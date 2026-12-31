# config Command Reference

## Syntax

Run from the Skill root:

```shell
uv run --locked python scripts/jira_base.py config init
uv run --locked python scripts/jira_base.py config validate
uv run --locked python scripts/jira_base.py config check
```

| Action | Behavior |
| --- | --- |
| `init` | Creates the config from the [template](../../templates/config.template.json), creating parent directories if needed. All optional fields are prefilled with their defaults. Fill in `base_url` and `pat` before validation. Does not overwrite an existing file or contact Jira. |
| `validate` | Checks the config file, fields, and local path rules without contacting Jira or writing to the output directory. It does not verify credentials or output write access. |
| `check` | Runs the same validation, then checks whether `GET /rest/api/2/myself` returns an authenticated user. It does not test JQL search compatibility or permissions to read specific issues or attachments. |

## Jira compatibility

- **Authentication:** Jira must accept `Authorization: Bearer <PAT>`. The Skill does not use Basic authentication with an email address and API token.
- **JQL search:** `search` and `refresh` send `startAt` and `maxResults` to `POST /rest/api/2/search` and use the response's `total` to verify completeness. Instances that offer only token-based pagination via `POST /rest/api/2/search/jql` are not compatible.

## Configuration file

All actions use [the same config path](../../SKILL.md#environment-variable). An absolute `JIRA_BASE_CONFIG_PATH` may point outside the Skill root; a relative path must remain inside it. An empty, invalid, or missing explicit path does not fall back to the default. `init` can create a missing file; the other actions require it to exist.

The file must be a regular UTF-8 JSON file containing one object. Unknown fields, duplicate keys, and non-finite numbers are rejected. Explicit values, including those written by `init`, are used as configured. Omit an optional field to use the current runtime default. Invalid values are rejected, not replaced with defaults.

| Field | Requirement or default |
| --- | --- |
| `base_url` | Required absolute ASCII Jira URL, including the context path if used. Do not include credentials, a query, or a fragment. Remote Jira requires HTTPS and a trusted certificate. HTTP is accepted only for `localhost`, `127.0.0.1`, and `[::1]`. |
| `pat` | Required non-empty PAT consisting of printable ASCII without whitespace. Set it locally in the file, not in chat or a command-line argument. |
| `output_root` | Defaults to `.out/`. A relative path starts at the Skill root, not at the config file or current directory. An explicit absolute directory can be outside the Skill root. |
| `request_timeout_seconds` | `60`; positive finite number, in seconds per request attempt. |
| `default_search_limit` | `50`; positive integer page size, not a total result limit. |
| `max_retries` | `3`; non-negative integer number of retries after the initial attempt. |
| `retry_backoff_seconds` | `1`; non-negative finite number, in seconds. |
| `max_attachment_bytes` | `104857600` (100 MiB); positive integer per file. |
| `max_total_attachment_bytes` | `1073741824` (1 GiB); positive integer per dataset. |

Config and output paths reject `..`, symbolic links, and Windows junctions. To keep your configuration and datasets when replacing the Skill directory, set `JIRA_BASE_CONFIG_PATH` and `output_root` to absolute paths outside it.

On Linux, the config must be owned by the current user with no group or other permissions (for example, `0600`). On Windows, restrict access with a private user ACL. Do not commit the config.

## Result

- `0`: the requested action succeeded.
- `1`: setup, validation, connection, or authentication failed. Read the diagnostic; it does not include the PAT.
- `2`: invalid command-line arguments.

`validate` and `check` do not modify the config. None of the actions creates a dataset.
