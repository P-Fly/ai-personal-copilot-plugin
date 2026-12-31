# retry Command Reference

`retry` retries only the `partial` and `failed` issue entries in an existing dataset and updates it at its original path. It does not run the saved JQL or recollect `success` or `not_found` entries.

## Syntax

Run from the Skill root:

```text
uv run --locked python scripts/jira_base.py retry --dataset-dir PATH
```

## Arguments

| Argument | Required | Description |
| --- | --- | --- |
| `--dataset-dir` | Yes | Existing dataset directory beneath `output_root`. Relative paths are based on `output_root`. |

## Preconditions

- The input must pass [dataset validation](../dataset-schema.md), including its manifest, referenced issue bundles, and downloaded attachments.
- Retry requires valid local [configuration](./config.md) even when there are no eligible entries. When it contacts Jira, use the same Jira instance that produced the input.

## Behavior

1. Acquire the [dataset lock](../dataset-schema.md#in-place-updates-and-recovery) and validate the input before making Jira requests.
2. Identify issue keys whose index status is `partial` or `failed`.
3. Recollect each eligible issue in full using the saved page size, attachment policy, and limits. Replace its facts and binaries together only after a complete, validated collection.
4. Update the retried entries and summary at `PATH`, preserve ineligible entries' statuses and collected facts, and validate the result. No new dataset directory is published.

`retry` does not execute or alter the saved JQL, modify successful issue bundles, add newly matching issues, remove no-longer-matching issues, or retry `not_found` entries.

On a committed retry, retained failure messages may be redacted against the current PAT, including messages belonging to `not_found` entries and selection failures. Their statuses and recorded facts remain unchanged.

If there are no `partial` or `failed` entries, the command succeeds without Jira requests and leaves the dataset unchanged.

A completed retry preserves `dataset_id`, `created_at`, `refreshed_at`, and `refresh_generation` and sets `updated_at` to the collection-start time. A no-op changes none of these fields.

## Failure Rules

- If any required fact or requested download fails, or the new bundle fails validation, discard the entire attempt for that issue and continue. Even a single failed comment page or attachment download prevents replacing any of its facts or binaries.
- With a prior bundle, the entry remains `partial`; only the failure details change. Without one, the entry remains `failed` unless the current issue request returns `404`, in which case it becomes `not_found`. See [whole-issue updates](../dataset-schema.md#whole-issue-updates).
- Retrying issue-level failures cannot change `selection_result` or resolve a selection failure. Use [refresh](./refresh.md) to rerun the saved JQL.
- An existing lock stops the command before dataset validation or Jira requests.
- A failure before writing leaves the data unchanged. Once writing starts, a failure or interruption may leave partial changes. See [in-place updates and recovery](../dataset-schema.md#in-place-updates-and-recovery).

## Result

- `0`: the updated dataset is complete, or there were no eligible entries. A no-op does not imply completeness.
- `1`: the dataset was updated and is incomplete, or the operation failed. A failure does not guarantee that the input was left unchanged.
- `2`: invalid command-line arguments.

## Output

After a validated update or a no-op, `retry` reports the original dataset location as `Dataset:`. On failure it reports a diagnostic, not a `Dataset:` result.