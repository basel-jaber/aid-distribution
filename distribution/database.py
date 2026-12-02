import atexit
import os
from threading import Lock

from psycopg_pool import ConnectionPool


pool_lock = Lock()
pool = None


def connect():
    global pool
    with pool_lock:
        if pool is None:
            pool = ConnectionPool(
                os.environ["DATABASE_URL"],
                kwargs={
                    "autocommit": True,
                    "connect_timeout": 2,
                    "options": "-c statement_timeout=1500",
                },
                min_size=2,
                max_size=4,
                timeout=1.5,
                open=False,
            )
            pool.open()
            atexit.register(pool.close)
    return pool.connection()
