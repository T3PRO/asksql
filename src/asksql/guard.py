"""Parse the SQL, refuse anything that is not a plain read, and add the row filters and limit.

Everything is an allow list. A new kind of statement, table or function is refused until someone
decides that it is safe.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from .policy import Policy

Schema = dict[str, dict[str, str]]

# Functions that sqlglot does not model itself. The ones it does model are listed by name below.
SAFE_FUNCTIONS = frozenset(
    """abs age avg cast ceil ceiling char_length coalesce concat concat_ws count cume_dist
    current_date current_timestamp date date_part date_trunc datetime dense_rank extract first_value
    floor greatest ifnull iif initcap instr julianday lag last_value lead least left length
    ln log lower ltrim make_date max min mod now nth_value ntile nullif percent_rank
    percentile_cont percentile_disc position power random rank replace right round row_number
    rtrim sign split_part sqrt stddev strftime string_agg group_concat substr substring sum
    time to_char to_date total trim trunc unixepoch upper variance""".split()
)
_FORBIDDEN = (
    exp.DML,
    exp.DDL,
    exp.Command,
    exp.Into,
    exp.Lock,
    exp.Parameter,
    exp.Placeholder,
)


class Refused(ValueError):
    """The query breaks a rule. The message is safe to show, and useful to the model."""


def _function_name(node: exp.Func) -> str:
    return (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()


# sqlglot gives some safe functions another canonical name than the one people write.
_CANONICAL = frozenset(
    """anonymous_agg_func array_agg case current_time date_add date_diff date_sub day day_of_month
    day_of_week day_of_year exists group_concat if in_out json_extract logical_and logical_or month
    quarter str_position str_to_date str_to_time stddev_pop stddev_samp time_str_to_time
    time_to_str timestamp timestamp_trunc to_char ts_or_ds_to_date ts_or_ds_to_timestamp
    variance_pop week year unix_to_time time_to_unix and or xor""".split()
)


def _check_functions(tree: exp.Query) -> None:
    for node in tree.find_all(exp.Func):
        name = _function_name(node)
        known = name in SAFE_FUNCTIONS or (
            name in _CANONICAL and not isinstance(node, exp.Anonymous)
        )
        if not known:
            raise Refused(f"the function {name}() is not allowed")


def _narrow_tables(tree: exp.Query, visible: Schema, policy: Policy, dialect: str) -> None:
    """Replace every table by a subquery with only its visible columns and rows.

    This is the rule that protects hidden data. Whatever the rest of the query does, such as
    SELECT member FROM member, which returns whole rows in PostgreSQL, the hidden column is gone.
    """
    columns = {table.lower(): (table, list(kinds)) for table, kinds in visible.items()}
    filters = {name.lower(): condition for name, condition in policy.row_filters.items()}
    tables = [
        source
        for scope in traverse_scope(tree)
        for source in scope.sources.values()
        if isinstance(source, exp.Table)
    ]
    for source in {id(table): table for table in tables}.values():
        name, shown = columns[source.name.lower()]
        inner = exp.select(*(exp.column(c, quoted=True) for c in shown)).from_(
            exp.Table(this=exp.to_identifier(name, quoted=True), meta_checked=True)
        )
        if condition := filters.get(name.lower()):
            inner = inner.where(sqlglot.parse_one(condition, read=dialect))
        alias = exp.to_identifier(source.alias or name, quoted=True)
        source.replace(exp.Subquery(this=inner, alias=exp.TableAlias(this=alias)))
    for table in tree.find_all(exp.Table):
        is_cte = any(table.name == cte.alias for cte in tree.find_all(exp.CTE))
        if not table.args.get("meta_checked") and not is_cte:
            raise Refused("this query reads a table in a way that cannot be checked")


def check(sql: str, schema: Schema, policy: Policy, dialect: str) -> str:
    """Return SQL that is safe to run, or raise Refused."""
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except SqlglotError as error:
        raise Refused(f"the SQL cannot be parsed: {str(error).splitlines()[0]}") from error
    if len(statements) != 1:
        raise Refused("exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise Refused("only SELECT is allowed")
    if found := next(tree.find_all(*_FORBIDDEN), None):
        raise Refused(f"{found.key.upper()} is not allowed")
    _check_functions(tree)

    visible = {
        table: {name: kind for name, kind in columns.items() if not policy.hides(table, name)}
        for table, columns in schema.items()
        if policy.allows(table)
    }
    names = {table.lower() for table in visible}
    for scope in traverse_scope(tree):
        for source in scope.sources.values():
            if not isinstance(source, exp.Table):
                continue
            if source.db or source.catalog:
                raise Refused("write table names without a schema")
            if source.name.lower() not in names:
                raise Refused(
                    f"there is no table {source.name!r}, use: {', '.join(sorted(visible))}"
                )
    known_sources = {id(s) for scope in traverse_scope(tree) for s in scope.tables}
    if any(id(table) not in known_sources for table in tree.find_all(exp.Table)):
        raise Refused("this query reads a table in a way that cannot be checked")

    try:
        # Expands SELECT * and resolves every column against the visible schema. A hidden column
        # is not in that schema, so it fails here like a column that does not exist.
        tree = qualify(
            tree,
            schema=dict(visible),
            dialect=dialect,
            quote_identifiers=True,
            validate_qualify_columns=True,
        )
    except SqlglotError as error:
        raise Refused(f"unknown column or name: {str(error).splitlines()[0]}") from error
    if any(tree.find_all(exp.Star)) and not all(
        isinstance(star.parent, exp.Count) for star in tree.find_all(exp.Star)
    ):
        raise Refused("list the columns instead of using *")

    _narrow_tables(tree, visible, policy, dialect)
    limited = exp.select("*").from_(tree.subquery("answer")).limit(policy.max_rows + 1)
    return limited.sql(dialect=dialect)
