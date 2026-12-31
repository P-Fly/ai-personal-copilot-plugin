# jira-base Development

## Scope

`jira-base` is a standalone CLI for collecting Jira REST data into local snapshots. It owns configuration, authentication, collection, and dataset validation and publication without depending on another Skill.

## Public Contract

- [../SKILL.md](../SKILL.md) defines the user entry contract.
- The [config](../references/commands/config.md), [search](../references/commands/search.md), [refresh](../references/commands/refresh.md), and [retry](../references/commands/retry.md) references define command behavior.
- [../references/dataset-schema.md](../references/dataset-schema.md) and [../schemas](../schemas/) define the versioned dataset contract.
- [config.template.json](../templates/config.template.json) contains every config field, with empty placeholders for required fields and runtime defaults for optional fields. The loader defines field rules and defaults; the dataset schemas do not validate config.

Higher-level skills must integrate through the public CLI and versioned dataset contract. They must not import private modules from `scripts/`.

## Architecture

### Entry and Command Discovery

- `jira_base.py` is a stable, thin executable that calls `cli.main()` directly.
- `cli.py` discovers commands, builds `argparse` subparsers from command metadata, creates shared runtime context, dispatches one command, and maps `CommandResult` to user output and an exit code.
- `command_base.py` defines the `Command` abstract base class. Every command declares `name` and `help`, configures its own subparser, and implements `execute(args, context) -> CommandResult`.
- `command_registry.py` owns the `register_command` decorator, duplicate-name validation, deterministic discovery, and registry lookup.
- Discovery imports every non-private module matching `commands/*_cmd.py` in lexical filename order. `commands/__init__.py` must not maintain a manual import list.
- Each discovered command module registers exactly one concrete `Command` subclass. Import failures, missing registration, multiple registrations from one module, and duplicate command names are startup errors.
- Discovery is limited to the Skill's internal `commands` package.
- Top-level and command-specific help are generated from the registry. Adding a command must require only a new `commands/<name>_cmd.py` module and its tests; `cli.py` and `commands/__init__.py` must remain unchanged.

### Command and Service Layers

- Modules under `commands/` validate command-specific inputs and orchestrate services. They do not implement HTTP transport, Jira pagination, normalization, schema validation, or filesystem commit algorithms.
- `context.py` resolves bundled paths from the Skill root and handles the configuration path override.
- `models.py` owns typed frozen dataclasses for runtime configuration, command results, failures, and collection records. Nested dictionaries remain mutable; services represent manifests and issue bundles as dictionaries.
- `errors.py` defines narrow domain exceptions that preserve operation and failure scope without hiding unexpected programmer errors.
- `normalizers.py` contains pure Jira-response-to-dataset transformations and must not perform network or filesystem I/O.
- `schema_validation.py` loads the bundled schemas into one Draft 2020-12 registry and validates manifests and issue bundles.
- `paths.py` and `time_utils.py` own trusted path construction and UTC timestamp generation respectively.
- `config_loader.py` initializes a new private file without overwriting an existing one, rejects invalid JSON and fields, applies explicit defaults for optional fields, and builds `RuntimeConfig`. It requires owner-only access on Linux; Windows users must protect the file with a private ACL. It does not import provider tooling or retrieve configuration from elsewhere.
- `http_transport.py` owns authentication headers, SSL, timeouts, response decoding, `Retry-After`, bounded backoff, and streaming response access.
- `jira_client.py` owns Jira endpoints and pagination but does not write local files or decide dataset completeness.
- `issue_collector.py` coordinates current issue, history, comment, and attachment metadata collection and produces issue bundles plus scoped failures.
- `attachment_downloader.py` enforces size limits, trusted identifiers, streaming temporary files, and atomic placement.
- `dataset_service.py` implements the search, refresh, and retry lifecycles. It reconciles selections, reuses saved collection settings, and applies the same whole-issue update policy to refresh and retry.
- `dataset_workspace.py` owns dataset locks, temporary directories, manifest and bundle persistence, file validation, and publication of new datasets.
- No `renderers/` layer is needed because the public output is normative JSON rather than Markdown.

### Dependencies and Runtime Constraints

