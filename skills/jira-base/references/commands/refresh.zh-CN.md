# refresh 命令参考

`refresh` 重新执行已保存的 JQL，按保存的设置采集，并在原路径更新已有数据集。

## 语法

从 Skill 根目录运行：

```text
uv run --locked python scripts/jira_base.py refresh --dataset-dir PATH
```

## 参数

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `--dataset-dir` | 是 | `output_root` 下的已有数据集目录。相对路径以 `output_root` 为基准。 |

不接受 JQL、limit、输出目录或附件选项。选择范围或附件策略变化时，执行新的 `search`。

## 前置条件

- 输入必须通过[数据集校验](../dataset-schema.zh-CN.md)，包括 manifest、引用的 issue 聚合文件和已下载附件。
- 保存的 JQL 会通过当前 [Jira 连接](./config.zh-CN.md)执行。请使用生成输入数据集的同一 Jira 实例。

## 行为

1. 获取[数据集锁](../dataset-schema.zh-CN.md#原路径更新与恢复)，在请求 Jira 前校验输入。
2. 重新执行保存的 JQL 原文，在修改任何数据前确认查询结果完整。
3. 移除不再匹配的 issue 及其附件文件。若确认查询成功且匹配数为零，移除原索引中的所有 issue 及其附件文件。
4. 按保存的分页大小、附件策略和限额逐个采集 issue。仅在该 issue 完整采集并通过校验后，才整体替换其数据和附件文件。
5. 更新 `PATH` 处的 manifest 并校验数据集，不发布新的数据集目录。

完成刷新后，`dataset_id` 和 `created_at` 保持不变，`updated_at` 和 `refreshed_at` 设为本次采集开始时间，`refresh_generation` 加一。

## 失败规则

- 如果锁文件已存在，命令在校验数据集或请求 Jira 前停止。
- JQL 请求失败、分页不完整或查询结果不一致时，命令在采集 issue 前停止，返回 `Status: failed`。原有数据和 manifest 保持不变，命令释放本次获取的锁。
- 单个 issue 采集或校验失败不影响其他 issue 的更新。按[逐个 issue 更新](../dataset-schema.zh-CN.md#逐个-issue-更新)规则，有旧聚合文件时保留原数据及附件并标记为 `partial`；否则记录为 `failed` 或 `not_found`。可使用 [retry](./retry.zh-CN.md) 重试 `partial` 和 `failed` 项。
- 写入前失败不会修改数据。开始写入后发生失败或中断，可能留下部分修改，处理方式见[原路径更新与恢复](../dataset-schema.zh-CN.md#原路径更新与恢复)。

## 结果

- `0`：已更新，数据集完整。
- `1`：已更新但数据集不完整，或操作失败。操作失败不保证输入未被修改。
- `2`：命令行参数无效。

## 输出

更新通过校验后，`refresh` 通过 `Dataset:` 报告原数据集路径。操作失败时只报告诊断，不返回 `Dataset:`。