# config 命令参考

## 语法

从 Skill 根目录运行：

```shell
uv run --locked python scripts/jira_base.py config init
uv run --locked python scripts/jira_base.py config validate
uv run --locked python scripts/jira_base.py config check
```

| 子命令 | 行为 |
| --- | --- |
| `init` | 根据[模板](../../templates/config.template.json)创建配置，按需创建父目录。所有可选字段已填入默认值，校验前需填写 `base_url` 和 `pat`。不覆盖已有文件，不访问 Jira。 |
| `validate` | 检查配置文件、字段和本地路径规则，不访问 Jira，也不写入输出目录。不验证凭据或输出目录的写权限。 |
| `check` | 先执行同样的校验，再检查 `GET /rest/api/2/myself` 是否返回已认证用户。不检查 JQL 搜索接口的兼容性，也不验证读取特定 issue 或附件的权限。 |

## Jira 兼容性要求

- **认证**：Jira 必须接受 `Authorization: Bearer <PAT>`。本 Skill 不使用邮箱地址和 API 令牌进行 Basic 认证。
- **JQL 搜索**：`search` 和 `refresh` 通过 `POST /rest/api/2/search` 提交 `startAt` 和 `maxResults`，并使用响应中的 `total` 核对查询结果是否完整。仅支持通过 `POST /rest/api/2/search/jql` 进行令牌分页的实例与本 Skill 不兼容。

## 配置文件

三个子命令都使用[同一配置路径](../../SKILL.zh-CN.md#环境变量)。`JIRA_BASE_CONFIG_PATH` 为绝对路径时可指向 Skill 外部；为相对路径时必须留在 Skill 根目录内。显式指定的路径为空、无效或不存在时，不回退到默认位置。`init` 可创建缺失的文件，其他子命令要求文件已存在。

配置必须是只含一个对象的普通 UTF-8 JSON 文件。拒绝未知字段、重复键和非有限数值。显式填写的值（包括 `init` 写入的值）以文件为准。省略可选字段时，才使用当前版本的默认值。无效值会报错，不会回退到默认值。

| 字段 | 要求或默认值 |
| --- | --- |
| `base_url` | 必填，Jira 的绝对 ASCII URL；如使用上下文路径，须一并填写。不含凭据、查询参数或片段。远程 Jira 要求 HTTPS 和受信任的证书。仅 `localhost`、`127.0.0.1` 和 `[::1]` 允许 HTTP。 |
| `pat` | 必填，非空 PAT，由不含空白的可打印 ASCII 字符组成。只在本地文件中填写，不要粘贴到会话或作为命令行参数传入。 |
| `output_root` | 默认 `.out/`。相对路径以 Skill 根目录为基准，而非配置文件所在目录或当前目录。显式指定的绝对路径可位于 Skill 之外。 |
| `request_timeout_seconds` | `60`，每次请求尝试的超时秒数，必须是有限正数。 |
| `default_search_limit` | `50`，分页大小，必须是正整数，不限制总结果数。 |
| `max_retries` | `3`，首次请求之后的重试次数，必须是非负整数。 |
| `retry_backoff_seconds` | `1`，退避秒数，必须是有限非负数。 |
| `max_attachment_bytes` | `104857600`（100 MiB），单文件大小上限，必须是正整数。 |
| `max_total_attachment_bytes` | `1073741824`（1 GiB），单个数据集的附件总量上限，必须是正整数。 |

配置和输出路径不接受 `..`、符号链接或 Windows 目录联接。如需在替换 Skill 目录时保留配置和数据集，请将 `JIRA_BASE_CONFIG_PATH` 和 `output_root` 设为该目录之外的绝对路径。

Linux 上配置须归当前用户所有，且不授予用户组或其他用户权限（如 `0600`）。Windows 上请通过私有用户 ACL 限制访问。不要提交实际配置。

## 结果

- `0`：所请求的操作成功。
- `1`：初始化、校验、连接或认证失败。请查看诊断信息，其中不会包含 PAT。
- `2`：命令行参数无效。

`validate` 和 `check` 不修改配置。三个子命令都不创建数据集。