- Dataset validation uses `jsonschema` and `referencing` for Draft 2020-12.
- Run the Skill on Python 3.12 or later on Windows or Linux, using its own `pyproject.toml` and `uv.lock`. Use a writable local filesystem that supports exclusive file creation, file replacement, and renaming sibling directories.
- Do not hand-roll a partial schema validator or silently continue when the dependency or a referenced bundled schema is unavailable.
- Keep Jira HTTP access on the Python standard library unless a future contract requires a third-party client for behavior that the standard library cannot provide cleanly.

## Implementation Requirements

- Accept exactly one JQL input source: `--jql` or UTF-8 `--jql-file`. Remove one terminal LF or CRLF from file input if present. Reject empty or whitespace-only JQL, including saved queries. Submit the remaining expression unchanged in the Jira REST request body.
- Treat `--limit` and `default_search_limit` as the requested page size for search, changelog, and comments. Advance by the actual page length when Jira returns a smaller page. Collect issues in the order Jira returns them without injecting `ORDER BY`. The serialized manifest sorts object keys, so index order does not preserve Jira result order.
- Paginated search, changelog, and comment endpoints may omit `startAt`. When present, it must be a non-boolean integer matching the requested offset. Reject repeated stable record identifiers and other paging responses that cannot prove complete forward progress.
- Reconcile reported search totals, fetched unique issue keys, and paging behavior. Mark the issue collection incomplete and record a selection failure when pagination is inconsistent or a server-side result cap prevents full retrieval.
- Collect current issue payloads, changelog pages, comment pages, and attachment metadata by default. Fall back to `expand=changelog` only if the first changelog page returns HTTP `404`. The embedded changelog must explicitly include integer `startAt: 0`, even for an empty result. Require a non-negative integer `total` matching the length of `histories` and unique history IDs.
- Request current issue payloads with `fields=*all` and `expand=names`. Preserve the returned field-ID-to-display-name map in `issue.source.raw.names` as source metadata, without renaming keys or rewriting values in `issue.fields`. The map does not become a normalized public field.
- Download attachment binaries only when requested.
- Require HTTPS for remote Jira connections; allow HTTP only for the local loopback host and bypass environment proxies for that loopback exception. Reject cross-origin redirects and do not forward bearer credentials across same-origin redirects.
- Bound DNS waiting, TCP connection, proxy tunneling, TLS handshake, redirects, response headers, successful response body, attachment stream, and final HTTP error body of each attempt by one `request_timeout_seconds` deadline, including when a peer continually drips data. Limit JSON responses to 16 MiB.
- The default opener gives redirected requests the remaining budget and closes active sockets at deadline expiry. DNS-only worker concurrency and waiting are bounded; workers may finish after timeout but must never continue into a connection or authenticated request. Injected test openers must honor their timeout.
- Reject non-standard non-finite JSON numbers, finite-range overflow, and duplicate object keys in Jira responses, local configuration, and existing datasets.
- Retry transient transport, TLS EOF, `429`, and `5xx` failures with bounded backoff; do not retry permanent URL, certificate, size-limit, JSON, or client failures.
- Normalize and bound all public text derived from HTTP responses or parsing errors, and redact the configured PAT.
- Remove partial attachment temporary content before a stream retry. Enforce configured per-file and total attachment limits, reject duplicate attachment IDs, and generate attachment paths from trusted identifiers rather than filenames.
- Write and validate an aggregate bundle for each `success` or `partial` issue. `failed` and `not_found` entries have no bundle.
- Write dataset JSON as UTF-8 and emit non-ASCII source text directly instead of escaping it as Unicode code points.
- Reject symbolic links and Windows junctions in dataset paths and trees. Validate the manifest, summary, referenced files, and downloaded sizes and SHA-256 digests. Report an incomplete result only if the resulting dataset is valid and records its collection failures.
- `search` can publish incomplete selections and partially collected bundles. `refresh` must reject selection failures, unsafe or duplicate keys, and unreconciled totals before collecting issues or changing files. A verified selection replaces the old selection, including when empty. Remove deselected bundles and binaries before calculating the remaining attachment budget.
- `retry` processes only `partial` and `failed` entries without rerunning or changing the saved JQL or `selection_result`. Preserve ineligible entries and redact retained failure messages against the current PAT.
- Record selection failures in the manifest and issue-level failures in manifest index entries and issue bundles; never replace unavailable data with an empty collection silently.
- Convert expected filesystem failures to domain failures or scoped `local_write` records, and normalize public failure messages to a single line.
- Preserve `source.raw` for diagnostics while maintaining normalized stable fields for all normal consumers.
- Use null only when the Jira source value is null or when the dataset contract explicitly identifies a platform-specific source member as optional. Reject any other missing required nested fact or unexpected source type instead of representing it as known absence. The platform-specific optional source members currently defined are:
	- Jira user `accountId` and `name`: normalize an omitted member to `account_id: null` or `name: null`; preserve a present string or null.
	- Changelog item `fieldId`: normalize an omitted member to `field_id: null`; preserve a present string or null, and never derive it from `field`.
