"""
The data store for Python and PostgreSQL (no ORM, DB-API 2.0, psycopg2 or psycopg), used by the generated DAO.
"sdmc init -lang python -db pg" writes it to the DAO folder, "sdmc ds" updates it to the sdmc version.

The generated DAO call only the adapter: the methods of DataStore below and OutParam. Keep their
names and parameters; everything else is yours: the connection, logging, retries, whatever you need.

    import psycopg2
    from dbal.data_store_no_orm import create_ds

    ds = create_ds(psycopg2.connect(host='localhost', dbname='postgres', user='postgres', password=''))
    tasks = TasksDao(ds).read_task_list()
    ds.commit()

Made from src/resources/data_store_no_orm.py of SQL DAL Maker: https://sqldalmaker.sourceforge.net/
"""


class OutParam:
    """
    OUT and INOUT parameters of a procedure: pass it among the parameters, read value after the call.
    """

    def __init__(self, value=None):
        self.value = value


class DataStore:

    def in_transaction(self) -> bool:
        pass

    def begin(self):
        pass

    def commit(self):
        pass

    def rollback(self):
        pass

    # the adapter of the generated DAO ------------------------------------------------------------------

    def insert_row(self, sql, params, ai_values):
        """
        :param sql: str
        :param params: list, values of SQL parameters
        :param ai_values: a list like [["o_id", None], ...] to obtain the generated values
        :return: None
        :raises Exception: if no rows inserted
        """
        pass

    def exec_dml(self, sql, params):
        """
        :param sql: str
        :param params: list, values of SQL parameters; OutParam for OUT and INOUT of a procedure
        :return: int, the number of affected rows
        """
        pass

    def query_scalar(self, sql, params, out_params=None):
        """
        :param sql: str
        :param params: list, values of SQL parameters
        :param out_params: DAO methods declared with "out_params" pass it; not used here
        :return: the single scalar value
        :raises Exception: if the number of fetched rows != 1
        """
        pass

    def query_all_scalars(self, sql, params, out_params=None):
        """
        :param sql: str
        :param params: list, values of SQL parameters
        :param out_params: DAO methods declared with "out_params" pass it; not used here
        :return: list of scalar values
        """
        pass

    def query_row(self, sql, params, out_params=None):
        """
        :param sql: str
        :param params: list, values of SQL parameters
        :param out_params: DAO methods declared with "out_params" pass it; not used here
        :return: dict, the single fetched row, or an error string
        """
        pass

    def query_all_rows(self, sql, params, callback, out_params=None):
        """
        :param sql: str
        :param params: list, values of SQL parameters
        :param callback: called with each fetched row, a dict column -> value
        :param out_params: DAO methods declared with "out_params" pass it; not used here
        :return: None
        """
        pass


def create_ds(conn) -> DataStore:
    """
    :param conn: a DB-API connection of psycopg2 or psycopg
    """
    return _DS(conn)


