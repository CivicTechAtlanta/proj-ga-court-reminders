import os
from dataclasses import dataclass

from court_db.config import _load_secrets_manager_json


@dataclass(frozen=True)
class AppDatabaseConfig:
    host: str
    port: int
    database: str
    user: str
    password: str

    @classmethod
    def from_env(cls, environ=None, secret_loader=None):
        environ = os.environ if environ is None else environ
        secret_loader = secret_loader or _load_secrets_manager_json
        secret = (
            secret_loader(environ["APP_DB_SECRET_ID"])
            if environ.get("APP_DB_SECRET_ID")
            else {}
        )
        return cls(
            host=secret.get("host") or environ.get("APP_DB_HOST", "localhost"),
            port=int(secret.get("port") or environ.get("APP_DB_PORT", "7002")),
            database=secret.get("dbname") or environ.get("APP_DB_NAME", "appdb"),
            user=secret.get("username") or environ.get("APP_DB_USER", "app"),
            password=secret.get("password") or environ.get("APP_DB_PASSWORD", "app"),
        )
