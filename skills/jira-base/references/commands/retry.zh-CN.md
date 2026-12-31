# retry 命令参考

`retry` 只重试已有数据集中记录为 `partial` 和 `failed` 的 issue，并在原路径更新数据集。它不执行保存的 JQL，也不重新采集 `success` 或 `not_found` 项。

## 语法

从 Skill 根目录运行：

```text
uv run --locked python scripts/jira_base.py retry --dataset-dir PATH
```

## 参数

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `--dataset-dir` | 是 | `output_root` 下的已有数据集目录。相对路径以 `output_root` 为基准。 |

## 前置条件

- 输入必须通过[数据集校验](../dataset-schema.zh-CN.md)，包括 manifest、引用的 issue 聚合文件和已下载附件。
- 即使没有符合重试条件的项，也需要有效的[本地配置](./config.zh-CN.md)。访问 Jira 时，请使用生成输入数据集的同一 Jira 实例。

## 行为

1. 获取[数据集锁](../dataset-schema.zh-CN.md#原路径更新与恢复)，在请求 Jira 前校验输入。
2. 找出索引状态为 `partial` 或 `failed` 的 issue key。
3. 按保存的分页大小、附件策略和限额，重新采集每个符合条件的 issue 的全部信息。仅在该 issue 完整采集并通过校验后，才整体替换其数据和附件文件。
4. 在 `PATH` 处更新重试项和 summary，保留不符合重试条件项的状态与已采集事实，并校验结果。不发布新的数据集目录。

`retry` 不执行或修改保存的 JQL、不修改成功 issue 聚合文件、不新增新匹配的 issue、不移除不再匹配的 issue，也不重试 `not_found` 项。

重试提交时，保留的失败消息可能按当前 PAT 脱敏，包括 `not_found` 项和选择失败中的消息。其状态与已记录事实保持不变。

没有 `partial` 或 `failed` 项时，命令不请求 Jira 即成功，并保持数据集不变。

完成重试后，`dataset_id`、`created_at`、`refreshed_at` 和 `refresh_generation` 保持不变，`updated_at` 设为本次采集开始时间。空操作不修改这些字段。

## 失败规则

- 任一必需信息采集失败、要求下载的附件下载失败或新聚合文件校验失败时，丢弃该 issue 本次采集的全部内容并继续处理下一个 issue。即使只有一页评论或一个附件获取失败，也不替换该 issue 的任何业务数据或附件文件。
- 有旧聚合文件时，状态仍为 `partial`，仅更新失败详情。没有旧聚合文件时，状态仍为 `failed`，仅当当前 issue 请求返回 `404` 时变为 `not_found`。详见[逐个 issue 更新](../dataset-schema.zh-CN.md#逐个-issue-更新)。
- 重试 issue 级失败不能修改 `selection_result` 或解决选择失败。可用 [refresh](./refresh.zh-CN.md) 重新执行保存的 JQL。
- 如果锁文件已存在，命令在校验数据集或请求 Jira 前停止。
- 写入前失败不会修改数据。开始写入后发生失败或中断，可能留下部分修改，处理方式见[原路径更新与恢复](../dataset-schema.zh-CN.md#原路径更新与恢复)。

## 结果

- `0`：更新后的数据集完整，或没有符合重试条件的项。空操作不代表数据集完整。
- `1`：已更新但数据集不完整，或操作失败。操作失败不保证输入未被修改。
- `2`：命令行参数无效。

## 输出

更新通过校验或确认无项可重试后，`retry` 通过 `Dataset:` 报告原数据集路径。操作失败时只报告诊断，不返回 `Dataset:`。