- Preserve available fractional-second precision, including more than six digits, when normalizing Jira source timestamps and converting them to UTC. Remove trailing fractional zeros without rounding or changing the instant.
- Record `source.collected_at` for each Jira source record and `download.collected_at` for each attachment download state. Retaining a bundle preserves those timestamps and its `collected_at`.
- When downloads are requested, require every attachment of a `success` issue to be `downloaded` both before replacement and when validating the dataset. Every downloaded attachment requires a non-null integer size for binary validation.
- Validate both the manifest and its referenced bundles against schema version `1.0`. Other versions are rejected; there is no reader for older or newer formats.

### Dataset Updates and Locking

- For `search`, validate and flush a sibling candidate before renaming it to a new dataset directory. Linux also syncs directories; Windows does not promise equivalent directory durability after a power loss. A post-publication sync warning must not hide a published dataset.
- For `refresh` and `retry`, resolve the dataset path and acquire the same sibling lock using exclusive file creation before reading dataset content or contacting Jira. Hold it through validation and updates. If the lock already exists, fail without waiting, changing the data, or accessing Jira. Report both paths and explain that the lock can indicate an active or interrupted update. Do not infer the lock is stale from its age or remove it automatically.
- Apply [whole-issue updates](../references/dataset-schema.md#whole-issue-updates) one issue at a time. Stage its binaries separately and validate the complete bundle, identity, and binaries before replacing either the bundle or the attachment directory. The attempt can reuse the issue's previous byte allowance. Only a successful replacement changes the running byte count.
- On a collection or staged bundle validation failure, including an unsafe key in an individual issue response, discard the attempt and continue. Never merge facts across attempts. Retain prior facts and binaries as `partial` or, without a bundle, record `failed` or `not_found`. Synchronize the latest failures in the index and any retained bundle. Filesystem errors that prevent a valid update remain command failures.
- If a search candidate or an issue staging directory cannot be removed, report each path in a separate `Warning:`. Preserve the original result, any error message, and any lock cleanup warning.
- Update the original directory without cloning the dataset, copying retained binaries, or providing automatic rollback. Write `manifest.json` to a temporary file in the same directory, close it, and replace the old manifest. This prevents a process interruption from leaving a half-written manifest; it does not make the entire update atomic.
- Track whether changes may have begun before the first write to the dataset. Release only the lock acquired by the current command, and only if no changes began or the update finished and the result passed validation. A valid incomplete result is a finished update. If data may have changed and the result is unconfirmed, retain the lock; a reported failure must explain that the data may be partially updated. If the result is confirmed but lock removal fails, report the lock path as a warning without hiding the validated result.

### Configuration and Local Paths

- `config init` writes a new config from the bundled template. `config validate` runs the loader without accessing Jira. `config check` runs the same loader, then requires `GET /rest/api/2/myself` to return a non-empty string `name` or `accountId`. Keep PATs out of diagnostics, tracked files, and dataset metadata.
- Resolve relative config, output, and query paths from the Skill. An explicit absolute config or output override is allowed; query files remain in the Skill, and dataset inputs remain below the configured output root. That boundary applies to application files, not system Python dependencies or the OS certificate store.

## Change Guide

### Add a Command

1. Add `scripts/commands/<name>_cmd.py` with one registered concrete `Command` subclass.
2. Put command-specific argument definitions and service orchestration in that class while reusing existing service boundaries.
3. Add focused command tests and extend the CLI contract matrix for discovery, help, arguments, output, and exit behavior.
4. Add or update the bilingual command reference and entry documentation when the public command set changes.

### Change Command Behavior

- Keep command-specific validation and orchestration in the matching module under `scripts/commands/` and reusable behavior in the owning service.
- Update the affected command reference, `SKILL.md` when users observe the change, and focused plus CLI contract tests.

### Change the Dataset Contract or Schemas

- Update the affected schemas, dataset reference, command references, and executable examples together.
- Add tests for schema loading, cross-field invariants, lifecycle behavior, and compatibility rejection affected by the change.

### Change Configuration

- When changing config fields or defaults, keep the loader, template, configuration tests, and public field table aligned.

## Validation

From the Skill root, prepare the local runtime and run the unified test entry point with:

```text
uv sync --locked
uv run --locked python scripts/tests/run_all_tests.py
```

Run the same test suite on Linux and Windows with Python 3.12. Maintain coverage for:

- Automatic command discovery, deterministic ordering, generated help, duplicate-name rejection, invalid module registration, and adding a fixture command without editing the CLI or package initializer.
- CLI selection mutual exclusion and complete JQL preservation, including issue-key-list queries.
- UTF-8 file parsing, rejection of empty or whitespace-only JQL from either input, terminal-newline handling, mutual exclusion of `--jql-file` and `--jql`, and request-body submission for long JQL.
- Current issue requests include `fields=*all` and `expand=names`; collected bundles preserve the returned name map and custom field IDs and values, and pass the existing bundled schemas.
- Jira paging for search, history, and comments. With 50 results and a page size of 10, request five pages and collect all 50 issues. For a short page, advance by its actual length and stop only when the result is reconciled or a paging failure is detected.
- `--limit` must not truncate the final issue set, and an invalid JQL `LIMIT` clause must be returned as a Jira/JQL error without rewriting the submitted JQL.
- Changed totals, duplicate issue keys, and server-side result caps must produce a selection failure, `selection_result.consistent: false`, and `summary.complete: false`.
- Paginated endpoints accept omitted offsets but reject null, mistyped, or mismatched offsets. The `expand=changelog` fallback rejects a missing `startAt` or any value other than integer zero.
- Schema-valid manifest and aggregate issue-bundle rendering, including validation of the JSON examples in the dataset reference.
- Summary-counter equality, issue-key-to-bundle-path correspondence, status/path/failure invariants, and lifecycle timestamp transitions across search, refresh, and retry.
- Attachment metadata collection, skipped downloads, successful downloads, download failures, size-limit rejection, duplicate filenames, and paths derived from the containing issue key and attachment ID with path-traversal resistance.
- Retry behavior for `429`, `Retry-After`, transient `5xx`, and exhausted retries; invalid JQL and authentication or authorization failures must not retry.
- Shared attempt deadlines across redirects, DNS waiting, TLS handshakes, proxy CONNECT, and dripped status or header lines, in addition to response bodies.
- Config initialization does not overwrite existing files; validation rejects missing credentials, unknown fields, wrong types, invalid bounds, and unusable paths without returning secrets. Validate stays offline; check sends the expected request.
- CLI path tests reject links, traversal, and dataset inputs outside the output root; exercise the same suite on native Windows and Linux.
- Source timestamps retain precision beyond microseconds across timezone conversion.
- Partial failure recording and manifest completeness behavior.
- Output-root defaults and overrides, publication of a new directory by `search`, and post-publication sync warnings.
- In-place `refresh` and `retry` return the input path after a validated update and do not publish another directory. Check contention between the two commands on the same dataset, lock removal after a no-op or a validated incomplete result, and lock removal on a handled failure before writing. Terminate an updater after it starts writing and verify that the next command reports the retained lock and refuses to modify the dataset or contact Jira.
- A failed first or later search page leaves the entire refresh input unchanged and releases the lock. A confirmed empty selection removes previously selected issues and their binaries.
- Both update commands discard partial attempts, preserve prior bundles and binaries, and account for retained and discarded attachment bytes. Verify failure with and without a prior bundle, continued collection of other issues, and later recovery. `retry` must not rerun JQL or rewrite successful bundles; retained failures are redacted.
- Exit codes `0` and `1` for complete results, validated incomplete results, no-op retry, and operational failures, including lock refusal; exit code `2` for invalid CLI arguments.
- Manifest rejection for invalid or unsupported schema versions.
- Draft 2020-12 schema loading with all bundled references resolved, plus a clear startup failure when `jsonschema` or a required schema is unavailable.

## Documentation Sync

- Keep implementation details in this development guide. Update [../SKILL.md](../SKILL.md) only when users need the information to invoke the skill correctly or the user-visible contract changes.
- Update the English source first, then synchronize the Chinese pair.
- Keep affected entry documentation, command and dataset references, schemas, templates, implementation, and tests aligned before publishing behavior or contract changes.