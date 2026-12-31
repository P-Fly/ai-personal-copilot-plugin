# Dataset Schema Reference

`jira-base` reads and writes dataset schema version `1.0`. The bundled [manifest](../schemas/manifest.schema.json), [issue bundle](../schemas/issue-bundle.schema.json), and [common definitions](../schemas/common.schema.json) define the JSON structure. This reference also describes invariants enforced at runtime.

## Dataset Layout

```text
dataset_<name>/
    manifest.json
    issues/
        <issue-key>.json
    attachments/
        <issue-key>/
            <attachment-id>
```

`manifest.json` is the machine-readable entry point. Each referenced issue bundle contains the current issue facts, history, comments, attachment metadata, and issue-level failures. JSON files use UTF-8. A binary is present for each successful download and is named by attachment ID, not by the original filename. Bundle and attachment paths are relative to the dataset directory and use `/`. Use the reported dataset path rather than deriving it from `dataset_id`.

## In-Place Updates and Recovery

`search` creates a new dataset. `refresh` and `retry` update an existing dataset at its original path and share a `.<dataset-name>.jira-base.lock` file beside that directory. They acquire the lock before validating the input or contacting Jira. If the lock already exists, the command returns `Status: failed` with exit code `1` and reports the dataset and lock paths on stderr without modifying the dataset. The lock may belong to a running command or remain after an interrupted or failed update; its presence does not establish that the dataset is damaged.

The command removes the lock if it completes and the result passes validation, including a valid but incomplete result, or if it can confirm no dataset writes began. If writes may have started and the result cannot be confirmed, it leaves the lock in place. If the result is validated but the lock cannot be removed, the command reports the result and a warning. The update is not atomic across the whole dataset and does not create a backup or roll back changes. The lock does not block readers; arrange for downstream readers and other tools not to access the dataset during an update.

For a leftover lock, first confirm that no update is still running. Inspect the data or restore a known-good copy before deciding whether to reuse the directory. Remove the reported lock file manually only after making that decision; the CLI does not remove existing locks automatically. The next update validates the input before writing. Passing validation does not prove that the interrupted update finished. If you cannot establish that the data is usable, leave the affected dataset alone and use [search](./commands/search.md) to create a new one.

### Whole-issue updates

`search` can store the readable parts of a newly collected issue. In contrast, `refresh` and `retry` replace an issue only when its current fields, history, comments, attachment metadata, and all requested binaries have been collected and validated together. A successful replacement removes obsolete binaries for that issue.

If an attempt fails, none of its facts or files are used. The index records the latest failures and collection continues with the next issue:

| Prior bundle | Result |
| --- | --- |
| Present, including a partial bundle | `partial`. Keep the entire prior bundle and binaries, including their collection timestamps. Replace only `failures` in the bundle to match the index. This also applies to a current issue request returning `404`. |
| Absent | `failed`, or `not_found` if the current issue request returned `404`. The path stays `null`; no bundle or binaries are saved. |

For retained data, `failures` describes the latest attempt, not necessarily the contents of the stored bundle. For example, a failed download can coexist with a previous `downloaded` record and its file. This replacement rule does not make filesystem writes atomic.

## Manifest

```json
{
  "schema_version": "1.0",
  "dataset_id": "20260825T093000Z-7f3a27c2df4f41a4a9cb3a62da7452f2",
  "created_at": "2026-08-25T09:30:00Z",
  "updated_at": "2026-08-25T09:30:00Z",
  "refreshed_at": null,
  "refresh_generation": 0,
  "summary": {
    "selected": 2,
    "success": 1,
    "partial": 0,
    "failed": 1,
    "not_found": 0,
    "complete": false
  },
  "selection": { "jql": "project = ABC AND issuetype = Bug" },
  "selection_result": { "reported_total": 2, "fetched_issue_count": 2, "consistent": true },
  "collection": {
    "download_attachments": false,
    "page_size": 50,
    "max_attachment_bytes": 104857600,
    "max_total_attachment_bytes": 1073741824
  },
  "issues": {
    "ABC-123": { "status": "success", "path": "issues/ABC-123.json", "failures": [] },
    "ABC-456": {
      "status": "failed",
      "path": null,
      "failures": [
        {
          "scope": "issue",
          "operation": "get_issue",
          "message": "HTTP 503",
          "occurred_at": "2026-08-25T09:30:10Z",
          "http_status": 503,
          "exception_type": "TransportError"
        }
      ]
    }
  },
  "selection_failures": []
}
```

Lifecycle timestamps record collection-start times, not when a command finishes:

- `created_at`: the initial `search` collection-start time; it never changes.
- `updated_at`: the collection-start time recorded by the operation that wrote the current manifest.
- `refreshed_at`: the collection-start time recorded by the most recent `refresh` that updated the manifest, or `null` if it has not been refreshed.

`refresh_generation` starts at zero and increments when `refresh` writes the updated manifest. Store it as a non-negative integer, not a floating-point number such as `0.0`. A retry preserves `refreshed_at` and `refresh_generation`; a no-op does not change the manifest. These fields do not indicate whether an interrupted update finished.

