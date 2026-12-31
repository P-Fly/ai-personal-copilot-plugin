# <Data name> format

<!-- Replace this job-summary example with the actual public contract. Link to each generated schema. For non-JSON formats, describe equivalent layout and parsing rules. -->

## Files and compatibility

Read `summary.json` at the path reported by a successful export. It contains one UTF-8 JSON object. The schema for version `1.0` is `schemas/job-summary.schema.json`. Check `schema_version` before reading the counts; reject unsupported versions.

<!-- For multiple files, identify the entry point, paths relative to it, references between files, and how to recognize a complete set. -->

## Example

```json
{
  "schema_version": "1.0",
  "project": "demo",
  "finished": 12,
  "failed": 2
}
```

## Fields and consistency

All four fields are required. None may be `null`. Version `1.0` allows no additional fields.

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | String | Format identifier, `1.0`. |
| `project` | Non-empty string | Project identifier supplied to the export. |
| `finished` | Non-negative integer | Number of finished jobs, including failures. |
| `failed` | Non-negative integer | Number of finished jobs that failed. |

In addition to schema validation, check `failed <= finished`. The two counts refer to the same project and export.

## Completeness and updates

Zero finished jobs means a complete, empty result. Both counts must then be zero. Each successful export replaces the prior file. A failed export leaves the prior file in place; do not treat it as the result of the failed run.

<!-- Explain partial results, optional fields, units, time zones, and diagnostic-only data if present. -->
