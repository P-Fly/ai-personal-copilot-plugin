# search Command Reference

`search` retrieves Jira facts into one new application-neutral dataset.

## Syntax

Run from the Skill root:

```text
uv run --locked python scripts/jira_base.py search (--jql JQL | --jql-file PATH) [--limit N] [--download-attachments]
```

## Arguments

| Argument | Required | Description |
| --- | --- | --- |
| `--jql` | One of two | Complete JQL expression; mutually exclusive with `--jql-file`. |
| `--jql-file` | One of two | UTF-8 file containing complete JQL; mutually exclusive with `--jql`. |
| `--limit` | No | Positive Jira REST page size; overrides the configured value and does not limit the total result count. |
| `--download-attachments` | No | Download attachment binaries in addition to the attachment metadata collected by default. |

## Selection

- `--jql` accepts the complete query, including an optional `ORDER BY` clause for Jira pagination. The manifest's issue index does not preserve Jira result order.
- `--jql-file` must be a regular UTF-8 file inside the Skill, not the active config file. A relative path starts at the Skill root. One trailing LF or CRLF is removed if present.
- Both inputs reject empty or whitespace-only queries before contacting Jira. All other whitespace is preserved.
- `--limit` overrides `default_search_limit`, which defaults to `50`. The page size is saved and also used for paginated history and comments; it does not truncate the result set.
- Search uses the current [Jira configuration](./config.md). The dataset is published under `output_root`, which defaults to `.out/` within the Skill root.

The resolved complete JQL is persisted unchanged in `manifest.json`. The command does not inject, remove, or reinterpret JQL predicates.

Use `--limit` to set page size, not a `LIMIT` clause in JQL. Jira validates the query as submitted.

To retrieve a known list of issues, encode the list in complete JQL. For example:

```text
uv run --locked python scripts/jira_base.py search --jql "key in (ABC-123, ABC-456, ABC-789) ORDER BY key ASC"
```

For a long list, generate the same complete JQL into a file, then use:

```text
uv run --locked python scripts/jira_base.py search --jql-file selected-issues.jql
```

## Collection

For each selected issue, the command retrieves:

1. The current issue payload and normalized issue fields.
2. Every readable changelog page.
3. Every readable comment page.
4. Attachment metadata.

The command creates the manifest and one aggregate issue bundle for each successfully or partially collected issue, as described in the [dataset schema reference](../dataset-schema.md).

`--download-attachments` additionally downloads binary attachment content to the dataset's `attachments/` directory. Metadata collection is mandatory regardless of this flag.

## Failure Rules

- If the selected issue set cannot be confirmed complete, or any required issue fact or requested attachment cannot be collected, the dataset records the failure and is marked incomplete instead of treating unavailable data as empty.
- Before using a dataset as complete input, check `summary.complete`, `selection_result.consistent`, and the relevant issue statuses in `manifest.json`; file existence alone does not establish completeness.
- Use [retry](./retry.md) for `partial` or `failed` issue entries. Use [refresh](./refresh.md) to rerun the saved JQL after a selection failure.

See the [dataset schema reference](../dataset-schema.md) for completeness fields and issue status meanings.

## Result

- `0`: a complete dataset was published.
- `1`: an incomplete dataset was published, or the operation failed without publishing a dataset. Only a published result includes a `Dataset:` path.
- `2`: invalid command-line arguments.

## Output

Search creates `output_root` if needed and publishes to a new `dataset_<UTC timestamp>_<opaque id>` directory. If the destination already exists, the command fails rather than updating it. Use the returned path to open `manifest.json`.