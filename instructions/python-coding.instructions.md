---
description: "Use when creating, editing, refactoring, or reviewing Python code."
name: "Python Coding"
applyTo: "**/*.py"
---
# Python Coding

- Follow the project's Python version, formatting, linting, and naming conventions. Use PEP 8 for style, PEP 257 for docstrings, and PEP 484 for type hints as defaults where the project has no convention. Avoid unrelated formatting changes.
- Add type hints to new public functions and to code affected by non-trivial refactors. Prefer a `dataclass` for lightweight internal records before adding a modeling dependency.
- Keep CLI entry points focused on argument handling and dispatch. Extract business logic when doing so makes it easier to understand or test.
- Use docstrings for public interfaces and comments for non-obvious intent or constraints. Do not restate the code.
- Catch specific exceptions in narrow `try` blocks. Surface failures clearly instead of swallowing them or returning a misleading success result.
- Follow the project's test layout. Run the smallest relevant test or check that exercises the changed behavior before running broader checks.
