# jira-base 开发说明

## 范围

`jira-base` 是独立的 CLI，将 Jira REST 数据采集为本地快照。配置、认证、采集、数据集校验和发布均不依赖其他 Skill。

## 公共契约

- [../SKILL.zh-CN.md](../SKILL.zh-CN.md) 定义用户入口契约。
- [config](../references/commands/config.zh-CN.md)、[search](../references/commands/search.zh-CN.md)、[refresh](../references/commands/refresh.zh-CN.md) 和 [retry](../references/commands/retry.zh-CN.md) 参考定义命令行为。
- [../references/dataset-schema.zh-CN.md](../references/dataset-schema.zh-CN.md) 与 [../schemas](../schemas/) 定义带版本的数据集契约。
- [config.template.json](../templates/config.template.json) 列出所有配置字段：必填项留空，可选项填入运行时默认值。配置加载器定义字段规则和默认值；数据集 Schema 不校验配置。

上层 skill 必须通过公开 CLI 和带版本的数据集契约进行集成，不得导入 `scripts/` 中的私有模块。

## 架构

### 入口与命令发现

- `jira_base.py` 是稳定的薄执行入口，直接调用 `cli.main()`。
- `cli.py` 负责发现命令、根据命令元数据构建 `argparse` 子解析器、创建共享运行上下文、分派单个命令，并将 `CommandResult` 映射为用户输出和退出码。
- `command_base.py` 定义 `Command` 抽象基类。每个命令声明 `name` 和 `help`、配置自己的子解析器，并实现 `execute(args, context) -> CommandResult`。
- `command_registry.py` 负责 `register_command` 装饰器、重复名称校验、确定性发现和注册表查询。
- 发现机制按文件名字典序导入所有匹配 `commands/*_cmd.py` 的非私有模块。`commands/__init__.py` 不得维护手工导入列表。
- 每个被发现的命令模块必须注册且仅注册一个具体 `Command` 子类。导入失败、未注册、单模块多次注册和命令重名均属于启动错误。
- 命令发现仅扫描 Skill 内部的 `commands` 包。
- 顶层和命令级帮助均由注册表生成。新增命令时只需增加 `commands/<name>_cmd.py` 模块及其测试；`cli.py` 和 `commands/__init__.py` 必须保持不变。

### 命令与服务分层

- `commands/` 下的模块负责校验命令专有输入并编排服务，不实现 HTTP 传输、Jira 分页、规范化、schema 校验或文件系统提交算法。
- `context.py` 以 Skill 根目录为基准解析内置资源路径，并处理配置文件路径的覆盖。
- `models.py` 使用带类型的冻结 dataclass 维护运行配置、命令结果、失败和采集记录。嵌套字典仍可变；服务使用字典表示 manifest 和 issue 聚合文件。
- `errors.py` 定义范围明确的领域异常，保留操作与失败范围，同时不隐藏意外的编程错误。
- `normalizers.py` 包含从 Jira 响应到数据集的纯转换，不得执行网络或文件系统 I/O。
- `schema_validation.py` 将内置 schema 加载到统一的 Draft 2020-12 registry，并校验 manifest 和 issue 聚合文件。
- `paths.py` 与 `time_utils.py` 分别负责可信路径构造和 UTC 时间戳生成。
- `config_loader.py` 初始化私有配置而不覆盖已有文件，拒绝无效的 JSON 和字段，为可选字段应用明确的默认值并构造 `RuntimeConfig`。Linux 要求文件只能由所有者访问；Windows 用户须用私有 ACL 保护文件。不导入配置管理工具，也不从其他位置搜索配置。
- `http_transport.py` 负责认证 header、SSL、超时、响应解码、`Retry-After`、有上限退避和流式响应访问。
- `jira_client.py` 负责 Jira endpoint 和分页，不写入本地文件，也不判断数据集完整性。
- `issue_collector.py` 协调当前 issue、history、评论和附件元数据采集，生成 issue 聚合文件及带范围的失败记录。
- `attachment_downloader.py` 执行大小限制、可信标识符、流式临时文件和原子放置。
- `dataset_service.py` 实现 search、refresh 和 retry 的生命周期，核对查询结果、复用已保存的采集设置，并为 refresh 和 retry 提供统一的逐个 issue 更新策略。
- `dataset_workspace.py` 负责数据集锁、临时目录、manifest 和聚合文件的写入、文件校验及新数据集的发布。
- 公共输出是规范性 JSON 而非 Markdown，因此不需要 `renderers/` 层。