`refresh` and `retry` validate the saved manifest before contacting Jira or changing the dataset. `selection.jql` must contain a non-whitespace character. Issue keys and attachment IDs must be safe path components, even when there is no corresponding file. Consecutive dots (`..`) and trailing dots are not allowed.

The `issues` index contains the unique, usable issue keys obtained from the JQL selection, including entries without a bundle. `summary.selected` and `selection_result.fetched_issue_count` both equal the index size. The four status counters count the corresponding entries and sum to `summary.selected`. `selection_result.reported_total` is null when no usable total was recorded. A consistent selection has a matching reported total and no selection failures.

Issue index status has these invariants:

- `success`: the bundle path is present and `failures` is empty.
- `partial`: a usable bundle path is present and `failures` is non-empty.
- `failed`: no usable bundle exists, the path is null, and `failures` is non-empty.
- `not_found`: the current issue request returned HTTP `404` and no usable bundle is available; the path is null and `failures` is non-empty.

`summary.complete` is true exactly when `selection_result.consistent` is true, `selection_failures` is empty, and every indexed issue is `success`.

An empty complete selection has `reported_total: 0`, `fetched_issue_count: 0`, `consistent: true`, no selection failures, and `summary.complete: true`. Consumers can therefore distinguish an empty result from a failed or incomplete selection.

Dataset validation also checks counters, bundle paths, and referenced files. Each bundle must match the manifest's `dataset_id`, its index key, and its index entry's `failures`. The directory tree must contain only regular files and directories, with no symbolic links or Windows junctions.

## Issue Bundle

Each `issues/<issue-key>.json` contains:

```json
{
  "schema_version": "1.0",
  "dataset_id": "20260825T093000Z-7f3a27c2df4f41a4a9cb3a62da7452f2",
  "issue_key": "ABC-123",
  "collected_at": "2026-08-25T09:30:02Z",
  "issue": {
    "issue_id": "10001",
    "summary": "Example issue",
    "status": { "id": "1", "name": "Open" },
    "priority": null,
    "assignee": null,
    "reporter": null,
    "created_at": "2026-08-20T08:00:00Z",
    "updated_at": "2026-08-25T09:00:00Z",
    "fields": {
      "summary": "Example issue",
      "status": { "id": "1", "name": "Open" },
      "priority": null,
      "assignee": null,
      "reporter": null,
      "created": "2026-08-20T08:00:00.000+0000",
      "updated": "2026-08-25T09:00:00.000+0000",
      "attachment": []
    },
    "source": {
      "api": "/rest/api/2/issue/ABC-123",
      "collected_at": "2026-08-25T09:30:01Z",
      "raw": {
        "id": "10001",
        "key": "ABC-123",
        "fields": {
          "summary": "Example issue",
          "status": { "id": "1", "name": "Open" },
          "priority": null,
          "assignee": null,
          "reporter": null,
          "created": "2026-08-20T08:00:00.000+0000",
          "updated": "2026-08-25T09:00:00.000+0000",
          "attachment": []
        }
      }
    }
  },
  "histories": [],
  "comments": [],
  "attachments": [],
  "failures": []
}
```

Known source-null values are `null`; a missing required nested fact or a value with an unexpected type is a collection failure, not known absence. The platform-specific optional source members currently defined are:

- Jira user `accountId` and `name`: an omitted member is normalized to `account_id: null` or `name: null`; a present value must be a string or null.
- Changelog item `fieldId`: an omitted member is normalized to `field_id: null`; a present value must be a string or null and is never inferred from `field`.

Schema-defined non-null timestamps must be valid RFC 3339 UTC dates and times with seconds and a final `Z`. Validation checks the calendar date and time without changing fractional digits. Normalized Jira source timestamps preserve fractional-second precision, including more than six digits; trailing fractional zeros may be removed without rounding or changing the instant. Normalized Jira identifiers are strings. Passthrough `issue.fields` and `source.raw` retain Jira's original representations.

Every attachment has a `download` object with `status`, `path`, `sha256`, and `collected_at`. Its status is one of:

- `not_requested`: binary download was not requested; `path` and `sha256` are null.
- `downloaded`: binary download succeeded; the attachment has a non-null integer `size_bytes`, a dataset-relative `path`, and a lowercase SHA-256 digest in `sha256`.
- `failed`: binary download was requested but failed; `path` and `sha256` are null.

`download.collected_at` records when that download state was determined. When `collection.download_attachments` is `true`, every attachment of a `success` issue must be `downloaded`. A `partial` issue may have missing downloads. Runtime validation requires unique attachment IDs per issue and verifies each downloaded file's path, declared size, and digest, including for `partial` issues.

Failure `message` values are non-empty single-line strings of at most 4,096 characters. `scope: local_write` identifies an attachment write failure during collection; filesystem failures that prevent a valid snapshot are reported at command level instead.

The normalized top-level issue fields are the stable contract. `issue.fields` carries the Jira field map, including custom fields, for consumers that explicitly understand those field IDs. Each `source.api` identifies the originating endpoint, `source.collected_at` records when that source record was retrieved, and `source.raw` preserves the complete source object for diagnostics and future normalization; normal consumers must not depend on its shape.