"""Supabase (Postgres) connection. Pazhaya sqlite3 maathiriye use pannalam:

    with db() as c:
        row = c.execute("SELECT * FROM shops WHERE slug=?", (slug,)).fetchone()
        row["name"], row[0], dict(row)

Block mudinja commit, error vandhaa rollback. .env-la DATABASE_URL venum.
"""
import os
import threading
import time

import psycopg
from psycopg.adapt import Loader
from psycopg.types.numeric import FloatLoader
from psycopg_pool import ConnectionPool

IntegrityError = psycopg.IntegrityError

_pool = None
_pool_pid = None
_lock = threading.Lock()


class Row(dict):
    """sqlite3.Row maathiri: row["name"] um row[0] um velai seiyum."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _row_factory(cursor):
    names = [d.name for d in cursor.description or []]
    return lambda values: Row(zip(names, values))


class _TimeText(Loader):
    """timestamp-a SQLite maathiri 'YYYY-MM-DD HH:MM:SS' text-a tharum."""
    def load(self, data):
        return bytes(data).decode()[:19]


def _configure(conn):
    conn.adapters.register_loader("timestamp", _TimeText)
    conn.adapters.register_loader("numeric", FloatLoader)   # AVG / SUM -> float
    conn.execute("SET timezone TO 'UTC'")


def _check(conn):
    """30 sec-ku mela summa irundha connection-a mattum test pannum (ovvoru vaati panna slow)."""
    if time.monotonic() - getattr(conn, "_last_used", 0) > 30:
        ConnectionPool.check_connection(conn)


def _get_pool():
    global _pool, _pool_pid
    with _lock:
        if _pool is None or _pool_pid != os.getpid():       # gunicorn worker-ku thani pool
            url = os.environ.get("DATABASE_URL", "").strip()
            if not url:
                raise RuntimeError("DATABASE_URL .env-la podunga (Supabase > Connect > Session pooler)")
            _pool = ConnectionPool(
                url, min_size=1, max_size=int(os.environ.get("DB_POOL", "5")),
                kwargs={"row_factory": _row_factory, "prepare_threshold": None, "autocommit": True},
                configure=_configure, check=_check, open=True)
            _pool_pid = os.getpid()
    return _pool


def _sql(query, params):
    """Code-la irukkura ? -> Postgres %s."""
    if not params:
        return query, None
    return query.replace("%", "%%").replace("?", "%s"), params


class _Conn:
    def __enter__(self):
        self._pool = _get_pool()
        self._conn = self._pool.getconn()
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._conn._last_used = time.monotonic()
            self._pool.putconn(self._conn)
        return False

    def _begin(self):
        """Write-ku mattum transaction. Verum SELECT-ku vendaam: network round trip micham."""
        if self._conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
            self._conn.execute("BEGIN")

    def execute(self, query, params=()):
        q = query.lstrip().upper()
        if not q.startswith("SELECT") or "FOR UPDATE" in q:
            self._begin()
        return self._conn.execute(*_sql(query, params))

    def executemany(self, query, rows):
        rows = list(rows)
        if rows:
            self._begin()
            with self._conn.cursor() as cur:
                cur.executemany(query.replace("%", "%%").replace("?", "%s"), rows)

    def rollback(self):
        self._conn.rollback()


def db():
    return _Conn()