### 依赖与运行约束

- 数据集使用 `jsonschema` 和 `referencing` 执行 Draft 2020-12 校验。
- 在 Windows 或 Linux 上使用 Python 3.12 或更高版本，以及本 Skill 的 `pyproject.toml` 和 `uv.lock`。使用支持独占创建文件、替换文件和重命名同级目录的可写本地文件系统。
- 不得手写不完整的 schema 校验器；依赖或被引用的内置 schema 不可用时，也不得静默继续。
- Jira HTTP 访问继续使用 Python 标准库，除非未来契约要求标准库无法清晰提供的行为，才考虑引入第三方客户端。

## 实现要求

- JQL 输入必须来自 `--jql` 或 UTF-8 `--jql-file`，两者不可同时使用。文件末尾如有 LF 或 CRLF，移除一个。拒绝空查询或仅含空白字符的查询，包括数据集中保存的 JQL。通过 Jira REST 请求正文原样提交其余内容。
- `--limit` 和 `default_search_limit` 用于请求搜索、changelog 和评论的分页大小。Jira 返回较小的分页时按实际页长推进。不注入 `ORDER BY`，按 Jira 返回的顺序采集；manifest 写入时对对象键排序，索引顺序不代表 Jira 返回顺序。
- search、changelog 和 comment 的分页接口允许省略 `startAt`。提供该字段时，必须是与请求 offset 一致的非布尔整数。拒绝重复的稳定记录标识以及其他无法证明完整向前推进的分页响应。
- 核对报告的搜索总数、获取的唯一 issue key 数和分页行为。分页不一致或服务端结果上限阻止完整获取时，必须将 issue 集合标记为不完整并记录选择失败。
- 默认采集当前 issue 原始数据、changelog 分页、评论分页和附件元数据。仅当 changelog 首页请求返回 HTTP `404` 时，才回退到 `expand=changelog`。即使结果为空，内嵌的 changelog 也必须显式提供整数 `startAt: 0`。`total` 必须是与 `histories` 长度相等的非负整数，且历史记录 ID 不得重复。
- 使用 `fields=*all` 和 `expand=names` 请求当前 issue 原始数据。将返回的字段 ID 到显示名映射作为来源元数据保留在 `issue.source.raw.names`，不得重命名 `issue.fields` 中的键或改写其值。该映射不成为规范化公共字段。
- 仅在请求时下载附件二进制文件。
- 远程 Jira 连接必须使用 HTTPS；仅本机 loopback host 可使用 HTTP，且此 loopback 例外必须绕过环境代理。拒绝跨 origin 重定向，同 origin 重定向不得转发 bearer 凭据。
- 每次 attempt 的 DNS 等待、TCP 连接、代理隧道、TLS 握手、重定向、响应头、成功响应正文、附件流与最终 HTTP 错误正文共用一个 `request_timeout_seconds` deadline；对端持续滴流数据时也不得延长该 deadline。JSON 响应上限为 16 MiB。
- 默认 opener 为重定向请求使用剩余预算，并在 deadline 到期时关闭活动 socket。仅执行 DNS 的工作线程并发数和等待时间有上限；工作线程可能在超时后才结束，但不得继续建立连接或发送认证请求。注入的测试 opener 必须遵守其 timeout。
- Jira 响应、本地配置与现有数据集必须拒绝非标准非有限 JSON 数值、有限范围溢出和重复对象键。
- 对瞬态传输、TLS EOF、`429` 和 `5xx` 失败使用有上限的退避重试；不重试永久 URL、证书、大小限制、JSON 或客户端失败。
- 由 HTTP 响应或解析错误产生的全部公开文本必须统一规范化、限制长度并脱敏已配置 PAT。
- 附件流重试前必须删除部分写入的临时内容。执行已配置的单文件和总附件限制，拒绝重复 attachment ID，并使用可信标识符而不是文件名生成附件路径。
- 为每个 `success` 或 `partial` 的 issue 写入并校验聚合文件；`failed` 和 `not_found` 项没有聚合文件。
- 以 UTF-8 写入数据集 JSON，并直接输出非 ASCII 来源文本，而不是将其转义为 Unicode 码位。
- 拒绝数据集路径和目录树中的符号链接与 Windows 目录联接。校验 manifest、summary、引用文件、已下载附件大小和 SHA-256 摘要。仅当结果数据集有效并明确记录采集失败时，才报告有效但不完整的结果。
- `search` 可以发布查询结果不完整的数据集和部分采集的聚合文件。`refresh` 遇到选择失败、不安全或重复的 issue key、总数不一致时，必须在采集 issue 或修改文件前停止。已确认完整的查询结果替换原有集合，包括空结果。计算剩余附件额度前，先移除不再匹配的聚合文件和附件文件。
- `retry` 只处理 `partial` 和 `failed` 项，不重跑或修改保存的 JQL，也不修改 `selection_result`。保留不符合重试条件的项，按当前 PAT 对保留的失败消息脱敏。
- 在 manifest 中记录选择失败，并在 manifest 索引项和 issue 聚合文件中记录 issue 级失败；不得静默用空集合替代不可用数据。
- 将预期的文件系统失败转换为领域失败或带范围的 `local_write` 记录，并将公共失败消息规范化为单行。
- 保存供诊断使用的 `source.raw`，同时为所有正常消费者维护规范化稳定字段。
- 仅当 Jira 源值为 null，或数据集契约明确将某个平台特定的源成员定义为可选时，才使用 null。其他必需的嵌套事实缺失或源类型异常时必须拒绝，不得表示为已知不存在。当前明确允许省略的平台特定源成员如下：
	- Jira 用户的 `accountId` 和 `name`：将省略的成员规范化为 `account_id: null` 或 `name: null`；保留已提供的字符串或 null。
	- Changelog item 的 `fieldId`：将省略的成员规范化为 `field_id: null`；保留已提供的字符串或 null，且绝不根据 `field` 推导该值。
