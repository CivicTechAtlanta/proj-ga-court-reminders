"""Print the connection URL of the --mock or --app database in Floci.

By default the URL is for clients on this machine (DBeaver, psql), through
the RDS proxy port docker-compose.yml publishes. With --docker-network it
is for containers on the project's Docker network, such as the psql
container that `script/db/psql --mock|--app` starts. Credentials come from the Secrets
Manager secret the selected database stack writes; locally they are dummy values.
"""

import argparse
import json
import os
from urllib.parse import quote

import boto3


LOCAL_ENDPOINT_URL = "http://localhost:4566"
TARGETS = {
    "mock": ("CourtDatabaseStack", "CourtCaseDatabase", "CourtCaseDatabaseCredentials"),
    "app": ("CourtAppDatabaseStack", "AppDatabase", "AppDatabaseCredentials"),
}


def main():
    parser = argparse.ArgumentParser()
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--mock", dest="target", action="store_const", const="mock")
    target.add_argument("--app", dest="target", action="store_const", const="app")
    parser.add_argument(
        "--docker-network",
        action="store_true",
        help="address the database as containers on the compose network see it",
    )
    args = parser.parse_args()
    stack, instance_prefix, secret_prefix = TARGETS[args.target]

    if os.getenv("AWS_ENDPOINT_URL") != LOCAL_ENDPOINT_URL:
        raise SystemExit("This helper only reads local Floci.")

    # Resolve the instance and secret through the stack rather than by
    # listing: a rolled-back update can leave orphaned copies behind in Floci.
    resources = boto3.client("cloudformation").list_stack_resources(StackName=stack)[
        "StackResourceSummaries"
    ]
    instance_id = _physical_id(
        resources, "AWS::RDS::DBInstance", instance_prefix, stack
    )
    secret_arn = _physical_id(
        resources, "AWS::SecretsManager::Secret", secret_prefix, stack
    )

    instance = boto3.client("rds").describe_db_instances(
        DBInstanceIdentifier=instance_id
    )["DBInstances"][0]
    endpoint = instance["Endpoint"]
    creds = json.loads(
        boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)[
            "SecretString"
        ]
    )

    host = endpoint["Address"] if args.docker_network else "localhost"
    print(
        f"postgresql://{quote(creds['username'], safe='')}:{quote(creds['password'], safe='')}"
        f"@{host}:{endpoint['Port']}/{quote(creds['dbname'], safe='')}"
    )


def _physical_id(resources, resource_type, logical_prefix, stack="CourtDatabaseStack"):
    matches = [
        r["PhysicalResourceId"]
        for r in resources
        if r["ResourceType"] == resource_type
        and r["LogicalResourceId"].startswith(logical_prefix)
    ]
    if len(matches) != 1:
        raise SystemExit(
            f"Expected one {resource_type} {logical_prefix}* in {stack}, "
            f"found {len(matches)}; run: . script/setup"
        )
    return matches[0]


if __name__ == "__main__":
    main()
