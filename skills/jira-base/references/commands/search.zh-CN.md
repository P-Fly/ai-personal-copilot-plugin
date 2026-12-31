# search 命令参考

`search` 将 Jira 事实获取为一个新的、与应用无关的数据集。

## 语法

从 Skill 根目录运行：

```text
uv run --locked python scripts/jira_base.py search (--jql JQL | --jql-file PATH) [--limit N] [--download-attachments]
```

## 参数

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `--jql` | 二选一 | 完整 JQL 表达式；与 `--jql-file` 互斥。 |
| `--jql-file` | 二选一 | 包含完整 JQL 的 UTF-8 文件；与 `--jql` 互斥。 |
| `--limit` | 否 | Jira REST 单页大小，必须为正整数；覆盖配置值，但不限制总结果数。 |
| `--download-attachments` | 否 | 在默认采集附件元数据的基础上下载附件二进制文件。 |

## 选择条件

- `--jql` 接收完整查询，可使用 `ORDER BY` 指定 Jira 分页时的排序。manifest 的 issue 索引不保留 Jira 返回顺序。
- `--jql-file` 必须是 Skill 内的普通 UTF-8 文件，不能是当前配置文件；相对路径以 Skill 根目录为基准。若末尾有 LF 或 CRLF，移除一个。
- 两种输入方式都会在请求 Jira 前拒绝空查询或仅含空白字符的查询。其他空白字符原样保留。
- `--limit` 覆盖 `default_search_limit`，默认值为 `50`。分页大小会保存，也用于 changelog 和评论分页，不截断结果集。
- search 使用当前的 [Jira 配置](./config.zh-CN.md)。新数据集发布在 `output_root` 下，默认是 Skill 根目录中的 `.out/`。

解析后的完整 JQL 原样保存到 `manifest.json`。本命令不注入、删除或重新解释 JQL 谓词。

使用 `--limit` 设置分页大小，不要在 JQL 中添加 `LIMIT` 子句。Jira 按提交的原文校验查询。

获取已知的多个 issue 时，也要把列表写入完整 JQL。例如：

```text
uv run --locked python scripts/jira_base.py search --jql "key in (ABC-123, ABC-456, ABC-789) ORDER BY key ASC"
```

issue 列表很长时，可将相同的完整 JQL 生成到文件后执行：

```text
uv run --locked python scripts/jira_base.py search --jql-file selected-issues.jql
```

## 采集内容

对每个选中的 issue，命令获取：

1. 当前 issue 原始数据和规范化 issue 字段。
2. 每一页可读取的 changelog。
3. 每一页可读取的评论。
4. 附件元数据。

命令创建 manifest，并按[数据集 schema 参考](../dataset-schema.zh-CN.md)为每个成功或部分成功采集的 issue 创建一个聚合文件。

`--download-attachments` 额外将附件二进制内容下载到数据集的 `attachments/` 目录。无论是否指定此参数，附件元数据都是必采集内容。

## 失败规则

- 无法确认所选 issue 集合完整，或任何必需 issue 事实或请求下载的附件无法采集时，数据集会记录失败并标记为不完整，而不会将不可用数据当作空数据。
- 将数据集作为完整输入前，应检查 `manifest.json` 中的 `summary.complete`、`selection_result.consistent` 和相关 issue 状态；文件存在不代表数据集完整。
- 对 `partial` 或 `failed` issue 项使用 [retry](./retry.zh-CN.md)。选择失败后可用 [refresh](./refresh.zh-CN.md) 重新执行保存的 JQL。

完整性字段和 issue 状态含义见[数据集 schema 参考](../dataset-schema.zh-CN.md)。

## 结果

- `0`：已发布完整数据集。
- `1`：发布了不完整数据集，或操作失败、未发布数据集。只有发布结果会报告 `Dataset:` 路径。
- `2`：命令行参数无效。

## 输出

search 按需创建 `output_root`，并发布到新的 `dataset_<UTC timestamp>_<opaque id>` 目录。如果目标已存在，命令报错而不更新它。使用返回的路径打开 `manifest.json`。