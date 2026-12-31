---
name: <skill-name>
description: '<What the skill produces or does>. Use when <specific requests or situations>.'
---
# <Display name>

<!-- Write for the person requesting the task and the agent carrying it out. Replace prompts, remove notes, and omit irrelevant sections. -->

<State the outcome, the required input, and the most important scope boundary.>

## How to use

1. <Identify the input and what to ask if it is missing.>
2. <Perform the task. Explain the decisions that change the result.>
3. <Return or save the result. State how to handle missing evidence or a failure.>

<!-- For a text-only skill, this can be the entire workflow. Example: group supplied changes by audience, omit empty groups, and never infer a release date. -->

## Commands

<!-- Only for public commands. Link each command to its own reference when needed. -->

- `<command>`: <When to choose it and what it changes.>

<Summarize any shared outcome, warning, or recovery rule users must know before running a command.>

## Setup

<List actual prerequisites, where to run commands, and how to initialize and validate local configuration. Link to the configuration guide for fields and permissions.>

## Environment variables

<!-- Include every variable defined by this skill. Omit this section if there are none. -->

| Variable | Purpose and accepted values | Default when unset |
| --- | --- | --- |
| `<SKILL_NAME>_CONFIG_PATH` | <Configuration file path and relative path base> | `.config/config.json` |

## Quick use

> <A realistic user request or invocation.>

<Show the expected response or output location and the next action. Link to any public data contract.>
