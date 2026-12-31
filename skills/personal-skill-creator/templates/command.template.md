# `<command>` command reference

<!-- Document one public operation. Adapt the fictional export example to the real interface. Leave implementation details to the maintenance guide. -->

`export` saves counts for the finished jobs in one project. Use it when a dashboard needs a new summary.

## Syntax

```text
job-summary export --project NAME
```

## Arguments

| Argument | Required | Meaning |
| --- | --- | --- |
| `--project NAME` | Yes | Project identifier, for example `demo`. It must not be empty. |

<!-- Describe allowed combinations, precedence, and path bases when relevant. -->

## Prerequisites

The service must be configured and the account must have read access to the project.

## Behavior

A successful export replaces the previous summary. No finished jobs is a valid result with both counts set to zero.

## Failure and recovery

If the service cannot return a complete result, the command reports an error and leaves the previous summary unchanged. Check the project and permissions before retrying. An existing file is not evidence of a successful export.

## Result and output

| Exit code | Result |
| --- | --- |
| `0` | The command reports the path to the new `summary.json`. |
| `1` | Export failed. No new summary is available. |

<!-- Link to the data reference instead of repeating field definitions. Include partial results, no-ops, and other exit codes only if supported. -->
