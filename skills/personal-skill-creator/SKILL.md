---
name: personal-skill-creator
description: 'Create a new Agent Skill from a task description or turn a repeatable workflow into a reusable skill. Use when asked to create, write, scaffold, or initialize a skill, even without a template name. Draft English and Simplified Chinese documentation and add configuration examples or data schemas only when needed.'
---
# Personal Skill Creator

Describe what the new skill should do and give an example of a request it should handle. A name and target directory help but are not required to start. The result is a reviewable first draft, not a generated software project.

## Examples

- “Create a skill named `release-notes` that turns the supplied change list into short release notes grouped by audience.”
- “Turn our job reporting workflow into a skill. It should explain how to run the existing export command and document the JSON consumed by our dashboard.”

## Create the skill

1. **Identify the task.** Determine when to use the new skill, its inputs, the expected result, and what it must not do. Use the conversation and any supplied examples or implementation. Ask only about missing decisions that affect the draft. Do not ask for credentials.
2. **Resolve the destination.** Use the requested location or the target project's established skill directory. If the project or location is ambiguous, ask. Propose a valid name if needed. Create a new `<skill-name>/` in the target workspace, never inside this creator. If the destination already exists, stop and report the conflict; do not overwrite or reorganize existing skills.
3. **Choose files.** Read the [authoring conventions](./references/authoring.md) and the relevant templates below. For a simple prompt-only skill, start and finish with the entry pair. Do not create empty directories or include unused templates.
4. **Write the draft.** Give the agent concrete steps to perform the task, not just a description. Replace template prompts and sample facts with the user's requirements. Adapt or drop headings freely. Write English first, then the matching Simplified Chinese documents. Link only to files that exist in the new skill.
5. **Check and hand off.** Review the new files against the checklist below. Report the destination, files created, checks performed, and any unresolved assumptions. If you cannot write files, provide the proposed paths and contents and state that nothing was written.

## Choose templates

Paths below are relative to the **new** skill. Each Markdown target also gets a sibling `.zh-CN.md`. These templates are starting points, not required outlines.

| When | Template | Target |
| --- | --- | --- |
| Always | [Skill entry](./templates/skill.template.md) | `SKILL.md` |
| A public command needs detailed instructions | [Command](./templates/command.template.md) | `references/commands/<command>.md` |
| Users need a separate guide to a rule, format, or workflow | [Topic](./templates/topic.template.md) | `references/<topic>.md` |
| Another tool consumes output files | [Data contract](./templates/data-schema.template.md) | `references/<data>-schema.md` |
| An output contract includes JSON | [JSON Schema](./templates/data.schema.json) | `schemas/<data>.schema.json` |
| The skill reads local configuration | [Configuration guide](./templates/configuration.template.md) and [complete example](./templates/config.template.json) | `references/configuration.md` or the `config` command reference, plus `templates/config.template.json` for JSON configuration |
| There are scripts, tests, templates, references, schemas, or other maintained resources | [Maintenance guide](./templates/development.template.md) | `docs/development.md` |

The `job-summary` examples illustrate one fictional skill. Do not assume its commands, fields, or defaults exist. This creator does not generate scripts, install dependencies, or implement the proposed commands. Distinguish a proposed interface from an available one.

## Review the draft

- Check the directory name, frontmatter, and a realistic request against the intended trigger. Walk through the instructions to confirm they lead to the requested result.
- Check bilingual parity, relative links, and the removal of authoring notes, unused placeholders, and references back to this creator.
- When applicable, reconcile commands, environment variables, defaults, and failure behavior with the implementation. Check data examples against their schemas and documented rules. Identify checks that could not be run.
- Review only the new skill. Do not enforce template headings or their order across other skills.
