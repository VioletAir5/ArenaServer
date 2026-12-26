# ArenaServer agent instructions

## Project context

- Read the relevant source, tests, and existing documentation before changing behavior. `services/gateway` is the implemented service; the other service directories are planned scopes. `shared` owns only infrastructure reused across services.
- Treat `docs/architecture/README.md` as a target design proposal. Check the source before describing a feature as implemented.
- For networking changes, trace the event path, owning thread, object and file descriptor lifetime, and failure paths. Check nonblocking I/O, partial reads and writes, `EAGAIN`, epoll registration, queue bounds, and callback teardown where relevant.
- Run the focused build and tests available for the modified code; report what ran and any remaining verification gap.

## Knowledge graph synchronization

- Before using an existing Understand Anything graph, check its analyzed source commit against the current project, including staged, unstaged, and relevant untracked files. Treat current source and tests as authoritative when the graph is stale. Use `.ua/`, or the existing legacy `.understand-anything/` directory when present.
- After changing source behavior or structure and completing the relevant tests, inspect the final task diff. Refresh an existing graph with the `understand` skill when the relevant source changes have been committed through the normal authorized workflow and the project has no relevant uncommitted changes. Prefer incremental analysis and retain the project's language and exclusion settings.
- When source changes remain uncommitted, report graph synchronization as pending and explain the current behavior from source. Never commit, stash, or discard work solely to enable graph synchronization. When no baseline graph exists, report it as uninitialized; create the baseline when the user requests codebase analysis or graph initialization.
- When changed business flows are represented in an existing domain graph, refresh it with `understand-domain` after the source graph is current. Create a new domain graph when the task requests one.
- Verify that added, deleted, and renamed symbols and affected relationships match the analyzed source. Record the analyzed source commit; a later commit containing only graph artifacts does not require another source analysis.
- If analysis or validation fails, preserve the last valid graph and its baseline metadata, report the failure, and leave synchronization pending. Do not claim that a stale or incomplete graph is current.
- In the delivery summary, report graph status (updated, pending, failed, or uninitialized), the analyzed source commit when available, the affected scope, and any remaining verification gap. These requirements concern generated graph artifacts; prose documentation follows the explicit-request policy below.
- Invoke synchronization explicitly as part of task completion when its conditions are met. Setting `--auto-update` alone does not install a Codex commit-event trigger.

## Documentation scope

Create or update prose documentation when the user explicitly requests it or the task explicitly includes a document change. Routine code changes, design changes, and use of debugging, profiling, load-testing, tracing, or monitoring tools do not automatically require Obsidian synchronization, Change Notes, Knowledge Notes, architecture notes, tool notes, or tutorial updates. Keep task findings and verification results in the delivery summary by default. Apply this scope even when a general workflow skill recommends documentation synchronization.

Existing unrelated working tree changes are context, not part of the current task's changes or documentation.

## Output location for requested documentation

When documentation is requested, write new Change Notes, Knowledge Notes, current-state architecture notes, and tool notes to the **Obsidian vault**, under this top-level folder:

- Windows: `C:\Users\wuzhitao\Documents\Obsidian Vault\ArenaServer`
- WSL: `/mnt/c/Users/wuzhitao/Documents/Obsidian Vault/ArenaServer`

Use `changes/`, `knowledge/<topic>/`, `architecture/`, and `tool/` beneath that folder. The repository's existing `docs/` remains project source material; edit it when a task specifically requires a repository document to change. If requested documentation cannot be written to the vault, report the pending path and retain the completed code work.

## Content for requested notes

**Change Note:** Explain the project-specific change and why it was needed. Include Summary, Motivation, Changed Files, Before, After, Runtime Flow, Data / State Changes, Concurrency / Ownership / Lifetime, Invariants, Failure Paths, Trade-offs, Verification, and Related Knowledge. In the concurrency section, identify the owner and mutation thread, any locks or atomics, cross-thread handoff, destruction and callback lifetime, and race risks. Explain why a lock is unnecessary when thread affinity supplies the guarantee. Mark a section "Not applicable" with a short reason when appropriate; do not invent behavior to fill a template.

**Knowledge Note:** Explain a reusable concept independently of one change. Include Problem, Core Idea, How It Works, Relevant OS / C++ Behavior, Project Usage, Invariants, Common Failure Modes, and Related Implementation. Anchor project usage to real repository paths and symbols. Link related Change Notes without repeating their history.

**Architecture Note:** Describe the system as currently implemented, with a clear label for planned behavior. Within the requested scope, refresh claims that no longer match the source.

**Tool Note:** Search `tool/` for an existing note and keep one reusable note per tool. Explain what it inspects, when it helps, a procedure actually run in this project, required options, how to interpret the output, and known limitations. Keep run-specific findings in the requested Change Note or delivery summary.

For requested notes, check claims, source anchors, commands, and internal links against the actual implementation and verification. Explain why the mechanism works, including important Linux, TCP, epoll, C++ ownership, concurrency, or performance behavior when relevant. Prefer precise explanations and compact call chains over lists of edited functions. Report the created or updated note paths.
