# 数据集 Schema 参考

`jira-base` 读写的数据集 Schema 版本为 `1.0`。[manifest](../schemas/manifest.schema.json)、[issue 聚合文件](../schemas/issue-bundle.schema.json)和[公共定义](../schemas/common.schema.json)规定 JSON 结构。本文也说明运行时校验的不变量。

## 数据集结构

```text
dataset_<name>/
    manifest.json
    issues/
        <issue-key>.json
    attachments/
        <issue-key>/
            <attachment-id>
```

`manifest.json` 是机器可读入口。每个被引用的 issue 聚合文件包含当前 issue 事实、changelog、评论、附件元数据和 issue 级失败记录。JSON 文件使用 UTF-8。仅下载成功的附件有二进制文件，文件名使用附件 ID，而非原始文件名。聚合文件和附件的路径相对于数据集目录，并使用 `/` 分隔。请使用报告的数据集路径，不要根据 `dataset_id` 推导路径。

## 原路径更新与恢复

`search` 创建新数据集。`refresh` 和 `retry` 在原路径更新已有数据集，并共用同级的 `.<数据集目录名>.jira-base.lock` 文件。两者在校验输入或请求 Jira 前获取锁。如果锁文件已存在，命令返回 `Status: failed` 和退出码 `1`，在标准错误中报告数据集路径和锁文件路径，不修改数据集。锁可能属于仍在运行的命令，也可能是上次更新中断或失败后留下的；仅凭锁文件不能判定数据集已损坏。

命令完成且结果通过校验时，即使数据集不完整，也会移除锁。能确认尚未开始写入数据时，也会移除锁。如果可能已开始写入且无法确认结果，就保留锁。如果结果已通过校验，但无法移除锁，则报告结果并附上警告。原路径更新不是整套数据集的原子操作，不创建备份，也不回滚已写入的内容。锁不会阻止下游读取；更新期间，应避免下游和其他工具访问该数据集。

发现残留锁时，先确认没有更新进程仍在运行。检查数据，或从已知可用的备份恢复，再决定是否继续使用原目录；只有做出这个决定后，才手动移除诊断中报告的锁文件。CLI 不会自动清除已有的锁。下一次更新在写入前仍会校验输入，但通过校验并不代表上次中断的更新已完成。如果无法确认数据可用，请保留原目录，改用 [search](./commands/search.zh-CN.md) 创建新数据集。

### 逐个 issue 更新

`search` 可以保存新采集的 issue 中已成功获取的部分信息。`refresh` 和 `retry` 则要求当前 issue 字段、变更历史、评论、附件元数据和要求下载的所有附件均采集成功且通过校验后，才整体替换该 issue。替换成功时移除该 issue 不再使用的附件文件。

若本次采集或校验失败，不使用该 issue 本次获取的任何数据或文件。索引记录最新失败原因，命令继续处理下一个 issue：

| 旧聚合文件 | 处理结果 |
| --- | --- |
| 有，包括原本不完整的聚合文件 | `partial`。保留旧聚合文件中的全部业务数据、附件文件和原采集时间，仅更新聚合文件中的 `failures`，使其与索引一致。当前 issue 请求返回 `404` 时也遵循此规则。 |
| 无 | `failed`；若当前 issue 请求返回 `404`，则为 `not_found`。路径为 `null`，不保存聚合文件或附件文件。 |

保留旧数据时，`failures` 描述最近一次尝试，不一定反映已保存内容的状态。例如，本次下载失败时，之前的 `downloaded` 记录及其文件仍可保留。逐个 issue 更新不保证文件系统写入的原子性。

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

生命周期时间戳记录采集开始时间，而非命令结束时间：

- `created_at`：初次 `search` 的采集开始时间，之后保持不变。
- `updated_at`：写入当前 manifest 的操作记录的采集开始时间。
- `refreshed_at`：最近一次将刷新结果写入 manifest 时记录的采集开始时间；从未刷新则为 `null`。

`refresh_generation` 从零开始，`refresh` 写入更新后的 manifest 时加一。该值必须写成非负整数，不能使用 `0.0` 等浮点数形式。重试保留 `refreshed_at` 和 `refresh_generation`；空操作不修改 manifest。这些字段不能说明中断的更新是否已完成。

