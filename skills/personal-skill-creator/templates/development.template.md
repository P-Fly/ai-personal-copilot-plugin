# Maintaining <skill-name>

<!-- Write for maintainers. For a documentation-only skill, describe how instructions, references, and templates work together instead of inventing a software architecture. -->

## Scope and public contracts

<Define responsibilities and boundaries. Link to the skill entry, command references, configuration, schemas, and data contracts that apply. Identify the source of truth for each fact.>

## Architecture

<Describe entry points, resource or module ownership, the execution flow, dependencies, supported platforms, and integration boundaries.>

## Implementation requirements

<Explain the invariants and mechanisms that preserve public behavior. Cover validation, errors, sensitive data, state changes, and recovery only where relevant.>

<!-- Example: describe how an export checks the counts before replacing the old file. The public reference states only what happens to that file. -->

## Change guide

<For each common change, name the resources that must change together. For example, a new output field may affect the writer, schema, example, consumer guide, and tests.>

## Verification

<Give reproducible checks, expected results, and a failure case. Include setup and actual test commands if available. For a text workflow, use sample requests and expected decisions.>

## Documentation updates

Update the English source first, synchronize the Simplified Chinese counterpart, and check references in both languages. Keep public guarantees in the owning user reference and implementation details here.
