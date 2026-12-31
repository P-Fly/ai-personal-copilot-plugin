# Skill authoring conventions

The [Agent Skills specification](https://agentskills.io/specification) governs discovery and metadata. The bilingual, layout, and configuration rules below are conventions for skills created here. Template headings and examples are suggestions.

## Entry and language

- Put `SKILL.md` directly inside the skill directory. Start with YAML frontmatter containing `name` and `description`, followed by Markdown instructions.
- Match `name` to the directory exactly. Use 1–64 lowercase letters (`a-z`), digits, or hyphens, with no leading, trailing, or consecutive hyphens.
- In 1–1,024 characters, describe both the capability and the requests that should trigger it. Use terms people actually use. Include `compatibility` only for real requirements (1–500 characters). Do not require a platform-specific switch for automatic selection.
- Pair **every maintained Markdown file**, including templates, with a Simplified Chinese translation in the same directory: `guide.md` and `guide.zh-CN.md`. Only `SKILL.md` is the discovery entry. Preserve identifiers, commands, examples, structure, meaning, and the strength of requirements. Translate prose, including descriptive metadata.
- Use relative links to the same language, adjusting translated heading anchors. Keep one copy of language-neutral JSON and schemas. The new skill must remain usable on its own, without links to the creator or a particular installation.

## Decide where information belongs

| Reader's decision | Where to explain it |
| --- | --- |
| Should I use this skill, what must I supply, and how do I start? | `SKILL.md`: scope, prerequisites, instructions, a short example, and links to details. |
| How do I invoke an operation and respond to its result? | Command reference: arguments, precedence, observable changes, failures, recovery, outputs, and exit behavior. |
| Which rule applies across operations? | Topic reference: the rule, its limits, and a worked example. |
| Can another tool use this output? | Data reference and, for JSON, schemas. |
| How do I change or verify the skill? | `docs/development.md`: design, implementation constraints, maintenance steps, tests, and documentation updates. |

Give each fact one authoritative home. For example, explain whether a failed export preserves the old file and how to recover in the user reference. Explain the temporary-file and replacement mechanism in the maintenance guide. A user must not need the maintenance guide to run the skill.

## Files consumed by other tools

Document the entry file, layout, encoding, field meanings, types, units, missing and null values, and examples. Explain version compatibility, how to distinguish empty, incomplete, and failed results, and what can change on subsequent runs. Identify stable fields and any diagnostic content consumers must not depend on.

Provide JSON Schema under `schemas/` for each public JSON format. Link it from the data reference. State constraints that the schema cannot check, such as agreement across files or a count matching a list length. For other formats, describe the equivalent rules directly. Do not require an output schema for ordinary chat responses.

## Configuration and runtime files

Apply only the conventions for capabilities the skill actually uses.

| Skill-relative default | Purpose |
| --- | --- |
| `.config/config.json` | Private local JSON configuration |
| `.log/` | Runtime logs, if written |
| `.out/` | Generated output files |

- Resolve relative configuration, log, and output paths from the skill root, not the working directory. Keep these files inside the skill by default. Document any explicit external path override. Do not commit runtime files or secrets, or include secrets in examples, logs, or diagnostics.
- Normally expose only `<SKILL_NAME>_CONFIG_PATH` for configuration. Uppercase the name and replace hyphens with underscores. Use the default only when the variable is unset. An empty or invalid explicit path is an error, not a reason to try another file.
- Keep other persistent settings in the configuration file. List **every** skill-defined environment variable in `SKILL.md`, including any exceptions, with purpose, accepted values, and default or behavior when unset. Do not hide variables in code or detailed references.
- Include every supported field in the configuration template. Show actual non-sensitive defaults where available. Leave secrets and required user-supplied values blank or use clearly identified placeholders. Distinguish an omitted optional field from an invalid supplied value. Validate local configuration; a separate schema is optional.

## Skills with an implementation

Use public commands and documented artifacts to integrate skills, not imports from another skill's private modules. Keep dependencies local to the skill; for Python, describe its own environment and dependency files. Document supported platforms and verify Windows and Linux behavior before claiming support. Do not add runtimes, commands, or platform guarantees simply because they appear in an example.