`refresh` 和 `retry` 在请求 Jira 或修改数据集之前校验已有 manifest。`selection.jql` 必须包含非空白字符。即使没有对应的文件，issue key 和附件 ID 也必须能安全地用作路径的一部分，不能包含连续的点号（`..`）或以点号结尾。

`issues` 索引包含从 JQL 选择结果中获得的唯一、可用的 issue key，包括没有聚合文件的项。`summary.selected` 和 `selection_result.fetched_issue_count` 均等于索引项数量。四个状态分别统计对应的索引项，合计为 `summary.selected`。未记录到可用总数时，`selection_result.reported_total` 为 `null`。选择一致时，Jira 报告的总数与索引数量相等，且无选择失败。

issue 索引状态遵循以下不变量：

- `success`：存在聚合文件路径，且 `failures` 为空。
- `partial`：存在可用聚合文件路径，且 `failures` 非空。
- `failed`：不存在可用聚合文件，路径为 null，且 `failures` 非空。
- `not_found`：当前 issue 请求返回 HTTP `404`，且没有可用的聚合文件；路径为 `null`，`failures` 非空。

仅当 `selection_result.consistent` 为 `true`、`selection_failures` 为空且所有索引项均为 `success` 时，`summary.complete` 才为 `true`。

空且完整的选择结果具有 `reported_total: 0`、`fetched_issue_count: 0`、`consistent: true`、无选择失败以及 `summary.complete: true`。消费者因此可以区分空结果与失败或不完整的选择结果。

数据集校验还检查计数、聚合文件路径和引用的文件。每个聚合文件的 `dataset_id`、`issue_key` 和 `failures` 须分别与 manifest、索引的 key 和索引项中的 `failures` 一致。目录树只允许普通文件和目录，不得包含符号链接或 Windows 目录联接。

## Issue 聚合文件

每个 `issues/<issue-key>.json` 包含：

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

已知源值为 null 时使用 `null`；必需的嵌套事实缺失或值类型异常时属于采集失败，不表示为已知不存在。当前明确允许省略的平台特定源成员如下：

- Jira 用户的 `accountId` 和 `name`：将省略的成员规范化为 `account_id: null` 或 `name: null`；已提供的值必须为字符串或 null。
- Changelog item 的 `fieldId`：将省略的成员规范化为 `field_id: null`；已提供的值必须为字符串或 null，且绝不根据 `field` 推导该值。

Schema 定义的非空时间戳必须是包含秒且以 `Z` 结尾的 RFC 3339 UTC 字符串。校验时检查日期和时间是否有效，不改写小数秒。规范化的 Jira 源时间戳保留小数秒精度，包括超过六位的精度；小数部分末尾的零可以移除，但不舍入或改变时间点。规范化的 Jira 标识符使用字符串。`issue.fields` 和 `source.raw` 保留 Jira 的原始表示。

每个附件都有包含 `status`、`path`、`sha256` 和 `collected_at` 的 `download` 对象。其状态为以下值之一：

- `not_requested`：未请求下载二进制文件，`path` 和 `sha256` 为 null。
- `downloaded`：二进制文件下载成功，附件具有非 null 的整数 `size_bytes`、数据集相对路径 `path`，以及 `sha256` 中的小写 SHA-256 摘要。
- `failed`：已请求下载二进制文件但失败，`path` 和 `sha256` 为 null。

`download.collected_at` 记录该下载状态的确定时间。`collection.download_attachments` 为 `true` 时，只有所有附件均为 `downloaded`，issue 才能标记为 `success`。`partial` 状态允许有未下载的附件。运行时校验要求同一 issue 中的附件 ID 唯一，并核对每个已下载文件的路径、声明大小和摘要，`partial` 状态的 issue 也不例外。

失败记录的 `message` 为非空单行字符串，最多 4,096 个字符。`scope: local_write` 表示采集期间写入附件失败；若文件系统错误导致无法发布有效快照，则报告为命令级失败。

issue 顶层的规范化字段是稳定契约。`issue.fields` 保存 Jira 字段映射，包括自定义字段，供明确理解这些字段 ID 的消费者使用。每个 `source.api` 标识来源 endpoint，`source.collected_at` 记录该来源记录的获取时间，`source.raw` 则保留完整来源对象，用于诊断和未来补充规范化字段；正常消费者不得依赖其结构。