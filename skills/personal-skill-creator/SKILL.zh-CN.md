---
name: personal-skill-creator
description: '根据任务描述创建新的 Agent Skill，或将可重复执行的工作流程整理为可复用的 Skill。当用户要求创建、编写、搭建或初始化 Skill 时使用，即使用户没有指定模板名称。生成英文和简体中文文档初稿，仅在需要时添加配置示例或数据 Schema。'
---
# Personal Skill Creator

描述新 Skill 要完成的任务，并给出一条它应当处理的用户请求。可以提供名称和目标目录，也可以稍后确定。交付的是可供审阅的初稿，不是自动生成的软件工程。

## 示例

- “帮我创建一个名为 `release-notes` 的 Skill，把提供的变更清单按受众整理成简短的发布说明。”
- “把我们的任务报告流程整理成一个 Skill，说明如何运行已有的导出命令，并描述仪表盘读取的 JSON 数据。”

## 创建 Skill

1. **明确任务。** 确定新 Skill 的适用场景、输入、预期结果和职责边界。利用对话、已有示例或实现，只询问影响初稿且尚未明确的问题。不要索取凭据。
2. **确定目标位置。** 使用用户指定的位置或目标项目已有的 Skill 目录。项目或位置不明确时，先询问用户。必要时建议一个有效名称。在目标工作区中新建 `<skill-name>/`，不要写入本创建工具自身的目录。目标已存在时，停止并报告冲突，不覆盖或重组已有 Skill。
3. **选择文件。** 阅读[编写约定](./references/authoring.zh-CN.md)和下方适用的模板。简单的纯提示词 Skill 只需一对入口文档。不创建空目录，不复制用不到的模板。
4. **编写初稿。** 给出 Agent 执行任务的具体步骤，不能只描述功能。按用户需求替换模板提示和示例内容，可自由调整或删除章节。先编写英文原文，再生成对应的简体中文文档。只链接新 Skill 中实际存在的文件。
5. **检查与交付。** 按下方清单检查新文件，报告目标位置、已创建的文件、执行过的检查和尚未确认的假设。如果无法写入文件，给出建议路径和文件内容，并明确说明未写入。

## 选择模板

下表路径相对于**新 Skill** 的根目录。每份 Markdown 目标文件都要在同一目录配套 `.zh-CN.md` 译文。模板只提供起点，不规定固定大纲。

| 使用条件 | 模板 | 目标文件 |
| --- | --- | --- |
| 所有 Skill | [Skill 入口](./templates/skill.template.zh-CN.md) | `SKILL.md` |
| 公开命令需要详细说明 | [命令参考](./templates/command.template.zh-CN.md) | `references/commands/<command>.md` |
| 用户需要单独了解一项规则、格式或流程 | [专题参考](./templates/topic.template.zh-CN.md) | `references/<topic>.md` |
| 输出文件供其他工具读取 | [数据契约](./templates/data-schema.template.zh-CN.md) | `references/<data>-schema.md` |
| 对外输出的数据包含 JSON | [JSON Schema](./templates/data.schema.json) | `schemas/<data>.schema.json` |
| Skill 读取本地配置 | [配置说明](./templates/configuration.template.zh-CN.md)和[完整示例](./templates/config.template.json) | `references/configuration.md` 或 `config` 命令参考；JSON 配置另配 `templates/config.template.json` |
| 有脚本、测试、模板、参考文档、Schema 或其他需维护的资源 | [开发说明](./templates/development.template.zh-CN.md) | `docs/development.md` |

`job-summary` 是虚构的示例 Skill。不要假设其中的命令、字段或默认值实际存在。本工具不生成脚本、不安装依赖，也不实现拟定的命令。须区分拟定接口和已经可用的接口。

## 检查初稿

- 核对目录名、文件头和一条真实使用场景下的请求，确认符合预期的触发条件。按步骤推演，确认能得到用户要求的结果。
- 检查双语内容是否一致、相对链接是否有效，确认已删除编写提示、未使用的占位符及指向本创建工具的引用。
- 适用时，核对命令、环境变量、默认值、失败行为与实现是否一致。按 Schema 和文档中的规则检查数据示例。明确指出无法执行的检查。
- 只检查新建的 Skill，不要求其他 Skill 遵循模板的章节或顺序。