class _DS(DataStore):

    def __init__(self, conn):
        self.conn = conn

    def in_transaction(self) -> bool:
        # libpq PQtransactionStatus, the same in psycopg2 (2.8+) and psycopg: 0 is IDLE
        return self.conn.info.transaction_status != 0

    def begin(self):
        pass  # psycopg starts a transaction by itself with the first statement

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def insert_row(self, sql, params, ai_values):
        sql = _format_sql(sql)
        if len(ai_values) > 0:
            sql += ' RETURNING ' + ', '.join(ai[0] for ai in ai_values)

        def do_insert(cursor):
            cursor.execute(sql, params)
            if cursor.rowcount == 0:
                raise Exception('No rows inserted')
            if len(ai_values) > 0:
                row = cursor.fetchone()
                for i in range(len(ai_values)):
                    ai_values[i][1] = row[i]

        self._exec(do_insert)

    def exec_dml(self, sql, params):
        sql = _format_sql(sql)

        def do_exec(cursor):
            if _get_sp_name(sql) is None:
                cursor.execute(sql, params)
                return cursor.rowcount
            # a procedure: OUT and INOUT values come as the row of the call
            out_params = []
            call_params = []
            for p in params:
                if isinstance(p, OutParam):
                    call_params.append(p.value)
                    out_params.append(p)
                else:
                    call_params.append(p)
            cursor.execute(sql, call_params)
            if len(out_params) > 0:
                row0 = cursor.fetchone()
                if len(row0) != len(out_params):
                    # OUT and INOUT given as literals ('ref1') are in the row too: the modes of the arguments say where
                    out_params = _get_out_params_by_modes(cursor, sql, params, len(row0))
                for i, value in enumerate(row0):
                    if out_params[i] is not None:
                        out_params[i].value = value
            return 0

        return self._exec(do_exec)

    def query_scalar(self, sql, params, out_params=None):
        rows = self.query_all_scalars(sql, params, out_params)
        if len(rows) == 0:
            raise Exception('No rows')
        if len(rows) > 1:
            raise Exception('More than 1 row exists')
        return rows[0]

    def query_all_scalars(self, sql, params, out_params=None):
        sql = _format_sql(sql)
        res = []

        def fetch_all(cursor):
            cursor.execute(sql, params)
            for row in cursor:
                res.append(row[0])

        self._exec(fetch_all)
        return res

    def query_row(self, sql, params, out_params=None):
        rows = []
        self.query_all_rows(sql, params, lambda row: rows.append(row), out_params)
        if len(rows) == 1:
            return rows[0]
        if len(rows) == 0:
            return 'No rows'
        return 'More than 1 row exists'

    def query_all_rows(self, sql, params, callback, out_params=None):
        sql = _format_sql(sql)

        def fetch_all(cursor):
            cursor.execute(sql, params)
            columns = [col[0] for col in cursor.description]
            for row in cursor:
                callback(dict(zip(columns, row)))

        self._exec(fetch_all)

    def _exec(self, func):
        cursor = self.conn.cursor()  # sqlite3 and mysql-connector cursors are not context managers
        try:
            return func(cursor)
        finally:
            cursor.close()


def _format_sql(sql):
    return sql.replace('?', '%s')


def _get_sp_name(sql):
    parts = sql.split()
    if len(parts) >= 2 and parts[0].strip().lower() == 'call':
        name = parts[1]
        end = name.find('(')
        if end == -1:
            return name
        return name[0:end]
    return None


def _get_out_params_by_modes(cursor, sql, params, row_len):
    """
    The row of "call p(...)" has the OUT and INOUT arguments in their order, the literal ones too.
    :return: list, for each value of the row its OutParam, or None for a literal or a value without OutParam
    """
    args = _get_call_args(sql)
    name = _get_sp_name(sql)
    schema = None
    if '.' in name:
        schema, name = name.rsplit('.', 1)
        schema = _unquote_name(schema)
    name = _unquote_name(name)
    cursor.execute('select p.proargmodes::text[] from pg_proc p join pg_namespace n on n.oid = p.pronamespace'
                   ' where p.prokind = %s and p.proname = %s and (%s::text is null or n.nspname = %s)'
                   ' and coalesce(array_length(p.proargmodes, 1), p.pronargs) = %s',
                   ['p', name, schema, schema, len(args)])
    found = cursor.fetchall()
    if len(found) != 1:
        raise Exception('Procedure {} with {} arguments: {} found'.format(name, len(args), len(found)))
    modes = found[0][0] or []
    out_params = []
    param_index = 0
    for i, arg in enumerate(args):
        n = arg.count('%s')
        param = params[param_index] if n == 1 else None
        param_index += n
        if i < len(modes) and modes[i] in ('o', 'b'):
            out_params.append(param if isinstance(param, OutParam) else None)
    if len(out_params) != row_len:
        raise Exception('Procedure {}: {} OUT and INOUT arguments, {} values'.format(name, len(out_params), row_len))
    return out_params


def _get_call_args(sql):
    """
    "call p(%s, 'a,b', f(1, 2))" -> ["%s", "'a,b'", "f(1, 2)"]
    """
    start = sql.find('(')
    if start == -1:
        return []
    args = []
    depth = 0
    quote = None
    current = ''
    for c in sql[start + 1:]:
        if quote is not None:
            if c == quote:
                quote = None
        elif c in '\'"':
            quote = c
        elif c == '(':
            depth += 1
        elif c == ')':
            if depth == 0:
                break
            depth -= 1
        elif c == ',' and depth == 0:
            args.append(current.strip())
            current = ''
            continue
        current += c
    if current.strip() != '' or len(args) > 0:
        args.append(current.strip())
    return args


def _unquote_name(name):
    if len(name) >= 2 and name[0] == '"' and name[-1] == '"':
        return name[1:-1]
    return name.lower()
