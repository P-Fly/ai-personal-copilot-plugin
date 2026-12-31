---
name: jira-base
description: '使用 Jira REST API 和 Personal Access Token（PAT）将 Jira issue、history、评论和附件采集到本地数据集。用于执行完整 JQL、刷新数据集或重试不完整的 issue。'
compatibility: "需要 Python 3.12 或更高版本、uv，以及支持 Bearer PAT 认证和 POST /rest/api/2/search 偏移量分页的 Jira 实例。支持 Windows 和 Linux。"
---
# Jira Base

将 Jira 事实采集到具有版本的本地数据集，不对数据进行解释。

## 命令

- [config](./references/commands/config.zh-CN.md)：初始化或校验本地配置，或检查 Jira 认证。
- [search](./references/commands/search.zh-CN.md)：根据完整 JQL 创建数据集。
- [refresh](./references/commands/refresh.zh-CN.md)：重新执行保存的 JQL，仅在确认匹配的 issue 集合完整后，才在原路径更新数据集。
- [retry](./references/commands/retry.zh-CN.md)：不重新执行 JQL，在原路径重试 `partial` 和 `failed` 的 issue。没有符合条件的项时，不请求 Jira，也不修改数据。

`refresh` 和 `retry` 仅在单个 issue 的全部必需信息和要求下载的附件均采集成功且通过校验后，才替换该 issue 的数据。任一环节失败时，丢弃该 issue 本次采集的全部内容，保留已有数据和文件，记录失败原因并继续处理下一个 issue。

| 退出码 | CLI 输出 | 含义 |
| --- | --- | --- |
| `0` | 标准输出包含 `Status: success` | 命令成功。`retry` 没有符合条件的项时，成功不代表数据集完整。 |
| `1` | 标准输出包含 `Status: incomplete` 和 `Dataset:` | 已创建或更新有效但不完整的数据集。 |
| `1` | 标准错误包含 `Status: failed` 和诊断信息，无 `Dataset:` | 操作失败。 |
| `2` | 标准错误仅输出 `Error: Invalid command arguments.`，无 `Status:` 或 `Dataset:` | 命令行参数解析失败。 |

`Warning:` 不改变命令状态或退出码。如果临时目录清理失败，请核对警告中的路径，手动删除该临时目录。

## 环境准备与初始化

在 Skill 根目录运行以下命令，准备 Python 环境并初始化本地配置：

```shell
uv sync --locked
uv run --locked python scripts/jira_base.py config init
```

在生成的配置文件中填写 `base_url` 和 `pat`。只在本地编辑 PAT，不要将其粘贴到会话、作为命令行参数传入或提交到 Git。

```shell
uv run --locked python scripts/jira_base.py config validate
```

校验不联网。如需同时验证 Jira 认证，使用 `config check`。

Jira 兼容性要求、配置字段、文件权限和自定义路径见 [config 命令参考](./references/commands/config.zh-CN.md)。

## 环境变量

此 Skill 只定义一个环境变量：

| 环境变量 | 用途 | 默认值 |
| --- | --- | --- |
| `JIRA_BASE_CONFIG_PATH` | 配置文件路径。相对路径以 Skill 根目录为基准。 | `.config/config.json` |

## 快速使用

```shell
uv run --locked python scripts/jira_base.py search --jql "project = ABC AND issuetype = Bug"
uv run --locked python scripts/jira_base.py search --jql-file query.jql
uv run --locked python scripts/jira_base.py refresh --dataset-dir DATASET_DIRECTORY_NAME
uv run --locked python scripts/jira_base.py retry --dataset-dir DATASET_DIRECTORY_NAME
```

`output_root` 默认为 Skill 根目录下的 `.out/`。将 `DATASET_DIRECTORY_NAME` 替换为相对于 `output_root` 的目录名。

`search` 采集 issue 事实、history、评论和附件元数据；仅在需要附件二进制文件时添加 `--download-attachments`。后续操作使用报告的 `Dataset:` 路径，使用数据前检查 manifest 的完整性。更新期间不要读取数据集；若发现残留锁，参阅[原路径更新与恢复](./references/dataset-schema.zh-CN.md#原路径更新与恢复)。
