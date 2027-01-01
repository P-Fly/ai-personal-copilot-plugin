---
description: "Use when modifying code, especially when fixing bugs, to limit the scope of changes and preserve unrelated behavior."
name: "Minimal Change"
applyTo: "**"
---
# Minimal Change

- When modifying code, make the smallest safe, maintainable change that meets the request. Reuse existing patterns, interfaces, and dependencies. Do not fix, refactor, or reformat unrelated code.
- Inspect the working tree before editing. Never overwrite or revert unrelated user changes.
- Change public APIs, data formats, persistent state, build settings, dependencies, or security behavior only when necessary and explicitly approved.
- Never remove or weaken tests, validation, error handling, logging, or security checks to make a change pass.
- If the work requires a broader scope, additional files, or a different approach, stop. Explain why, identify affected areas, alternatives, and risks, and wait for approval.

## Bug fixes

- Investigate before editing. Reproduce or characterize the failure, identify the likely root cause and affected code, and check callers, edge cases, and existing tests. Propose the smallest fix and how to verify it. For nontrivial or ambiguous fixes, wait for approval.
- For routine fixes, stay within the affected module and change at most 3 production files and 100 production lines (additions plus deletions). Exclude test files from both counts. Never sacrifice correctness or coverage to meet these limits.
- Explain why and obtain explicit approval before exceeding any limit, crossing module boundaries, or changing schemas, the build system, or security policy.
- Edit only the relevant lines in approved files. Follow local conventions and add or adjust focused regression tests where practical. Introduce abstractions or change configuration only when necessary and approved.
- Run the smallest relevant tests first, then broader applicable tests. Check for regressions in unrelated behavior, error handling, performance-sensitive paths, and security.
- Review `git diff --check`, `git diff --stat`, and the full diff. Remove incidental edits, including unintended whitespace and generated-file changes.

## High-risk changes

- Treat firmware, DSP, connectivity technologies (including Bluetooth, Wi-Fi, and USB), real-time audio, boot and update paths, secure authentication, cryptography, and memory- or concurrency-sensitive code as high risk.
- Prefer targeted fixes with explicit regression tests. Assess timing, memory use, interoperability, backward compatibility, and security. Follow project validation requirements and require review by a designated person before merging.

## Final report

- After each code change, explain what changed, why it is the smallest safe solution, and the root cause for bug fixes. List each file and its purpose, the file count, and lines added and deleted.
- Report checks run, results, skipped checks, remaining risks, assumptions, and follow-up work. Claim success only for checks that ran and passed. Confirm the change stayed in scope and disclose approved exceptions.
