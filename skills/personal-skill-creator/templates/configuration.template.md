# <Skill name> configuration

<!-- Adapt the job-summary fields to the actual configuration template. If there is a config command, combine this information with its command reference instead of maintaining two field lists. -->

## Setup

Copy `templates/config.template.json` to `.config/config.json` under the skill root unless a different path is explicitly configured. Do not overwrite an existing configuration. Fill in required values locally, restrict access to your account, and keep the file out of version control.

<!-- Link to the entry's environment variable section. Describe the actual initialization and validation commands, if any, including whether they access a network. -->

## Fields

| Field | Required or default | Accepted value |
| --- | --- | --- |
| `service_url` | Required | Absolute HTTPS URL of the job service. |
| `access_token` | Required | Non-empty credential. Leave the template blank; do not put a real token in chat or command arguments. |
| `request_timeout_seconds` | `30` | Positive integer, in seconds. |
| `output_root` | `.out/` | Directory for summary files. Relative paths start at the skill root. |

## Validation and recovery

Blank required fields in the template must be filled before use. Omitting an optional field uses its default. Invalid values are errors, not requests for defaults. Correct the reported field before retrying.

<!-- State which operations read or change the file. Do not promise a configuration schema or validation command that does not exist. -->