- 规范化 Jira 源时间戳并转换为 UTC 时，保留其可用的小数秒精度，包括超过六位的精度。移除小数部分末尾的零，但不舍入或改变时间点。
- 为每条 Jira 源记录保留 `source.collected_at`，并为每个附件下载状态保留 `download.collected_at`。保留旧聚合文件时，这些时间戳及聚合文件的 `collected_at` 均保持不变。
- 要求下载附件时，替换 issue 前和校验数据集时都必须确认 `success` 状态的 issue 的所有附件均为 `downloaded`。已下载附件必须具有非 null 的整数大小，才能校验二进制文件。
- 按 Schema 版本 `1.0` 校验 manifest 及其引用的聚合文件。拒绝其他版本；不兼容旧版或新版格式。

### 数据集更新与锁

- `search` 先校验并同步同级候选目录中的数据，再重命名到新的数据集目录。Linux 也同步目录；Windows 不保证断电后同等的目录持久性。发布后同步失败时报告警告，但仍报告已发布的数据集。
- `refresh` 和 `retry` 解析数据集路径后，在读取数据集内容或请求 Jira 前，独占创建该数据集共用的同级锁文件，并在校验和更新期间持有锁。已有锁时不等待、不修改数据、不请求 Jira，报告两个路径并说明更新可能仍在运行或已中断。不根据锁的存在时间判定它已失效，也不自动删除已有锁。
- 按[逐个 issue 更新](../references/dataset-schema.zh-CN.md#逐个-issue-更新)规则，单独暂存当前 issue 的附件。替换聚合文件或附件目录前，先校验完整的聚合文件、所属数据集、issue key 和附件文件。本次尝试可以复用该 issue 的旧附件额度，只有成功替换后才更新累计用量。
- 单个 issue 采集失败或暂存数据校验失败时（包括详情响应中的 issue key 不安全），丢弃本次结果并继续处理下一个 issue，不跨次合并数据。有旧聚合文件时保留全部旧数据及附件，标记为 `partial`；否则记录为 `failed` 或 `not_found`。将最新失败详情同步到索引和保留的聚合文件。导致更新无法完成的文件系统错误仍属于命令级失败。
- 如果无法删除 `search` 的候选目录或单个 issue 的暂存目录，每个残留目录的路径分别用一行 `Warning:` 报告。保留原命令结果、错误消息和锁文件清理警告。
- 在原目录更新，不复制整个数据集或保留的附件，不自动回滚。将 `manifest.json` 的完整内容写入同目录临时文件，关闭后再替换旧文件。这避免进程中断留下只写了一部分的 manifest，但不使整套更新成为原子操作。
- 在首次写入数据集前标记数据可能已变化。只移除本次命令获取的锁，且仅在未开始修改，或更新已完成并通过校验时移除。有效但不完整的结果也属于已完成的更新。如果数据可能已变化而结果未经确认，保留锁；能报告失败时，明确提示可能存在部分修改。如果结果已确认但移除锁失败，应报告锁路径和警告，不掩盖通过校验的结果。

### 配置和本地路径

- `config init` 根据内置模板写入新配置；`config validate` 运行加载器，不访问 Jira；`config check` 使用同一加载器，并要求 `GET /rest/api/2/myself` 返回非空字符串 `name` 或 `accountId`。诊断、受版本控制的文件和数据集元数据不得记录 PAT。
- 相对配置、输出和查询路径均以 Skill 为基准。允许显式指定绝对配置或输出路径；查询文件仍限制在 Skill 内，数据集输入仍限制在配置的输出根目录下。该边界约束业务文件，不约束系统 Python 依赖或系统证书存储。

## 变更指引

### 添加新命令

1. 新增 `scripts/commands/<name>_cmd.py`，其中包含一个已注册的具体 `Command` 子类。
2. 在该类中定义命令专有参数并编排服务，同时复用已有服务边界。
3. 新增聚焦命令测试，并扩展 CLI 契约矩阵以覆盖发现、帮助、参数、输出和退出行为。
4. 公共命令集变化时，新增或更新双语命令参考和入口文档。

### 调整命令行为

- 将命令专有的校验与编排保留在 `scripts/commands/` 下对应模块中，将可复用行为保留在所属服务中。
- 更新受影响的命令参考；用户可观察到变更时更新 `SKILL.zh-CN.md`；同时更新聚焦测试和 CLI 契约测试。

### 调整数据集契约或 Schema

- 同步更新受影响的 schema、数据集参考、命令参考和可执行示例。
- 为变更涉及的 schema 加载、跨字段不变量、生命周期行为和兼容性拒绝补充测试。

### 调整配置

- 变更配置字段或默认值时，同步配置加载器、模板、配置测试和公开字段表。

## 验证

从 Skill 根目录准备本地运行环境并执行统一测试入口：

```text
uv sync --locked
uv run --locked python scripts/tests/run_all_tests.py
```

在 Linux 和 Windows 上使用 Python 3.12 运行同一套测试。维护以下覆盖范围：

- 命令自动发现、确定性顺序、生成式帮助、重复名称拒绝、无效模块注册，以及无需编辑 CLI 或包初始化文件即可增加 fixture 命令。
- CLI 选择条件互斥和完整 JQL 原样保留，包括包含 issue key 列表的查询。
- 文件的 UTF-8 解析、两种输入方式对空查询和纯空白查询的拒绝、末尾换行处理、`--jql-file` 与 `--jql` 的互斥，以及长 JQL 的请求正文提交。
- 当前 issue 请求包含 `fields=*all` 和 `expand=names`；采集的聚合文件保留返回的名称映射以及自定义字段 ID 和值，并通过现有内置 schema 校验。
- Jira 搜索、changelog 和评论分页。若有 50 个结果且分页大小为 10，请求五页并采集全部 50 个 issue。页长不足时按实际长度推进，直到结果核对完整或检测到分页失败。
- `--limit` 不得截断最终 issue 集；JQL 中无效的 `LIMIT` 子句必须作为 Jira/JQL 错误返回，且不得改写用户提交的 JQL。
- 总数变化、重复 issue key 和服务端结果上限必须产生选择失败、`selection_result.consistent: false` 和 `summary.complete: false`。
- 分页接口允许省略 offset，但拒绝 null、错误类型或与请求不匹配的值。`expand=changelog` 回退时，缺少 `startAt` 或其值不是整数零都必须失败。
- schema 有效的 manifest 和 issue 聚合文件渲染，包括校验数据集参考中的 JSON 示例。
- search、refresh 和 retry 的 summary 计数等式、issue key 与聚合文件路径对应关系、状态/路径/失败不变量及生命周期时间转换。
- 附件元数据采集、跳过下载、成功下载、下载失败、大小限制拒绝、重复文件名，以及由所属 issue key 和 attachment ID 生成并抵抗路径穿越的输出路径。
- `429`、`Retry-After`、瞬态 `5xx` 和重试耗尽的重试行为；无效 JQL、认证失败或授权失败不得重试。
- 除响应正文外，重定向、DNS 等待、TLS 握手、代理 CONNECT 及滴流状态行或响应头也必须共用 attempt deadline。
- 初始化不会覆盖已有文件；校验拒绝凭据缺失、未知字段、类型错误、越界值及不可用路径，不返回凭据。validate 不联网，check 发送预期请求。
- CLI 路径测试拒绝链接、上级路径和输出根目录以外的数据集输入；在原生 Windows 和 Linux 上运行同一套测试。
- 源时间戳跨时区转换时保留超过微秒的精度。
- 部分失败记录与 manifest 完整性行为。
- 输出根目录默认值与显式覆盖、`search` 发布新目录，以及发布后的同步警告。
- `refresh` 和 `retry` 在更新通过校验后返回输入路径，不发布其他目录。验证两个命令对同一数据集的锁竞争、空操作或有效但不完整结果后的移锁，以及写入前发生可处理失败时的移锁。写入开始后终止更新进程，验证下一次命令报告残留锁，且不修改数据集或请求 Jira。
- `refresh` 的首页或后续分页查询失败时，原数据集保持不变并释放锁。确认查询结果为空时，移除原有 issue 和附件文件。
- 两个更新命令都应丢弃不完整的采集结果，保留旧聚合文件及附件，并正确计算保留和丢弃的附件字节数。覆盖有无旧聚合文件时的失败、其他 issue 继续采集和后续重试恢复。`retry` 不执行 JQL，不改写成功聚合文件，保留的失败消息须脱敏。
- 完整结果、有效但不完整的结果、`retry` 空操作和操作失败（含已有锁）的退出码 `0` 与 `1`；CLI 参数无效时的退出码 `2`。
- 对无效或不支持 schema 版本的 manifest 拒绝。
- Draft 2020-12 schema 加载及所有内置引用解析，并在 `jsonschema` 或必需 schema 不可用时明确启动失败。

## 文档同步

- 将实现细节保留在本开发文档中。只有使用者正确调用 skill 必须知道相关信息，或面向用户的契约发生变化时，才更新 [../SKILL.zh-CN.md](../SKILL.zh-CN.md)。
- 先更新英文源文档，再同步中文配对文档。
- 在发布行为或契约变更前，保持受影响的入口文档、命令和数据集参考、Schema、模板、实现与测试一致。