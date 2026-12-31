# ai-personal-copilot-plugin

Personal plugins for AI coding assistants.

## Instructions

Keep English instruction sources in [`instructions/`](./instructions/) as `*.instructions.md`.

**How instructions are loaded depends on the environment.** You may need to configure them separately after installing the plugin. See the steps below for your environment.

## Skills

Put each skill in [`skills/`](./skills/) as `<skill-name>/SKILL.md`.

The frontmatter must include a `name` that matches the directory name and a `description` that explains what the skill does and when to use it. The plugin loads skills from this directory.

- [Jira Base](./skills/jira-base/SKILL.md) collects Jira facts into local datasets.
- [Personal Skill Creator](./skills/personal-skill-creator/SKILL.md) turns a task description into a new Agent Skill with bilingual documentation and templates selected for the task.

## Documentation maintenance

Maintain English and Simplified Chinese versions of this repository's plugin component Markdown, including entry files, usage guides, references, and development docs. Put each translation next to its English source: `guide.md` pairs with `guide.zh-CN.md`.

Update the English source first, then sync the translation. Link to supporting docs in the same language. Only the English source is loaded as a component entry point; translations are for reference.

## Install in VS Code

### Install the plugin

1. Run **Chat: Install Plugin from Source** and enter this repository's Git URL or the absolute path to a local clone. Select **User** scope to use the plugin across workspaces.
2. In **Chat: Open Customizations**, confirm that the plugin is enabled, then start a new Copilot session to test the installed skills.

### Configure instructions (Copilot)

1. Copy the desired `*.instructions.md` files to [`~/.copilot/instructions/`](https://code.visualstudio.com/docs/agents/reference/custom-instructions-reference#_user-instructions) in the home directory of the user running Copilot (usually `%USERPROFILE%\.copilot\instructions\` on native Windows). Copy the files again when the originals change.
2. In **Chat: Open Customizations → Instructions**, confirm that the files appear under **User**, then start a new Copilot session and verify that the instructions take effect. If a file defines `applyTo`, test with a matching file.