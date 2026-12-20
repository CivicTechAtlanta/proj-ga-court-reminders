import psycopg

from .config import AppDatabaseConfig


def connect(config: AppDatabaseConfig):
    return psycopg.connect(
        host=config.host,
        port=config.port,
        dbname=config.database,
        user=config.user,
        password=config.password,
        connect_timeout=10,
        autocommit=True,
        options="-c statement_timeout=60000 -c lock_timeout=30000",
    )
