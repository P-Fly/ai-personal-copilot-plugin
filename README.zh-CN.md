# ai-personal-copilot-plugin

面向 AI 编程助手的个人插件。

## Instructions

在 [`instructions/`](./instructions/) 中保存英文原文，文件名以 `.instructions.md` 结尾。

**Instructions 的加载方式因环境而异。** 安装插件后可能还需单独配置，具体步骤见下文对应环境的说明。

## Skills

在 [`skills/`](./skills/) 下将每个 Skill 保存为 `<skill-name>/SKILL.md`。

文件头必须包含 `name` 和 `description`：`name` 必须与目录名一致，`description` 说明 Skill 的用途和使用时机。插件会从此目录加载 Skill。

- [Jira Base](./skills/jira-base/SKILL.zh-CN.md) 将 Jira 事实采集为本地数据集。
- [Personal Skill Creator](./skills/personal-skill-creator/SKILL.zh-CN.md) 根据任务描述创建新的 Agent Skill，按需选用模板并生成双语文档。

## 文档维护

本仓库维护的插件组件 Markdown 文档，包括入口文件、使用说明、参考资料和开发文档，均保留英文原文与简体中文译文。译文与原文放在同一目录，例如 `guide.md` 对应 `guide.zh-CN.md`。

先更新英文原文，再同步中文译文。配套文档的链接指向同语言的版本。只有英文原文作为组件加载入口，译文仅供阅读。

## VS Code 安装

### 安装插件

1. 运行 **Chat: Install Plugin from Source**，输入此仓库的 Git URL 或本地克隆的绝对路径。选择 **User** 范围以在多个工作区中使用此插件。
2. 在 **Chat: Open Customizations** 中确认插件已启用，然后启动新的 Copilot 会话，测试已安装的 Skill。

### 配置 Instructions（Copilot）

1. 将所需的 `*.instructions.md` 文件拷贝到运行 Copilot 的用户主目录下的 [`~/.copilot/instructions/`](https://code.visualstudio.com/docs/agents/reference/custom-instructions-reference#_user-instructions)（Windows 原生环境通常为 `%USERPROFILE%\.copilot\instructions\`）。原文件在更新后需要被重新同步。
2. 在 **Chat: Open Customizations → Instructions** 的 **User** 列表中确认文件已被识别，然后启动新的 Copilot 会话，验证 Instructions 是否生效。若设置了 `applyTo`，请用匹配的文件测试。
