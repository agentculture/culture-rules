# Changelog

All notable changes to this project will be documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/). This project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.50.0] - 2026-12-11

### Added

- Tests: the attempt's record is in the store, in `submitting`, at the moment the submit reaches the core (read by the fake core's own handler, also against the real MongoDB store); `config.idempotent` through the actor and the engine's retries; an import boundary (no module under `culture_rules/` imports `culture_agents` with a static import, or with an `import_module` or `__import__` call whose argument is a literal string; a name the code computes is not seen, and a relative import of a module of that name inside `culture_rules` is not an import of it); the request log of whole flows (only the version read, submit, run reads and cancel are ever sent); the deadlines against the real MongoDB store (marker `mongo`)

### Changed

- Run-agent actor: a submit the core answers with something that is not the contract's (a body that is not an object, an answer with no run or no run id, an error with no typed body) is now handled as a lost answer, not as a refusal. The step stays blocked and the same attempt asks again with the same idempotency key, so the core's replay names the run and the record learns its id; the run is tracked and, a replay carrying no token, cancelled as the socket's owner. Before, the record was closed as `not_submitted` and a run the core had made was left untracked. If the answers stay outside the contract until the attempt's run deadline, the step fails with a message that starts `bad_answer:` and says the answer did not fit the contract
- Run-agent actor: a step that stays blocked until the run deadline of its attempt's first try has passed no longer fails for good. That attempt now ends by the rule for an unknown outcome: when no try of it can have reached the core (each met a missing socket or a refused connection, or failed at the version read before any submit), the failure is retryable and the step's retry policy starts a new attempt with a new key and a new deadline; when a try may have reached the core (sent and its answer lost, `unavailable`, or an answer outside the contract) it is retried only for a step declared `config.idempotent: true`, otherwise it fails as before. The record keeps `submit_may_have_reached` (written before each send) and `submit_last_try`, so the decision is the same after a node restart. The message starts with how the last try ended (`core_unreachable:`, `unanswered:`, `unavailable:`, `bad_answer:`)
- Run-agent actor: an outage before any submit (the version read fails) now keeps the attempt's first run deadline instead of dropping it, so such a step ends at that deadline and is retried, rather than waiting until the engine's queue bound (twice `timeout_s`) and failing `queue_timeout` without a retry. A `limit_reached` or `admission_held` answer still lets the repeat send a new deadline, as long as no earlier try of the attempt may have reached the core
- Run-agent actor: a step attempt keeps the machine and the control socket of its first try, both fixed on its record before the first send. A blocked repeat goes to the record's socket even after the actor's `socket_path` was edited. A blocked repeat on another machine than the record's (the actor was pinned elsewhere meanwhile) submits nothing: the attempt fails with a message starting `moved:`, retryable under the same rule, and the next attempt runs on the new machine with a record of its own. Before, the repeat sent the same key to the new machine's core while the record kept the old machine, so no node read or cancelled that run
- Node: the hooks of the run-agent actor now serve a pinned actor wherever it is pinned now, for this machine's records. The node of a record's machine (where its token file and socket are) delivers, cancels or closes the record after its actor was pinned to another machine; before, such a record was left alone. An unpinned, disabled or deleted actor's records are still left alone
- Web: a run's canvas (Detailed view) shows a step's culture-agents run under its status line: the run id as monospace text that selects whole, and the record's status (`submitted`, or `terminal` with its `terminal_state`); before the core named the run it says "submitting, no run id yet"
- Docs: `docs/actors/agents.md` and `docs/operations/agent-runs.md` say what now happens when an attempt ends with no run id, a submit answer outside the contract, and an actor moved or its socket edited while a step is blocked; the limit "do not edit an actor's machine or `socket_path` while one of its steps is blocked" is removed
- From the review of the pull request, before any release:
  - Run-agent actor: once a try of an attempt may have reached the core (a send was attempted, or the record says an earlier try may have), `invoke` never raises. A store error writing the run id, noting how a try ended, closing a refused record, in the `conflict` branch, or reading the record on a repeat now leaves the step blocked (message `store_error:`), so the same attempt asks again with the same key. Before, the exception reached the engine as no acknowledgement, which started a new attempt with a new key, and the core made a second run for a step that is not idempotent. A store error while no try can have reached the core is still raised (nothing was submitted)
  - Run-agent actor: a submit answered `internal`, or with a typed error whose code the contract does not list, after it was sent is a lost answer (blocked, the same key again), not a refusal; `internal` at the version read still fails the step. A final refusal (`denied`, `invalid`, `unsupported`, an incompatible version, a version answer outside the contract) after an earlier try may have reached the core closes the record `abandoned`, not `not_submitted`, and the step's message says a run may exist and ends by its own deadline
  - Run-agent actor: a `moved:` attempt none of whose tries may have reached the core is closed `not_submitted` by the machine that finds it, so a machine whose node never runs again leaves nothing open; one that may have reached stays open for its own machine's node
  - Run-agent actor: the record's `submit_may_have_reached` is written false before the first send and only ever true after that (once true, always true), and the new `submit_sending` is true from just before a try is sent until how it ended is noted (a node that dies mid-send counts as reached). Before, a note read from an older copy of the record could write the flag back to false. A record written by 0.49 (no flag) counts as reached when it holds a `step_key`, whatever its deadline (0.49 could clear the deadline after a lost answer)
  - Node: the token sweep is held back only by this machine's open records with no run id, not by another machine's (a token file is saved only by a submit on its record's own machine). Each machine needs its own state directory
  - Web: a loop's card on the run's canvas shows the culture-agents run of its body's latest iteration and how many its iterations started (`agent run 3 of 3`); before, a step in a loop showed none. A card with the run line is laid out taller (`AGENT_RUN_ROW` in `web/src/workflows/layout.ts`), so a wrapped 50-character run id no longer covers the card below. The run line is a description list: the visible label is the term and the id itself its value; the `aria-label` that replaced the id for a screen reader is removed
  - Tests: regression tests for each of the above (`tests/actors/test_run_agent_after_send.py`); the held-submit test now makes the repeat and checks the new deadline; the fake core's socket directory no longer follows `TMPDIR` (a long one made every fake-core test fail to bind); a composite assertion is split

## [0.49.1] - 2026-12-11

### Changed

- The agent run guide (`docs/actors/agents.md`) and its operations page say what a live test of them found missing: the values of `agent_run.terminal_state` that are not a run's state (`not_submitted`, `abandoned`, `refused:<code>`, `unrecognised`) and what a blocked step shows; an agent step in a `for_each` loop (the item arrives as an input named `item`, in the JSON block after the instruction); the allow-list's `repo` is the exact directory of the checkout; and one more limit, not to edit an actor's machine or `socket_path` while one of its steps is blocked. No code change

## [0.49.0] - 2026-12-10

### Added

- A third `agent` actor kind, the run-agent actor (`culture_rules/actors/run_agent.py`): a workflow step runs as a culture-agents run through that product's control API (4.2 or later) on the node's own machine. The step waits; the node reads the run's state each cycle and, at a terminal state, resumes the workflow with five outputs (`run_id`, `state`, `final_message`, `branch`, `commits`) or fails the step with the run's reason. culture-rules owns no session: the run is listed, attached to and cancelled with the `agents` CLI as any other run (culture-agents issue 2, gate D4; guide `docs/actors/agents.md`, operations `docs/operations/agent-runs.md`)
- The stored actor's `params` choose the kind: any of `agent_id`, `harness`, `checkouts`, `caller` marks the run-agent actor, all four are required once one is present, `bridge_url` beside them is refused, and the actor must be pinned to a machine. The rules are checked at save and again at dispatch; a document that breaks one fails the step with the rule's code and submits nothing
- Run records in the store (collection `agent_run_records`), one per dispatched step, so a restarted node finds its runs again and repeats a submit with the same idempotency key, which the core answers with the same run. The run's token is kept in a 0600 file in a 0700 directory under the node's state directory, never in the store, a log or `/tmp`
- A step's deadline becomes the run's deadline less a 60 second margin; a step with less than the margin left is refused before any submit. Cancelling a workflow run cancels its agent runs, with the token, or as the socket's owner when the token file is lost
- `GET /runs/{id}` carries `agent_run` (the agent run id, the record status, the terminal state, the machine, the actor and the attempt) on a step that waits for an agent run (`api/openapi.json`)
- `culture_rules/actors/agents_client.py`: the control API client, cited (copied) from culture-agents' reference client; a test fails when the copy's digest drifts from the recorded one (`tests/fixtures/culture_agents_contract/`)
- From the review of the pull request, before any release: a store error right after the core accepted a run leaves the step blocked and asking again with the same key (no second run); a blocked step's record stays open; a run's reads and cancel go to the socket its submit went to, also after the actor's `socket_path` is edited; an outage before any submit keeps no deadline; a token file that cannot be read falls back to the cancel as the socket's owner; a result whose `commits` is not a list of commit ids fails the step as unrecognised; `agent_id`, `harness` and `caller` are checked against the control API's formats at save (`run_agent_format`); an actor document the factory refuses no longer stops the node's stages for other actors; each of the two stages starts no further record after 20 seconds in a cycle and goes on from there in the next; a late result of an attempt that is already over (above all the `cancelled` of the node's own cancel) is not delivered and uses up no retry; a `conflict` on a repeated submit keeps the run tracked so it is cancelled; a refused read while a step waits still has the run cancelled; open records are read by status with an index; `agent_run` in `GET /runs/{id}` is joined on the step's execution key, so each loop iteration shows its own
- The store backup includes the run records (`agent_run_records`), so a restored waiting step still finds its culture-agents run; the token files are not in the store and are not backed up

## [0.48.0] - 2026-12-09

### Removed

- The unused mesh actor (`MeshAgentActor`, `load_agentirc_client`, the `AgentClient` protocol, `MeshReply`, `valid_mesh_nick`) and the `agent` extra that pulled in `agentirc-cli` only for it. No stored actor and no production factory used it; the bridge and colleague actors are unchanged. An install that named `culture-rules[agent]` must drop the extra (culture-agents issue 2, gate D4, decision F)

## [0.47.0] - 2026-11-16

### Added

- `github.pr_open` (extensions/github/pr_open.py): a generic action kind that commits step-given files (`{path, content}`, UTF-8 text, at most 50 files and 1 MiB in all; relative paths only, nothing under `.git` or `.github/workflows/`) to a new branch off `base` (default: the repo's default branch) and opens a PR as the GitHub App with `title`, `body` and `labels`, outputting `number`, `url`, `head_sha`, `branch`, `base` and `labels_error`. It refuses a repo off `connection.repos`, an actor that does not list the kind in `params.actions` (`action_not_declared`), a branch equal to its base (`branch_is_base`) and the repo's default branch (`branch_is_default`); an existing branch opens nothing (`skipped: branch_exists` with the open PR's number); a claim in `github_pr_open_once`, keyed by the step's idempotency key and holding the pushed commit, keeps a retried step from opening a second PR (a lost answer is reconciled by a read that also finds a PR closed or merged since at the claim's recorded commit, a failure after the push resumes without pushing again). The claim is exclusive: each attempt holds it with its own owner token, a later attempt takes it over only by compare-and-set, records and releases are conditional on still owning it, and an attempt that lost it writes nothing more and fails `claim_lost` (retryable). An empty `base` means the default branch. The App client gains the calls it needs (a repo read, a ref read, a tree, a commit, a new branch, the pull, an open-PR lookup, a PR lookup by branch and head commit, and labels) and has no call that moves a ref. A save-time params validator checks the literal branch, base, files and labels, docs/actors/github.md documents it, and the editor's catalogue snapshot includes it
- `github.pr_open` takes an optional `base_sha`: the full commit of `base` the files were computed against. When the base branch is at another commit, the step fails `base_moved` (final) before any tree, commit or branch is made, with the claim released and both commits logged, so whole files computed against an older base never revert what landed since; a malformed literal is refused at save time (`invalid_sha`) and any malformed value at run time (`bad_input`). Absent or empty, nothing changes. docs/actors/github.md says a caller holding whole files should always pass it, and the catalogue snapshot includes it
- Review fix: `github.pr_open` does not read every 422 from creating the branch as "the branch exists": it reads the branch again, and only a branch that is really there is `skipped: branch_exists` (or a lost claim on a restarted attempt); otherwise (a branch named as a prefix of it, a ruleset) the step fails `branch_not_created` (final), releases the claim and sends nothing more, and a failed re-read keeps the claim and fails retryable. It had completed a first attempt as a skip with no branch, head or PR, and failed a restarted one `claim_lost` forever
- Review fix: on a retry, `github.pr_open` takes a PR on the branch for its own only when the PR's head is the claim's recorded commit: an open PR from another run or a person (or any open PR when the claim recorded no commit) is `skipped: branch_exists` with its number, unlabelled and not recorded as opened, where it had been labelled and reported as `opened_unconfirmed`

## [0.46.2] - 2026-11-16

### Added

- docs/deliveries/2026-11-13-jira-devague-spec.md: the delivery summary for the Jira conversations work (0.46.0, culture-rules#148 and cultureagent#61) and its live trial. All 20 plan tasks are delivered. On SCRUM-23 the conversation ran over six reply rounds and exported a converged spec to the library as one private item of kind spec, byte-equal to the export; the trial also exercised a rejected and an amended claim, two replies in one round, two failed rounds that continued on the same frame, and a repeated reply. The devague records carry the validation evidence, deviations d1–d11 and lapses l1–l10

## [0.46.1] - 2026-11-15

### Added

- `jira.comment` posts `**text**` as bold (an ADF `strong` mark) in a paragraph or a list item (extensions/jira/adf.py); asterisks with a space just inside them or a `*` between them stay as typed, a line without bold is sent exactly as before, and `flatten` reads bold back as plain text. docs/actors/jira.md says so

### Fixed

- harness-smoke passes again: the jira-devague-spec plan records (`.devague/plans/jira-devague-spec.json` and its two exports under docs/plans) named a per-user path (a bin directory under the home directory) in task t12's instruction, which steward doctor's portability check refuses outside the waiver list; the instruction now says "the node user's bin directory"

## [0.46.0] - 2026-11-13

### Added

- `jira.read` (extensions/jira/read.py): a read-only action kind returning an issue's `summary`, flattened `description`, `reporter`, every comment (`id`, `author` accountId, `created`, flattened `body`, all pages, no truncation) and named custom fields (by id or name through `/rest/api/3/field`); refusals (`actor_not_found`, `bad_input`, `project_not_allowed`) happen before the secret is read. The editor's catalogue snapshot includes it
- Every Jira event carries `data.author` (the accountId of the comment's or payload's author), and every `jira.*` trigger takes a `users` filter (extensions/jira/filters.py): a non-empty list of accountIds, never admitting a self-authored event or one without an author; a malformed list matches nothing. The trigger picker shows a Users field for `jira.*` triggers, and changing the surface drops the other app's filters
- extensions/jira/adf.py: `flatten` (ADF to plain text, never raising on external data) and `to_adf`; `jira.comment` sends a multi-line body as ADF paragraphs and lists, a one-line body byte-for-byte as before
- The runner argument type `segment` (actors/code.py): one safe path segment (1-128 characters, not `.` or `..`, no `/`, `\`, control character or leading `-`), refused before any process starts; the Actors tab's command editor offers it
- A bridge agent step may pass a `working_path` to the cultureagent `operate` role. `operate` is the actor's own opt-in (`params.sandbox: operate`, pinned like `read-only`): a step of any other actor asking for it is `sandbox_locked`, and a `working_path` is accepted only under `operate` (`working_path_invalid` otherwise; absolute, normalised, no `..`, NUL or backslash). It needs a cultureagent bridge that implements `operate`
- docs/operations/jira-conversations.md: a generic guide for a conversation with an agent in a Jira issue's comments (two rules, `concurrency_key`, `max_attempts`, `on_failure`, state under a `segment` directory, the `operate` opt-in, filtering comments by author with `list.filter`); docs/actors/jira.md covers `jira.read`, `data.author`, the `users` filter and that `self_identity` is required for the bot's own comments to be excluded
- The spec, plan and delivery records for this work (docs/specs and docs/plans `2026-11-13-jira-devague-spec*`, `.devague`), and a boundary test that pins today's files naming the spec tool and fails on any new one

### Changed

- `jira.comment` treats an absent or empty `connection.projects` as every project, as the Jira guide, the webhook and `jira.read` do; before, it refused every issue. An actor that lists `projects` still refuses the others before the secret is read
- `jira.comment` fails a malformed issue key (not a string, or no project prefix) with `bad_input`, as `jira.read` does; before, it reported `project_not_allowed`. The webhook, `jira.comment` and `jira.read` share one allowlist reading (extensions/jira/projects.py): keys compare upper-cased on both sides, so a lowercase `projects` list admits `SCRUM-1` in the webhook too, and a bare string is one project
- Review fixes, all failing closed: a bridge `working_path` must already be in `posixpath.normpath` form (no trailing slash, `.` part, doubled or leading `//` slash) and carry no whitespace or permission-rule metacharacter (`, ( ) * ? [ ] { }`), else `working_path_invalid`; the runner type `segment` refuses those metacharacters too (`SCRUM-12` still passes); a malformed `connection.projects` (a number, an object, a list with a non-string, or one naming no key) allows no project in the webhook, `jira.read` and `jira.comment` instead of raising or reading a dict's keys; `flatten` never raises on non-dict `attrs`, `content` or list items; comment paging advances by the items Jira sent, so a null comment no longer makes pages overlap; `to_adf` keeps an ordered list's start above 1 (`attrs.order`) and never sends an empty document, and `jira.comment` refuses an empty or blank-only body with `bad_input` before the secret is read

## [0.45.4] - 2026-11-11

### Security

- The repo export checks its `directory` as text before touching the filesystem (culture_rules/io/gitrepo.py `_subdir`): an absolute path, a `..` part (either slash) or a NUL is refused with `escapes the repository` before anything resolves it, and the resolved directory is checked again so that it is not itself a symlink leading out of the repo (files below it are still followed; #116 tracks one path-under-root check for every read and write). Before, the request's value was resolved first and checked after (SonarCloud S6549, a filesystem oracle), which kept main's quality gate red once SonarCloud's Python profile changed

## [0.45.3] - 2026-11-11

### Added

- docs/operations/move-host.md: a generic runbook for moving the control plane and the engine node to another machine (the order, what decides where steps run, transition tunnels, verification and rollback); rollout.md links to it

## [0.45.2] - 2026-11-08

### Changed

- The API's default address moves from 127.0.0.1:8765 to 127.0.0.1:8791 (culture-rules#141): one constant in culture_rules/defaults.py is read by `serve`, the HTTP client and the CLI/MCP, and the web dev proxy uses the same URL (a test keeps them in step). 8765 belongs to the culture console on spark; dev pages left running with the old default polled it until its abuse alerts fired. 8791 is the port production's LAN listener already uses (on its LAN address, not loopback, so a client still sets CULTURE_RULES_API_URL to reach it). Production sets its ports explicitly and is unaffected; a client that relied on the old default must set CULTURE_RULES_API_URL.

## [0.45.1] - 2026-11-07

### Fixed

- The newspaper link check (extensions/newspaper/render.py http_host) reads the host a browser opens: a backslash, userinfo (user@host), a percent-escape or non-ASCII letters in the authority, or a non-numeric port leaves a link with no host, so `http://evil.com\@good.com/x` no longer passes a `good.com` site allowlist while readers open evil.com. The rule list.filter got in 0.45.0 moves to core (node/actions/_urls.py browser_host) and both use it. One trailing dot is the same host (so `evil.com.` cannot slip past a site list), a backslash only counts in the authority, port 0 has no host, and a Unicode (non-ASCII) host is dropped rather than converted: the standard library's IDNA 2003 codec would map `ß` to `ss`; its `xn--` form is kept

## [0.45.0] - 2026-11-07

### Added

- Registry seams for the app knowledge left in core (d9): `ext.params_validator` (a kind's own save-time checks), `ext.trigger_filter` (match, validate and describe for `<namespace>.*` events), `ext.action_phrases` and `ext.builtin(..., phrase=)` (what describe says), `ext.health_section`, `ext.event_reservation` (types and id prefixes only the engine writes) and `ext.api_routes(..., roles=)` (the role each route needs, read by the auth policy; a declared path must name the extension as a segment, so an extension cannot set a core route's role); github.comment's status check, the discord.* trigger filters, the Discord gateways health section, GitHub's reserved event types and the Discord targets route role move to their extensions
- A boundary literal check: `tests/test_extension_boundary.py` fails when a core string literal (docstrings aside) spells an app's kind, built-in, collection or event namespace outside the pinned `APP_LITERALS_ALLOWED` pairs, and a fake extension reaches every d9 seam
- Generic builtin `json.parse`: JSON text parsed and checked against a shape from step config (`bad_params`, `not_json`, `shape_invalid` naming the failing field path)
- Shape rules: every type takes `nullable`, `text`/`word`/`lines` take `forbid` (patterns none may match, each screened for regex safety), `object` takes `ignore` (keys allowed but left out)
- Generic builtins `text.join` (scalars joined by a separator), `time.add` (an exact elapsed duration on the UTC timeline) and `date.local` (an instant as local time in an IANA zone by a strftime format)
- Generic builtin `file.read`: one file's text or JSON (whole or named fields), only under configured roots (symlinks resolved first), with a size cap enforced on the read itself, not only on the stated size
- Generic builtin `list.filter`: keep the items that pass configured rules in a fixed order (http/https host, dedupe by a field, a `where` condition per item, a limit), with a count per rule
- Condition ops `contains` (case-insensitive substring or membership), `host_suffix` (a host equal to a domain or under it) and `any`/`all` over a list with the `{"item": path}` operand (bounded list length and nesting; no text form), and `evaluate_item`
- The six building blocks register in core with their describe phrases and typed ports (guide `docs/operations/building-blocks.md`)
- Describe phrases for the new condition ops, in symbols (`title contains bug`, `host in domain example.com`, `any of links: ...`) and in words (`its host is in the domain example.com`, `for at least one of links, ...`), which the workflow paragraph uses
- `ext.builtin(..., label=, inputs=, outputs=)`: a builtin declares its picker label and typed ports (`BuiltinPortSpec`); `GET /steps/builtins` (viewer) serves the builtin catalogue from the registry, with CLI `culture-rules steps builtins [NAME]` (exit 2 on an older server) and the MCP tools `steps_builtins` / `steps_overview`; `scripts/export-builtins.py` writes the web tests' snapshot

### Changed

- Core's builtin phrases are registered with each builtin in `register_core`; `describe.BUILTIN_WORDS` reads only the registry
- The step editor's Built-in picker reads `GET /steps/builtins` (loaded once, with loading and failed states) instead of a hard-coded table; it pre-fills each builtin's declared ports as before and now offers every registered builtin, the six building blocks among them
- The editor's condition types include `contains`, `host_suffix`, `any`/`all` and the item operand; the Simple and Detailed views, the workflow list's guard and the rules view show them read-only in the words describe says (they are written as JSON)

### Security

- Route roles: a request that matches a core route always gets core's role; a role an extension declares applies only to a request no core route matches (`create_app` collects the core routes as `CoreRoutes`; without an app a declaration can only raise core's role), so `DELETE /rules/discord`, `PUT /actors/discord` or `PUT /variables/discord` can no longer be opened to a lesser role (review #7, Qodo #5)
- `list.filter` drops a URL whose host `urlsplit` and a browser could read differently: a backslash anywhere, userinfo, a `%` or a non-ASCII character in the authority, a non-numeric port, or a host that is not plain ASCII (or bracketed IPv6) (review #1)
- `host_suffix` compares ASCII-lowercased hosts and never matches a non-ASCII host or domain (no `casefold`: `straße.de` is not `strasse.de`) (review #2)
- `json.parse` reads `shape` from the step config only, so run data cannot replace the rules it is checked against (review #3)
- Condition evaluation has a real work bound: a `Budget` of `MAX_EVAL_STEPS` steps per evaluation (one per node, one per list member `in`/`contains` compares), failing closed with `budget_exceeded`; `list.filter` validates `where` once (`prepare`) and shares one budget across its items (review #4, #8, Qodo #4)
- `file.read` and `json.read` read through a descriptor bound to the checked file (`O_NOFOLLOW`, then the open descriptor verified under a root), so a file swapped for a symlink after the check is refused (Qodo #1)
- `time.add` with an amount too large for a float, and a NUL byte in a `file.read`/`json.read` path, fail final (`bad_params` / `path_refused`) instead of escaping as a retryable unknown outcome (review #5, #6)

### Fixed

- `file.read` skips a configured root that does not exist while another exists (Qodo #3); `list.filter` takes `items` from config as documented (Qodo #2); the building blocks' inputs are optional ports and `json.parse.text` is `any` (Qodo #6); the step editor shows the saved builtin while the catalogue loads or fails (Qodo #7); `list.filter` uses the condition module's public `walk_path`/`MISSING`, and the `contains` docstring says list membership matches string members only (review #9, #10); SonarCloud's open issues on the PR

## [0.44.0] - 2026-11-07

### Added

- An extension registry in core (`culture_rules/extensions/`, standard library only): an extension registers its action kinds, action ports, builtin steps, event types, webhook routes, API routes, node listeners and collections; the runner, the action catalogue, the server and the node daemon read it, so a new integration needs no core edit (no-flow-specific-code, Boundary release)
- `GET /actions/kinds` serves the action catalogue from the registry (kinds, params and the editor's hints: label, widget, choices, advanced, args_for, declarable_by_apps, shown_as), with CLI `culture-rules actions kinds [KIND]` and the MCP tools `actions_kinds` / `actions_overview`
- `DELETE /variables/{name}` (admin, dry run by default): writes a tombstone version, keeps the history, audits the delete, and is refused (`variable_in_use`) while an enabled rule references the variable; CLI `culture-rules variables delete NAME [--apply]`, MCP `variables_delete`; a delete and a rule create/update/enable/restore/import are serialized by a per-variable guard document (`variable_guards`, written in both transactions, the referrer check repeated inside the delete's), so no enabled rule can end up referencing a deleted variable, and enabling or restoring a referrer of a deleted variable is refused (`variable_undefined`)

### Changed

- Every app's integration code moved into its own package under `culture_rules/extensions/<app>/` (github incl. the checks settle and its webhook, jira, discord incl. the gateway, email, search, llm, decider, stt, library, repodocs, transcript, newspaper, http, machine); `culture_rules/apps/` and `culture_rules/server/hooks/` are gone, and a test (`tests/test_extension_boundary.py`) fails if a core module imports an app package. Kinds, ports, routes, listeners, event types and catalogue order are unchanged
- The editor's action picker and the Actors tab read the served catalogue instead of hard-coded tables; params the old form did not show (`once_key`, `idempotency_key`, `sender`, `not_after` on email.send) sit behind a "More settings" fold; the Actors tab offers only the kinds an app may declare (plus any it already lists)
- The node runs its listeners (the Discord gateway, the GitHub checks settle) after releasing expired chain holds, still before the poll

### Fixed

- Removed the dead workflow-trust path: `trusted.pinned_digest`, `workflows repoint-actor`'s `workflow_trusted` 409 and `--force` (the CLI refuses the flag; the API still accepts and ignores a `force` field, which clients before 0.44.0 always send), and the editor's "Move anyway" phase. The workflow and actor digests and the github-app pin remain

## [0.43.0] - 2026-11-07

### Removed

- The PR fixer is gone from code (no-flow-specific-code R1). It had been switched off live since 2026-10-19. Removed: its builtins (gate, review, handoff, fixer cooldown and levels, sonar and GitGuardian steps, the PR queue), the action kinds github.push and github.review_reply, its node stages (conflict, reaction and status-board watchers, story stop), the lineage and merge-hint helpers, the reviewer and workflow pins in actors/trusted.py, the docs/rules/pr-fixer bundle, deploy/pr-fixer and docs/operations/pr-fixer.md, and the editor's fixer fixtures
- github.comment no longer keeps a status board: `status` other than absent or false is refused when saved (`action_param_removed`) and at run time (`bad_input`)
- `rearm_settle` (the checks settle's re-arm after a refused push) and the duplicate `run_chain.step_state`
- `install.sh --gate-run-as` (refused by name now), the machine record's `install.gate_run_as` (a stored one loads ignored; saving it is refused) and `rollout upgrade`'s flag for it: its only reader was the fixer's gate, and a sudo prefix relaxed the node unit's NoNewPrivileges. Every node unit keeps `NoNewPrivileges=true`
- An agent actor with a locked instruction is refused (it was the fixer's)

### Changed

- The wheel ships no rule bundle: it carries deploy/release.json (the release manifest) and the node installer only; `rollout seed` and `rollout import` take `--bundle DIR` and exit 1 without one
- Shared helpers moved to generic homes: engine/run_chain.py (upstream, LineageError) and node/actions/github.py (source_rule_refusal)
- A bundle with no `variables.json` seeds nothing and records the seed step, so its import can follow
- A release whose `release.json` lists no new rules or variables skips `rollout seed` and `rollout import`; `rollout plan` says so. The release manifest's version must be a plain version (`0.43.0`, `0.43.0.dev3`) before it reaches a remote command
- A rule decision stored with the removed queue's `dispatch_revoked` still reads as a final skip
- GitHub comment events keep `command`, `mention`, `mention_command` and `comment_id` as generic facts (documented in docs/actors/github.md); only the fixer's variables that matched them are gone
- Kept, because other flows use them: the checks settle, the webhook settle path, run chains, chain holds, concurrency keys and pools, select, and the github-app pin (tests now cover the bridge agent's trust check for a pinned actor)

## [0.42.1] - 2026-11-03

### Fixed

- A Markdown link's text may hold one balanced level of brackets: `[[1]](url)` is a link whose text is `[1]` in `text.validate` and in the newspaper renderer (before, neither found the link). The example cited summary in docs/operations/text-steps.md uses that form

## [0.42.0] - 2026-11-02

### Added

- `culture_rules/model/shape.py`: a generic, declarative shape validator (text, word, lines, int, bool, list, object; strip, lower, limits, pattern, enum, required, default, object `extra` refuse or drop) that names the failing field path
- llm.complete `answer: {shape}` (the reply read as JSON and checked against the step's spec; `answer_not_json`, `answer_invalid`) and `cache` / `cache_name` / `cache_label` for any brief with an answer and a `content_path`
- The builtins `text.number` (items into numbered text by a template), `text.replace_refs` (numbered references swapped for a template filled from the item) and `text.validate` (explicit rules answered as a verdict, `ok` and `reasons`); registered, described and offered in the editor
- `newspaper.render` takes `texts` (every note it adds) and a per-section `summary_ok` verdict
- Docs: text steps guide (docs/operations/text-steps.md), structured answers and the cache (llm.md), the order for a release that moves behaviour into configuration (rollout.md), and the four harness prompt files

### Changed

- llm.complete holds no prompt text: `brief` is required and names one of the bound actor's `params.briefs`; the three code briefs and the default are gone (actors must carry them before the upgrade)
- `newspaper.render` has no summary-shape rule and no built-in notes; a step before it (`text.validate`) checks the summary as configured
- Every `<think>` block is dropped from a reply, not only a leading one
- The committed bundles carry their briefs on the actor and name them in each step; the newspaper bundle checks its summaries with `text.validate` and gives the renderer its texts
- The editor's llm.complete picker offers the chosen actor's brief names, an answer shape and the cache options

### Removed

- `culture_rules/node/actions/recording_answer.py` (the recording answer is an `answer` shape in step config)

## [0.41.0] - 2026-11-02

### Added

- markdown.from_html split_at and the parts output; the editor declares both
- discord.message forum posts: thread_name and tags (by name, tags_missing), long text as replies; the action picker offers both
- llm.complete actor briefs (params.briefs, admin-only, briefs_admin_only) named by a step brief
- llm.complete always streams: `stream: true` with `stream_options.include_usage`, the reply read as server-sent events (a plain JSON reply still parses), and the whole read bounded by the timeout
- Review fixes: a streamed reply may be up to 8 MiB; a stalled stream ends at the timeout; a transient mid-stream error event is retryable; SSE `event:`/`id:`/`retry:` lines are read; a forum reply that gets a 429 waits `retry_after` and is resent (at most 3 times); `get_channel` refuses a non-object reply
- Second review fixes: a forum thread start that times out, gets a 5xx or loses its connection mid-request is an unknown outcome, not retried (only a 429, a refused connection or a failed name lookup stays retryable); a forum that requires a tag fails `bad_params` (naming `tags_missing`) when no tag matched; forum reply waits never pass the step's deadline and are counted by a small budget object; a stream chunk with `"error": null` is not an error; a bare "unavailable" (a model or a feature) in a stream error is no longer transient; the harness prompt files say the `''` lead part comes only when content precedes the first heading of that rank
- Docs: Forum posts (discord.md), Actor briefs (llm.md), the forum flow as configuration (newspaper.md), and the four harness prompt files

## [0.40.1] - 2026-11-01

### Added

- Delivery summaries for the green PR merge prompt (docs/deliveries/2026-10-31-green-pr-merge-prompt.md) and the Govee lamp actor and wake-up (docs/deliveries/2026-10-30-govee-lamp-actor-and-wake-up.md), with their devague delivery records: obligations, test and live evidence, and behavioral deltas

### Changed

- The green-PR merge frame records who can set up a merge (c26, c27) and closes risks r1 and r2 from the two live merges

## [0.40.0] - 2026-10-31

### Added

- One-time button codes (green PR merge prompt deviation d3): a discord.message button with a value and code: true gets a random code, stored with the value in discord_buttons and discord_button_codes (30-day TTL) and copied by the gateway onto the click as data.code; discord_buttons.use_code checks and uses it up by compare-and-set
- The editor offers "gets a one-time code" on a valued button

### Changed

- github.merge is fenced by the operator click plus the clicked button's unused code, bound to the repo, number and sha it merges (code_not_found, code_mismatch, code_used), instead of workflow digest pins: the merge and merge_prompt trust roles are removed, so both workflows are configuration and editing them needs no release
- posted_by on a stored button is a record only; nothing trusts it
- A github.merge that merged nothing (secret, pr_not_open, head_moved, a merge GitHub refused) hands the button's code back, so the button can be clicked again; an unknown outcome keeps it used. A store failure in the fence is store_unavailable (retryable). Codes compare type-strictly (a stored true is not PR 1)
- Upgrading: buttons posted before 0.40.0 have no code and fail code_not_found; add code: true to the live prompt's button during the rollout

### Removed

- The workflow_not_trusted and prompt_not_trusted refusals of github.merge, and the trust roles ROLE_MERGE and ROLE_MERGE_PROMPT

## [0.39.1] - 2026-10-31

### Added

- The green PR merge prompt is pinned: the live merge_prompt and merge workflows' v2 digests are in TRUSTED_WORKFLOWS_V2 (roles merge_prompt and merge), so github.merge merges on the operator's click

### Fixed

- docs/operations/green-pr-merge.md step 1: the settled event carries no title, link or author, so merge_prompt reads the PR with github.pr before it posts (the workflow the end-to-end test builds)

## [0.39.0] - 2026-10-31

### Added

- Green PR merge prompt (spec docs/specs/2026-10-31-green-pr-merge-prompt.md, plan docs/plans/2026-10-31-green-pr-merge-prompt.md): the action kind `github.merge` (squash at a required `sha`, optional `delete_branch`, a once claim so an unknown outcome is never re-sent) and the read-only `github.pr`; `discord.message` `buttons`, the event `discord.button.clicked` (answered within 3 s) and its `custom_id` trigger filter (a value ending in `:` is a prefix; any other picks the id itself or the id followed by `:`, so `merge` never picks `merge-later:<token>`), and `discord.reply` answering a click privately; the editor pickers know them. Guide docs/operations/green-pr-merge.md and the actor guides. Release step: the `merge` trust role (`actors/trusted.py`) ships with no digest, so `github.merge` refuses every run until a release pins the live merge workflow (id `merge`) v2 digest. The prompt and merge rules are configured live, never committed
- The merge fence also pins where the button came from (deviation d2): `discord_buttons` records `posted_by` (the run and workflow whose `discord.message` posted each valued button), the click event carries it as `data.posted_by` (never from the click), and `github.merge` refuses `prompt_not_trusted` unless the stored click's posting run pinned a workflow trusted in the new `merge_prompt` role (shipped empty, like `merge`; going live pins two digests), and refuses `actor_not_app` for an actor whose `kind` is not `app`
- A `discord.message` button may carry a `value` (a JSON object, at most 4096 bytes; deviation d1): it is posted as `<custom_id>:<token>`, its value is stored in `discord_buttons` before the post (30-day TTL, deleted again when Discord refuses the post, kept when the post may have landed) and the gateway attaches it to the click as `data.value`, so the click workflow reads `trigger.data.value.*` and no `custom_id` is parsed; the action also returns the posted `custom_ids`, and the editor has a Value field per button

### Changed

- `github.merge` is the one merge kind, fenced by an operator click and a trusted merge role; it replaces the earlier wording that no merge kind exists and merging stays a human gate (the gate is now the click)

## [0.38.2] - 2026-10-31

### Added

- The Govee lamp as a runner actor, configuration only (spec docs/specs/2026-10-30-govee-lamp-actor-and-wake-up.md, plan docs/plans/2026-10-30-govee-lamp-actor-and-wake-up.md, guide docs/operations/govee-lamp.md): govee-cli owns the definition (govee rules actor), govee serve runs as a user unit, the runner saves a client token, and a workflow step calls a lamp command through machine.command. No culture-rules code changes; the actor and the flows that use it (a daily wake-up and its lamp-off) are configured live, never committed. Frame, plan and delivery records (deviations d1-d4, evidence e1-e13) under .devague/

## [0.38.1] - 2026-10-31

### Fixed

- A copy never sends `project`: only the owner clone's `culture.yaml` describes the project, so it no longer flips between clones.
- repodocs.sync: two full clones of one origin (e.g. ~/git/lobes-cli and ~/git/model-gear) no longer flip the library's one working draft per path between them every cycle. A pre-pass groups repos by origin (host lowercased, scp and https forms equal, .git, trailing / and path case ignored); the clone whose directory name is the origin's repo name (case-insensitive, - and _ equal; else the first by name) owns the drafts, and every other clone keeps the origin identity but sends only default-branch versions, spec links and committed tombstones, never a working draft or working tombstone. Each copy is logged once per run by name.
- repodocs.sync migration: drafts a copy pushed before are handed to its owner, which re-sends its own draft of each path once (replacing the copy's bytes) or sends a working tombstone when it has no such file, so copy-only drafts leave the project without manual cleanup. docs/operations/repodocs.md and the module docstring describe the rule.

## [0.38.0] - 2026-10-31

### Added

- repodocs.sync (#124): a new action kind that pushes every top-level repo's devague record (docs/specs, docs/plans, docs/deliveries, docs/design and .devague, gitignored files included) under its service actor's repos_root into culture-library's POST /api/repodocs. It sends each changed default-branch version at the head sha, the working draft when the disk differs, tombstones for vanished files (404 is done), project from culture.yaml and spec_links (Spec: trailers, else the delivering first-parent commit, followed through renames). A state file keeps unchanged cycles silent; max_seconds and max_files stop a run early and the next resumes. It outputs counts only.
- The bundle docs/rules/repodocs: the culture-library-repodocs service actor (grant LIBRARY_REPODOCS_PUSH_API_KEY), a one-step workflow and a schedule rule every 15 minutes on spark with a concurrency key so runs never overlap. It ships disabled.
- docs/operations/repodocs.md: what it pushes, the cycle length, setup (key, grant, import, enable) and verification with culture-library's scripts/verify-mirror.py.
- The editor offers repodocs.sync in the action picker, with enabled service actors that have a repos_root.

### Fixed

- repodocs.sync review round (PR #127): without refs/remotes/origin/HEAD the default branch is origin/main, origin/master, the local main or the local master before the checked-out branch, so a feature branch is no longer pushed as the default-branch head (docs/operations/repodocs.md updated)
- repodocs.sync: an origin that is a local path (/, ./, ../, ~) or a file: URL is identified as `<host>:<abs path>`, like a repo with no origin, instead of being sent and refused 400 on every push
- repodocs.sync: culture.yaml block lists at the key's own indentation (`domains:` then `- library`) are read instead of erasing the project's domains; connected `org/repo` entries are sent as `https://github.com/org/repo` and bare single names are dropped with a warning
- repodocs.sync: a committed file deleted on the default branch but left on disk is tombstoned at the head sha; a draft follows only when the bytes on disk differ from the last committed version
- repodocs.sync: a changed file is read once and the hashed bytes are sent; a file over 16 MiB on disk is cached as oversize (one error until it changes); a run stopped early merges its stat cache instead of dropping the rest
- repodocs.sync: a push answer with spec_links_applied: false leaves the links hash unrecorded (the head is still recorded, as the library would ignore the same head again); an answer without the field behaves as before

## [0.37.0] - 2026-10-29

### Added

- State between runs: generic named key sets (spec docs/specs/2026-10-28-state-between-runs.md, guide docs/operations/keysets.md). The builtins keyset.filter (drop items whose normalised key a set holds within a window) and keyset.add (remember items keys, insert-if-absent, max_keys cap; items_field reads a loop's output objects, deviation d2; a keyless item that looks like a loop output object fails with a hint, plain keyless items are counted, deviation d4), with set name, key field, normalisation and window as step config; one document per key under a TTL index; admin verbs keysets list|show|clear on the API, CLI and MCP (reads admin-only, clear dry-runs unless --apply, and an applied clear writes one audit entry in the same transaction, deviation d1)

## [0.36.1] - 2026-10-28

### Changed

- Delivery summary for newspaper-sources-manifest (#97): all 7 tasks delivered, with evidence e1-e18, deltas b1-b3 and lapses l1-l2 approved. The first scheduled daily run PUT item 98's manifest (200), and culture-library's eval gave unmatched 0 on items 81, 98 and 73. One clause stays open: o11's re-run case has no test yet (#117), so c5 is medium

## [0.36.0] - 2026-10-27

### Added

- Three generic capabilities for a sources manifest (#97), none of which names an app, a flow or a route in code:
  - `http.call` resolves a header value of the form `<word> grant:<NAME>` (for example `Bearer grant:TOKEN`): exactly one word, one space, one reference; the word is kept, the resolved value is registered with the redactor, and any other value holding `grant:` is sent unchanged
  - `http.call` takes a step param `save_to`, an absolute directory equal to one of the actor policy's `params.http.save_roots` (optional `save_max_bytes`, default 50 MiB): the body is streamed to `<root>/<sha256>.<ext>`, the extension from the response Content-Type (epub, pdf, md, json, txt), and the outputs are `status`, `path`, `sha256`, `size` and `content_type`, never the body. A symlink already at the target name is refused `path_refused` after the body is read, never written through (deviation d1)
  - the builtin `document.sections` splits an EPUB, an HTML page or a Markdown document at a configured heading (`split_on`) and outputs each section's heading, `http(s)` links and an excerpt shaped by `paragraphs` and `max_chars`, with `require_links` and `fields` (output names) in config; inputs `content_base64`, `html`, `markdown` or `content_path` + `content_root`; outputs `sections`, `count`, `found`
- A `for_each` loop's `outcomes` output port (#97 t7, deviation d4, generic engine): a loop that declares it outputs one entry per item, in order, `{index, item, status, errors}`; `status` is `succeeded` when every body step succeeded and `skipped` when any was skipped, `errors` maps each skipped body step that kept an error (a failure `on_error: "skip"` tolerated, the `input_missing` skips behind it) to its message, and a failed body step still fails the loop. `config.collect` (`{name: "<body step>.<output>"}`) copies a body step's scalar output into each entry (`null` for a list, an object, or no output); on a `for_each` loop, validation refuses it without an `outcomes` port, as a malformed path, on an unknown body step or an undeclared output, or under a reserved entry name, and refuses an `outcomes` port that is not an array (other steps' `collect` keys are theirs and not checked). `item` is copied as given, so loop over small items (ids, not documents); the outcomes are kept once, in the loop's outputs. Loops without the port, and `retry_until` loops, are unchanged
- The editor offers `document.sections` with its ports, `save_to` on the `http.call` action, and `save_roots` and `save_max_bytes` in the actor's HTTP policy form, which also accepts a `<word> grant:<NAME>` header reference
- Docs: `docs/actors/http.md` (the `params.http` policy, header references, `save_to`) and `docs/operations/sources-manifest.md` (the newspaper manifest as a configuration example; nothing in the committed bundle changes)

## [0.35.3] - 2026-10-27

### Changed

- The endpoint-actor ports share one copy of their helpers (#87): `node/actions/_endpoint.py` holds the no-proxy, no-redirect POST, the `base_url` check, the `not_after` parse and gate, the attempt-deadline arithmetic, the refusal exception and the `model_taken` rule, imported by `llm.complete`, `audio.transcribe` and `decider.assess`; each keeps its own failure codes, and no behaviour changes
- `newspaper.render` and `transcript.render` share one deterministic EPUB writer (#87, `node/actions/_epub.py`: escaping, container, package document, nav, NCX and the zip), and `transcript.render`'s root checks reuse `transcript_file`'s absolute-path and resolve steps; both books keep their exact bytes: every zip member (name, compression, time, permissions and content) is pinned by `tests/node/test_epub_bytes_pinned.py`, and the shared `opf()` now escapes every value it writes (no change for today's fixed values)
- `transcript.render` takes a fenced model answer apart by string slicing instead of a backtracking regular expression (SonarCloud S8786), with the same results, pinned case by case in `tests/node/test_transcript_unfence.py`

## [0.35.2] - 2026-10-27

### Changed

- Delivery summary for discord-surfaces: t11 is delivered (JetsonBot Experiments is the operator private server; e80 supersedes e67), the run is complete, c24 is high; c8 waits on jetson-ai-lab-cli#26

## [0.35.1] - 2026-10-27

### Changed

- Delivery summary for discord-surfaces now covers the whole plan (t1-t20): Releases 2-3 (#102, #103) and the t20 follow-ups (#104-#107); records o19-o32, e38-e62, b7-b12, l15

## [0.35.0] - 2026-10-27

### Added

- `discord.react` takes `remove` (a list of emoji): the bot takes back its own earlier reactions after adding `emoji`, so a flow can show progress on a message (⏳, then ⌛, then ✅) with one mark at a time; `emoji` or `remove` may be given alone. The REST client gains `remove_reaction`, and the editor offers the Remove field

### Changed

- `discord.react`: the emoji a step adds is never taken back by the same step; a take-back Discord refuses (4xx) is listed in `not_removed` instead of failing the step; `reacted` says whether a reaction was added; a blank or non-string `emoji` is refused up front, and `remove` items are trimmed like `emoji`
- An `any_of` check treats an empty list as unset (`remove: []` no longer satisfies emoji-or-remove), as the editor does
- Action words join a list param ("removing ⌛ and ⏳"); `add_reaction` and `remove_reaction` share one request helper
- The discord-library template's concurrency key carries a flow and bot prefix (`discord-message:discord-bot:…`): keys are global and coalesce
- `docs/actors/discord.md`: place `attachment.fetch` and the pushes that read its files on the node holding the attachments root (a step with no placement may run elsewhere and fail `path_refused`)

## [0.34.0] - 2026-10-27

### Added

- Discord application commands are actor configuration (d12): a Discord app actor's `params.commands` lists its slash and message commands (options of kind string or message, an optional `not_here` answer), validated on save; the gateway builds and syncs exactly those, and a command removed from the list disappears from Discord. A rule picks its command with the trigger filter `command` (on `discord.command.invoked`)

### Changed

- Upgrading: a bot that has commands registered and no `params.commands` loses them on its first 0.34.0 connect; set `params.commands` before upgrading (an older node ignores the key)
- No command is built in any more: `/save` and Save to library are an example in `docs/rules/discord-library/README.md`. The default answer for a command no rule takes is "This command is not set up here.", and a failed write answers "Could not take this right now"

## [0.33.0] - 2026-10-27

### Added

- `connection.command_guild_id` on a Discord app actor (one id or a list, within `guild_id`): `/save` and Save to library are registered and answered only in those servers; an invocation from another server is answered "not set up here" and records no event. Unset, every server of `guild_id` (as before). The editor has a Command guild ids field, checked for ids among the guild ids
- A server taken out of the command servers has its commands removed (synced empty, its sync record dropped), and an edit that moves the commands reconnects the bot at once

### Changed

- The dev dependency group includes `discord.py`, so the command-tree tests run locally and in CI (they were skipped)

## [0.32.1] - 2026-10-27

### Fixed

- The pinned opener behind `http.call` and `attachment.fetch` names itself with the User-Agent `culture-rules` (a request's own User-Agent header still wins): Discord's CDN answers 403 to Python's default `Python-urllib`, so every live attachment was skipped as `http_status` (found on 0.32.0 with a Markdown upload)
- An `attachment.fetch` item skipped as `http_status` now carries the answer's `status` (403, 404, ...)

## [0.32.0] - 2026-10-26

### Added

- Discord surfaces Release 3 (t16-t19): /save (an optional message link or id) and the message command Save to library, registered per guild for an actor declaring discord.command.invoked with connection.application_id, re-synced only when the definitions change; interactions are acknowledged privately before the event is written, and a command in a channel no rule selects is answered at once
- The interaction token never enters the event: it is kept 15 minutes in discord_interactions, keyed by the event id; the action kind discord.reply replaces the deferred response privately with it (interaction_expired after that)
- The action kind discord.sweep: a channel's messages since a stored cursor per flow and channel, oldest first and bounded per run; bot messages skipped unless include_bots; a first run starts now unless backfill
- The generic builtin cursor.advance: moves a stored cursor by compare-and-set after a run's saves, never backwards and never past another run's move (cursor_moved)
- A builtin code step's config.with (deviation d8): references such as inputs.item.content resolved onto its inputs like an action step's params, so a loop body can render each swept message
- Editor: discord.reply and discord.sweep (with the channel picker), the cursor.advance builtin, and the Discord connection's application id
- tests/rules/test_discord_command_and_sweep_flows.py: /save files the message and answers Saved privately; a sweep starts now, saves what came since (bots skipped) and nothing twice
- attachment.fetch also saves Markdown attachments (text/markdown, or a .md name with no type), as format md (deviation d10)

### Changed

- docs/actors/discord.md describes commands, the private reply, the sweep and config.with; nothing in the Discord plan is planned any more

## [0.31.0] - 2026-10-26

### Added

- Discord surfaces Release 2 (t12-t15): the event discord.reaction.added (raw, so uncached messages count; the emoji, the reactor and user_roles; delivery id actor:message:user:emoji), and an actor declaring only reactions listens
- user_roles on Discord message events, so the roles trigger filter matches
- The emoji trigger filter on discord.* triggers: a unicode emoji, a custom name:id (the id decides), an id or a name, or a list
- The action kind discord.react: the bot's reaction (unicode or custom name:id) on a message, with 429 handling
- The builtin attachment.fetch: pdf and epub attachments over https from Discord's CDN through http.call's vetted pinned opener (no redirects, no private addresses, at most 50 MiB), streamed to `<output_root>/<sha256>.<format>` with a retention_days cleanup; images and other types are skipped (unsupported_format)
- library.push reads a file by content_path + content_root (one of content_base64 or content_path; symlinks refused), so file bytes never enter run state (deviation d7: a run is one MongoDB document, capped at 16 MiB)
- Editor: discord.react with the server and channel picker, the Emoji field on reaction triggers, the attachment.fetch builtin's ports, and library.push's content_path source
- tests/rules/test_discord_reaction_flow.py: a reaction saves the message and each pdf/epub attachment, then reacts, end to end on fakes

### Changed

- docs/actors/discord.md and docs/actors/library.md describe reactions, the emoji filter and saving attachments; Release 3 (commands, reply, sweep) stays planned
- library.push reads a content_path only under a root its library actor lists in the new `content_roots` (none listed: refused), resolving symlinks in the root so the attachment.fetch chain works under a symlinked root
- attachment.fetch writes only under the node's attachments directory (`CULTURE_RULES_ATTACHMENTS_ROOT`, default `culture-rules/attachments` in the node user's XDG data home; output_root optional and under it), and allowed_hosts takes hostnames only, every resolved address vetted
- The gateway drops event types an actor does not declare before writing anything, selects channels per event type (a reaction rule no longer widens which messages are stored), and requests the privileged message content intent only for actors that listen for messages
- One emoji grammar (`emoji_ok`, matched whole) for the filter and discord.react; U+FE0F ignored when matching; emoji only on discord.reaction.added triggers (the editor drops it on a type change); discord.react looks a channel's server up once

## [0.30.2] - 2026-10-26

### Added

- Delivery summary for discord-surfaces Release 1 (docs/deliveries/2026-10-25-discord-surfaces.md): t1-t10 delivered, t11 and t20 partial, Releases 2-3 awaiting go/no-go; validate-delivery records o1-o18 and e1-e37, approved (o17 c28 and o18 c39 approved as unchecked, with no evidence)
- Lapse l5 (approved): evidence e33 cited a test that does not assert the missing visibility

### Fixed

- The package description named a Rules tab; the editor has four tabs (Workflows, Actors, Variables, Statistics) and no Rules tab

## [0.30.1] - 2026-10-26

### Added

- Validation refuses anything but a plain actor id in `params.actor` (`action_actor_not_literal`) on an action step, a rule's action and its `on_failure`: the node picks the actor from the value as written, so `inputs.actor` or `trigger.data.actor` could never resolve and failed `actor_unavailable` at run time. It is a save-time check: a document stored earlier still loads and runs; the editor shows it with a Pick an actor fix.
- tests/rules/test_discord_library_bundle.py: the discord-library bundle as data and end to end on doubles of Discord's REST API and culture-library (a message becomes one private `discord-message` item; the same message again reports `created: false`).

### Changed

- The discord-library bundle reads as `discord-bot` by id, runs only on discord-bot's events (condition `data.actor`) and pushes kind `discord-message` (culture-library 0.17.0, culture-library#19); its unused `actor` input is gone.
- docs/actors/library.md, docs/actors/discord.md and the bundle README name kind `discord-message` and the literal actor; the discord-surfaces plan records carry delta b1, deviation d6 and lapses l1-l4.

## [0.30.0] - 2026-10-25

### Added

- builtin run.read: a step's outputs from an earlier run, so a rule that continues from another workflow can build on everything it produced; with no run_id it reads the run that started this one, verified from the store (lineage.upstream), and with a run_id (by hand) a run that succeeded
- builtin markdown.from_html: generic HTML (headings, paragraphs, lists, links, bold, italic) as Markdown, whole and in chunks of at most max_chars; links as [label](<url>) so chat apps embed no preview, Markdown characters in the text escaped, config drop_classes, italic_classes and item_paragraphs; both builtins are offered in the step panel's Built-in select
- docs/operations/newspaper.md step 7: posting each issue to Discord as configuration only (a continuation rule on rules.run.succeeded with run.read, markdown.from_html and a discord.message for_each)

## [0.29.0] - 2026-10-25

### Added

- Discord surfaces, Release 1 (spec docs/specs/2026-10-25-discord-surfaces.md): any number of Discord bots, each its own app actor
- connection.guild_id takes one id or a list (unset = every guild) in the gateway, the targets API, the REST client and the Actors form
- discord.* trigger filters: include_bots (default off), channels (ids, a bare id, or all), users (ids or names) and roles; users OR roles; type-checked on save and spelled out in the rule sentence
- action kind discord.read: one message in full (text untruncated, author, url, attachments) with the actor's own token, within its allow-list
- builtin markdown.render: fields as one deterministic Markdown page plus content_base64 for library.push; offered in the step panel's Built-in select
- DiscordClient.get_message and history (oldest-first, page-capped) and a bounded 429 retry on every GET
- Discord events expire after 30 days (CULTURE_RULES_DISCORD_EVENT_RETENTION_DAYS) through a TTL index; other events never expire
- the disabled bundle docs/rules/discord-library and the guide's several-bots, filters and rollout-order sections

### Changed

- the Discord gateway's delivery id is actor-scoped, so two bots seeing one message record two events
- the gateway stores a message only when an enabled discord.* rule selects its channel; a Discord actor with no such rule records nothing

## [0.28.1] - 2026-10-25

### Changed

- Delivery summary for gwen-reads-the-library: t9 (live configuration) done and validated by hand-started runs; records d4 (withdrawn by d5) and evidence e17-e21

## [0.28.0] - 2026-10-25

### Added

- Builtins `json.read` (named fields from a JSON file under a root) and `checklist.merge`, `checklist.set`, `checklist.render`, `checklist.bind` (a stored to-do list per key: ids kept across re-extraction and never reused, a flip applied only when its `at` is newer, unknown ids ignored, Markdown with a revision and the bound library item, stale-push detection)
- `llm.complete` brief `recording` ({summary, word, facts, action_items}) and `cache: true`, which keeps the first valid answer beside the content file
- `transcript.render` `format: md`: the title, summary, key facts and the transcript as Markdown, right to left for Hebrew, derived text HTML-escaped
- `library.push` `format` (the actor lists its `formats`; md, txt, json, epub, pdf) and replace by `item_id` through the actor's `replace_path` and `replace_method`; the reply may wrap the item (`{item: {id}}`) or be the item itself, as culture-library's `PUT /api/library/{id}/file` answers (culture-library#10)
- docs/operations/library-items.md: the pieces, the rules that keep a to-do list correct, and a worked configuration
- The spec, plan and split for gwen-reads-the-library (docs/specs, docs/plans)

### Changed

- `audio.transcribe` hashes the audio itself when no `audio_sha256` is given, and a missing file fails `audio_missing` (final)
- docs/actors/llm.md describes all three briefs, content_path and the cache; docs/actors/library.md describes formats and replace

### Fixed

- From the review of #93:
  - `transcript.render` reads a recording answer whose `summary` is a list of lines, as `llm.complete` outputs it, fresh or cached;
  - a cache hit reports empty `usage`, so it no longer counts toward the token budget;
  - the cache hashes the content file in chunks;
  - `checklist.set` refuses an `at` outside 1970–9999, which could not render;
  - `checklist.bind` stores a decimal string `item_id` as the int `library.push` takes;
  - a store giving up under contention is a retryable `checklist_contended`;
  - the byte-level atomic write is shared from `transcript_file`

## [0.27.0] - 2026-10-24

### Added

- library.push reads its library from the actor (culture-rules#86, d8): `upload_path`, the `kinds` and `visibilities` it accepts, and an optional `queue_path` (`{device_id}` as one segment; unset, the push only uploads and needs no device id)
- library.push takes `visibility`, checked against the actor's `visibilities`
- The editor's action picker offers the kinds and visibilities the chosen library actor lists

### Changed

- Migration: 0.27.0 refuses the old shapes before any request. An existing library actor
  needs `upload_path` and `kinds` added (plus `queue_path`, e.g.
  `/api/devices/{device_id}/queue`, to keep queueing on a device), and every stored
  `library.push` step needs a `kind` from that list (`docs/actors/library.md`)
- library.push's `kind` is required and must be one of the actor's `kinds`: there is no built-in kind list and no default `article`
- The newspaper and transcripts bundles point the library actor at culture-library (127.0.0.1:8796, grant LIBRARY_PUSH_API_KEY, no device queue): the newspaper is pushed as kind `newspaper`, visibility `public`; transcripts as kind `transcript`, visibility `private`
- docs/actors/library.md, the newspaper and transcripts-on-the-reader operations docs and the harness prompt files describe the library as configuration

### Fixed

- The action picker's param selects no longer share an element id with the "What happens" select (a param named `kind` collided with it)
- The editor drops a `device_id`, `kind` or `visibility` the newly chosen library actor does not use or list, so a hidden value can no longer stay saved (#91 review)
- `library.push` ignores `device_id` when the actor has no `queue_path`, so a leftover value never blocks an upload-only push (#91 review)
- `workflows describe` names a push's kind and visibility (`kind newspaper (public)`) (#91 review)
- The culture-rules library key is minted `--private`, so re-pushing an item another key uploaded (the 33 migrated transcripts) returns that item instead of 409 (#91 review)

## [0.26.1] - 2026-10-24

### Fixed

- The model rule holds a decider by model and domain (`clef@general`), so one decider actor per domain is allowed, as docs/actors/decider.md says; a second for the same domain is still refused model_taken
- decider.assess: a reply nested deeper than json can parse fails decider_bad_response (or keeps its status mapping) instead of raising
- decider.assess reuses llm.complete's base-URL check, opener and refusal type instead of copies (SonarCloud's duplication gate on the rebased PR)
- Carries the 0.25.0 review fixes (the summary-only book cache, the title's local time, one transcript file cap, the editor picker and either fixes); 0.26.0 went live before them

## [0.26.0] - 2026-10-24

### Added

- The decider step: action kind decider.assess asks the mesh decider (POST /v1/systemone on the lobes gateway) for probabilities over a step's choice, noul and score questions; outputs answers (unchanged), picks (the top pick per question), host, domain and usage for a later step's when (docs/actors/decider.md)
- The bundle docs/rules/decider: the decider agent actor (lobes gateway on spark, domain general, model clef); decider.assess is an endpoint kind
- The editor's action picker offers Ask the decider with agent actors that have a base_url

## [0.25.0] - 2026-10-24

### Added

- Transcripts on the reader: every finished Pocket transcription becomes one EPUB on the Xteink reader, titled `<YYYY-MM-DD> <HHMM> <word>`, a 1-2 line summary in the recording language then the transcript, right to left for Hebrew (workflow transcript-to-reader, rule pocket-to-reader, ships disabled; docs/operations/transcripts-on-the-reader.md)
- Action kind transcript.render: one deterministic EPUB from a schema-1 transcript under a given root
- llm.complete: brief transcript (a second locked brief) and content_path + content_root + content_max_chars (reads the transcript itself; its text never enters run state)
- library.push: optional kind (book, article, transcript)
- The action catalog: any_of param groups (llm.complete needs content or content_path)

### Changed

- The editor fold (Python and TS) reads an OR of one predecessor per branch as a continuation from either workflow
- transcribe-file and transcribe-file-he take an optional recorded_at and pass audio_path, output_dir and recorded_at through; both pocket-transcribe rules map recording_at

### Fixed

- transcript.render keeps only a book whose summary was used; a summaryless book (summary step failed or skipped) is not stored and a stored one is ignored, so a later run makes the summarised book
- The book title carries the local time: `<YYYY-MM-DD> <HHMM> <word>`, so two recordings of one day with one word no longer share a title
- One transcript file cap (32 MiB) for llm.complete's excerpt and transcript.render
- Editor: the action picker knows llm.complete's content_path, content_root, content_max_chars, brief and not_after (content or content_path), transcript.render and library.push kind
- Editor: an either continuation's onward sentence says no condition when every branch is its predecessor alone, as the API paragraph does; the chain view draws an edge from each of its predecessors

## [0.24.2] - 2026-10-23

### Changed

- Deviation d3 (two STT lanes: stt-en whisper for every recording, stt-he zipformer beside it) approved by the operator on the file-in-transcription plan

### Fixed

- The web test "deleting the last workflow lands on the empty state" re-queries the empty-state heading on each attempt, since the reload can mount it twice (it flaked under coverage)

## [0.24.1] - 2026-10-23

### Added

- StoragePort contract tests: a feed end moves past other collections writes and covers every change it returned (memory and MongoDB); consumer, reporter and SSE cursor tests

### Fixed

- Change-feed cursors on quiet collections never moved: MongoStore.changes() reopened a change stream from the last event on every poll, so each node made mongod rescan the oplog since then (rule_decisions: 10.8 days) and pinned a core per node on spark. changes() now returns a ChangeFeed with `end`, the feed position it read up to (MongoDB: the stream post-batch resume token). The chain and trigger consumers save it through settle_cursor once a batch is handled: a cursor saved anyway goes to `end`; a quiet move is saved at most every 5 minutes (monotonic QuietCursor) and only if the stored cursor is unchanged, so a cursor shared by several nodes never moves back
- The run reporter and the editor change stream (SSE) keep their in-memory cursors at the feed end too, so a quiet collection is not re-read on every cycle or poll

## [0.24.0] - 2026-10-23

### Added

- A Hebrew STT lane in docs/rules/pocket-transcribe: actor stt-he (ivrit-ai/zipformer2-66m-streaming-he on thor through a loopback tunnel on spark, no key, pool stt-thor), workflow transcribe-file-he and rule pocket-transcribe-he, which skips only recordings marked en (d3, proposed)
- Flow tests: an unlabelled recording runs both lanes into two files, en runs whisper only, an event with no language field still runs the Hebrew lane, a Hebrew-lane failure leaves the whisper lane succeeded

### Changed

- The whisper actor is now stt-en (was whisper-he) and serves every language; concurrency keys are stt-en:/stt-he:<audio_sha256>
- docs/operations/pocket-transcribe.md and docs/actors/stt.md describe the two lanes, the thor tunnel and the backfill of existing recordings

## [0.23.3] - 2026-10-23

### Added

- docs/deliveries/2026-10-22-file-in-transcription.md: the file-in transcription delivery summary (all eight tasks delivered; claims backed by e2–e22)
- A Benchmark section in docs/operations/pocket-transcribe.md: the operator's 56 min reference recording for comparing STT models, with counts only
- The Benchmark section's first comparison: `ivrit-ai/zipformer2-66m-streaming-he` on thor's CPU, which the operator read as far better than the whisper benchmark

### Changed

- c27 now passes: after lobes-cli#330, the live re-run on spark was read by the operator as usable (e2 supersedes e1). Evidence e2–e22 and delta b1 (data.error_reason, from d2) recorded and approved

## [0.23.2] - 2026-10-23

### Changed

- Operator adjudication recorded 2026-10-23: model-actors evidence e1-e20 and lapse l2 approved (the delivery summary updated to match); file-in-transcription lapses l1-l3, obligation o21 and its failing evidence approved (c27 waits on lobes-cli#329 for a re-run)

## [0.23.1] - 2026-10-23

### Added

- Model actors closeout: delivery summary docs/deliveries/2026-10-19-model-actors-in-the-cli-and-mcp.md, evidence e1-e20 for obligations o1-o20 (proposed), deviations d7 (cortex-spark2 lane only) and d8 (the summarise notes update), and the live step log .devague/evidence-log-model-actors.md; the 2026-10-23 05:00 newspaper issue had 4 of 4 summaries on cortex-spark2
- File-in transcription t8 record: obligation o21 for c27 and its evidence (fail: the pipeline is proven on a real 56-minute recording, the Hebrew quality is not; lobes-cli#329)

### Fixed

- docs/operations/pocket-transcribe.md: the actor-update recipe now says to drop updated_at, which actors update refuses (422)

## [0.23.0] - 2026-10-23

### Added

- `audio.transcribe` action kind (#73 part A): sends a given audio file to an agent actor's OpenAI-compatible `/v1/audio/transcriptions` (the lobes gateway); reads only under the actor's `audio_root` and writes only under `output_root` (`path_refused`, symlinks included); checks the file against `audio_sha256` (`audio_mismatch`)
- Long audio is cut by ffmpeg on the actor's machine into windows of at most 480 s at silences (the lobes caps are 600 s and 16 MiB; a 16 kHz mono WAV reaches 16 MiB at about 524 s), with timestamps offset per window; each window's reply is kept so a retry resumes
- The result file `<output_dir>/<audio_sha256>/transcript.<model-slug>.json` (schema 1, written atomically, `window_count` and `empty_window_count`); scalar outputs only; the same audio and model again is a no-op; error codes `stt_unavailable` (retryable), `stt_rejected`, `audio_undecodable`, `ffmpeg_missing`, `path_refused`, `audio_mismatch`, `invalid_request`, `stt_bad_response`
- The bundle `docs/rules/pocket-transcribe` (workflow `transcribe-file`, actor example `whisper-he`, rule fired by `pocketsync.recording.landed`, ships disabled), `docs/actors/stt.md` and `docs/operations/pocket-transcribe.md`
- The editor's action picker offers Transcribe an audio file with agent actors that have a `base_url`

### Changed

- Run events (`rules.run.*`) carry `data.error_reason`, the failing action's own code read from the start of `error_message` (`stt_unavailable` from `stt_unavailable: server answered 503`); `error_code` is unchanged (`actor_failed` for a port failure)
- STT actors count as endpoint actors (`ENDPOINT_KINDS` in `actors/model_rule.py`) for `model_taken` and `workflows repoint-actor`

## [0.22.0] - 2026-10-19

### Added

- Model actors (spec `docs/specs/2026-10-19-model-actors-in-the-cli-and-mcp.md`, setup `docs/operations/model-actors.md`): `culture-rules actors enrol-models --gateway MACHINE --match GLOB [--pool MODEL=POOL] [--api-key grant:NAME] [--apply]` (`POST /actors/enrol-models`, admin, dry-run by default) plans and writes one endpoint actor per matched model; `actors references ID` (`GET /actors/{id}/references`) lists the workflows and rules that name an actor, by action or placement; `workflows repoint-actor WF --from A --to B` (`POST /workflows/{id}/repoint-actor`, a trusted workflow needs `--force`). All are MCP tools; an older server answers exit 2 'server too old'
- `actors disable ID --force` and `actors delete ID --force` (`?force=true`): without it, `POST /actors/{id}/disable` and `DELETE /actors/{id}` are refused with 409 `actor_in_use` while an enabled workflow or rule names the actor
- The shared variable `model_gateways`, a list of `machine=URL` strings, is the allowlist of gateways `enrol-models` may call; the `--api-key` grant is resolved only after the allowlist check and the bearer goes to the listed URL only
- The model rule: one enabled endpoint actor (an `agent` actor with `params.base_url`) per model (`params.model`, else the actor's `model`); create, update, enable, restore and import refuse a second one with 409 `model_taken` naming the holder (an import is checked with its bundle laid over the store). At run time `llm.complete` lets the holder with the lowest id serve and refuses the others, so two actors already sharing a model never stop it. Mesh agents without `base_url` are outside the rule
- `workflows repoint-actor` refuses a target that cannot run the steps with 409 `target_kind_mismatch`: it must be the same kind as the old actor (an `app` on the same surface) and an endpoint actor when the old one is or a step is `llm.complete`; the Actors page's Move offers only such targets
- Actors page: Add models (admin), Used by with Move (editor), and Disable showing the in-use refusal with Disable anyway; hidden on a server older than 0.22.0
- `docs/operations/model-actors.md`: the verbs, `model_gateways`, the model rule and the one-time newspaper move runbook

### Changed

- The newspaper bundle summarises on the `cortex-spark2` actor instead of `newspaper-llm`; an install with the earlier actor moves once (disable `newspaper-llm --force`, enrol, repoint, check)
- CI's `test` job runs on `ubuntu-latest` again: with 0.21.1's `GLIBC_TUNABLES=glibc.pthread.rseq=1` mongod 8.0 starts on the kernel 7.0 runner images. The Mongo test rig keeps a container whose mongod exits and, when mongod does not come up, reports the container's state and log tail
- `culture-rules learn`, the `explain` notes and the four harness prompt files (`CLAUDE.md`, `QWEN.md`, `AGENTS.override.md`, `AGENTS.colleague.md`) describe the model-actor verbs

## [0.21.1] - 2026-10-18

### Changed

- Close out workflow-connecting-phrases (#69): the operator approved evidence e1-e14, deltas b1-b9 and lapse l2; t20 rolled 0.21.0 out live (4 nodes, rollout verify passed, migrate-notes moved 10 workflows byte for byte), filed as e15 and e16; the delivery summary records it, with the first post-rollout pr-fix chain run still to observe
- CI: the `test` job runs on `ubuntu-24.04`, not `ubuntu-latest`, while kernel 7.0 runner images are checked (the same pin as #72)

### Fixed

- Mongo test rigs: mongod 8.0 refuses to start on a kernel reporting 6.19 to 7.0.13 (TCMalloc and rseq, SERVER-121912), which GitHub's kernel 7.0 runner images do, so the Mongo-backed tests failed or hung; both rigs now pass `GLIBC_TUNABLES=glibc.pthread.rseq=1`, which turns off TCMalloc's per-CPU caches and with them the check

## [0.21.0] - 2026-10-18

### Added

- Workflow phrases (#69, spec `docs/specs/2026-10-17-workflow-connecting-phrases.md`, plan `docs/plans/2026-10-17-workflow-connecting-phrases.md`): `description` on a workflow and a step is plain language (one line per step, a short paragraph for the workflow), and a new optional `notes` field on Workflow and Step holds technical text (`schemas/workflow.schema.json`, `schemas/step.schema.json`)
- `culture_rules/model/paragraph.py` (stdlib, no AI): one phrase table `PHRASES` builds a workflow's paragraph, one sentence per line with lead-ins and no colons ("First", "Then", "Then, at the same time,", "Once both are done,", "Each time, if …"), "; then" joins, waits, retries and loop bounds as trailing clauses, conditions in words (`describe.condition_words`; `""` reads "empty"), the rule sentences ("It starts when …") and the Then side ("Then it continues into …", "Where the chain ends here, it updates the chain's status comment on GitHub …"). A missing description is stood in for by the step's name (else a generic d19 line); disabled rules and steps are flagged
- `GET /workflows/{id}/describe` and `culture-rules workflows describe` return the description and the paragraph before the d19 numbered lines; the CLI marks a stand-in `[ ]` and a disabled rule or step "(disabled)"; the MCP tool returns the same
- `culture-rules workflows migrate-notes [--apply]` (`POST /workflows/migrate-notes`, admin, dry-run by default, an MCP tool): moves old description text into notes byte for byte, one audited write per workflow, a second apply reports 0
- `culture-rules rules migrate-orphans [--apply]` (`POST /rules/migrate-orphans`, admin, dry-run by default, an MCP tool): gives each workflow-less rule its own stepless workflow (the D7 move); a rule pointing at a missing or deleted workflow is only listed as not adopted
- A server-owned workflow `revision` (store metadata, not a model field), bumped on every write: `PUT /workflows/{id}` needs `expected_revision`, and a stale or missing one gets 409 `revision_conflict` naming `current_revision`; the client, `workflows update` (`--expected-revision`) and the MCP tool send it
- A versioned workflow digest: `workflow_role` trusts a run whose v1 digest is in `TRUSTED_WORKFLOWS` or whose v2 digest (ignoring description and notes at every level) is in `TRUSTED_WORKFLOWS_V2`; one role either way, and it fails closed. v2 pins exist for the committed pr-fixer workflows
- `python -m culture_rules.actors.trusted workflow-v2 < FILE` prints the v2 digest new pins use (`workflow` still prints v1)
- Editor: `/workflows` is an overview of full-width cards (name, description or "No description yet", step count including loop bodies, apps touched: app actors on github, jira, discord, email, search), with New workflow and New rule; an open workflow has a compact pane (a search box and workflow names) that collapses to a rail

### Changed

- Editor, Simple (the default view) is text only: the workflow's description and "How it runs" in the quiet-inline style, rendered from the API's paragraph (the editor builds no phrase). Selecting a step opens the step panel (the one-line description, hint "Start with a verb", and notes); selecting a rule sentence opens that rule's entry-point editor (enable switch, Stop-runs offer). A stand-in reads italic and muted, a disabled rule or step muted with a small "disabled" tag
- Editor, Detailed: the workflow's notes on top, the canvas with its legend, and the entry-point and Then editors Simple used to hold (live updates, the Stop-runs offer and the rest restored, d10). Debug is unchanged; old `/rules` links still redirect
- Editor: the overview's chains, rules-without-a-workflow and deleted section is gone (deleted workflows are restored or purged from the CLI/MCP only); the workflow header carries the enable switch and "See it as one chain" when continuations link it; a stale save shows "This workflow changed since you opened it" with Reload
- The committed `docs/rules` workflows are migrated (descriptions empty, notes hold the old text); `pr-fix`'s step names read as plain stand-ins (d12)
- v1 workflow digest ignores `notes` (as pre-notes code ignored the unknown field), so the committed v1 pins keep matching
- Rollout import keeps a stored description the committed file lacks
- Rollout order (`culture-rules rollout plan`, `docs/operations/rollout.md`): idle, pause, upgrade every host, `workflows migrate-notes` (dry run, `--apply`, dry run reports 0), seed, import, `rules migrate-orphans` (dry run, `--apply`, dry run reports 0), enable, resume, verify
- Docs: `CLAUDE.md`, `QWEN.md`, `AGENTS.override.md`, `AGENTS.colleague.md`, `README.md`, `web/README.md`, `docs/demo.md` and `docs/operations/pr-fixer.md` describe the overview, the three views, description and notes, the paragraph and the migrations
- `docs/rules/pr-fixer/release.json` is 0.21.0, with no new rules or variables

### Deviations

Approved deviations d1–d15 of the plan (`.devague/deliveries/workflow-connecting-phrases.json`):

- d1: the plan's "React Flow canvas" for the old Simple view reads "the fold layout" (When entry cards, steps column, Then column)
- d2: the v1 workflow digest drops `notes` at every level, as pre-notes code ignored the unknown field
- d3: notes are carried by the JSON schemas and `web/src/api/workflows.ts`; `api/openapi.json` and `web/src/api/types.ts` are untouched
- d4: tests that used a description edit as their "untrusted edit" now edit `name`; the pr-fixer-single fixture stays trusted through v1
- d5: consecutive steps that share a `config.when` say it once and join with "; then"
- d6: new task t21, the compact workflows pane that collapses to a rail; Simple uses the full main width
- d7: stale saves are caught by a server-stamped `revision`, not `version` (`expected_revision`, 409 naming the current one)
- d8: disabled rules and steps flagged on the segment, not in words (strike-through; amended by d13)
- d9: new task t22 ports the deleted Simple view tests onto Detailed's entry and Then editors
- d10: new task t23 restores in Detailed's entry editors the 8 behaviours the old Simple had (live updates, Stop-runs offer and the rest)
- d11: one sentence per line, lead-ins without colons, "; then" joins, trailing clauses, the step name as a stand-in for a missing description, the Then side in plain words, the "Start with a verb" hint
- d12: `pr-fix`'s step names renamed to plain stand-ins, with a new v2 pin (the old one kept)
- d13: no legend in Simple, no chains/rules-without-a-workflow/deleted section (rules adopted by `rules migrate-orphans`), full-width cards, notes on top of Detailed, a muted "disabled" tag instead of strike-through (CLI "(disabled)"), loop bodies and siblings read as their own sentences, `""` reads "empty", the enable switch in the header
- d14: in Simple a step opens the step panel and a rule sentence opens that rule's editor
- d15: Simple's quiet-inline design (teal lead-ins, plain joins, the disabled pill before the period, a soft tint on the selected step)

## [0.20.2] - 2026-10-13

Docs and records only: no code, rule or variable changes.

### Changed

- `docs/operations/pr-fixer.md`: the Claude level is live (section 10 and the spark table). The operator ran the setup as two scripts in their own terminal. The reviewer-shell prerequisite needs cultureagent 0.15.1 or later, which has been live on spark2 since 2026-10-12
- `docs/rules/pr-fixer/release.json` is 0.20.2, with no new rules or variables
- Records: `claude-fixer-level` obligation `o1` on `c14` and its live evidence. `e1` failed (tester#5: `review_qwen` `permission_blocked`) and `e2` passed (tester#9: Claude fixed it, the gate passed, Qwen approved, the App pushed `e8d8e19`); both are proposed until the operator confirms them. The delivery summary is `docs/deliveries/2026-10-12-claude-fixer-level.md`

## [0.20.1] - 2026-10-12

**The Claude level stays off after this release.** Its first live try (plan `claude-fixer-level` t7, tester#5) passed the agent, the hand-off and the gate, but `review_qwen` ended `permission_blocked` and nothing was pushed, so the operator set level 1 back to `enabled=false` (`fixer_levels` v3, deviation d1). It is turned on again only after this release and the cultureagent qwen bridge's plan-mode shell exclusion are live and t7 passes on a re-run.

### Changed

- The reviewer brief (`pr-fixer-review`, shared by `codex-reviewer` and `qwen-reviewer`) tells a reviewer whose tools include file reading and search to use them rather than shell commands, and to always finish with the verdict line. Qwen in plan mode asked to run a shell command to find the tests, the bridge refused it (it answers every permission request `cancelled`), and the review ended with no verdict (`review_invalid`). Codex, whose only way to read is its read-only shell, is unaffected. A run records the new brief's `instruction_sha256`
- `docs/rules/pr-fixer/release.json` is 0.20.1, with no new rules or variables
- Records: the `claude-fixer-level` deviation d1 (the live t7 result, level 1 off, and the two guards), recorded from the operator's decisions on 2026-10-12

## [0.20.0] - 2026-10-12

**The Claude level ships disabled, Claude never reviews, and this release claims no speed-up.** The seeded level 1 is `enabled=false`; whether Claude-first fixes land faster is checked live only after the operator's setup and the flip (#56). A rollout does not change the live `fixer_levels`: `rollout seed` and `seed-variables.sh` skip a variable that already exists, so the live ladder changes only by `culture-rules variables set fixer_levels ... --apply`.

### Added

- The Claude fixer level (#56): `pr-fix` gains the path `agent_claude` (actor `claude-fixer`, sandbox `workspace-write`, `require_commit`, when `fixer == claude-fixer`) with its own hand-off steps, `handoff_export_claude` (spark, `run_as` `culture-claude-fixer`) and `handoff_import_claude` (spark2, as the gate's fixer user), feeding `select`'s new `claude` source, so a Claude commit is labelled `claude-fixer` and never `codex-fixer`. The Codex path is unchanged but for its export's `run_as` (`culture-codex-fixer`)
- Actor `claude-fixer` (`docs/rules/pr-fixer/actors/claude-fixer.json`): Claude Code through the cultureagent claude bridge (0.15.0) on spark as `culture-claude-fixer`, harness `claude`, `bridge_url` `http://127.0.0.1:8096`, `callback_url` `http://127.0.0.1:18765`, `bridge_token` `grant:RULES_CLAUDE_FIXER_TOKEN`, pool `claude-spark`, `max_concurrency` 1. Not digest-pinned, like the other fixers: everything it produces is gated and reviewed. Committed digest `sha256:2d03fa3066d563411afe580572aa297bfcdc49dc375bd10e1398a72423713c1d`
- The seeded `fixer_levels` has three levels: level 1 `claude-fixer` reviewed by `qwen-reviewer` (pool `claude-spark`, queue `pr-fixer-claude`, **`enabled=false`**), level 2 `qwen-fixer` reviewed by `codex-reviewer` (`qwen-spark2`, `pr-fixer`), level 3 `codex-fixer` reviewed by `qwen-reviewer` (`codex-spark`, `pr-fixer-codex`). With level 1 disabled try 1 goes to `qwen-fixer`. A chain test runs one story through all three levels on fakes (`tests/rules/test_claude_ladder_chain.py`)
- `handoff.export` takes the account from the step's `config.run_as` (#56 t1): it replaces the one account in `CULTURE_RULES_HANDOFF_RUN_AS`, which stays the default for a step that names none. A `run_as` that is not an account name (lowercase letters, digits, `-`, `_`, 1-32 characters, not starting with `-`) is refused `bad_config`; with a `run_as`, the prefix must be `sudo` with only `-n`/`--non-interactive` and `-H`/`--set-home` and exactly one account (`-u NAME`, `--user NAME` or `--user=NAME`, itself an account name) before `--`, and anything else (another option, two accounts or none, no `--`, not sudo) is refused before anything runs (Codex reviews of #56, rounds 1 and 2); unset, the step still fails `handoff_runner_unconfigured`
- `docs/operations/pr-fixer.md`: section 10, the operator's ordered setup for the Claude level on spark (the account, Claude Code and its login, the bridge config and unit on 8096, the grants `CLAUDE_FIXER_BRIDGE_TOKEN` and `RULES_CLAUDE_FIXER_TOKEN`, the hand-off's sudoers line, the actor, the live check and the `fixer_levels` flip, verify); "Rolling out the Claude level (0.20.0)"; the three-level ladder, the hand-off per account, and the current `pr-fix` describe output

### Changed

- `codex-fixer`'s bridge moves from port 8095 to **8097** (the actor's `bridge_url` and section 9): 8095 on spark is the climate stack's weather-web. Committed digest `sha256:35c050a2d423e7e2c075ae6b7bf2358dc92041af1f6e79dc1dd73a6e71f77e8e` (not pinned)
- Codex is level 3 of the seeded ladder (it was level 2); Qwen is level 2
- `pr-fixer-retry-failed` retries a Claude agent timeout too: its pattern is `agent(_qwen|_codex|_claude)?`
- New trusted digest needing the operator's approval: `ROLE_FIX` `sha256:2255b0820f32a355eff9b20e4ab9dea506660d12b54e29130a248b8cf58a708c` (`pr-fix` with the Claude path). The three earlier `pr-fix` digests stay trusted while runs pinned to them may still push. `review-commit` is unchanged: `qwen-reviewer` reviews a Claude try through the existing `review_qwen` step, and `REVIEWER_BACKENDS` stays `codex`, `qwen`
- The `select` built-in's docstring names the three paths (no code change)
- `docs/rules/pr-fixer/release.json` is 0.20.0, with no new rules or variables
- Records: devague spec and plan `claude-fixer-level` (`docs/specs/2026-10-11-claude-fixer-level.md`, `docs/plans/2026-10-11-claude-fixer-level.md`); the `rollout-cli` deviation d9 (the state-based resume check shipped in 0.19.3) approved by the operator on 2026-10-11

### Known limits

- Live, the Claude level needs the operator's hand-turns first (section 10): the `culture-claude-fixer` account and its Claude login, the claude bridge on 8096 (cultureagent 0.15.0) and its live check, the grants, the sudoers line, the registered actor, and `qwen-reviewer` registered live with `qwen-fixer`'s endpoints (spark2's Qwen bridge listens only on the tailnet); 0.20.0 pins that document's digest (`sha256:94ea1151…6618`) next to the committed loopback one

## [0.19.3] - 2026-10-11

### Fixed

- `rollout resume` (#62) of a paused engine refuses, with exit 1 and in a dry run too, while any rule `enable` restores (the snapshot plus the release's new rules) is disabled or no snapshot is recorded, and changes nothing: `import` re-imports the bundle's rules disabled, so resuming before `enable` runs the engine with them off. On the 0.19.2 rollout a scripted loop ran `resume` after a correctly refused `enable` (a node still reported the old engine), and the pr-fixer rules were off for about 9 s. The check reads the rules, not the recorded `enable` step (review of #63): an `enable` recorded before a later `import` does not count, and an editor's `enable` (its step unrecorded) does. A running engine is not checked, so `verify`'s "run rollout resume" hint still works. `--force` resumes anyway, and the `resume` step records `forced: true` only when it overrode the check
- MCP tools refuse a boolean, integer or string argument that is not of its declared JSON type (Codex r1, review of #63): input validation is off, so a string such as `"false"` for `force` was truthy and turned a guard off (`rollout_resume`'s new guard, `rollout_pause`'s idle guard, `rollout_seed`'s keep-existing), and `true` passed as an integer. `apply` was already exact

### Changed

- The daily newspaper's rule `daily-newspaper` runs at 05:00 Asia/Jerusalem (`0 5 * * *`), not 06:30: the operator moved it live on 2026-10-11, and the bundle, its tests and `docs/operations/newspaper.md` follow, so a re-import keeps it (daily-newspaper d7)
- `docs/rules/pr-fixer/release.json` is 0.19.3, with no new rules or variables

## [0.19.2] - 2026-10-11

### Fixed

- PR fixer (#59), seen live on the first levels-mode stories (culture-rules-tester#6 and #8):
  - **A merge from base may settle a version collision.** When both parents moved the project's version from their merge base, a protected root `pyproject.toml` or `uv.lock` that parses to the same TOML as each parent but for the project's own version (`project.version`; the `version` of the one `[[package]]` named like the project) is no longer a `protected_path` violation. The comparison is on parsed TOML and type-exact, so a version look-alike inside a string is data (Codex r1) and `true`, `1` and `1.0` never pass for each other (Codex r2), nor `-0.0` and `0.0` or `+nan` and `-nan` (floats compare by their exact bits), nor one instant written with two offsets (Codex r3, r4). The conflict instruction asks for exactly that bump, so a correct merge was guarded on every try. Any other change to those files is still guarded, and a plain commit still may not bump the version
  - **The reviewer judges the story's original task.** `queue.add` gives a first request its own instruction as `task` (retries and re-fixes already carried it), and the `pr-fixer-review-commit` rule passes the try's `task` as the reviewer's `pr_intent`. After a guard or gate retry, `pr_intent` was the retry's "revert these changes" text, so codex-reviewer refused a correct merge for not reverting a commit that was never pushed
- `rollout upgrade` on the shared-venv host (#60): the restart of the API and the node waits up to 240 s (`RESTART_TIMEOUT_S`). The API took 70-80 s to stop on SIGTERM, past the old 60 s timeout, so a good upgrade was recorded as failed in both of today's rollouts
- `docs/rules/newspaper/variables.json`: the `newspaper_to` description says an empty list skips the email and still delivers to the reader (d6), not that the run fails
- `docs/rules/pr-fixer/release.json` is 0.19.2, with no new rules or variables

## [0.19.1] - 2026-10-11

### Added

- Machine `install.ssh_target` (#57): `rollout upgrade`'s ssh and scp target on an `install_sh` host, ahead of the record's `address` (then its name). Set it to the host's alias in the ssh client config when `address` is a tailnet IP: ssh matches `Host` entries by the name it is given, so the IP missed the alias's `User` and known host (`Host key verification failed` on orin and spark2, publickey denied on thor in the 0.18.13 rollout). `[user@]host` (letters, digits, `.`, `_`, `-`; never starting with `-`) so ssh and scp read it alike, admin-only like the rest of `install`; `upgrade` checks a fallback `address` the same way

### Fixed

- `rollout upgrade` on the shared-venv host (#57) also accepts the host whose `culture-rules-node.service` runs `node run --host <name>` (its `ExecStart`, read over D-Bus with `busctl` like the venv), so spark, whose OS hostname is `spark-f8a9`, can be upgraded through the CLI. The unit's arguments go through the CLI's own parser, so the host is the one the node actually runs as (the last `--host`, abbreviations included), and an argv the CLI refuses or exits early on (`-h`, a stray `--`, a missing value, an unknown option) names no host. The unit is read only with `--apply`, after the admin-only start is recorded, and a refusal is recorded as the step's failure naming the host the node unit runs as
- `docs/rules/pr-fixer/release.json` is 0.19.1, with no new rules or variables (0.18.13's are live)

## [0.19.0] - 2026-10-11

### Added

- The daily newspaper (#53): every morning at 06:30 Asia/Jerusalem a scheduled rule searches the web for the operator's sections, has Qwen (cortex) summarise each one, and delivers one dated issue by email and as an EPUB queued on the operator's Xteink reader. The operator's setup is `docs/operations/newspaper.md`; the actor guides are `docs/actors/email.md`, `search.md`, `llm.md` and `library.md`
- App surfaces `email` and `search` (`APP_SURFACES`). An `email` actor's connection holds `api_key` (a `grant:` reference), `domain` (one of `EMAIL_DOMAINS`: `culture.dev` | `jetson-ai-lab.org`, default `culture.dev`), `local_part` (default `no-reply`) and `recipients`, the allowlist (an empty list refuses everyone). A `search` actor's connection holds `api_key`. Both connections are checked field by field on save: a literal key, another domain, or a malformed local part or recipient is refused with its path
- Action kind `email.send` (`to`, `subject`, `html` and/or `text`): sends from `local_part@domain` through Resend. A recipient outside the actor's allowlist is refused (`recipient_not_allowed`) before the key is read, naming no secret; the engine's idempotency key goes out as Resend's `Idempotency-Key`, so a retried send sends one email. Output `{message_id}`. Attachments are not supported
- Action kind `search.web` (`query`, `count`, `freshness`, `country`, `lang`): one Brave web search; the URL is a constant. Results come back as `{title, url, snippet, age, source}`, at most `count` (capped at 20), each field cut to a fixed length. Output `{results, query, count}`
- Action kind `llm.complete` (`content`, `max_tokens`, `temperature`) on an `agent` actor with `params.base_url`, `params.model` and an optional `params.api_key` grant reference: one OpenAI-compatible `POST /v1/chat/completions` whose system message is the newspaper brief locked in code (`NEWSPAPER_BRIEF`) and whose body never has a `tools` field; `max_tokens` is capped at 4000. It never goes through the coding-agent bridge, and the actor's `concurrency_pool` applies. Output `{text, model, usage}`; an unreachable server, 5xx, 408 or 429 is the retryable `llm_unavailable`
- Action kind `library.push` (`content_base64`, `title`, `author`, `device_id`) on a `service` actor with `params.base_url`, `params.api_key` (a grant reference to an `xtk_` key) and an optional `params.device_id`: uploads the EPUB to xteink (`POST /api/library`, multipart, kind `article`) and, only after a 2xx upload, queues the returned item for the device. Output `{item_id, created, queue_id}`
- Built-ins `newspaper.sections` (parses and validates the `newspaper_sections` JSON string; a bad value fails the run naming the field, before any search), `newspaper.filter` (must and must-not terms, site lists, dedupe, cap), `newspaper.render` (the HTML email body and an EPUB with one chapter per section, a table of contents and no remote resources; a summary linking outside its section's results is withheld, and a section with no results says "No results.") and `newspaper.issue` (one issue per local date in the `newspaper_issues` collection: `claim`, the `before_email` and `before_push` fences, and `record`)
- Engine: the step option `config.on_error: "skip"` (d1). A dispatched step (not a loop or wait step) that ends failed becomes `skipped`, keeps its error, and history records `failure_tolerated`; later steps run without its outputs. The newspaper's summary step uses it, so the issue goes out with "Summary unavailable." when cortex is down
- The `docs/rules/newspaper` bundle: actors `newspaper-email` (sender `newsletter-no-reply@culture.dev`, empty allowlist), `newspaper-search`, `newspaper-llm` (model `cortex-spark2`, pool `qwen-spark2`) and `newspaper-library`; the workflow `daily-newspaper` (no bridge actor and no agent step; outputs `message_id`, `item_id`, `date`, `email_uncertain` and `email_sent`); the rule `daily-newspaper` (schedule `30 6 * * *`, tz `Asia/Jerusalem`, placed on spark, **disabled**); and the variables `newspaper_sections`, `newspaper_to` and `newspaper_device` with `seed-variables.sh`. No key, address, device id or non-loopback URL is committed
- Editor: the Actors tab offers the `email` and `search` surfaces, with the sender domain as a drop-down of exactly `culture.dev` and `jetson-ai-lab.org`, and the action picker has parameter forms for `email.send`, `search.web`, `llm.complete` and `library.push`

### Review hardening (Codex round 1)

- Partial delivery no longer sends a date twice (P1). `newspaper.issue` moves to `node/actions/newspaper_issue.py` with two fence phases between the claim and the record: `before_email` renews the run's one-hour lease on the date (a run whose date was taken over fails `claim_lost`, not retryable, and sends nothing more), keeps the first rendered email for the date and answers it with the durable key `newspaper:<date>:email`, or `send: false` when the date's email is already recorded; `before_push` records the email's message id (`email: {message_id, at}`) and renews the lease before the push; `record` adds `library: {item_id, queue_id, at}`. A run that takes the date over after a failed push skips the email and retries only the push. The workflow gains the steps `email_gate` and `push_gate`, and its `message_id` output now comes from `push_gate`
- `email.send` takes an optional `idempotency_key` param that replaces the engine's per-run key (`bad_input` when it is not a string of 1 to 256 characters)
- A busy pool can no longer push the issue past 06:45 (P2). `claim` answers `summaries_until`, the slot plus the claim step's `config.summary_window_s` (600 seconds), which each summary passes as `llm.complete`'s new `not_after` param. Past it `llm.complete` fails `llm_deadline` (not retryable) without a request, and `LimitedActor` asks the port first (`refuse_before_admit`), so a summary queued behind the pool gives up at its next re-ask instead of waiting out the queue bound; the issue goes out with the results only
- A tolerated failure (`config.on_error: "skip"`) clears the step's outputs and keeps its error (P2): an output that failed validation no longer reaches later steps or a loop's aggregated outputs
- `newspaper.render` formats text before it builds links (P2): each line is split into link and text tokens, bold applies only to escaped text and link labels, and the anchor is built last, so a `**` inside a result URL can no longer break an `href` or an EPUB chapter's XML
- A summary is shown only when every line is a bullet carrying a link into its section's results (P2), the locked brief's format; a paragraph or heading, sourced or not, gives the results-only rendering with the link note. The brief is unchanged
- `search.web` drops a result whose URL does not parse (`https://[bad`, a bad port) and keeps the rest (P2); one malformed URL no longer fails the whole search

### Review hardening (Codex round 2)

- A date's email is never sent twice, even past Resend's key window (P1). The first `before_email` fence that answers `send: true` records `email_attempt: {at, key}`. A later fence for the date resends the stored request only within 23 hours of that attempt (`EMAIL_RETRY_WINDOW_S`), where Resend still dedupes the key. Past it, with no recorded message id, it records `email: {uncertain: true, attempted_at}` and answers `send: false` and `email_uncertain: true`. `before_push` passes an uncertain email (`message_id` null), so the push still goes ahead, and the workflow gains the output `email_uncertain`
- A resend repeats the whole request (P2). The first `before_email` freezes `{subject, html, to, sender}`: the recipients from its new `to` input and the sender of the actor in its `config.email_actor`. The `email` step sends the frozen `to` and `sender`, so a changed `newspaper_to` or sender after a lost acknowledgement no longer makes Resend answer 409. `email.send` takes an optional `sender` param, which must be at the actor's domain (`sender_not_allowed` otherwise, not retried). The allowlist is still checked on every send: a frozen recipient that was removed fails `recipient_not_allowed`
- `llm.complete` checks `not_after` after it resolves the bearer token's grant, just before the request (P2). A lookup that blocks past `not_after` fails `llm_deadline` without a request, and the request's timeout is what remains after the lookup
- A completed `llm.complete` replays after `not_after` (P2). `LimitedActor` asks the inner port's new `replay(idempotency_key)` before `refuse_before_admit` and before admission, so a completion re-asked after a lost acknowledgement returns its result instead of `llm_deadline`, without taking a slot, pooled or not

### Review hardening (Codex round 3)

- The 23-hour resend window now bounds every send, not only the fence (P1). A run whose email step was waiting to retry after a lost acknowledgement, resumed by a node that was down for a day, retried with the fence's persisted `send: true` and could send a second email. `before_email` now answers `send_until` (the first attempt plus 23 hours), which the `email` step passes as `email.send`'s new `not_after` param. `email.send` checks it after the key is resolved, immediately before the request, on every attempt: at or past it the send fails `email_window_passed` (not retried) and makes no request. A malformed `not_after` is `bad_input`
- The `email` step is now `config.on_error: "skip"`, so the push fence judges any email failure. With no message id and the first attempt past its window, `before_push` records `email: {uncertain: true, attempted_at}` and the push goes ahead (`email_uncertain: true`); with no message id inside the window it fails the run, so no other email failure (`recipient_not_allowed`, an `http_4xx`, retries used up) passes as delivered

### An empty recipient list (d6, the operator's decision)

- An empty `newspaper_to` no longer fails the run at `email_gate`: the email is skipped and the issue still goes to the reader. `newspaper.issue`'s `before_email` accepts `to: []`, freezes it and answers `send: false`, `no_recipients: true` without recording an attempt; the date is recorded delivered with no message id and is never marked uncertain. The run and `push_gate` report `no_recipients`. A recipient list frozen empty keeps that date email-less even if `newspaper_to` is seeded later the same day

### Code review (PR #54)

- `docs/rules/pr-fixer/release.json` (0.19.0) again names 0.18.13's new rules (`pr-fixer-retry-capacity`, `pr-fixer-queue-progress-capacity`) and variables (`fixer_levels`, `fixer_unavailable`, `fixer_capacity_cooldown_s`). 0.18.13 was never rolled out live, so a rollout to 0.19.0 must still enable and seed them. `release.json` names everything new since the last release rolled out live (`docs/operations/rollout.md`)
- `library.push` recomputes its timeout from the attempt deadline right before the queue call, so a slow upload no longer carries the queue call past the deadline; with no time left it fails `deadline_passed`, retryable (the retried upload is deduplicated by sha256)
- One grant-reference check: `llm.complete`'s actor check and the app actors' `api_key` check both use `culture_rules.actors.secrets.is_secret_ref`, so `grant:` and `grant:-bad` are refused as an LLM actor's `api_key` (it used to accept any `grant:` prefix). `is_secret_ref` and `parse_ref` now match the whole value, so a reference with a trailing newline is refused
- The in-process replay ledgers of `llm.complete` and `library.push` are bounded: each keeps its last 1024 completed results (`LEDGER_SIZE`, least recently used dropped first) instead of every result for the daemon's lifetime
- `newspaper.render` derives the masthead note "Summaries were unavailable for this issue." itself: it is shown once when at least one section has results and none of them has a summary (an empty section does not count). The `summaries_unavailable` input it read was never wired by the workflow and is gone; `llm.complete`'s docstring now says what the workflow does on `llm_unavailable`
- The `summary` step of `daily-newspaper` is skipped for a section whose filtered results are empty (`when`: `deliver == true && item.results != []`), so an empty section makes no `llm.complete` request; it renders "No results."
- An email that fails inside its 23-hour window no longer fails the run before the push (the reader gets the issue; never a second email). `before_push` records nothing for such an email and answers `email_sent: false`; it also answers `push: false` when the date's issue is already in the library, and the `push` step is skipped then. `record` stores the library ids and marks the date delivered only once the email is sent or uncertain; otherwise it leaves the date claimed and releases its lease. The run succeeds with the new output `email_sent: false`. A re-run of the date within 23 hours resends the frozen request under the same key and skips the push; a later one sends nothing and reports `email_uncertain: true`. The workflow's `item_id` output now comes from `record` (the recorded id, a string). `docs/operations/newspaper.md` gains "When the email fails"
- Docs: `newspaper_to`'s description (`variables.json`, `docs/operations/newspaper.md`) says what an empty list does: the run fails at `email_gate` (`bad_input: to`) before anything is emailed or queued. `pyproject.toml`'s build-hook comment names both things `hatch_build.py` bundles, `web_dist` and `deploy_data`
- Sonar on #54: `before_push` split into helpers (S3776); one call per `pytest.raises` in the Brave and Resend tests (S5778); the render determinism tests compare two renders, not one expression with itself (S5863); no redundant exception class in an `except` tuple (S5713); the editor's email-address check is a linear function, `isEmailAddress`, instead of a regex (S8786)

### Known limits

- The summary replay ledger is per process: a summary completed just before a node restart and re-asked after its `not_after` is lost (a missed summary, never a wrong send)
- The summaries wait in the `qwen-spark2` pool, one section at a time, behind any running PR fix, until the summary window closes at 06:40; a section whose summary did not finish by then goes out with its results
- A run that fails after its claim holds the date for an hour from its last fence; a re-run for the same date within that hour sends nothing. A later re-run's window has closed, so it sends the results only
- A node that dies between a successful push and its record can queue the issue on the reader twice; the email is covered by its durable key and frozen request
- An email whose acknowledgement was lost and not retried within 23 hours is not resent; the run reports `email_uncertain`, and the operator checks the inbox for that date
- The summary link check compares URLs exactly: a summary that rewrites a result's URL (a trailing slash, another scheme) is withheld, and the section shows its results instead

### Changed

- devague: frame, spec and plan `daily-newspaper` (operator-confirmed). Deviations: d1 (the `on_error` skip step option), d2 (the builtins fitted to `for_each`, the `XTEINK_PUSH_API_KEY` grant, all four actors on spark) and d3 (the Codex round-1 hardening) and d4 (the Codex round-2 hardening, including that an email not acknowledged within 23 h is never resent) approved; d5 (the Codex round-3 fix: the window enforced before every email request) proposed. Lapses l1 and l2 (the red step of test-first not observed) approved

## [0.18.13] - 2026-10-11

### Added

- PR fixer escalation (#39): fixer **levels**. The new shared variable `fixer_levels` lists the levels in order, one `key=value` string each (`level`, `actor`, `reviewer`, `pool`, `queue`, `enabled`; d1, parsed strictly, `bad_levels` fails closed), plus `fixer_unavailable` (`next` or `hand_back`). Try *n* of a story is due at the *n*-th enabled level (the last repeats); each level has its own queue on its own concurrency pool (`queues/pr-fixer` on `qwen-spark2`, `queues/pr-fixer-codex` on `codex-spark`), and `queue.progress` resolves the level at dispatch, skipping an unavailable one (actor unknown, deleted or disabled, token budget spent, or resting; a full pool is not unavailability, d2). With no level left the story is handed back once (`no_fixer_available`). The dispatch names the level, fixer, reviewer and try; `pr-fix` takes them as inputs and the status comment names each try's fixer and level. Seeded: level 1 `qwen-fixer` reviewed by `codex-reviewer`, level 2 `codex-fixer` reviewed by `qwen-reviewer`, **disabled**
- Capacity cooldown and retry (#39): a try whose agent hits its backend's usage limit (`capacity_exhausted`) fails, and the new rule `pr-fixer-retry-capacity` runs the new workflow `queue-add-capacity`: the built-in `fixer.cooldown` rests that level (`fixer_cooldowns/<actor>`, for the new variable `fixer_capacity_cooldown_s`, default 3600 s), then `queue.add` puts the story back as a retry, so its next try takes the next available level; the new rule `pr-fixer-queue-progress-capacity` moves the queues. The failed try still counts toward the 3
- The Codex hand-off (#39): `pr-fix` runs one agent step per level (`agent_qwen` on spark2, `agent_codex` on spark, each guarded by the try's fixer), then the built-ins `handoff.export` (spark: as the fixer account through `CULTURE_RULES_HANDOFF_RUN_AS`, packs the Codex commits, size-capped, into the `handoffs` collection) and `handoff.import` (spark2: as the gate's fixer user, verifies the pack with `index-pack --strict` and checks out exactly the agent's commit in a fresh worktree), and `select` hands the single, unchanged gate the path that ran. No ssh, no network share, no cultureagent change
- The reviewer follows the fixer (#39): `review-commit` runs `review_codex` (a Qwen try) or `review_qwen` (a Codex try), routed by the try's reviewer; the verdict step takes the one review step that succeeded (two fail closed) and still derives reviewer and implementer from the store: never the same actor or backend, read-only, a trusted digest. `REVIEWER_BACKENDS` gains `qwen`
- Actors (#39): `qwen-reviewer` (Qwen Code on spark2 in mode `plan`, the locked reviewer brief, sharing the `qwen-spark2` pool with `qwen-fixer`: one Qwen job at a time), pinned in `TRUSTED_ACTOR_DIGESTS`; and `codex-fixer` (Codex through a second cultureagent codex bridge on spark as `culture-codex-fixer`, sandbox `workspace-write`, pool `codex-spark`, `max_concurrency` 1, bridge token `grant:RULES_CODEX_FIXER_TOKEN`), not pinned, like `qwen-fixer`: everything a fixer produces is gated and reviewed. Committed digest `sha256:183cd42529d4cf2044268462ec67cf4e7c3fe9e24211c9fbfdd2f5833bcdaa50`
- `docs/operations/pr-fixer.md`: the levels, the capacity cooldown, the hand-off, the reviewer rule, the current `review-commit` and describe output, "Rolling out the escalation" (what the release adds, the digests to approve, the order) and section 9, the operator's setup for the Codex level on spark: the `culture-codex-fixer` account and its `codex login`, the second Codex bridge (port 8095, its own bridge token), the grant secret names, the sudoers entry and a node-unit drop-in for `CULTURE_RULES_HANDOFF_RUN_AS` with `NoNewPrivileges=false`
- `release.json` 0.18.13: `new_rules` `pr-fixer-retry-capacity` and `pr-fixer-queue-progress-capacity`; `new_variables` `fixer_levels`, `fixer_unavailable` and `fixer_capacity_cooldown_s`

### Changed

- New trusted digests needing the operator's approval: `ROLE_FIX` `sha256:721e25bea3163437e4d6808eb2e817057e4f9900d2f7123ee0a00f1880136005` (`pr-fix`, one agent step per level), `ROLE_REVIEW` `sha256:0653ba8c61a2eb0368819ac07b2a9b08ad3a8e6b023c6bfcf8ff4b93682b2bbd` (`review-commit`, the reviewer follows the fixer) and `qwen-reviewer` `sha256:5b0e1aa73c6222a757b8357fec19b2c86d937848353bfe443c4e268fffda8b1a` (the committed, loopback document; the live one, with spark2's tailnet bridge URL, needs its own digest pinned before level 2 is enabled). The earlier `pr-fix` and `review-commit` digests stay trusted while runs pinned to them may still push
- Live behaviour change at the rollout (d3): seeding `fixer_levels` switches the live queue into levels mode even with only level 1 enabled, so an unavailable `qwen-fixer` (disabled, out of budget) hands the story back once (`no_fixer_available`) at dispatch instead of failing at the agent step; a closed PR or a moved head is still dropped silently
- The status comment's story root follows a retry's `rules.run.failed` link (d4), so a timeout or capacity retry keeps one status comment per story
- The verdict step checks "reviewer allowed" (flag and backend) before "read-only", and the bridge adapter locks an actor whose default mode is `plan` (`mode_locked`) (d5, proposed)
- devague: plan `pr-fixer-escalation` (spec, plan t1-t7, deviations d1-d4 approved, d5 proposed)

### Review hardening (Codex round 1)

- `queue.progress` writes a request's move to another level's queue and its own queue's compare-and-set in one store transaction, the compare-and-set first: a `/fix` that lands between them rolls the move back (its idempotency key included), and the retried pass moves the newer request. Before, the retry found its move key already seen, added nothing and dropped the source request, so the PR ended in no queue (`tests/node/test_queue_move_race.py`)
- `handoff.import` writes an import receipt (`imported`: idempotency key, worktree, time) into the hand-off document before returning and keeps the pack (until it expires, a day after the receipt: round 2), instead of deleting it. A replay with the same idempotency key (a lost acknowledgement) returns the receipt's worktree while it is still exactly `head_after` and clean, else rebuilds one from the pack; another step importing the same hand-off is refused `handoff_already_imported`

### Review hardening (Codex round 2)

- `queue.add` with levels routes a request in one store transaction: the add to the due level's queue and the removal of the PR's request from the other level queues commit together, re-run whole on a write conflict (at most 10 times, then a retryable `queue_contention`). Before, a `queue.progress` pass could move the just-refreshed request to another level's queue between the two, and the removal then deleted it: the PR was in no queue (`tests/node/test_queue_fix_race.py`)
- `handoff.import` claims the hand-off for its step before building anything (a compare-and-set on the document's new `rev`, naming the step's idempotency key, that also renews retention), so a second importer with another key is refused `handoff_already_imported` before any command runs and can no longer overwrite the first one's receipt; a claim lost after building (an export re-ran and another step claimed the replaced document) removes the built workspace
- `handoff.import` completes only once its receipt is durably written by compare-and-set on its claim; a hand-off pruned meanwhile fails the step `handoff_receipt_lost` (not retryable) and removes the built workspace, instead of reporting a worktree a replay could not find
- Hand-off retention: each document carries `expires_at` (a date, renewed by the export, an import's claim and its receipt) with a MongoDB TTL index (`handoffs_expiry`); exports and imports also prune at most 100 expired hand-offs through a ranged query that reads only their ids and `rev` (never a pack body: `find_range` gains a `fields` projection on both stores), each deleted after a compare-and-set mark so one an import claimed meanwhile stays (`tests/actors/test_handoff_claims.py`, `tests/actors/test_handoff_mongo.py`)

### Review hardening (Codex round 3)

- `queue.add` with levels: a replay of an idempotency key the queue has already seen writes nothing and now removes nothing from the other level queues either. Before, replaying a `/fix` after `queue.progress` had moved its request to another level's queue removed the moved request, and the PR was in no queue (`tests/node/test_queue_replay.py`)
- `handoff.export` never erases an import's claim or receipt: an export of an existing hand-off with the same commits (`start_sha`, `head_after`) only renews its `rev` and `expires_at` by compare-and-set and reports the stored pack; one with other commits replaces an unclaimed hand-off by compare-and-set and is refused `handoff_conflict` (not retryable) once an import claimed it. Before, an export replay replaced the document, and a second importer could then claim and import the same hand-off
- The hand-off prune deletes each expired hand-off in one store transaction that reads its `rev` again, instead of a compare-and-set mark followed by an unconditional delete that could remove a hand-off exported again in between; the `expired` mark is gone (a hand-off is there or not)
- A `handoff.import` replay whose receipt write lost to another same-key replay reports that replay's worktree only while it is intact (`HEAD` at `head_after`, clean); otherwise it records the worktree it built, instead of reporting one that was removed (`tests/actors/test_handoff_round3.py`)

### Known limits

- A Codex try that rewrites history fails at the hand-off export (`handoff_not_descendant`) and hands back once: no retry rule covers it
- The hand-off's size cap is checked only after the pack is written (in the node's temp space), not while it is streamed
- An imported hand-off pack stays in the `handoffs` collection for about a day after its receipt (its `expires_at`), so a replay can rebuild its worktree; an import running longer than a day past its claim could lose its hand-off and fails `handoff_receipt_lost`
- Qwen's read-only is an approval policy (mode `plan`), not a sandbox: the verdict step checks afterwards that the checkout is unchanged
- The Claude level waits for a cultureagent Claude bridge

## [0.18.12] - 2026-10-11

### Added

- `culture-rules rollout` (#45, plan `rollout-cli`): roll a release out to every node one step per command, each a dry run until `--apply`, `--json` and an MCP tool per verb. `plan --wheel` shows the steps, each host's install flags, the snapshot and the release's new rules and variables; `idle`, `pause` (stores the enabled-rule snapshot, then pauses; refused while a run is not terminal unless `--force`), `upgrade --host <name> --wheel <whl>` (`install.sh` over ssh/scp with the host's flags, or the shared venv on spark), `seed`, `import` (refused before seed), `enable` (the snapshot plus the release's new rules; refused while an online node runs an older version), `resume` and `verify` (node and API versions, not paused, enabled rules, no `no_builtin` failure since resume). Also `overview`, `list` and `show`. Runbook: `docs/operations/rollout.md`
- Machine records gain an optional typed `install` section (`mode` install_sh or shared_venv, `node_name`, grant-name `secrets`, `gate_run_as` (a `sudo -n -u` prefix), `extras`, `wheelhouse`, `python`, `events_host`, `events_port`); records without it save unchanged
- API: the `rollouts` collection with `GET /rollouts`, `GET /rollouts/{id}` (viewer) and `PUT /rollouts/{id}` (admin, audited, strict, no secret literals); `GET /machines/status` items gain `engine_version`; `GET /health` gains `version`
- The wheel ships `install.sh`, the pr-fixer bundle and two manifests as `culture_rules/deploy_data`: `variables.json` (every seed variable; `seed-variables.sh` now reads it, behaviour unchanged) and `release.json` (the release's version, new rules and new variables; its version equals the package's)
- devague: the `rollout-cli` frame, spec and plan (operator-confirmed) and deviations d1-d2 (approved), d3 (approved) and d4 (proposed)

### Review hardening (Codex rounds 1-2; d3, d4)

- Only an admin may add, change or remove a machine's `install` section (403 `install_requires_admin`); install fields refuse control characters and whitespace, and `upgrade` refuses an `address` that could read as an ssh option
- Rollout steps are recorded with `POST /rollouts/{id}/steps/{name}` (merged server-side, server time) and the snapshot with `POST /rollouts/{id}/snapshot` (first wins, 409 `snapshot_recorded`); both admin and audited. `resume_requested` is first-wins too (409 `step_recorded`), so a second `resume` never moves the verify boundary
- `upgrade --apply` records its start before running anything, so a token without the admin role is refused before any command; the shared venv is read from the API and node units' `ExecStart` over D-Bus (`busctl`), the exact argv, directly or after `grant run ... --`
- `GET /runs` gains `since` and `cursor`; `verify` pages through every failed run since `resume_requested`
- Versions order by PEP 440; an unparseable version counts as older
- `enable` refuses before any write when a rule outside the snapshot plus the new rules is enabled, or when a snapshot rule no longer exists
- Every rollout verb that writes to `/rollouts` refuses (exit 2) on an API without those endpoints, and `plan` reports the API version and whether they exist. The release that ships the CLI is bootstrapped once by hand: `docs/operations/rollout.md`, "Bootstrapping the first release" (d4)

## [0.18.11] - 2026-10-10

### Fixed

- PR fixer conflict watch (d39, #44, operator-approved): a conflict is requested until a rule hears it, not just emitted once. A head/base pair none of whose `github.pr.conflicting` events has a firing or a recorded decision from any rule on that type, and whose last event the deciding trigger consumer has evaluated (its fire marker; a pending event is never sent twice), is emitted again at a later sweep as a new generation (the event id hashed with the generation; generation 0 keeps the d31 id), at least one `conflict_watch_interval_s` after the last, only while such a rule is enabled and the engine is not paused, and at most 3 events per pair. A conflict seen while `pr-fixer-conflict` was off (between an import and the re-enable: katvan#57 in the 0.18.6 rollout) or the engine paused is no longer lost. The check reads the store only; the per-cycle GitHub request budget is unchanged
- devague: deviation d39 (operator-approved)

## [0.18.10] - 2026-10-10

### Changed

- PR fixer settle timeout (d38, #48, operator-approved): a checks settle that timed out no longer starts a fix on its own. `pr-fixer-checks` passes the settle's conclusion to `queue-add` as the new optional input `checks_conclusion`; at dispatch `queue.progress` reads a `timeout` request's head check suites again (the PR read's new `with_checks`, the App's `Checks: read`), leaving out `ignored_check_apps` as the settler does. Every counted suite completed green drops the request (`checks_green_on_reread`): no run, and the story's status comment ends with a short final text. A suite still running dispatches with the running suites named in the instruction; a red suite, no counted suite or an unread list dispatches as before. The live case was culture#490 (`run-d98fe21dcbe8d1ea819d49a8a1c8f4b6`), told to "fix the failing checks" with every check green. `checks_settle` exports the suite helpers the queue shares (`ignored_check_apps`, `counted_suites`, `suites_state`)
- devague: deviation d38 (operator-approved)

## [0.18.9] - 2026-10-10

### Changed

- devague: the operator approved d36's follow-up records after the /code-review on #46 (obligation o48, evidence e93, delta b25) and d37's records (obligations o49-o50, evidence e94-e95, deltas b26-b27); the delivery summary marks them approved

## [0.18.8] - 2026-10-10

### Changed

- PR fixer merge from base on every path (d36, operator-approved): every fixer try, whatever started the story, is told at the bridge call (like the d26 status-notes hint) that when the PR needs its base branch it may make exactly one real two-parent `git merge <base_sha>` of the run's base commit, with every conflict resolved in that merge commit, never a squash, flatten, cherry-pick or rebase of the base, never a plain-commit copy, never a later base commit. The live case was katvan#57, where a trusted `/fix` asking to merge main got a single-parent commit tree-identical to the merge, so d31's resolution-only review never applied (a 513,944-character diff over the 30k cap). Only a fixer run given a `base_sha` gets the paragraph; a locked brief never does, nor an instruction that already names the base commit (the conflict rule's, or a `/fix` ordering that merge). Nothing is stored, so a retry never carries it twice and a request without an instruction still falls back to its task. No rule, workflow or variable changes: no digest changes
- Gate and review (d36): when the reviewed diff is over the reviewer's cap and the built commit, not a merge from base and without the base commit in its history, holds the base's own version of files the base changed since the PR branched (which the PR head did not) making up at least half of its change, a finding names those files and the base commit, and every finding of that review asks for one real merge of the base commit instead of a smaller change (the reviewer then judges only the merge's resolution). Best effort: it runs last, after the built commit, diff and bundle exist, only with 10 seconds to spare, within its own 10-second budget, reusing the review diff's line counts; a git failure or timeout finds nothing and never changes the verdict, the built commit or the bundle. A copy of a later base commit than `base_sha` may get no finding (the gate's repository holds only `base_sha`)
- PR fixer live base tip (d37, operator-approved): a try is given the base branch's tip read at dispatch (`queue.progress` asks the PR read for `base_tip_sha`, the App's branch read), not GitHub's `base.sha`, which is the base as of the PR's last push: the fork point of katvan#57 (where a real merge of `main` was refused `merge_commit`) or a commit irc-lens#68's head did not hold (`source_unavailable`). The gate and the push accept a `base_sha` that is the PR's `base.sha`, or the tip the queue dispatched the run with (`base_tip_sha` of its verified dispatch event, which only the queue writes) while the App places it between `base.sha` and the branch's tip; any other commit, even one on the branch, is still refused (`base_mismatch`, `base_changed`). The gate fetches a base the worktree lacks (as the fixer user, by SHA, from the run's GitHub clone URL or `origin`; else `base_unavailable`), and the conflict rule's instruction defers to the d36 paragraph, which names the tip
- Gate (d37): an infrastructure refusal (`source_unavailable`, `base_unavailable`, git, run-as or deadline timeouts, a `base_unverified` GitHub may answer later) is the new verdict `unjudged` and a merge or history refusal while building a repo without a gate section is a `guard` verdict with the refusal as its finding, so `pr-fixer-retry` puts the try back in the queue within its 3 tries instead of the story ending at try 1; a `merge_commit` finding asks for one real merge of the given base commit
- New rule `pr-fixer-retry-failed` (d37, ships disabled): a try whose agent ran out of time (the bridge's `timeout`, or the step's deadline) goes back to the queue with its own instruction and a note; any other failure still hands back once. Engine: a failed run now records its workflow outputs sourced from inputs or variables (never a step's value), so its `rules.run.failed` event carries them (the exported ones); the push's lineage accepts a verified failed-run link for a retry's `queue.add` run only
- devague: deviations d36 and d37 (operator-approved)

## [0.18.7] - 2026-10-10

### Added

- PR fixer stop (#40, d34): a trusted author stops a PR's fixer story with a `/stop` comment (or `@rules-culture-dev stop`; forms in the new shared variable `fixer_stop_triggers`) or a thumbs-down on the story's `/fix` comment or status comment. New rules `pr-fixer-stop` and `pr-fixer-stop-reaction` run the non-agentic workflow `queue-stop`, whose built-in `queue.stop` records the stop on the PR's key, removes the PR's queued request and retries, revokes an unclaimed dispatch, cancels the PR's running fixer runs (d17: no push, no hand-back) and ends the story's status comment ("stopped by @user"); a sweep two minutes later catches a stage that was just starting. `pr-fixer-queue-progress-stopped` moves the queue after a stop. All ship disabled
- Reaction watch (d34): GitHub sends no webhook for reactions, so while a fixer story is queued or running each node reads the thumbs-down reactions on its `/fix` and status comments (every `reaction_watch_interval_s`, default 60 s; at most 10 requests and 10 s per cycle) and emits one `github.reaction.added` event per reaction; the type and the `reaction_` id prefix are reserved at external ingest
- GitHub webhook: issue and review comments carry their `comment_id`, and a comment starting with the App's mention carries the next word as `mention_command` (`@rules-culture-dev stop`)

### Changed

- CI (operator, #43): the `test` job's new step `SonarCloud unresolved issues` (`scripts/sonar-pr-issues.py`) fails a pull request while SonarCloud lists any OPEN or CONFIRMED issue on it, after waiting for the analysis of the PR's head commit; ACCEPTED and FALSE_POSITIVE issues pass. A code smell no longer slips through a green quality gate
- After a stop, `queue.add` quietly drops a request of the stopped story (judged before its budget, and again inside its compare-and-set) and an automatic request for the head it was stopped at; a trusted `/fix` or a new head starts a new story, retries included. `queue.progress` drops a stopped story's request at dispatch, and `github.push` refuses `story_stopped` for a run of a story begun before its stop, judged again after consuming the approval. A thumbs-down only stops the story it names while that story is live; stops are monotonic
- `pr-fixer-comment` and `pr-fixer-review-comment` never start a fix on a comment asking to stop
- docs: the PR fixer guide covers stopping a story and its rollout; the editor's fold counts follow the bundle (21 rules, 7 workflows)

## [0.18.6] - 2026-10-10

### Added

- PR fixer, merge from base (d31, operator-approved): the fixer may resolve a PR's conflict with its base branch. The gate allows exactly one merge in the agent's commits whose second parent is already on the PR's base (an ancestor of `base_sha`) and not yet in the PR head, builds it as one bot merge of the PR head and that commit (same engine-written identity and message), and bundles `base_sha` with it. The diff guard and the reviewer's `diff` judge only the merge's resolution, never the base's own commits: cleanly merged files against the clean `git merge-tree` of its two parents, conflicted files against both parents (new guard rules `conflict_unresolved` and `conflict_not_text`), under a header naming the merged commit, so a large base no longer trips the reviewer's 30k cap; the tests still run on the whole commit. `github.push`'s `foreign_author` check exempts that merge's second-parent history and nothing else; every other new commit, the merge included, must still be the bot's
- Conflict watch (d31): the node sweeps the open, same-repo, non-draft PRs of `vars.fixer_repos` every `vars.conflict_watch_interval_s` (default 600 s; listing pages and PR reads share at most 10 requests and 10 s per node cycle) and emits one `github.pr.conflicting` event per conflicting PR head and base pair (type and `conflict_` id prefix reserved at ingest); the new, disabled rule `pr-fixer-conflict` queues a fix that merges exactly that base commit. The status comment says "Started by a conflict with the base branch"

## [0.18.5] - 2026-10-10

### Added

- Editor (#29 part a, d8): the Simple view's entry card edits a rule's exclusive group and priority together. A chip reads 'group deploy · priority 2' (or 'no group'); its form lists the group's rules ranked as the engine picks (highest priority, then lowest id; a disabled rule never wins; ties said plainly). Saves go through the existing re-read-before-write rule PUT (a cleared group is stored as null, priority as an integer), and a 422 shows at the field its path names

### Changed

- devague: the editor-fold plan records d8, obligation o21, evidence e30–e32 and delta b10 (approved); the delivery summary carries them. The inputs mapping (part b) remains, after which e4 is re-filed

## [0.18.4] - 2026-10-10

### Added

- PR fixer queue (#35, d28-d30): a shared `concurrency_pool` cap per model server (one slot count across the actors naming it, held across hosts), and the fixer's requests wait in a first-come-first-served queue owned by rules: the four trigger rules run `queue-add`, progress rules run `queue-progress`, and `pr-fixer-dispatch` starts the try. One try per run; a failed try or requested changes goes to the back of the queue as a retry; at most 3 tries per story; a closed or moved PR is dropped at dispatch; a dispatch is claimed by its intended run or expires, never both
- Rules: `resets_attempt_budget` (d32) — a firing that starts a new story on its key; set on the comment and review-comment fixer rules, so a trusted `/fix` resets the budget

### Changed

- `sonar.gate_issues` (d33): on a passing gate it hands the agent the PR's own new-code issues, to fix only when the trusted request names them, never the backlog
- PR fixer status comment (d35): one comment per story, carried through the queue and every retry, closed once when the story ends
- github.push lineage verifies a dispatched fix back through its queue-add run to an enabled trusted trigger rule; new pr-fix digest pinned (operator-approved)
- docs: the gate table lists lobes-cli, culture, katvan and irc-lens; the delivery summary carries d28-d35 and the #35 evidence (o38-o41, e82-e86, b15-b18, approved)

## [0.18.2] - 2026-10-10

### Fixed

- PR fixer (#31, d27): a run whose PR is merged or closed during the quiet period ends `superseded` with `pr_not_open` at the wake, before any workspace is set up, instead of failing on `git fetch` of the deleted branch (run-048498ce, culture-rules #27). The PR-head lookup now also returns the PR's `state` and `merged` (same read); a merged PR keeps its head sha, so the sha alone could not tell. The status comment says the PR is no longer open, not that its head moved
- devague: the pr-fixer records d23–d26 and lapse l7 (filed live, not yet on main) land with this PR, with l1–l6 confirmed, and d27 for #31

## [0.18.1] - 2026-10-10

### Changed

- The editor-fold delivery summary closes the run: 0.18.0 is released to all four nodes and checked live (evidence e29, approved); every evidence, delta and lapse record is settled
- CI: the MongoDB test image is pulled through Google's Docker Hub mirror (`mirror.gcr.io`) and tagged `mongo:8.0`, falling back to Docker Hub; anonymous Docker Hub pulls from shared runners failed with `toomanyrequests`

## [0.18.0] - 2026-10-09

### Changed

- Editor: the Detailed view is compact. A card shows its machine, enable switch and name (the `in` / `out` cards a count such as "9 inputs") and no port rows; one edge joins two connected cards, labelled with its wire count when it carries more than one, dashed if any wire hops machines and lit if any wire is. Selecting a card (click, or Enter) expands its port rows and draws its wires from its ports, so wires are still dragged from a port; while a wire is dragged, the card under the pointer expands so the drop lands on a port. Cards are laid out at their compact height. Debug keeps the full port view
- Editor: in a workflow's layout, `in` has the first column to itself and `out` the last; no step shares either, including a step wired to nothing (Detailed view, and the layout fallback)
- Tests: the regex-safety timing bounds are 1 s, not 0.1 s; unguarded backtracking takes 6.8 s, and 0.1 s flaked on a loaded CI runner
- devague: the editor-fold plan records the redesign as deviation d7, evidence e23 (o5) and e24 (o6), and delta b9; the delivery summary carries them
- The editor-fold delivery is complete: t12's live condition edit, enable/disable and the converted rule's next run were observed on the test rule (evidence e25–e27)

## [0.17.2] - 2026-10-09

### Changed

- CI: the pytest step runs coverage with `COVERAGE_CORE=sysmon` (faster tracer, same line coverage)
- SonarCloud: `web/src/main.tsx` (the React render root) is excluded; the JS security sensor timed out at 300 s on it every time `web/` changed
- The editor-fold delivery summary links the e4 follow-up, issue #29

## [0.17.1] - 2026-10-09

### Fixed

- SonarCloud: trigger params narrow arrays and primitives explicitly (S6551); the deprecated agent-state Tab alias is documented for Sonar (S6564)

### Changed

- The editor-fold delivery summary records what happened after merge: t11 delivered (PR #27); t12 released to all four nodes

## [0.17.0] - 2026-10-09

### Added

- Editor: the Rules tab is folded into Workflows (spec 2026-10-09): rules show as a workflow's entry points (When) and continuations, owned by the workflow they start; four tabs, Workflows | Actors | Variables | Statistics
- Workflows list of chain cards (connected by continuation links) with a Chain view, rules without a workflow (D7 candidates), New workflow and New rule
- A three-view switch per workflow: Simple (When / Then, the default), Detailed (steps and edges) and Debug (every port, type and reference, upstream and downstream highlighting)
- Shared when identical (D3-D6): order and limits, placement, actions and guard conditions held identically by every entry point show once and fan out rule by rule, re-reading each rule first and skipping one changed meanwhile, with per-rule results and retry
- D7: a rule with no workflow can be given a stored workflow with no steps (two writes with rollback and orphan handling); New rule does it automatically
- Saving one of the PR fixer's trusted workflows asks first, naming the push trust it loses (c32)
- Edits never overwrite a concurrent change: every form keeps the rule it was opened on, and every per-entry save re-reads the rule first, refusing with a reload offer if it changed; D7 cleanup never deletes a workflow a rule uses
- Old `/rules` and `/rules/<id>` links redirect to the rule's workflow at its entry point; agent-state reports the entry-point state and keeps rules as a deprecated alias for one release

### Changed

- CLAUDE.md, QWEN.md, AGENTS.override.md, AGENTS.colleague.md, .pi/SYSTEM.md, the CLI learn text and the explain catalog describe the four tabs; the 2026-10-03 spec has a dated amendment
- The Workflows tab keeps one live stream for workflows, runs, rules, asks and rule_decisions

### Fixed

- Rule saves from the editor no longer send server-managed fields (updated_at and the soft-delete fields), which the strict rule PUT refused with 422

## [0.16.1] - 2026-10-09

### Changed

- docs/operations/pr-fixer.md: spark2 runs cultureagent 0.14.1, whose qwen bridge forwards titled `tool_call_update`s, so the agent's `STATUS:` notes arrive.

### Fixed

- The status comment fell back to its bare headline whenever a known secret shared a 12-character piece with the engine's own wording. This was seen live on culture-rules-tester#8, where a webhook secret held a fragment of the public hostname and so matched every run link. For the whole-body check, the engine's fixed literals (the run-link base and the headline) now lose their interior. Each keeps its first and last 11 token characters, so a piece of a secret that crosses into a fact or relayed text still matches, and only a piece wholly inside the engine's public wording is not counted. Relayed text and engine facts are checked exactly as before.
- `CULTURE_RULES_PUBLIC_URL` is used only when it is a plain http(s) origin (`scheme://host[:port][/path]`, with no credentials, query, fragment, whitespace or control characters). It is rebuilt from its parts; anything else falls back to the default with a warning.

## [0.16.0] - 2026-10-09

Deviation d26: the PR fixer says that it works, on the PR, in one status comment per fix chain, edited live. Ships over the live 0.15.0 (d21, d25); no pinned workflow changes.

### Added

- The PR fixer's live status comment (d26, `culture_rules/node/fixer_status.py` reads and renders, `culture_rules/node/status_board.py` writes): once the first run of a fix chain is past its quiet period and GitGuardian hold, the node on the App actor's machine posts one comment as the App (what started the chain, with the author and head SHA; the stage list; the chain's run link) and edits it as the stages move: agent working (try N of 3) with its latest status notes, the gate verdict, the review verdict and findings count, the pushed head or the failure, and the agent's fix summary. The comment's record (`fixer_status_comments`, a node collection backed up with the run history) is keyed by the chain's root run, so a re-fix reuses the comment.
- A single writer reconciling desired state (d26): one process writes an App actor's status comments, the holder of the actor's writer lease (`fixer_status_writers`, `{owner: host:pid:boot-random, until}`, 120 s, compare-and-set at every cycle and before every call; nodes keep their clocks within 30 s, `MAX_CLOCK_SKEW_S`: a holder starts no call past `until - 50 s`, another process takes the lease only after `until + 30 s` by its clock), and only a node on the actor's current placed machine (spark for the shipped `github-app`) tries; records are selected by actor, so moving the actor hands the writer over once the old lease expires; an App actor without a machine gets no live status (`status: true` posts a plain chain-end comment). Each cycle the writer renders the body the store's inputs describe (`desired_rev`) and edits the comment to it (or posts it) while GitHub has not acknowledged it; `acked_rev` moves only on a 2xx, ambiguous failures are retried with backoff, so the newest desired body always wins and a record is done only when the acknowledged body is the final one. Store writes are compare-and-set on the record's revision, with split field ownership: the chain-end action and the API own the inputs (final text, run, time), the writer owns the delivery state; each write re-reads and re-applies only its own fields, retrying a lost compare-and-set, and an ending decided on older inputs is not applied over newer ones: every send carries the inputs snapshot (`inputs_rev`) its body was rendered from. A POST whose answer was lost stays `posting` and is resolved by listing the PR's comments (`GitHubApp.list_issue_comments`) for this App's comment with the chain's marker, else the record gives up silently. Writes keep a 5 s floor (notes alone a minute); failures back off to 15 minutes, 403/422 and refused repos give up after 3 tries; a final undelivered after 24 h or a record idle for 7 days gives up; a cycle makes at most 10 HTTP requests (each charged before it is sent through the new `GitHubApp.request_guard`) within 10 s after the drive stage, each call bounded by 20 s; records are selected per actor, due first, paged with a composite (`retry_at`, id) cursor; indexes are declared and final records are dropped after 30 days.
- The status stage's GitHub requests run under a watchdog (d26, opt-in through `GitHubApp.watchdog()`): a worker thread from a small bounded pool, waited on with the call's hard deadline, so dripping headers, chunks or trailers can no longer outlast it (`deadline_exceeded`). Every other caller (push, settle, threads, plain comments, the API) runs its requests inline, as before. The transport also reads the body in chunks against the deadline, with a size cap.
- `github.comment` takes an optional `status: true` (d26): the body becomes the chain's pending final, delivered by the node's status stage as the comment's final section with the engine's run link and marked final only once GitHub acknowledged it. The action resolves no credential, never calls GitHub and never fails the run. Outside an opted-in chain on the same PR it posts a plain comment (the text made inert, then the run link). It does not combine with `once_key` (`action_param_conflict` at save, `bad_input` at run time). `rules describe` reads `(as its chain's status comment)`. Every chain-end action and hand-back of the shipped fixer rules sets it; the GitGuardian findings comment (d25) stays separate.
- The agent's free status notes (d26): a bridge `progress` callback whose note carries `STATUS: <text>` (a shell tool call `echo "STATUS: ..."`, reported by its title) is normalized, checked and kept on the bridge invocation (the last 5); a refused note is counted and drops the kept notes. An agent step whose run writes a status comment gets a fixed hint appended to its instruction (never a locked brief). As deployed (cultureagent 0.14.0 with Qwen Code's preparing tool calls), the full title arrives in a `tool_call_update`, which the bridge does not describe: notes need a cultureagent change (docs/operations/pr-fixer.md, "The agent's status notes").
- `culture_rules/apps/public_text.py` (d26): untrusted text relayed into a public comment is normalized (NFKC, control and format characters and every URL removed), checked (credential formats and random strings over several views, so markup cannot split a token; known secret values of the process, any 12-character piece of them or of their hex/base64 encodings, so spacing, markup and note boundaries cannot split one), on raw, entity-decoded and normalized views and the stripped view of each, then escaped into inert Markdown (metacharacters escaped, `<` `>` `&` as entities, mentions neutralised). The rendered body is checked again as a whole before every post or edit; a refused section reads `[withheld]`; engine-validated facts (logins, SHAs, run ids, verdicts) get only the known-secret check, and a final body whose facts fail it falls back to a final built from safe facts (`**PR fixer finished**: <outcome>.` and the run link), never the working headline. The residual risk (an agent's own encoding) is documented.
- `culture_rules.actors.secrets.known_values()` (d26): the secret values the process holds (resolved through grant, injected `CULTURE_RULES_SECRET_*`, bridge bearer tokens), in memory only.
- `GitHubApp.update_issue_comment` and `GitHubApp.list_issue_comments` (d26).

### Changed

- The shipped fixer rules' chain-end texts no longer carry the agent's summary (the status comment shows it as the fix summary) or the run link (the engine links the run that ended the chain). `pr-fixer-publish`'s success line reads the gate verdict from its trigger: `publish-fix` exports no verdict, so it read `gate ,`.

## [0.15.0] - 2026-10-08

Deviation d25: a failed GitGuardian check is reported as a PR comment and never auto-fixed. Ships with the 0.14.0 split; roll out both together.

### Added

- GitGuardian findings are reported, never auto-fixed (d25): a new rule `pr-fixer-secrets` fires once per PR head SHA whose checks settle with GitGuardian's suite failed and runs the new workflow `report-secrets`, whose built-in `gitguardian.findings` (`culture_rules/node/actions/gitguardian.py`, parser `culture_rules/apps/gitguardian.py`) reads the GitGuardian check run as the App (new read-only `GitHubApp.list_check_runs`) and posts one comment: per finding the secret type, file:line, short commit, incident link and status (at most 50, then "… and N more"), and the remediation (revoke and rotate; rewriting history does not un-leak it). No secret value is quoted: only a recognizable findings table is read (the known header immediately followed by a separator of the same cell count, contiguous rows, never inside fenced or indented code, with CommonMark fence closing and tabs expanded), its columns cleaned of markdown, and no URL from the check is echoed (the incident and check links are rebuilt from validated digits and names); a `neutral` (too large to scan) check is no finding. A GitGuardian failure that completes after the settle is reported by `pr-fixer-secrets-late` on the new `github.pr.checks_failed_late` event (once per repo, head SHA and app). The comment is durable once per head SHA through the action's `once_key`, shared by both rules; the rules keep their own key (`pr-secrets:{repository}#{number}@{head_sha}`), outside the fixer's budget.
- The fixer never fixes a head GitGuardian fails on (d25): `pr-fixer-checks` gains `not (gitguardian ∈ failed_apps)`, and `pr-fix` gains a `secrets` step (built-in `gitguardian.hold`) after the quiet period that fails the run `secrets_found` while GitGuardian fails, so a `/fix` comment, a review or a re-fix never reaches the agent. Only the held `pr-fix` digest is trusted (d21's never ran live). Rollout: docs/operations/pr-fixer.md, "Rolling out the GitGuardian report (d25)".
- `github.pr.checks_settled` carries `failed_apps` (d25): the app slugs of the counted suites that concluded `failure`. A counted app's failure that completes after the settle emits `github.pr.checks_failed_late` (d25).
- `github.comment` takes an optional `once_key` (d25): the port claims (repo, PR, key) in the store (`github_comment_once`, backed up with the run history) before posting, so the comment is posted at most once across runs, rules, budget resets, restores and nodes; a claimed key completes `skipped: posted_before` (`claimed_before` when that post's outcome is unknown). Only a client error from GitHub (4xx but 408) releases the claim; a 5xx, 408, network error or deadline keeps it.
- The checks settler's event types (`github.pr.checks_settled`, `github.pr.checks_failed_late`) and id prefixes (`settled_`, `late_`) are reserved at external ingest (d25): the bus and the webhook sink quarantine them. Before, only the settler's internal source was reserved, so a forged settled event with another source was accepted. The schedule and probe namespaces (kind or type `schedule`/`probe`, sources `culture-rules/schedule` and `culture-rules/probe`, ids `schedule/*` and `probe/*`) are reserved the same way (pre-existing gap), and an envelope whose `type` is not a string is quarantined instead of raising and stalling ingest. A late failure is a candidate (`checks_settle_late`) emitted only once the App's current listing confirms the app's suite still failed, so no clock decides it; the recovery scan also notes candidates for stored late completions the webhook never handled, including those received up to 5 minutes before the settle (clock skew). Candidates carry a random token, drawn on every insert and every refresh, and a confirmer drops a candidate only at the token it read, so a stale clean listing never drops a newer failure (not even a candidate dropped and noted again: no ABA). Emitting the late event and dropping the candidate happen in one transaction that requires that token, so a stale failing listing never emits after a newer clean one dropped it. Every field `reserved_reason` reads (`id`, `type`, `kind`, `source`) must be a non-empty string when present, or the envelope is quarantined; nothing malformed can raise and stall ingest. Text that is not UTF-8 encodable (a lone surrogate, in any field or in `data`) is refused on the bus and in the webhook sink before it reaches the store, and quarantine records keep such text escaped (backslashreplace), so recording the refusal can no longer raise either. More generally (mostly pre-existing), ingest and the webhook sink never raise on envelope content: `reserved_reason` also refuses, iteratively, nesting deeper than 32, a key that is not a string, has NUL or starts with `$`, and an int outside signed 64-bit; such a refusal keeps only a bounded ASCII summary; and a known content error from the store (`is_content_error`: a driver `InvalidDocument`/`InvalidStringData`/`DocumentTooLarge`, `OverflowError`, `RecursionError`, `UnicodeError`) becomes a minimal, always-storable quarantine record (deduplicated on the full id) while the batch goes on. Anything else (an outage, `OperationFailure`, `WriteConcernError`, an unknown error) propagates: the bus batch is retried, so a valid event is never dropped; a failed webhook delivery stays missing until it is redelivered by hand (GitHub does not redeliver on its own).

### Changed

- Describe vocabulary: `gitguardian.findings` and `gitguardian.hold` read as the head's GitGuardian findings and the hold; a rule with one attempt reads `≤1 attempt`; a `github.comment` with a `once_key` reads `(once per once_key)`.

## [0.14.0] - 2026-10-08

0.13.0 is the delivery of plan pr-fixer-rule (#17); this
release follows it with deviation d21: the PR fixer split into chained rules and workflows.

### Added

- The PR fixer as three workflows chained by run events (d21 phase 2, docs/rules/pr-fixer): `pr-fixer-{checks,comment,review,review-comment}` run `pr-fix` (quiet period, trusted threads, the failing SonarCloud conditions, agent and gate: builds and gates one commit, never reviews or pushes it); `pr-fixer-review-commit` fires on `pr-fix` succeeding and runs `review-commit` (Codex, then the verdict); `pr-fixer-refix` fires on `request_changes` and runs `pr-fix` again with the findings; `pr-fixer-publish` fires on an approval with a passing gate and runs `publish-fix` (push, threads, replies). Disabling `pr-fixer-publish` gives a review-only mode in which the review posts its verdict. Only fix runs count toward the PR's attempt budget. The review stage is named `pr-fixer-review-commit` (d21's text says `pr-fixer-review`, which already names the review-submitted trigger rule). The 0.13.0 single workflow moves to a test fixture and stays trusted for the transition. Rollout order: docs/operations/pr-fixer.md, "Rolling out the split".
- Review records per commit (d21): each outcome stays an immutable record in `fixer_reviews`; one that names a whole target (repo, PR, base, start, tip; `review_target`) moves that commit's forward-only pointer in `fixer_review_targets`. The per-run `fixer_review_current` pointers are no longer read.
- Chain verification (d21): the `review` builtin in a `review-commit` run walks to the `pr-fix` run whose success started it, verified from the store (`culture_rules/actors/lineage.py`: the run is its rule's firing on that run's genuine event, equal to its completion record; the upstream run is a trusted `pr-fix` that succeeded), and judges that run's last gate and implementer. `github.push` verifies the whole chain before anything else: trusted workflows in their roles, verified lineage, the commit, start, bundle, repo, PR and branch exactly as the fix run's gate built them, a passing gate, every rule of the chain enabled, and an approval written by the chain's own review run. New refusals: `chain_unverified`, `chain_mismatch`, `review_not_in_chain`; a request for changes with the attempt budget spent ends the chain with `changes_requested` and the findings.
- Workflow trust by role (d21): `TRUSTED_WORKFLOWS` pins digests per role (`pr-fixer`, `pr-fix`, `review-commit`, `publish-fix`); a run may do only what its role allows.
- Chain holds (d21): a keyed run whose event a live rule would continue holds its key at its end, in the terminal transaction, so only the continuation is admitted; a fresh firing is deduplicated and fires when the chain ends. A continuation that does not take the key releases it; a 15-minute TTL is the backstop; a restore drops a hold with its reservation.
- `only_at_chain_end` on an action or `on_failure` (d21): skipped (`chain_continues`) while a live rule would continue the run's chain, so a chain posts one comment. `rules describe` adds `(only where its chain ends)`; the editor shows it as a checkbox, and the run-event trigger picker asks for a condition on the run's workflow.
- Comment intent (d21): start the comment with `/fix` or `@rules-culture-dev`. PR comments, reviews and review comments carry `command` (`/fix`) and `mention` (`@<app slug>`), read from the body's first token only (ASCII case-insensitive, a real token boundary; `/fix` needs whitespace or the end after it, so `/fix, please` is ignored); anything later in the body (a mention mid-sentence, a quote, a code block) never counts. The fixer's comment rules start a run only for a form listed in the new shared variable `fixer_comment_triggers` (default `["/fix", "@rules-culture-dev"]`); Qodo's billing notice, a status note and a closing comment start nothing.
- Every PR-scoped GitHub event carries the PR's `state`; every fixer trigger rule requires `state == "open"`.
- `require_commit` on an agent step (d21): a bridge turn that leaves no commit fails the step at once (`no_changes`), so the attempt ends before any gate or review and hands back once.
- The node cancels bridge jobs whose step attempt is over (timed out, superseded, failed, or its run failed or was cancelled) through the bridge's `POST /v1/invocations/<id>/cancel`, from the actor's machine, at most 5 tries (`cancel_sent_at`, `cancel_reason`).
- The `sonar.gate_issues` builtin (`culture_rules/node/actions/sonar.py`, client `culture_rules/apps/sonarcloud.py`): the agent gets only the issues behind the PR's failing SonarCloud quality-gate conditions (bugs, vulnerabilities, code smells, hotspots), at most 50, with a note; a failed lookup is advisory, never a failed run.
- Run events (d21, engine phase): every finished run emits exactly one `rules.run.succeeded` / `.failed` / `.cancelled` / `.superseded` event, carrying the run, rule, workflow, status, concurrency key, only the explicitly exported outputs, the error code and the trigger's PR fields, with causation/correlation lineage. The event is built once in the terminal transition and stored in the same transaction as an immutable completion record (`run_completions`); an outbox delivers un-emitted records exactly once. Rules fire on them with an ordinary `event` trigger and conditions over `trigger.data.*`; the editor's trigger picker offers them under "Rules engine (a run finished)". An event that does not equal its completion record is refused (`run_event_unverified`); ingest and the webhook sink quarantine envelopes in the engine's namespace (`event_quarantine`). See docs/run-events.md.
- Event hop limit (d21): derived events carry `hops`; a firing on an event more than 8 derivations from an external one (or with a malformed count, or none on a derived internal event) is refused as the recorded skip `hop_limit`, so rules firing on each other's runs stop.
- Change-feed consumers initialise their cursor once, by insert, so two nodes starting together never skip changes between their two heads.
- Backups carry the run-event decision state with run history (consumption marks, decision records, firing intents, key reservations, runs, completions, in that scan order); a chain without these tokens takes a new snapshot first. A restore runs a reconciliation pass before any node starts: it re-opens every emitted completion whose event is missing (keyset-paged) for re-delivery under its assigned (immutable) event id, drops orphan key reservations (refunding a failed start's attempt), and re-drives finished runs, final skip decisions and failed intents whose dependants were not decided yet, with every chain cursor pinned first (decision records now carry a bounded trigger snapshot; without one the trigger is recovered from a run or intent of the rule or its predecessors, transitively, else the continuation is recorded in `chain_needs_review`, left unhandled for a retry that resolves it, and counted by `health_status`); the remaining limits are listed in docs/operations/backup.md. A refused run event is never marked consumed. A record whose event id is taken is parked with backoff and read due-first; legacy records without `blocked` are migrated. Quarantine records are bounded (one per id and reason, counted, 8 KiB payload and 256-byte field caps, a final 16 KiB check, 30-day TTL installed by every node and the API); a webhook carrying a reserved type answers `quarantined`.
- Rule field `counts_toward_budget` (default true; d21): false keeps the concurrency key's one active run but neither counts the rule's runs toward nor refuses them by the attempt budget. It needs a `concurrency_key` and cannot be combined with `max_attempts`; `rules describe` reads `outside the attempt budget`.

- Fixes from Codex's review of phase 2:
  - every node releases chain holds past their TTL, so the pending event fires; a late continuation of an expired or released hold keeps the pending event instead of coalescing it away;
  - `github.push` follows a re-fix's verified lineage back to the run an external event started, and every rule along it must be enabled (disabling the initiating trigger rule stops the push);
  - a single-workflow run approved by the 0.13.0 build (per-run pointer, record without a target) is judged and consumed through a narrow legacy path, so in-flight runs survive the upgrade;
  - comment intent reads only the comment's first token, so no Markdown (fences, indented or inline code, quotes, lists) can smuggle in an ask;
  - `sonar.gate_issues` pages hotspots and issues up to the cap, reports `total` and `omitted` across every type, sets `truncated` from them, and its note names "the first N of TOTAL".

- The event hop count crosses the events-cli bus inside `data` (`_culture_rules_hops`): events-cli 0.10.0's envelope has no `hops` field and refuses unknown ones, so every caused emission (human asks) failed to publish on a node with the `events` extra. The node's sink moves it in, its source moves it back on engine-sourced events.

### Changed

- `github.push` reports a nothing-to-push commit as done only after reading the PR as the App: a closed PR is `pr_not_open`, never a success.
- Describe vocabulary: the review verdict reads "recorded for its commit (github.push checks it)", the push "(only on ... an approving review of exactly that commit)", an agent with `require_commit` "must commit".
- d21 on top of the 0.13.0 cognitive-complexity pass (Sonar S3776): d21's additions live in that pass's helpers, and the ten d21 functions over 15 (bridge orphan cancel, final-gate lookup, chain-hold decline, decision settle, completion re-open, envelope derive, hook sink, rule describe, trigger recovery and the restore re-drive) are split into named helpers, each check, error and write in its old order; characterization tests pin the branches that were uncovered.

## [0.13.1] - 2026-10-08

### Fixed

- Variables editor: empty items (null or "") no longer make a list mixed, so an edited null in a number list saves a number (5, not "5"), an edited empty item in a boolean list must be true or false, and non-numeric text there is refused

## [0.13.0] - 2026-10-07

### Added

- PR fixer (plan pr-fixer-rule): four disabled-by-default rules sharing one `pr-fixer` workflow, shipped as importable data in docs/rules/pr-fixer/ with a variable seed script. Settled red checks or a trusted comment or review starts a wait, then an agent on the cultureagent Qwen bridge, a test gate with a diff guard, and a GitHub App push. Review threads are replied to and resolved, and the run link is posted. The rules fire only for repos in vars.fixer_repos.
- Shared variables: a fifth editor tab (Variables), `vars.<name>` in conditions and `$var` inputs, the CLI/API/MCP `variables` noun with list `add`/`remove`, and fail-closed evaluation. Saving, enabling, importing or restoring a variable rule is refused while an online node lacks the capability.
- Engine: `wait` steps (quiet period, head_unchanged guard, superseded runs), `retry_until` with `carry`, built-in code steps (`gate`, `action`, `github.threads`, `github.threads_addressed`), the rule `on_failure` action and `run.id`/`run.error.*` references.
- Per-PR concurrency keys with a shared attempt budget (max_attempts, reset on a human push or green checks, coalescing of deduplicated events). Runs can be cancelled when a rule is disabled: `rules stop-runs` and an editor prompt.
- GitHub: once-per-SHA checks settle (`github.pr.checks_settled`, recovered from stored completions, polled only on a node that can serve the App), PR facts (head/base repo, branch, SHA, draft, author) on every fixer trigger, PR-comment enrichment, and the `github.push` and `github.review_reply` action kinds.
- Bridge actors (cultureagent bridge protocol) with callbacks on the API, plus the test gate run as a separate OS user and the spark2 fixer install scripts and ops recipe (docs/operations/pr-fixer.md).
- Plain descriptions (d19): `rules describe` / `workflows describe` (CLI, MCP, `GET /rules/{id}/describe`, `GET /workflows/{id}/describe`) render a rule as `When / If / Run / On / Then / On failure / Key` lines and a workflow as numbered steps, built only from the config by a fixed vocabulary (`culture_rules/model/describe.py`, no AI). The editor shows them behind an (i) "About" button on every rule and workflow (list rows and the open rule's or workflow's title): a non-modal, keyboard-operable panel with the same lines in mono, and Copy.
- Agent review before every fixer push (d20): the `pr-fixer` loop is now agent, gate, an independent reviewer (`codex-reviewer`: Codex through the cultureagent codex bridge on spark, sandbox `read-only`, shipped as docs/rules/pr-fixer/actors/codex-reviewer.json) and a built-in `review` verdict step. The reviewer gets the gate's verified diff of the fix and returns `approve` or `request_changes` with findings; it runs only after a passing gate (or no gate). Requested changes become the next attempt's instruction within the same 3 tries; after three, the run hands back with the last findings. The verdict is parsed fail-closed (anything malformed, ambiguous, for another commit, or from a reviewer that wrote, is not read-only or is the implementer's actor or backend fails the run).
- `github.push` refuses every push unless the run's review record approves exactly that commit by a reviewer whose actor and backend differ from the implementer's (`review_missing`, `review_rejected`, `review_commit_mismatch`, `reviewer_is_implementer`). The check reads the store, never a param, so a workflow edited to skip the review pushes nothing.
- Engine: a step's `config.when` (a condition over its inputs) skips it when false; a `retry_until` loop's `config.explain` adds the last attempt's text to `loop_max_exceeded`. The gate reports its verified diff (`diff`, `diff_chars`, `diff_truncated`, cap `diff_max_chars`). A bridge actor with `sandbox: read-only` cannot be widened by a step (`sandbox_locked`), and `max_bound_input_chars` refuses inputs the bridge would cut (`bound_inputs_too_large`).
- Hardening of the d20 review after Codex's adversarial review: the gate builds and pushes ONE commit itself (the agent tip's tree on the PR head), so intermediate agent commits never leave spark2, and merges are guarded (`merge_commit`); binary files, mode changes, symlinks and submodule pointers make the diff incomplete (`diff_problems`), so Codex never runs and the try asks for a text-only fix; the reviewer brief lives in code and is locked on the actor (`instruction_locked`, digest checked); the reviewer must be an actor flagged `reviewer: true` on codex (`reviewer_not_allowed`) and the implementer is the agent step that made the gated commit; review records are immutable per attempt with a forward-only current pointer, bound to repo, PR, start and tip (`review_target_mismatch`), and `github.push` re-checks the approval right before `git push` (`review_changed`).
- Second hardening round (Codex): only a workflow whose definition digest is pinned in code (`TRUSTED_WORKFLOW_DIGESTS`) can push or record a review (`workflow_not_trusted`); the gate-built commit carries only engine-written metadata (App bot author and committer, an engine message, the PR head's dates); a diff that is not valid UTF-8 is incomplete; thread replies name the pushed commit; review record ids include the verdict step key and conflicting results for one try fail closed (`review_conflict`); `github.push` consumes the approval by compare-and-set right before `git push`, after which no verdict can revoke it (`review_consumed`).
- Third hardening round (Codex): the security fields of `codex-reviewer` and `github-app` are pinned as digests in code (`TRUSTED_ACTOR_DIGESTS`; `actor_not_trusted`; the `github-app` digest is the live actor's, its `repos` scope deliberately excluded; `python -m culture_rules.actors.trusted` prints digests); the gate builds the published commit first and tests exactly it; it checks `base_sha` against the PR's base read as the App (`base_mismatch`, `base_unverified`) and the record keeps the policy commit; identical verdict replays no longer read as conflicts, and a clash before the first pointer is a conflict.
- Fourth hardening round (Codex): trust is checked on the configuration that executes - the bridge adapter refuses to dispatch a pinned actor from an untrusted snapshot and records the digest and endpoint it used, the verdict requires that recorded digest, and `github.push` checks and uses one actor snapshot; `github.push` refuses `base_changed` when the PR's base differs from the reviewed one.
- Fifth round (Codex, robustness): `base_changed` re-arms the head's checks settle in a new generation (`rearm_settle`, at most `REARM_LIMIT` per head), so a fresh run gates and reviews against the new base; the actor router refuses soft-deleted actors before model conversion and adapters get the raw stored document as their security snapshot.
- Re-arm hardening (Codex confirmation pass): the settle's poll claim and completion compare-and-set include the generation; a re-arm is bound to the refused review record (`replayed` on a replay); a head armed by a refusal keeps the PR number and branch; the agent factory requires the raw stored document.
- Workflow canvas zoom (d19): pinch or ctrl/cmd + wheel, Zoom out / Zoom in / Fit to width buttons and `+` / `-` / `0` keys, 25%–200%. A plain wheel still scrolls the page, and button zooms do not animate under prefers-reduced-motion.

### Changed

- Replay previews evaluate shared variables like live matching.
- Resumed action steps keep the placement derived from their actor.
- SonarCloud code smells fixed on #17: composite test assertions split (S9073), one throwing call per `pytest.raises` (S5778), constants for duplicated literals (S1192), narrower or re-raised exception handlers (S5713, S5754), unused private parameters removed (S1172), a linear commit-identity regex (S8786), and the (i) About panel and canvas zoom group use native `<dialog>` / `<fieldset>` (S6819, S6848) with the same look and keyboard behaviour.
- SonarCloud cognitive complexity (S3776) on #17: 41 functions over 15 (the run engine's wait wakes, timers and settle, the checks settle re-arm, the bridge callback recorder, the review record and verdict, the gate's diff guard, firing, the GitHub push and webhook paths, the model checks, the CLI renderer and three web functions) split into named helpers, each check, error and write in its old order; characterization tests pin the branches that were uncovered.

### Fixed

- Engine: time queued behind a busy actor no longer eats a step's working time. A `blocked` step (actor at its concurrency cap) gets its full `timeout_s` from the dispatch the actor accepts, not from the first, blocked dispatch (live: the pr-fixer agent accepted at 17:40 timed out at 17:52 on a deadline set at 16:47). Waiting has its own bound, twice `timeout_s` from the first `blocked` (`QUEUE_LIMIT_FACTOR`), after which the step fails `queue_timeout` (replaces `blocked_timeout`, which consumed an attempt and queued again). The bound also holds while a re-poll left the step `pending` on a drained or unavailable node, never once it is `dispatching` (that work may have started).
- Engine: a queued step is re-asked with a backoff (5, 10, 20, 40, then every 60 s) instead of every 5 s from any node, and its run history records the spell once (`dispatched`, `blocked`, then its outcome); repeat polls only move `rev` and update the step's `queue` record (`since`, `deadline`, `polls`, `last_at`, `left_at`), so a long queue cannot grow the run document toward MongoDB's 16 MB cap. A guarded wake whose head lookup is `blocked` backs off the same way, records `wait_blocked` once, and fails `queue_timeout` past the same bound (twice the wait step's `timeout_s`, default 3600 s), checked in housekeeping on any node, drained included, so an expired wait never looks up the head again. On upgrade, a step (or guarded wake) queued by the previous engine, which has no queue record, is adopted (`queue_adopted`): its spell is dated from its old deadline minus `timeout_s` (the first blocked dispatch), else its first `blocked` / `wait_blocked` history entry, and one already past the bound fails `queue_timeout` without being asked again.

- The node install's default extras include `yaml`, so the test gate can read a repo's `culture.yaml` (the first live gate failed with `extra_missing`).

- The node unit no longer blocks a sudo gate run-as: `deploy/node/install.sh --gate-run-as PREFIX` writes `CULTURE_RULES_GATE_RUN_AS` into node.env (kept across reinstalls) and, for a sudo prefix, `NoNewPrivileges=false`. A node that starts with a sudo prefix under no_new_privs logs an error naming the fix, and the gate refuses `run_as_blocked`.
- The gate's setup and test commands no longer see the run-as account's name in their temp paths (lobes-cli#302). They run with `TMPDIR` and pytest's `--basetemp` (through `PYTEST_ADDOPTS`, so a repo's own `--basetemp` still wins) inside the gate's workspace. The workspace is now `culture_rules_gate.XXXXXXXXXX/` holding `checkout/` and `tmp/`, and is removed whole. Under the default basetemp, every `tmp_path` held `pytest-of-culture-fixer`, so a lobes-cli test asserting `-f` was absent from a dry-run output failed only in the gate.
- The gate no longer hides run-as errors: a failed worktree pack carries a bounded stderr tail, and a probe tells `run_as_failed`/`run_as_blocked` (the prefix itself cannot run) from `source_unavailable` (a missing commit).

## [0.12.1] - 2026-10-07

### Added

- `culture.yaml` declares the PR fixer test gate (`uv sync`, then `uv run pytest -n auto`). The gate is read from a PR's base commit, so it must be on `main` before the fixer can push to culture-rules PRs.

## [0.12.0] - 2026-10-05

### Added

- `discord.message` action ("Post a message on Discord"): actor, server and channel picked from what the bot can see; the channel can be mapped from the trigger to reply in place
- `GET /actors/{id}/discord/targets` and `culture-rules actors discord-targets <id>` (CLI and MCP): the servers and text channels a Discord app actor can post to, with private channels the bot was not added to marked

### Changed

- `message` is "Send a message on the mesh" only and takes no actor in the editor; a stored `message` naming a Discord actor still posts to Discord and is shown as a Discord message
- Action picker mapping fields use the real event data names (`repository`, `key`, `project`, `channel_id`, `content`, ...)
- docs/actors/discord.md: posting a message; the API needs the bot token injected for the channel list

## [0.11.4] - 2026-10-05

### Changed

- Delivery validation for the second mile filed in devague: 13 obligations on c32, c35, c41-c46; evidence e1-e14 (13 pass, 1 fail: one typeless event rule remains after migrate-typeless); behavioral deltas b1-b4 (injected hidden secrets, actor-machine placement, Access bypass as path apps, migrate-typeless disables rather than reaching zero)

## [0.11.3] - 2026-10-05

### Added

- `deploy/node/install.sh --secret NAME` (repeatable) injects grant secrets into the node unit
- `docs/actors/`: one setup guide per app actor (GitHub, Discord, Jira): creating or inviting the app, sealing secrets, injecting them, the actor definition, events, verification and troubleshooting
- Ops doc: injected app secrets, actor pinning, the two path-scoped Access bypass apps, the Jira gateway base

### Fixed

- App secrets work when sealed `--hidden`: a `grant:NAME` reference resolves first to `CULTURE_RULES_SECRET_<NAME>`, which the service unit injects with `grant run --inject` (as it already does for the Mongo URI); `grant get` refuses hidden secrets, so GitHub, Discord and Jira app actors could not authenticate
- A rule action through an actor that lives on a machine runs on that machine (where its secrets are injected), and only that machine's node holds the actor's Discord gateway lease
- `deploy/node/install.sh` keeps the installed MongoDB CA on an upgrade without `--ca-file` (it used to drop the line from node.env)
- CLI: a server-side dry-run (the migrations) no longer prints `would None None`

## [0.11.2] - 2026-10-04

### Fixed

- Node: one malformed rule document (or a stored `cron: null`) no longer stops the schedule, probe, firing or chain stage for every other rule on the host; it is logged and skipped
- Events: a non-JSON or legacy fan-in cursor no longer wedges ingest when events are waiting, and an idle reset is persisted so the warning is logged once
- GitHub App actions: a revoked installation token is re-exchanged once on 401; repo shape and App ids are checked before the private key is read; a deleted or disabled actor drops its cached key
- Message action: a Discord or mesh timeout is an unknown outcome and is not retried (a retry could post twice); a single-string `connection.channels` is one channel
- Editor: guided messages for the trigger/action validation codes, `not_implemented`, `replay_invalid` and `not_json`

## [0.11.1] - 2026-10-04

### Changed

- Ops doc: the migrations (rules migrate-typeless, runs backfill-ids) are merged and part of the rollout; the Jira webhook token is sealed as RULES_JIRA_WEBHOOK_TOKEN

## [0.11.0] - 2026-10-04

### Added

- Typed triggers (#5): event triggers require params.type (trigger_type_required); schedule triggers (stdlib 5-field cron, UTC or an IANA tz, DST-safe, one run per slot on the placed host, no backfill); probe triggers run an allow-listed runner command on a cron and fire on change or on a condition over the output
- App actors (kind app) for GitHub, Jira and Discord: declared events, probes and actions, connection secrets as grant:NAME references only
- Webhook receivers POST /hooks/github (X-Hub-Signature-256) and POST /hooks/jira (HMAC or URL token, issues refetched by key), exempt from Access/auth by exact path only, deduped on delivery id, answering before any rule runs; query strings are stripped from access logs
- Discord Gateway listener held by one node mesh-wide under a named lease (`discord-gateway:<actor>`), writing discord.message.created events; discord extra
- Action kinds message (Discord or mesh), github.comment (as a GitHub App; github extra), jira.comment, http.call (destination allowlist, private/tailnet ranges refused, pinned address, no redirects) and machine.command (runner CodeRunner with typed args), registered as node action ports
- Rule actions dispatch through the actor named in params.actor with that actor's limits; an unknown or disabled actor fails the run with actor_unavailable
- Self-authored events (our App, bot or service account) do not fire rules unless the trigger sets include_self; per-rule fire-rate cap trigger.params.max_fires_per_hour (default 60, schedule triggers uncapped) records rate_capped skips
- Direct workflow runs: POST /workflows/{id}/run and `workflows run` (CLI and MCP) with typed inputs validated against the declared ports, pinning a synthetic `adhoc:<workflow>` rule
- A human actor is created on first Access sign-in (id from the email, or linked to an existing human with the same params.email)
- `actors enrol-agents`: enrols the mesh agents listed in the Culture server manifest (server.yaml in the per-user Culture directory) as agent actors for this machine, disabling (never deleting) ones no longer listed
- `rules migrate-typeless` and `runs backfill-ids` (admin, dry-run by default)
- /health reports webhook delivery outcomes per actor and the Discord gateway holder and state
- Editor: typed trigger picker and action picker with mapping chips; Actors tab app connection, declarations and runner command editors; Workflows tab run form with typed inputs and outputs in place, full step properties, selectable in/out nodes with inputs, outputs, variables and description editors, deleted-workflow view with admin purge, guided errors with fix options
- deploy/node/install.sh (dry-run by default, offline wheelhouse) and ops docs for the cache rule, hook Bypass paths, GitHub App, Discord bot, Jira webhook, kill switches and the four-node upgrade order
- Optional extras github (cryptography) and discord (discord.py); every module imports with them absent

### Changed

- Run docs carry top-level rule_id and workflow_id; rule history and run lists filter in the store
- Heartbeat online threshold derives from the beat cadence (offline_after); a missing heartbeat counts as offline, an unreadable one as online
- WorkflowRef.inputs accepts {"$ref"} and {"$literal"} forms
- The chain feed skips its shared transaction when no rule depends on the finished rule; a legacy events cursor starts fresh; event subscription depth is configurable (CULTURE_RULES_EVENTS_DEPTH)
- Switches are disabled while a toggle is in flight

### Fixed

- An event trigger with no type no longer matches every event
- A predecessor decision written final in one step on another host now cascades to its dependants
- Tall workflows no longer overflow the canvas; the workflow list dot resolves actor placement to its machine

## [0.10.5] - 2026-10-03

### Added

- Action params accept explicit {"$ref": path} and {"$literal": value} forms; a $ref that can never resolve is refused at save (422 invalid_reference)
- Each node cycle redelivers human ask answers that were recorded but not delivered (e.g. a crash in between); `node run --once --json` reports a `redelivered` count
- docs/operations/pause.md: what a pause holds back and what it drops

### Changed

- Colleague, mesh and runner actors no longer claim cross-process idempotency: an attempt whose outcome is unknown (crash, resume, lost ack, timeout) now fails with unsafe_retry instead of running again; declare the step idempotent to retry automatically
- Adding, changing or removing a runner actor's params.commands is admin-only on create, update and import (403 runner_commands_admin_only)
- Registered runner commands that evaluate inline code (sh -c, python -c, node -e, perl -e, ... also behind env/sudo wrappers) are refused at run time
- `matches` refuses catastrophic-backtracking patterns at save (422) and treats a stored one as a recorded non-match; its input cap drops from 10,000 to 2,000 characters
- `!=` on a missing field is now false like every other comparison; write !(a == b) to match when the field is absent
- A retry after a failed attempt counts against the actor's concurrency cap and token budget
- Plain strings resolve as references only when their path fits a namespace (trigger envelope fields or event keys, `workflow.outputs.*`, `rules.<id>.outputs.*`); others, like `rules.yaml` or `trigger.sh`, stay literal

### Fixed

- A step's claim lease is renewed while its actor runs, and a lapsed claim is taken over only when the holder's heartbeat is stale or the step's deadline passed, so a long step no longer runs twice
- Engine nodes beat from their own thread, so a long step no longer makes its host look offline
- Answering a human ask frees the human actor's concurrency slot at once (it stayed held until the step deadline)
- Actor adapters no longer cache failed results, so retry policies re-run the work
- A predecessor settling during an engine pause no longer turns a waiting must/may-run-after dependant into a final skip; it is re-evaluated on resume
- Literal strings such as trigger.sh in workflow step config are no longer reported as trigger references; {"$ref": "trigger..."} in a workflow is
- The inline-code guard for runner commands strips interpreter version suffixes without a regex, so a hostile 10k-character argument is classified in linear time

## [0.10.4] - 2026-10-03

### Added

- Workflows tab: a left-pane list of every workflow (New workflow, machine dot, name, enable switch), aligned with the Rules list
- Rules tab: the create button reads "New rule" (it opens the "When does this happen?" form), like "New workflow"

### Changed

- Cleared every SonarCloud maintainability issue on the PR (508) SonarCloud maintainability issues: split composite test assertions and pytest.raises blocks, read-only React props, native fieldset/output/dialog elements instead of ARIA roles, and 33 cognitive-complexity splits in culture_rules and web with no behaviour change
- `Node` takes its probe/load-reader/engine-version/beat-interval settings as one `HeartbeatOptions` (14 -> 11 parameters)
- The workflow import reads files with `Blob#text` only (the FileReader fallback was dead code for every supported browser); the logo SVG is decorative and named by visually hidden text

### Fixed

- The multi-host chaos test no longer times out when the killed host never wins an action race (harness holds the survivors per run advance until the victim dies); exactly-once and no-loss held throughout
- A WorkflowsCreate test that raced the router on slower CI runners

## [0.10.3] - 2026-10-03

### Added

- Workflows tab: New workflow, in the head next to Import and as the empty state's primary action. It asks only for a name (Enter creates, Escape cancels), creates the workflow with POST /workflows (no steps; an id held by a live or soft-deleted workflow moves on to -2, -3, ...) and opens it on the canvas with the step + focused. API errors show inline in the form.

### Fixed

- Editor parity for workflows (spec: every workflow operation reachable from the editor, the CLI and the MCP server): the Workflows tab had no create, rename, enable/disable or delete. It now renames the workflow (a draft edit written by Save), enables and disables it (POST /workflows/{id}/enable|disable), and deletes it softly with Undo (DELETE, then POST /workflows/{id}/restore); deleting a workflow a rule still uses keeps it and names the conflict.

## [0.10.2] - 2026-10-03

### Fixed

- Every API response now carries Cache-Control: no-store (API reads, 401/403 envelopes, unknown API paths, the event stream); the HTML shell is private, no-cache and content-hashed /assets are private, immutable. Cloudflare was serving a 15-minute-old /api/machines from its edge cache, so newly enrolled machines were missing from Statistics, and a shared cache could hand one principal's answer to another.

## [0.10.1] - 2026-10-03

### Fixed

- `culture-rules node run` no longer dies at startup against the real events-cli: events-cli rejects the raw MQTT filter `#` and has no catch-all pattern, so the node now registers one durable subscription per event-type depth (`*`, `*.*`, ... up to 4 segments) and drains them as one source. Any events-cli setup failure (rejected subscription, unreachable broker) now degrades the node to running without ingest instead of crashing it, and broker drains use a positive timeout (events-cli rejects 0).
- `/health` reports the node named by the new `CULTURE_RULES_NODE_NAME` (or `serve --node-name`) instead of `socket.gethostname()`; `node run` defaults `--host` to the same variable before the short hostname.
- `culture-rules mcp` without the `mcp` extra exits 2 with the install hint instead of 1 (anyio/mcp.server.stdio imports now raise `ServerExtraMissing`).
- `culture-rules serve` with a missing or unreachable store exits 2 naming `CULTURE_RULES_MONGO_URI` and `pip install 'culture-rules[store]'` instead of 1; under `--json` stderr holds only the JSON error.
- The web Statistics `#agent-state` test asserts `status` reaches `ready` instead of an always-true check.

## [0.10.0] - 2026-10-03

### Added

- Rules engine library `culture_rules`: typed model + JSON Schemas (rule, workflow, action, actor, machine, placement), a dependency-free condition evaluator, rule matching (all-fire, exclusive groups, supersede, must/may-after with explicit exports), placement by machine, actor or requirement, exactly-once claims, a persisted run executor with pinned versions, retries, bounded loops and pause/drain/cancel, append-only audit and soft delete/restore/purge.
- Storage port with an in-memory adapter and a MongoDB replica-set adapter (majority writes, change streams, TLS/auth, typed transient errors); deploy artifacts and runbook for a spark/thor/orin replica set with spark2 non-voting.
- Actors: agent (colleague work --json, correlation-matched mesh tasks), code runner (registered argv commands, admin-only sandboxed inline scripts), human asks (id-bearing event, exactly-once answer), per-actor budgets and concurrency caps, grant: secret references.
- Engine node daemon `culture-rules node run`: heartbeat with platform probe, events ingest, placed and shared trigger consumers, rule chaining re-evaluation, executor loop, run summaries.
- HTTP API under the optional `server` extra with a committed `api/openapi.json`, Cloudflare Access JWT on a loopback listener plus service tokens on the LAN listener, viewer/editor/admin roles, SSE live updates, replay, rule history, repo-backed export/import.
- CLI noun groups (rules, workflows, actors, machines, runs) over the API from one command registry, dry-run by default with --apply; `serve`, `node` and `mcp` verbs; MCP server under the optional `mcp` extra.
- Web editor (Vite + React + @xyflow/react) with four tabs — Rules, Workflows, Actors, Statistics — following the chosen design canvas; shipped inside the wheel and served by the API.
- Encrypted, versioned S3 backups with a restore drill (`backup` extra); cloudflared/rules.culture.dev runbook; observability (health, JSON logs, run-id propagation).
- Delivery artifacts: spec, plan, split plan and delivery summary under docs/; multi-host chaos tests; surface parity test; CI web job (typecheck, vitest, palette validation, Playwright, webglass) and a 60% coverage floor.

### Changed

- README, CLAUDE.md and the harness prompt files describe the shipped four-tab design and the CLI/MCP/API/node surface instead of a scaffold.

## [0.9.1] - 2026-10-02

### Changed

- `CLAUDE.md` expanded from the bootstrap seed into the full runtime prompt via `/init`, grounded in build brief #1 and product-model/UX issue #2: domain model (rule/condition/workflow/action/actor), settled constraints, planned shape, build pitfalls, exact CI commands, CLI contract, harness editing rules, worktree and memory conventions.
- `README.md` rewritten to describe the rules engine and its three-tab editor (planned) instead of the template; skill count corrected (19, not 11); template-only "Make it your own" section removed.
- `QWEN.md`, `AGENTS.override.md` and `AGENTS.colleague.md` now describe culture-rules (status: scaffold) rather than "a clonable template", and no longer point at the removed "Cloning this template" section of `CLAUDE.md`.

## [0.9.0] - 2026-09-06

### Added

- **Four agent harnesses, each reading exactly one root file.** Claude
  Code→`CLAUDE.md`; Pi/`associate`→`AGENTS.override.md` (context) plus
  `.pi/SYSTEM.md` (system prompt, which *replaces* Pi's default);
  colleague→`AGENTS.colleague.md`; Qwen Code→`QWEN.md`. Deliberately **no**
  `AGENTS.md` — `AGENTS.override.md` is what stops Pi inheriting `CLAUDE.md`.
- One skill tree, four loaders: `.qwen/skills`, `.colleague/skills` and
  `.pi/skills` are relative symlinks onto `.claude/skills`. No forked scripts,
  no duplicated docs.
- `docs/harness-selection.md` (the two selections), plus
  `docs/automation-contract.md` and `docs/harness-invocations.yaml` (the four
  forced invocations as a machine-readable contract), and
  `docs/harness-verification.md` (the instrumented run).
- `scripts/harness-smoke.py` — a per-harness CI check that fails when **any one**
  of the four configs is broken, so three-quarters of a clone cannot rot
  unnoticed. A skipped check is reported as not-verified, never as a pass.
- `scripts/scan-secrets.py` — CI gate against committed credentials and
  non-localhost endpoints, with planted-secret tests proving it catches.

### Changed

- `culture.yaml` declares `backend: claude`. Because no code path rewrites that
  key, the template's declaration is what every clone inherits — the previous
  `colleague` value is why ~30 siblings carry a backend disagreeing with their
  seeded prompt file.
- `backend-fingerprints.yaml` re-synced from steward: list-valued prompts, so
  `acp` accepts `QWEN.md` and `colleague` accepts `AGENTS.override.md` and
  `.pi/SYSTEM.md`.

### Fixed

- `CLAUDE.md`, `README.md`, `QWEN.md`, `AGENTS.override.md`,
  `AGENTS.colleague.md` and `docs/skill-sources.md` had claimed this repo was a
  colleague resident, contradicting `culture.yaml`. Every harness prompt now
  names `backend: claude` / `CLAUDE.md` as the mesh resident, while stating
  that its own harness stays interactively available regardless.
- `.pi/settings.json`'s `skills` key is **inert** — that key belongs to a
  `package.json` manifest, not `settings.json`. Syscall instrumentation on a
  fresh clone: settings alone opened **0** `SKILL.md`; the `.pi/skills` symlink
  opened **19**. Replaced with the symlink, settings file removed.
- `doctor` no longer accepts an interactive harness's prompt file as the mesh
  resident's. Four harnesses ride three backend names, so `AGENTS.override.md`,
  `.pi/SYSTEM.md` and `QWEN.md` are *recognized* under `colleague`/`acp` — but
  the Culture daemon reads exactly one file per backend, and a clone carrying
  only Pi's files under `backend: colleague` used to report healthy with no
  resident prompt at all. `prompt_file_present` now requires the resident
  prompt; the others are reported by a new `harness_prompts` info check.
- `scan-secrets.py` closes three evasions: values containing `@`/`:`/`%`/`=`/`?`
  are now matched in full instead of stopping at a base64-ish alphabet (a
  quoted JSON key is matched too, which it never was); the placeholder
  exemption is a whole-value judgement, so a high-entropy literal merely
  *containing* `fake`/`example` is still reported; and endpoint hosts are
  parsed with `urlsplit`, so a bracketed IPv6 authority such as
  `http://[2001:db8::1]:8080` can no longer slip past the localhost allowlist.
- `harness-smoke.py`: a live probe is satisfied by **stdout only** (stderr
  noise mentioning `yes` or a prompt filename no longer counts as an answer,
  and a yes/no probe must answer exactly `yes`); a nonzero exit from `steward
  doctor` or `guild create` can no longer reach a passing branch on
  success-shaped JSON; failure/skip/waiver diagnostics go to stderr, leaving
  stdout to results; and an unknown `--stage` exits 1 (user error) rather than
  argparse's 2 (reserved for environment failures).

Known gaps carried into this release (not a changelog category — recorded
here so the release is not read as claiming more than it delivers): colleague
loads **0 of 19** skills from the nested tree, blocked on two upstream defects
filed with a reproduction as
[`agentculture/colleague#494`](https://github.com/agentculture/colleague/issues/494)
(the template ships the correct shape regardless); and retrofitting
already-provisioned siblings is an explicit **non-goal**, so
`culture-rules#25` stays open for the existing fleet.

## [0.8.0] - 2026-09-05

### Added

- **`validate-delivery` skill** (origin `devague`, re-broadcast by
  `guildmaster`) — the validation leg between `/assign-to-workforce` and
  `/summarize-delivery`: run the confirmed plan's behavioral tests agent-side,
  then file obligations, evidence, and behavioral deltas. Record-only; the
  `devague` CLI never runs a test.
- **`scripts/` wrappers for the five prompt-only workflow skills** — `scope`,
  `challenge`, `deviate`, `validate-delivery`, `summarize-delivery`. Each
  forwards its arguments to the `devague` CLI verbatim, so upstream owns the
  surface. Every clone now ships a complete, convention-clean skill directory
  instead of inheriting the script-less shape.

### Changed

- **Re-synced all eight `devague`-origin workflow skills** — `scope`, `think`,
  `challenge`, `spec-to-plan`, `assign-to-workforce`, `deviate`,
  `validate-delivery`, `summarize-delivery` — from devague `0.24.1`
  (`ec15362`), matching guildmaster's canonical copies. Notable upstream
  content: `/scope` fans out to read-only exploration subagents at 5+ candidate
  surfaces, and `assign-to-workforce split-plan --write` persists a durable
  gate-2 record.
- **All eight `SKILL.md` files are now byte-verbatim with upstream.** devague
  ships `type: command` on all eight itself, so nothing is added to the
  frontmatter here. The only divergence is the five wrapper scripts, which are
  additions, not edits.
- **`docs/skill-sources.md` updated for the re-sync** — count corrected from
  seven skills to eight (`validate-delivery` had no row), all eight rows
  repointed to `../guildmaster/.claude/skills/`, and pins refreshed to devague
  `0.24.1`.
- **The 2026-07-15 "vendor directly from devague" divergence is superseded.**
  That decision existed to keep guildmaster's `scripts/*.sh` wrappers out of
  this repo. The wrappers are now wanted: without them a clone ships a
  `SKILL.md` with no sibling `scripts/` and fails a
  `test_skills_convention`-style gate (guildmaster#95). The old section is
  retained, marked superseded, with its stale re-sync recipe replaced — that
  recipe would have deleted the wrappers this release adds and skipped
  `validate-delivery` entirely.

### Fixed

- **`scope.sh` usage advertised an invalid claim kind** — `--kind non-goal`
  (hyphen) is rejected by `devague capture`, which accepts `non_goal`. Anyone
  copying the wrapper's usage line got `invalid choice: 'non-goal'`. Corrected
  in both this repo and guildmaster.

## [0.7.0] - 2026-08-24

### Added

- **`resume <task-id|last> [--detach]` verb** in `ask-colleague` — pick a cut / timed-out / SIGTERM'd run back up from its persisted artifact, continuing on the original `colleague/<id>` work branch.
- **Per-seat thinking effort** in `ask-colleague` — `--effort` (acting seat), `--seat-effort S=R` (any seat), `--role NAME` (colleague#416). Rule of thumb: `--effort off` for small well-specified briefs, default for ordinary work, `xhigh` for open-ended judgement.
- **Review diff front-loading** — `ask-colleague review` embeds a filtered, bounded diff directly in the prompt instead of relying on the colleague run to fetch it.

### Changed

- **`ask-colleague` re-vendored byte-verbatim from `agentculture/colleague` @ 1.63.0** (cite-don't-import) — all five files (`SKILL.md`, `scripts/ask-colleague.sh`, `prompts/{explore,review,write}.md`). Every repo scaffolded from this template (`guild create` instantiates it) shipped the Qwen3.6-era wrapper until now.
- **Default colleague model is `unsloth/Qwen3.8-27B-NVFP4`** (was the Qwen3.6 pin). The lobes gateway on `:8001` no longer serves 3.6, so the previous default only worked via colleague's auto-refresh warning path.
- **`docs/skill-sources.md` ledger row** for `ask-colleague` updated to the 1.63.0 sync (was `2026-06-12 (colleague 1.7.0, direct)`) and its verb list extended with `plan` / `resume` / the pilot verbs.

## [0.6.1] - 2026-07-20

### Added

- **Worktree location convention** in `CLAUDE.md` — every worktree you create
  by hand (workforce fan-out lanes, scratch checkouts) lives in
  `../.worktrees.culture-rules/<name>/`, one
  repo-named directory beside the checkout, replacing a shared `../worktrees/`
  folder. This workspace holds many sibling projects, so a generic shared
  folder accumulates orphaned trees from several repos at once with nothing
  indicating ownership — a stale-tree sweep can't tell a live lane from junk.
  Matches the convention already documented in sibling repo `reachy-mini-cli`.
  Adds branch-prefix guidance (scope the prefix to the work; plain `agent/*`
  collides with leftovers from earlier fan-outs and fails `git worktree add
  -b`), and notes that the vendored `assign-to-workforce` skill uses both the
  shared path *and* `agent/<task-id>` branches in its fan-out example — it is
  cited verbatim and must not be edited, so both are overridden when following
  it. Teardown guidance names `git worktree remove <path>` as the verb that
  actually deletes a worktree; `git worktree prune` only clears metadata for
  directories that are already gone. Tool-managed throwaways are explicitly
  out of scope: `ask-colleague`'s read-only verbs create a detached worktree
  under `${TMPDIR:-/tmp}` and reap it on an EXIT trap, so they never persist
  to need an owner.

## [0.6.0] - 2026-07-18

### Added

- **Four devague-origin skills re-vendored into `.claude/skills/`**
  (cite-don't-import), synced to the fixed devague source
  (devague#74/#75/#76):
  - `challenge` — a risk-scaled blind-spot discovery pass that runs between
    `/think` and `/spec-to-plan`, routing findings back through the existing
    deterministic moves as human-adjudicated proposals.
  - `scope` — the idea→scope leg that surveys the surfaces an idea touches
    before framing, seeding the Announcement Frame with provenance-backed
    boundary/non-goal/assumption claims.
  - `deviate` — stops an in-flight `assign-to-workforce` run when execution
    must diverge from the confirmed plan and records the divergence as a
    first-class, append-only deviation record.
  - `summarize-delivery` — closes the loop after an `assign-to-workforce`
    run with a planned-vs-actual accountability artifact.

  These four originate in `devague` and are re-broadcast via guildmaster; see
  `docs/skill-sources.md` for provenance.

## [0.5.0] - 2026-06-24

### Added

- **Memory-discipline "Conventions and workflow" section in `CLAUDE.md`** — a
  per-task *recall-before / remember-after* convention (scope localized to this
  repo's nick) so the vendored `remember` / `recall` skills are actually used,
  not just present: `/recall` before non-trivial work to build on prior
  decisions instead of re-deriving them, and `/remember` when a non-obvious
  decision, constraint, fix-and-why, or hard-won gotcha surfaces. The section
  documents this repo's memory as **in-repo and public** — records resolve to
  `<repo-root>/.eidetic/memory` (committed, team- and mesh-shared). Inserted
  idempotently (skipped if already present), slotted under an existing
  "Conventions and workflow" heading when one exists, else appended.

### Changed

- **Refreshed the `remember` + `recall` wrappers from eidetic-cli 0.10.0**
  (cite-don't-import) — picks up eidetic's **project-local store default**: the
  files backend now resolves per record by visibility — PUBLIC records inside a
  git repo go to `<repo-root>/.eidetic/memory` (committed, team-shared), PRIVATE
  records (or any record outside a repo) go to `$HOME/.eidetic/memory` (never
  committed), an explicit `EIDETIC_DATA_DIR` still wins, and recall reads both
  stores and merges. Also carries the 0.9.3 hardening (interactive-stdin guard,
  `help` as a search term, SIGPIPE-safe suffix parsing). **Recipe policy
  override (the wrappers here are NOT byte-verbatim):** the injected default
  visibility is flipped from eidetic's `private` to **`public`**, so a plain
  `/remember` lands the note in `./.eidetic/memory` in this repo, kept as part
  of the repo — pass `--visibility private` to route a record to `$HOME`
  instead. `remember` drives `eidetic remember` (idempotent upsert of one JSON
  record or an NDJSON batch on stdin); `recall` drives `eidetic recall` with
  four search modes (exact / approximate / keyword / hybrid). Each `SKILL.md` is
  localized only in the illustrative `--scope <nick>` examples (Provenance keeps
  "First-party to eidetic-cli"). Runtime dep: the `eidetic` CLI on PATH (else a
  local eidetic-cli checkout with `uv`) — **`eidetic >= 0.10.0`** for the
  in-repo routing; on an older CLI the public records still work but are stored
  in `$HOME/.eidetic/memory` instead of in-repo. Propagated by rollout-cli's
  `eidetic-memory` recipe.

## [0.4.0] - 2026-06-23

### Added

- **Vendored the `remember` + `recall` memory skills from eidetic-cli**
  (cite-don't-import) — the write/read halves of eidetic's shared
  `$HOME/.eidetic/memory` surface, so this agent (Claude and its colleague
  backend) can persist facts across sessions and recall them later, sharing
  one store.
  `remember` drives `eidetic remember` (idempotent upsert of one JSON record or
  an NDJSON batch on stdin, dedup by id + content hash); `recall` drives
  `eidetic recall` with four search modes — exact / approximate / keyword /
  hybrid — each hit carrying text, full provenance metadata, a relevance score,
  and a freshness signal. The `.sh` wrappers are byte-verbatim from eidetic-cli
  (their first-party origin); each `SKILL.md` is localized only in the
  illustrative `--scope <nick>` examples (Provenance keeps "First-party to
  eidetic-cli"). Both default to this agent's PRIVATE scope, reading the suffix
  from `culture.yaml`. Runtime dep: the `eidetic` CLI on PATH (else a local
  eidetic-cli checkout with `uv`). Propagated by rollout-cli's `eidetic-memory`
  recipe.

## [0.3.4] - 2026-06-20

### Fixed

- Identity docs and self-description strings still claimed `backend: claude`
  (prompt file `CLAUDE.md`), but this template was promoted to a colleague
  resident in #14/#15: `culture.yaml` declares `backend: colleague` (Qwen) with
  `AGENTS.colleague.md` as the resident prompt. Corrected the stale claim in
  `CLAUDE.md` (Identity section), `README.md`, `docs/skill-sources.md`, and the
  two CLI description strings (`overview` artifacts and `explain doctor`). The
  `doctor` backend→prompt-file mapping and the tests were already on
  `colleague`; this aligns the prose and self-description with them.

## [0.3.3] - 2026-06-20

### Fixed

- pyproject.toml: correct the `license` field and PyPI classifier from MIT to
  Apache-2.0 to match the `LICENSE` file. The README License section was already
  corrected in 0.3.2, but the package metadata was missed; the built wheel now
  reports `License-Expression: Apache-2.0`.

## [0.3.2] - 2026-06-18

### Added

- ask-colleague skill: `monitor`/`guide`/`stop` pilot verbs plus a `--watch`
  flag to dispatch, watch the live feed of, send mid-flight guidance to, and
  cooperatively stop a running colleague flight (re-vendored from colleague).

### Changed

- README: correct the License section from MIT to Apache 2.0 to match the
  `LICENSE` file.

## [0.3.1] - 2026-06-13

### Changed

- CLAUDE.md: add a convention to reach for the `ask-colleague` skill reflexively
  for explore/review/write/grade — read-only `review`/`explore` are always safe;
  side-effecting `write` needs the user's go-ahead.

## [0.3.0] - 2026-06-13

### Added

- AGENTS.colleague.md resident prompt file (backend colleague <-> AGENTS.colleague.md)

### Changed

- Promote agent identity to a colleague resident: culture.yaml backend
  claude -> colleague with a pinned model. The `doctor` backend-consistency
  map gains `colleague` -> AGENTS.colleague.md.

## [0.2.1] - 2026-06-12

### Changed

- **Re-vendored the `ask-colleague` skill from colleague (now 1.7.0, up from the
  0.39.2 sync)** — the wrapper had drifted multiple releases behind origin. Picks
  up the `clean` verb (reap stale/corrupt `colleague/*` branches + orphaned
  `.colleague/` artifacts a crashed run left behind), the `--json` flag on every
  verb (result JSON on stdout, diagnostics/digest on stderr), the
  `_colleague_via_uv` local-dev resolution that honors `--repo`, and the
  tri-state (0/1/2) exit-code contract. `scripts/ask-colleague.sh` + `prompts/`
  are byte-identical to the origin; `SKILL.md` diverges only in the one
  consumer-identifying Provenance clause (`culture-rules vendors from
  guildmaster`). `docs/skill-sources.md` sync row updated to
  `2026-06-12 (colleague 1.7.0, direct)`. Refs: colleague#183, #186.

## [0.2.0] - 2026-06-06

### Added

- **`ask-colleague` skill** (`.claude/skills/ask-colleague/`) — the first-party front door to the `colleague` CLI (the renamed `convertible`). On top of `explore` / `review` / `write` it adds a `feedback` verb (grade a finished work item — the ROI loop), and `write` now **previews by default** in a throwaway worktree (no side effects) unless `--apply` / `--pr` is given. Reach for it reflexively — `review` for a diverse second opinion on a committed diff before opening a PR, `explore` for a fresh read of an unfamiliar area.

### Changed

- **Replaced the `outsource` skill with `ask-colleague`.** `outsource` was renamed to `ask-colleague` upstream ([colleague#148](https://github.com/agentculture/colleague/pull/148)). Because guildmaster has not re-broadcast the rename yet (its kit still ships the old `outsource`), `ask-colleague` is vendored **directly from the sibling `colleague` checkout** rather than from guildmaster — a tracked local divergence recorded in `docs/skill-sources.md`, parallel to the `agex` → `devex` one. Vendored verbatim except one consumer-identifying clause in the Provenance paragraph.
- **Ledger + CLAUDE.md + `.gitignore`:** point `docs/skill-sources.md` and the CLAUDE.md Skills section at `colleague` / `ask-colleague`, swap the *optional* runtime prerequisite `convertible` → `colleague` (env prefix `CONVERTIBLE_*` → `COLLEAGUE_*`, with the legacy names kept as a deprecated fallback), and gitignore the `.colleague/` run-artifact dir the skill writes (plus the stale `.agex/`).

## [0.1.4] - 2026-05-31

### Added

- **Vendor the `outsource` skill** (`.claude/skills/outsource/`) from
  guildmaster's canonical copy (origin
  [`agentculture/convertible`](https://github.com/agentculture/convertible),
  re-broadcast via guildmaster — guildmaster
  [#51](https://github.com/agentculture/guildmaster/pull/51)). Every agent
  cloned from this template now inherits the ability to hand a scoped task to a
  *different* engine/mind: `explore` (read-only investigation), `review` (a
  diverse second opinion on the committed diff), and `write` (delegate a small
  implementation). `explore`/`review` run isolated in a throwaway `git worktree`;
  `write` refuses a dirty tree. Fulfils
  [#8](https://github.com/agentculture/culture-rules/issues/8).
- **Ledger + CLAUDE.md:** record `outsource` in `docs/skill-sources.md`
  (origin = convertible, re-broadcast via guildmaster; vendored verbatim — it
  already carries `type: command`) and document its *optional* runtime
  dependency on the `convertible` CLI (the skill exits with an install hint if
  absent, so a clone that never uses it is unaffected).

### Changed

### Fixed

## [0.1.3] - 2026-05-31

### Changed

- Expanded the clone-and-rename instructions in `CLAUDE.md`: added `README.md` to
  the rename targets and a portable `git grep` discovery command so a cloner can
  find every occurrence of the template name (hard-coded in ~100 places across the
  package, including the CLI command files and `_ISSUES_URL` in
  `culture_rules/cli/__init__.py`) rather than renaming by hand.
- Synced `README.md`'s "Make it your own" checklist with `CLAUDE.md`: it now lists
  `README.md` itself as a rename target and points to `CLAUDE.md`'s discovery
  command as the authoritative procedure, so the two onboarding checklists no
  longer drift.

## [0.1.2] - 2026-05-30

### Changed

- Renamed the PR-lifecycle CLI references `agex` / `agex-cli` to `devex` (same
  tool, new name) across `CLAUDE.md`, `docs/skill-sources.md`, `.gitignore`, and
  the vendored `cicd`, `assign-to-workforce`, and `communicate` skills — the
  `cicd` scripts now invoke `devex pr`.
- Logged the vendored-skill in-place patch as a local divergence in
  `docs/skill-sources.md`; the matching canonical rename is tracked upstream for
  guildmaster in
  [agentculture/guildmaster#48](https://github.com/agentculture/guildmaster/issues/48)
  so a future re-sync reconciles cleanly.
- Aligned the documented `devex` version floor to `>=0.21` across the vendored
  `cicd` `SKILL.md` and `workflow.sh` install hint (were `>=0.1`), matching
  `docs/skill-sources.md` and the `await`-era feature set; flagged upstream on
  guildmaster#48.

### Fixed

- SonarCloud now reports code coverage — added `relative_files = true` to
  `[tool.coverage.run]` so `coverage.xml` emits repo-relative paths that map to
  `sonar.sources=culture_rules` (absolute / `.venv` paths were dropped
  as unmappable). Mirrors the sibling `convertible` setup.

## [0.1.1] - 2026-05-26

### Changed

- **CI gates on the SonarCloud quality gate**
  ([issue #3](https://github.com/agentculture/culture-rules/issues/3)) —
  added `sonar.qualitygate.wait=true` to `sonar-project.properties` so a failing
  gate fails the `test` job when `SONAR_TOKEN` is set. Token-less repos and fork
  PRs remain green (the scan step is guarded by `if: env.SONAR_TOKEN != ''`).

## [0.1.0] - 2026-05-26

### Added

- **Onboarded into the AgentCulture mesh** ([issue #1](https://github.com/agentculture/culture-rules/issues/1)).
- **Agent-first CLI** cited from teken's (`afi-cli`) `python-cli` reference
  (`teken cli cite`) — verbs `whoami`, `learn`, `explain`, `overview`, `doctor`,
  and the `cli` noun group. Runtime is self-contained (`dependencies = []`);
  `teken>=0.8` is a dev dependency only. Passes the seven-bundle agent-first
  rubric (`teken cli doctor . --strict`). `doctor` checks the agent-identity
  invariants (prompt-file-present, backend-consistency, skills-present).
- **Mesh identity**: `culture.yaml` (`suffix: culture-rules`,
  `backend: claude`) and the matching `CLAUDE.md` prompt file.
- **Canonical guildmaster skill kit** (11 skills) vendored under
  `.claude/skills/` (cite-don't-import): `agent-config`, `assign-to-workforce`,
  `cicd`, `communicate`, `doc-test-alignment`, `pypi-maintainer`, `run-tests`,
  `sonarclaude`, `spec-to-plan`, `think`, `version-bump`. Every `SKILL.md`
  carries `type: command` (load-bearing for the culture/claude backend);
  `cicd` / `communicate` consumer-identifying prose adapted, all script bodies
  verbatim. Provenance in `docs/skill-sources.md`. Three skills (`think`,
  `spec-to-plan`, `assign-to-workforce`) originate in `devague`, re-broadcast
  via guildmaster.
- **Build + deploy baseline**: `pyproject.toml` (hatchling), `tests/` (pytest,
  xdist, coverage), `.github/workflows/{tests,publish}.yml` (CI rubric/lint gate,
  PyPI Trusted Publishing), `.flake8`, `.markdownlint-cli2.yaml`,
  `sonar-project.properties`, and `.claude/skills.local.yaml.example`.

### Changed

### Fixed
