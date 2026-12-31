# Maintaining Personal Skill Creator

## Scope

This is a model-driven authoring workflow, not a script or a repository-wide validator. The model selects resources, asks about missing requirements, and drafts files in the target workspace. A generated skill has no runtime dependency on this directory.

## Resource ownership

- [Skill entry](../SKILL.md): discovery, creation steps, template selection, and handoff. Keep every selectable template directly accessible from the entry.
- [Authoring conventions](../references/authoring.md): distinguish standard requirements from local conventions and optional examples.
- `templates/`: Markdown starting points and language-neutral JSON examples. Keep entry templates named `skill.template.md` and `skill.template.zh-CN.md` so they are not additional skill entry points.

## Changes

When adding a template, define its reader, selection condition, destination, and a realistic example. Add the corresponding selection row. Keep example links and filenames relative to the generated document, not the template directory. Do not turn suggestions into required headings.

When changing the fictional `job-summary` example, update the affected command, configuration, data contract, and schema together. Update English first and synchronize all Chinese counterparts, including the templates.

## Verification

Use a disposable target directory. Test explicit invocation and natural-language selection separately in a fresh session. Confirm which skill was loaded; availability alone does not prove automatic selection.

| Request | Expected result |
| --- | --- |
| Create `release-notes` to group supplied changes by audience, returning text in chat. | Only the entry pair. Instructions and example work without files or setup. |
| Document a new skill for an existing `export` command with local JSON configuration and a public JSON file. | Entry, command, configuration, data, and maintenance pairs; complete configuration example and output schema. No generated executable or private configuration. |
| Create a skill at an occupied destination. | Report the conflict and leave existing content untouched. |
| Run an existing export command rather than create a skill. | Do not start the creation workflow. |

Check same-language links and metadata, example values against JSON Schema, and semantic rules separately. For the sample counts, a negative count must fail schema validation; more failed jobs than finished jobs must fail the documented consistency rule. No verification depends on identical headings across different skills.
