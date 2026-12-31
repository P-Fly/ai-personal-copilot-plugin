---
name: jira-base
description: 'Collect Jira issues, history, comments, and attachments into local datasets using the Jira REST API and a Personal Access Token (PAT). Use for complete JQL queries, refreshing a dataset, or retrying incomplete issues.'
compatibility: "Requires Python 3.12+, uv, and a Jira instance that accepts a PAT as a Bearer token and supports offset-based pagination on POST /rest/api/2/search. Supports Windows and Linux."
---
# Jira Base

Collect Jira facts into versioned local datasets without interpreting them.

## Commands

- [config](./references/commands/config.md): Initialize or validate local configuration, or check Jira authentication.
- [search](./references/commands/search.md): Create a dataset from a complete JQL query.
- [refresh](./references/commands/refresh.md): Rerun the saved JQL. Update the original dataset only if the complete set of matching issue keys can be verified.
- [retry](./references/commands/retry.md): Retry `partial` and `failed` issues in place without rerunning JQL. If no entries qualify, leave the data unchanged without contacting Jira.

`refresh` and `retry` replace an issue only after collecting and validating all required facts and requested attachments. If any part fails, they discard that attempt, keep any prior facts and files, record the failure, and continue with the next issue.

| Exit code | CLI output | Meaning |
| --- | --- | --- |
| `0` | `Status: success` on stdout | The command succeeded. A `retry` with no eligible issues does not establish dataset completeness. |
| `1` | `Status: incomplete` and `Dataset:` on stdout | The command created or updated a valid but incomplete dataset. |
| `1` | `Status: failed` and a diagnostic on stderr, no `Dataset:` | The operation failed. |
| `2` | Only `Error: Invalid command arguments.` on stderr, no `Status:` or `Dataset:` | Argument parsing failed. |

`Warning:` lines do not change the status or exit code. If a temporary directory could not be removed, check the reported path and remove that directory manually.

## Setup

From the Skill root, run these commands to prepare the Python environment and initialize the local configuration:

```shell
uv sync --locked
uv run --locked python scripts/jira_base.py config init
```

Fill in `base_url` and `pat` in the generated config. Edit the PAT locally; do not paste it into chat, pass it on the command line, or commit it.

```shell
uv run --locked python scripts/jira_base.py config validate
```

Validation is offline. Use `config check` when you also want to verify Jira authentication.

See the [config reference](./references/commands/config.md) for Jira compatibility, configuration fields, file permissions, and path overrides.

## Environment Variable

The Skill defines one environment variable:

| Variable | Purpose | Default |
| --- | --- | --- |
| `JIRA_BASE_CONFIG_PATH` | Config file path. Relative paths start at the Skill root. | `.config/config.json` |

## Quick Use

```shell
uv run --locked python scripts/jira_base.py search --jql "project = ABC AND issuetype = Bug"
uv run --locked python scripts/jira_base.py search --jql-file query.jql
uv run --locked python scripts/jira_base.py refresh --dataset-dir DATASET_DIRECTORY_NAME
uv run --locked python scripts/jira_base.py retry --dataset-dir DATASET_DIRECTORY_NAME
```

`output_root` defaults to `.out/` under the Skill root. Replace `DATASET_DIRECTORY_NAME` with a directory name relative to `output_root`.

`search` collects issue facts, history, comments, and attachment metadata; use `--download-attachments` only when binaries are needed. Use the reported `Dataset:` path for subsequent operations and check the manifest's completeness before using the data. Do not read the dataset while it is being updated. If a lock remains, see [in-place updates and recovery](./references/dataset-schema.md#in-place-updates-and-recovery).
