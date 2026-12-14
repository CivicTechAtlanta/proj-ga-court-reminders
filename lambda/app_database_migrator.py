"""CloudFormation and manual entry point for app database migrations."""

import json
import traceback

from app_db.config import AppDatabaseConfig
from app_db.migrate import migrate
from cfn_response import respond


def handler(event, context):
    if "ResponseURL" not in event:
        return migrate(AppDatabaseConfig.from_env())
    try:
        if event["RequestType"] == "Delete":
            data = {}
        else:
            summary = migrate(AppDatabaseConfig.from_env())
            data = {"Applied": json.dumps(summary["applied"])}
    except Exception as exc:  # noqa: BLE001 - CloudFormation must hear back
        traceback.print_exc()
        respond(
            event,
            "FAILED",
            {},
            "app-database-migrations",
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise
    return respond(event, "SUCCESS", data, "app-database-migrations")
