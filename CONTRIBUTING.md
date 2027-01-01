# Contributing

Thanks for your interest in the GA Court Reminders project!

## Branch Naming

We generally do development tied to GitHub issues.  Do development on a branch with name tied to the issue: use the pattern `issue-XX-short-description`, e.g. `issue-18-repo-structure-update`

## Pull Requests

- PRs require at least 1 review before merging
- Use **squash merge** to main

## Local Development Setup

For the full local stack, follow [Getting started](README.md#getting-started).
After you configure credentials, [start the local stack](README.md#step-4-start-the-local-stack).

## Running Tests and Linting

For the Python checks alone, run these commands from the repository root with
[uv](https://docs.astral.sh/uv/) installed:

```bash
uv sync --locked
./script/lint
uv run ruff format --check .
./script/test
```

The test suite skips database integration tests when the required databases
are unavailable. See [Checks](README.md#checks) for the script shortcuts.
To apply formatting instead of just checking it, run `./script/format`.

The [Test workflow](.github/workflows/test.yml) runs these checks in its
Lint and test job. Its separate Synthesize CDK stacks job runs on pull
requests and pushes to main. To reproduce that job after `uv sync --locked`,
use Node.js 22 and the AWS CDK CLI (`npm install --global aws-cdk`) with
a running container engine for Lambda bundling in both modes. On ARM64
Linux, the AWS mode requires support for running amd64 containers.

```bash
uv run cdk synth --quiet --output cdk.out.aws
uv run cdk synth --quiet --context court_db=local --output cdk.out.local
```

The first command uses SQL Server (the default AWS mode). The second uses
Floci Postgres. The repository ignores `cdk.out/`. Keep `cdk.out.aws/` and
`cdk.out.local/` out of your commit as well.

## Adding a Dependency

For a project dependency, run `uv add <package>` at the repository root.
This updates `pyproject.toml` and `uv.lock`. Lambda functions bundle packages
from [lambda/requirements.txt](lambda/requirements.txt). Add a new runtime
dependency there and use `uv add --dev <package>` at the root if tests also
need to import it.

## Working on Reminders

See [Lambda functions](README.md#lambda-functions) for the entry points.
The reminder logic and message templates are in [lambda/reminders/](lambda/reminders/).
See [Testing the reminder cadences](README.md#testing-the-reminder-cadences)
for the local test data.
