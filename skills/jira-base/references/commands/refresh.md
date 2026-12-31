# refresh Command Reference

`refresh` reruns the saved JQL, applies the saved collection settings, and updates the existing dataset at its original path.

## Syntax

Run from the Skill root:

```text
uv run --locked python scripts/jira_base.py refresh --dataset-dir PATH
```

## Arguments

| Argument | Required | Description |
| --- | --- | --- |
| `--dataset-dir` | Yes | Existing dataset directory beneath `output_root`. Relative paths are based on `output_root`. |

No JQL, limit, output directory, or attachment option is accepted. Run `search` to create a dataset with a different selection or attachment policy.

## Preconditions

- The input must pass [dataset validation](../dataset-schema.md), including its manifest, referenced issue bundles, and downloaded attachments.
- The saved JQL is run against the current [Jira connection](./config.md). Use the same Jira instance that produced the input.

## Behavior

1. Acquire the [dataset lock](../dataset-schema.md#in-place-updates-and-recovery) and validate the input before making Jira requests.
2. Rerun the stored JQL unchanged and verify the complete selection before modifying any data.
3. Remove issues and their binaries that no longer match. A confirmed result of zero matches removes all previously indexed issues and their binaries.
4. Collect each selected issue using the saved page size, attachment policy, and limits. Replace its facts and binaries together only after a complete, validated collection.
5. Update the manifest at `PATH` and validate the dataset. No new dataset directory is published.

A completed refresh preserves `dataset_id` and `created_at`, sets `updated_at` and `refreshed_at` to the collection-start time, and increments `refresh_generation` by one.

## Failure Rules

- An existing lock stops the command before dataset validation or Jira requests.
- A failed JQL request, incomplete pagination, or inconsistent selection stops the command with `Status: failed` before issue collection. The original data and manifest remain unchanged, and the command releases its lock.
- An issue collection or validation failure does not discard other issues' updates. [Whole-issue updates](../dataset-schema.md#whole-issue-updates) keep the prior bundle and binaries as `partial`, or record `failed` or `not_found` without a bundle. Use [retry](./retry.md) for `partial` and `failed` entries.
- A failure before writing leaves the data unchanged. Once writing starts, a failure or interruption may leave partial changes. See [in-place updates and recovery](../dataset-schema.md#in-place-updates-and-recovery).

## Result

- `0`: the dataset was updated and is complete.
- `1`: the dataset was updated and is incomplete, or the operation failed. A failure does not guarantee that the input was left unchanged.
- `2`: invalid command-line arguments.

## Output

After a validated update, `refresh` reports the original dataset location as `Dataset:`. On failure it reports a diagnostic, not a `Dataset:` result.