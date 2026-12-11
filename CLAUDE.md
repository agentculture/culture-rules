# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

`culture-rules` is the **rules engine for the AgentCulture mesh**: rules →
conditions → workflows → actions, carried out by actors (agents, humans,
code, …). It ships as one PyPI distribution, `culture-rules`, whose import
package is `culture_rules`. Its backend is Python, and its visual editor is
a Node.js + React Flow (`@xyflow/react`) app in `web/` with four tabs:
**Workflows | Actors | Variables | Statistics**. There is no Rules tab: the
editor folds each rule into the workflow it starts, as an entry point
(spec `docs/specs/2026-10-09-editor-rules-folded-into-workflows-three-views.md`).

**Status: the first mile is built and shipped** (PR #4, merged to `main`: the
engine, API, node, CLI, MCP server, editor and ops docs exist on disk), and
the **second mile** (issues #5–#7) is built on `rules/second-mile`. guildmaster provisioned the
repo from `culture-agent-template`; the build then followed the devague
plan. What exists today:

- **`culture_rules`** is the library: `model`, `engine`, `actors`, `events`,
  `machines`, `ops`, `store`, `io`, plus `auth` and the `client`.
- **The engine node daemon** (`culture-rules node run`, `culture_rules/node`,
  approved deviation d3): heartbeat and probe, event ingest, placed and
  unplaced triggers, the executor loop, actor adapters with limits, and the
  run reporter. It talks to the store directly.
- **The HTTP API** (`culture_rules/server`, the `server` extra). The
  contract is pinned in `api/openapi.json`. Auth is Cloudflare Access on a
  loopback listener, service tokens on a LAN listener, and roles.
- **The CLI** over the API: the noun groups `rules`, `workflows`, `actors`,
  `actions`, `steps`, `machines`, `runs` and `rollout`, plus `serve`, `node` and `mcp`, alongside the
  identity verbs. Writes are dry-run by default, `--apply` commits. The model
  verbs are `actors enrol-models|references|disable` and `workflows
  repoint-actor` (below).
- **The MCP server** (`culture-rules mcp`, the `mcp` extra) serves the same
  verbs as tools. A parity test keeps CLI and MCP identical.
- **The web editor** in `web/`, built into the wheel as
  `culture_rules/web_dist` and served by the API. CI has a `web` job.
  Rules are folded into Workflows; it is an editor change only, and rules
  keep their stored shape in the engine, API, CLI and MCP:
  - `/workflows` is an overview of full-width cards, one per workflow (name,
    description or "No description yet", step count including loop bodies,
    apps touched), with New workflow and New rule; deleted workflows are
    restored or purged from the CLI/MCP only;
  - an open workflow has a compact pane (a search box and workflow names)
    that collapses to a rail; its header carries the enable switch and,
    when continuations link it, "See it as one chain";
  - a workflow opens in one of three views, kept per viewer in
    localStorage: **Simple** (the default: the description and "How it
    runs", the API's paragraph; a step opens its panel for the one-line
    description and notes, a rule sentence opens that rule's entry-point
    editor), **Detailed** (the workflow's notes on top, the canvas with its
    legend, and the entry-point and Then editors) and **Debug** (every
    port, type and reference, with upstream and downstream highlighting);
  - a save sends the workflow's `revision`; a stale one reads "This
    workflow changed since you opened it" with Reload;
  - a value every entry point's rule holds identically shows once; editing
    it writes rule by rule, re-reading each rule first and skipping one
    changed meanwhile;
  - New rule gives the rule a stored workflow with no steps at once (D7);
  - old `/rules` and `/rules/<id>` links redirect to the workflow.
- **Ops docs** in `docs/operations/` (replica set, backup, rules.culture.dev)
  and the executed walkthrough in `docs/demo.md`.
- **Second mile** (spec `docs/specs/2026-10-03-culture-rules-second-mile.md`):
  - typed triggers: `event` needs `params.type`; `schedule` (stdlib cron,
    UTC or an IANA tz); `probe` (a runner command on a cron, fires on
    change or a condition);
  - `app` actors for GitHub, Jira and Discord with webhook receivers at
    exactly `POST /hooks/github` and `POST /hooks/jira`, plus a Discord
    Gateway listener held by one node under a named lease;
  - action kinds `message` (on the mesh), `discord.message` (server and
    channel picked from what the bot can see,
    `GET /actors/{id}/discord/targets`), `github.comment` (as a GitHub App),
    `jira.comment`, `http.call` (destination allowlist) and
    `machine.command`, dispatched through the actor in `params.actor`;
  - direct workflow runs (`workflows run`), a human actor on first sign-in,
    `actors enrol-agents`, `rules migrate-typeless`, `runs backfill-ids`;
  - the editor's trigger and action pickers, Actors app and command
    editors, and the Workflows run form, step panel and in/out editors.
- **Daily newspaper** (#53, spec `docs/specs/2026-10-11-daily-newspaper.md`,
  setup `docs/operations/newspaper.md`, actor guides in `docs/actors/`):
  - `email` and `search` app surfaces (sender domain `culture.dev` or
    `jetson-ai-lab.org`, a recipient allowlist);
  - action kinds `email.send` (Resend), `search.web` (Brave),
    `llm.complete` (an OpenAI-compatible endpoint on an `agent` actor, with
    a brief from the actor's configuration and no tools) and `library.push` (an EPUB to the library its actor describes),
    plus the `newspaper.*` builtins;
  - the step option `config.on_error: "skip"`, which turns a failed step
    `skipped`;
  - the bundle `docs/rules/newspaper` (05:00 Asia/Jerusalem, ships disabled).
- **Workflow phrases** (#69, spec
  `docs/specs/2026-10-17-workflow-connecting-phrases.md`, deviations d1–d15
  in `.devague/deliveries/workflow-connecting-phrases.json`):
  - `description` on a workflow and a step is plain language (one line per
    step, a short paragraph for the workflow); the new optional `notes` holds
    technical text. `workflows migrate-notes [--apply]` moves old description
    text into notes; the committed `docs/rules` workflows are migrated;
  - `GET /workflows/{id}/describe` and `workflows describe` return the
    description and a paragraph built from one phrase table
    (`culture_rules/model/paragraph.py`, stdlib, no AI): one sentence per
    line, the rule sentences ("It starts when …") and the Then side, then
    the d19 numbered lines;
  - a workflow carries a server-owned `revision`; `PUT /workflows/{id}`
    needs `expected_revision` (409 `revision_conflict` otherwise), and
    `workflows update` sends it (`--expected-revision`);
  - the v1 and v2 workflow digests remain (`python -m culture_rules.actors.trusted`;
    v2 ignores description and notes); nothing pins a workflow, and
    `workflows repoint-actor` has no trust check;
  - `rules migrate-orphans [--apply]` gives each workflow-less rule its own
    stepless workflow; the rollout order runs both migrations
    (`docs/operations/rollout.md`);
  - the wheel ships the release manifest `deploy/release.json` (as
    `culture_rules/deploy_data/release.json`) and no rule bundle: `rollout seed` and
    `rollout import` take `--bundle DIR` and exit 1 without it.
- **Model actors** (spec `docs/specs/2026-10-19-model-actors-in-the-cli-and-mcp.md`,
  setup `docs/operations/model-actors.md`):
  - `actors enrol-models --gateway MACHINE --match GLOB` (repeatable; admin)
    plans, then with `--apply` writes, one endpoint actor per matched model
    served by the gateways in the shared variable `model_gateways` (a list of
    `"machine=URL"` strings, the allowlist; the grant is resolved only after
    it passes), `actors references ID` lists what names an actor,
    `actors disable ID [--force]` is refused with `actor_in_use` while an
    enabled workflow or rule uses it, and `workflows repoint-actor WF --from A
    --to B` moves a workflow;
  - the model rule: one enabled endpoint actor (one with `params.base_url`)
    per model (409 `model_taken`, and again at run time in `llm.complete`);
    mesh agents without `base_url` are outside it;
  - the same verbs are MCP tools, and the Actors page has Add models, Used by
    with Move, and Disable anyway; an older server answers exit 2;
  - the newspaper bundle summarises on `cortex-spark2`.
- **File-in transcription** (#73 part A, spec
  `docs/specs/2026-10-22-file-in-transcription.md`, setup
  `docs/operations/pocket-transcribe.md`, actor guide `docs/actors/stt.md`):
  - the action kind `audio.transcribe` sends a given audio file to an agent
    actor's OpenAI-compatible `/v1/audio/transcriptions` (the lobes gateway),
    reading only under the actor's `audio_root` and writing only under its
    `output_root` (`path_refused` otherwise, symlinks included);
  - ffmpeg on the actor's machine cuts it into windows of at most 480 s at
    silences; each window's reply is kept so a retry resumes;
  - the result is `<output_dir>/<audio_sha256>/transcript.<model-slug>.json`
    (schema 1, written atomically); the outputs are scalars only, and the
    same audio and model again is a no-op;
  - STT actors count as endpoint actors (`ENDPOINT_KINDS`);
  - the bundle `docs/rules/pocket-transcribe` (workflow `transcribe-file`,
    fired by `pocketsync.recording.landed`) ships disabled.
- **Transcripts on the reader** (spec
  `docs/specs/2026-10-23-transcripts-on-the-reader.md`, setup
  `docs/operations/transcripts-on-the-reader.md`):
  - the action kind `transcript.render` builds one deterministic EPUB from a
    transcript file under a given root: titled `<YYYY-MM-DD> <HHMM> <word>`
    (the Asia/Jerusalem date and time of `recorded_at`), a 1-2 line summary, then the
    transcript, right to left unless the language is `en`;
  - `llm.complete` takes `brief: transcript` (a brief named from the actor's briefs) and
    `content_path` + `content_root`, reading the transcript itself so its
    text never enters run state (d2); `library.push` takes `kind`;
  - the workflow `transcript-to-reader` and the rule `pocket-to-reader`
    (`rules.run.succeeded` of `transcribe-file-he`, or of `transcribe-file`
    for an `en` recording; disabled) put each finished transcript in the
    library; the editor's fold reads an OR of one predecessor per
    branch as continuing from either (d3).
- **The decider step** (spec `docs/specs/2026-10-24-decider-step-in-workflows.md`,
  guide `docs/actors/decider.md`):
  - the action kind `decider.assess` asks the mesh's decider
    (`POST <base_url>/v1/systemone` on the lobes gateway, `X-Lobes-Model:
    decider:<domain>`) for probabilities over the questions a step defines
    (`choice`, `noul`, `score`); it never writes text;
  - outputs `answers` (the reply, unchanged), `picks` (the highest-probability
    pick per question), `host`, `domain` and `usage`, so a later step's `when`
    branches on e.g. `picks.action`;
  - the domain belongs to the actor (`params.domain`), and a step picks a decider
    by its actor; the bundle `docs/rules/decider` holds the `decider` actor
    (domain `general`, model `clef`); it is an endpoint kind, and the model rule
    holds a decider by model and domain (`clef@general`), one actor per domain.
- **The library is configuration** (culture-rules#86, deviation d8 on
  `transcripts-on-the-reader`, guide `docs/actors/library.md`):
  - `library.push`'s actor describes its library: `base_url`, `upload_path`,
    the `kinds` and `visibilities` it accepts, and an optional `queue_path`
    (`{device_id}` as one segment; unset, the push only uploads);
  - each push step names its `kind` (no built-in list, no default) and may
    name a `visibility`; the editor offers what the chosen actor lists;
  - the bundles point at culture-library (library.culture.dev, no device
    queue): the newspaper as kind `newspaper`, visibility `public`, and
    transcripts as kind `transcript`, visibility `private`.
- **Library items** (spec `docs/specs/2026-10-24-gwen-reads-the-library.md`,
  guide `docs/operations/library-items.md`): generic steps that keep library
  items current; the flows that use them are configured live, never committed:
  - `library.push` takes a `format` the actor lists (`md` among them) and
    replaces an item's file by `item_id` through the actor's `replace_path` and
    `replace_method` (the route is culture-library#10's);
  - `llm.complete` with a `recording` brief and an `answer` shape returns {summary, word, facts,
    action_items}, and `cache: true` keeps the first valid answer beside the
    transcript; `transcript.render` takes `format: md`;
  - the builtins `json.read` (fields from a JSON file under a root) and
    `checklist.merge|set|render|bind` (a stored to-do list: stable ids kept
    across re-extraction, a flip applied only when newer, Markdown with a
    revision, a bound library item and stale-push detection);
  - `audio.transcribe` hashes the audio itself when no `audio_sha256` is given.
- **Discord surfaces, Releases 1-3** (spec `docs/specs/2026-10-25-discord-surfaces.md`,
  guide `docs/actors/discord.md`):
  - any number of Discord bots, one app actor each (Culture.dev as `discord-bot`,
    `jetson-bot`); the gateway's delivery id is per actor, and `connection.guild_id`
    is one id or a list (upgrade every node and the API before switching to a list);
  - `discord.*` trigger filters `include_bots`, `channels`, `users`, `roles` (users OR
    roles; `extensions/discord/filters.py`); the gateway stores only channels an enabled
    `discord.*` rule selects, and Discord events expire after 30 days;
  - the action kind `discord.read` (one message in full, with attachments) and the
    builtin `markdown.render` (a deterministic page and its `content_base64` for
    `library.push`); the bundle `docs/rules/discord-library` ships disabled;
  - Release 2: the event `discord.reaction.added` (an actor declaring it listens; it
    carries the emoji, the reactor and `user_roles`, which message events now carry
    too), the trigger filter `emoji` (unicode, or a custom `name:id`), the action kind
    `discord.react`, and the builtin `attachment.fetch` (pdf, epub and Markdown over https from
    Discord's CDN, through http.call's vetted opener, at most 50 MiB) which writes each
    file under an `output_root` on the node (deviation d7: file bytes never enter run
    state, a MongoDB document); `library.push` reads it by `content_path` +
    `content_root`;
  - Release 3: application commands, registered per guild when the actor declares
    `discord.command.invoked` and has `connection.application_id`; which commands is the
    actor's `params.commands` (d12: slash and message commands, none built in; a rule picks
    one with the trigger filter `command`; `connection.command_guild_id` narrows the guilds);
    the event never holds the interaction token (a 15-minute collection keyed by the event
    id), and `discord.reply` answers the invoker privately with it; `discord.sweep` reads a
    channel since a stored cursor (bots skipped unless `include_bots`; a first run starts
    now unless `backfill`) and the generic builtin `cursor.advance` moves the cursor by
    compare-and-set after the saves; a builtin code step's `config.with` maps
    `inputs.item.*` references onto its inputs (deviation d8).
- **State between runs** (spec `docs/specs/2026-10-28-state-between-runs.md`, guide
  `docs/operations/keysets.md`): generic named key sets that remember keys for a window:
  - the builtins `keyset.filter` (drop the items whose normalised key a named set already
    holds; a list, or one list per loop iteration, in the same shape and order; outputs
    counts, never keys) and `keyset.add` (remember the items' keys until now plus
    `window_days`, insert-if-absent so a retry adds nothing twice; more than `max_keys` is
    refused); the set name, key field, normalisation (`lower_host`, `drop_scheme`,
    `drop_fragment`, `drop_trailing_slash`, `drop_query` patterns) and window are step
    config, with no defaults in code;
  - one document per key in the `keysets` collection (id sha256 of set and key) under a TTL
    index on `expires_at`; a set name is shared by every workflow that names it;
  - admin verbs `keysets list|show|clear` (API, CLI, MCP; reads are admin too, `clear` dry
    runs unless `--apply`, and an applied clear is audited, deviation d1); flows that use them (the newspaper not repeating links) are
    configured live, never committed.
- **Green PR merge prompt** (spec `docs/specs/2026-10-31-green-pr-merge-prompt.md`, plan
  `docs/plans/2026-10-31-green-pr-merge-prompt.md`, guide `docs/operations/green-pr-merge.md`,
  actor guides `docs/actors/github.md` and `docs/actors/discord.md`): generic surfaces only;
  the prompt and merge rules are configured live, never committed:
  - there is **one merge kind, fenced by an operator click and a one-time button code**:
    `github.merge` (`extensions/github/merge.py`) squash-merges at `sha` (required; the
    head moving is refused `head_moved`, GitHub's 409/405 fail without retry, a once claim
    in `github_merge_once` never re-sends an unknown outcome) and may delete a same-repo
    branch; before any secret or request it refuses an actor that is not an `app`
    (`actor_not_app`) or not pinned (`actor_not_trusted`), a run that is not its rule firing
    on a stored `discord.button.clicked` event (`not_started_by_click`), and a click whose
    stored `data.code` is missing (`code_not_found`), belongs to another button or another
    repo, number or sha (`code_mismatch`) or was used by another run (`code_used`); the code
    is used up by compare-and-set (deviation d3). `github.pr` is the read-only PR facts;
  - **no workflow is pinned for it** (d3 replaced d2's `merge` and `merge_prompt` roles):
    both workflows are configuration, so moving the prompt's channel or text is an edit, not
    a release; the gate is the operator's click (the click rule's `users` filter) plus the
    code;
  - `discord.message` takes `buttons` (at most 5: `label`, `style`, `custom_id`, an
    optional `value`, and `code: true` for a one-time code bound to the value), the gateway turns a click into `discord.button.clicked` (the actor
    lists it in `params.events`), answers every click within 3 s (an admitted click
    disables the buttons), `custom_id` is a trigger filter (prefix), and `discord.reply`
    with the click's `event_id` answers the clicker privately;
  - a button's `value` (a JSON object, deviation d1) is its meaning, kept in the store:
    it is posted as `<custom_id>:<token>`, the port stores the value in `discord_buttons`
    before the post (30 days) with `posted_by` (the posting run and its workflow, a record
    only) and a coded button's code (also in `discord_button_codes`), and the click carries
    them as `data.value`, `data.posted_by` and `data.code`, so the guide's click workflow
    reads `trigger.data.value.repo|number|sha` and no id is parsed.
- **Repo documents** (culture-rules#124, guide `docs/operations/repodocs.md`; the contract
  is culture-library's `docs/api/repodocs.md`):
  - the action kind `repodocs.sync` (`extensions/repodocs/port.py`, stdlib, git as argv lists)
    pushes every top-level repo under its `service` actor's `repos_root` (worktree dirs,
    symlinks and linked worktrees skipped): every file under `docs/specs|plans|deliveries|design`
    and `.devague` (gitignored ones too), with `project` from `culture.yaml`;
  - a changed default-branch blob goes out at the head sha (`commit == default_branch_head`,
    so it becomes current; no backfill), bytes that differ on disk as the `working` draft, a
    vanished file as a tombstone (404 is done), and specs carry `spec_links` (`Spec:`
    trailers, else the first-parent commit that added the delivery summary, followed through
    renames);
  - a state file keeps unchanged cycles silent; `max_seconds`/`max_files` stop a run early
    and the next resumes; outputs are counts only;
  - the bundle `docs/rules/repodocs` runs it every 15 minutes on spark, one run at a time,
    and ships disabled.
- **Jira conversations** (spec `docs/specs/2026-11-13-jira-devague-spec.md`, guide
  `docs/operations/jira-conversations.md`): generic surfaces only; the flows that use them
  are configured live, never committed. `jira.read` returns an issue's description, every
  comment (author accountId, flattened body, all pages) and named custom fields; every
  Jira event carries `data.author`, and every `jira.*` trigger takes a `users` filter
  (never a self-authored event, which needs the actor's `self_identity`); `jira.comment`
  sends multi-line text as ADF paragraphs and lists, and an absent or empty
  `connection.projects` means every project for both kinds. The runner argument type
  `segment` is one safe path segment. A bridge agent step may pass a `working_path` to the
  cultureagent `operate` role, which is the actor's own opt-in (`params.sandbox: operate`,
  pinned like `read-only`).
- **Forum posts and actor briefs**: `markdown.from_html` takes `split_at` (h1-h6) and then also outputs `parts` (`{index, heading, text}`, a `''` lead part first when content precedes the first heading of that rank); `discord.message` takes `thread_name` and `tags` to post into a forum as a thread (tags matched by name, unknown ones listed in `tags_missing`, text over 2000 characters posted as replies, a failure after the thread exists is not retried); `llm.complete` takes a `brief` naming one of the agent actor's `params.briefs` (only admins may edit `params.briefs`, else `briefs_admin_only`). Flows that use them are configured live, never committed (guides `docs/actors/discord.md`, `docs/actors/llm.md`, `docs/operations/newspaper.md`).
- **No prompts in code**: `llm.complete` takes its system prompt only from the bound actor's `params.briefs` (a step's `brief` names one; there is no built-in brief and no default; only admins edit briefs), an optional `answer: {shape}` checked by the generic shape validator (`culture_rules/model/shape.py`: `text`, `word`, `lines`, `int`, `bool`, `list`, `object`; `answer_not_json` / `answer_invalid`), and `cache` / `cache_name` / `cache_label` for any brief with an answer and a `content_path`. The generic builtins `text.number` (items into numbered text by a template), `text.replace_refs` (numbered references swapped for a template, e.g. a link) and `text.validate` (explicit rules, a verdict `ok` + `reasons`, never a failure) take every format and rule as step config (guide `docs/operations/text-steps.md`); `newspaper.render` takes its notes as `texts` and a per-section `summary_ok` verdict and holds no shape rule. A release that moves behaviour into configuration rolls out actor configuration first, then the code, then the live steps (`docs/operations/rollout.md`).
- **Opening a PR as the App**: the action kind `github.pr_open` (`extensions/github/pr_open.py`, guide `docs/actors/github.md`) commits step-given files (`{path, content}`, at most 50 files and 1 MiB) to a new `branch` off `base` (default: the repo's default branch) and opens a PR with `title`, `body` and `labels`, outputting `number`, `url` and `head_sha`; it refuses a repo off `connection.repos`, an actor that does not list it in `params.actions` (`action_not_declared`) and the default branch (`branch_is_default`), an existing branch opens nothing (`skipped: branch_exists` with the open PR's number), and a claim keyed by the step's idempotency key keeps a retry from opening a second PR.
- **Agent runs through culture-agents**: a third `agent` actor kind (guide `docs/actors/agents.md`, operations `docs/operations/agent-runs.md`) runs a step as a culture-agents run: any of `params.agent_id`, `harness`, `checkouts` (clone URL to checkout path), `caller` marks it (all four required, `socket_path` optional) and the actor must be pinned to a machine (`run_agent_unpinned` at save); the step gives `instruction`, `repo` (the clone URL) and `head_sha` (a full commit id), refuses `model`, `sandbox`, `mode` and `working_path`, and receives `run_id`, `state`, `final_message`, `branch` and `commits`; the run's deadline is the step's less 60 seconds; the run token lives in a 0600 file under the node's state directory, never in the store; the node cancels the run of a step attempt that is over; `runs/<id>` branches stay in the checkout until `agents branches remove`; the bridge actor stays until D6 and a run's question inside a workflow is not supported yet (planned); removing the mesh actor is a separate change.

Approved deviations from the plan: **d1** `Rule.placement` (where a rule's
trigger and condition evaluate), **d2** the `grant` tool replaces shushu for
secret references, **d3** the engine node daemon. The second-mile plan has
its own deviations d1–d5 (in `.devague/plans/culture-rules-second-mile.json`).
Persisted state lives in a
MongoDB replica set; only `MemoryStore` (tests) is in-process.

Two GitHub issues drove the build:

- [#1](https://github.com/agentculture/culture-rules/issues/1) is the
  **build brief**: repo shape, packaging/CI pitfalls, and the neighbours to
  scope.
- [#2](https://github.com/agentculture/culture-rules/issues/2) is the
  **product model + UX**: the mental model and the interaction design the
  implementation converges on.

The spec is `docs/specs/2026-10-03-culture-rules-engine-editor.md`. Where
the spec and #2 differ, the spec wins: the operator added **Statistics** as
a fourth tab. The design canvas
(<https://claude.ai/artifact/Jgm3JPnAhKWpeiCxFXvNBi>, row "Chosen") is the
visual source of truth for the editor. For new work the order is still
`/scope` → `/think` → `/challenge` (optional) → `/spec-to-plan` → code. To
read the issues use `gh issue view 1`; if `gh` errors on the deprecated
Projects-classic field, use `gh issue view 1 --json title,body,comments`.

## Domain model

Where #2 refines #1, #2 wins. It is the product-model issue.

| Concept | Meaning | Constraints already set |
|---------|---------|-------------------------|
| **Rule** | *When* work should happen. It reads visually as `Trigger → Condition → Workflow → Action`; condition and workflow are optional, the action is required. | Rules may chain to a predecessor through a **relationship**, not an extra box in the flow: *must run after* and *may run after*, and a rule may supersede another. The relationship also defines which upstream outputs are visible. A rule is placed on a machine, an actor or a capability requirement (d1). |
| **Condition** | A predicate over the trigger plus variables/context. | **Never `eval()` user Python.** It is a typed JSON predicate tree, evaluated by a dependency-free evaluator, so the frontend edits it graphically and the backend evaluates it deterministically. A CEL-style text form is advanced/secondary. |
| **Workflow** | *How* reusable work is done: steps, branching, waits, and agent/code/human work. | Has **inputs, internal variables, steps, outputs**. It must not know which external event triggered it. Each step has typed ports and its own placement. This is the graph React Flow edits. |
| **Action** | A concrete side effect or terminal operation: comment on a PR, send a message, call a service, run code, ask a human. Distinct from a workflow step. | Retry, timeout and idempotency are explicit fields. |
| **Actor** | *Who/what can perform work*: agent, human, service/daemon, code/runner, robot, … | **Not a stage in the rule chain.** It is a generic Actor model with concrete types, capabilities, limits and secret references. An agent actor's work is dispatched through the bridge when `params.bridge_url` is set, otherwise through `colleague work`, or as a culture-agents run when the actor's `params` name `agent_id`, `harness`, `checkouts` and `caller` (`docs/actors/agents.md`); no mesh actor ships (removed in 0.48.0). |

Settled constraints that shape the architecture:

- **Human actors make runs long-running and asynchronous.** Run state is
  **persisted** (MongoDB), not an in-memory call stack.
- **Variables are scoped:** trigger/rule context, workflow inputs,
  workflow-local, workflow outputs, and exported values for downstream rules.
  Prefer **explicit exported outputs** over a global mutable bag. Mappings
  (output → action input / downstream rule input) are graphical, with
  the textual reference form inspectable but never required.
- **Exactly four primary tabs: Workflows | Actors | Variables | Statistics.**
  There is no Rules tab: a rule is an entry point of the workflow it
  starts (a sentence in Simple, an entry-point editor in Detailed).
  Variables are the shared values rules read
  as `vars.<name>`.
  Statistics is per-machine state and work (one lane per enrolled machine).
  Runs, history, ledger and inbox are never top-level navigation. They
  appear contextually, as details of a rule or workflow. Raw YAML/JSON is an
  advanced mode, never the default.
- **UX is visual composition, not an admin dashboard:**
  - large type and large targets, minimal chrome and prose;
  - progressive disclosure: rule creation starts from "When does this
    happen?" and grows through a `+` affordance;
  - smooth overview↔edit transitions;
  - keyboard accessibility and `prefers-reduced-motion` support despite the
    animation.

## Shape and packaging

- **`culture_rules` is the library**: model plus engine, importable on its
  own, with **zero third-party runtime dependencies**. Everything third-party
  sits behind an optional extra and is imported lazily: `server`, `store`,
  `mcp`, `events`, `yaml`, `backup`, `agent`.
- **Apps plug in through one registry**, `culture_rules/extensions`
  (stdlib only): an extension's `register(ext)` adds action kinds (their
  `ParamSpec`s), action ports, built-in code steps, event types, webhook
  routes (`POST /hooks/...`), node listeners and collections, and API
  routes. `ACTION_KINDS`, `default_ports`, the API's routes and the node's
  listeners read `registry()`; the built-in apps register in
  `culture_rules/extensions/builtin.py`, every factory imported lazily.
- **What core used to know about apps is registered too** (d9):
  - `ext.params_validator(kind, fn)`: a kind's own save-time checks
    (`github.comment`'s `params.status`, `action_param_removed`), run by
    `model/validate.py`;
  - `ext.trigger_filter(namespace, match=, validate=, describe=)`: the
    filters of the event types `<namespace>.*`; `engine/matching.py`
    finds the match with one dict lookup per event, `validate.py` runs every
    filter's check on every event trigger and `model/describe.py` adds the
    words (the `discord.*` filters, `extensions/discord/filters.py`);
  - `ext.action_phrases(kind, words=, after=)` and `ext.builtin(...,
    phrase=)`: what describe says for an app's kind or built-in;
    `describe.py` keeps core's action words, every built-in (core's
    included) brings its phrase, and `ACTION_WORDS`/`BUILTIN_WORDS` are live
    views;
  - `ext.health_section(name, provider, empty=)`: a key of the health
    document after `hooks` (Discord's `gateways`);
  - `ext.event_reservation(name, check)`: types and id prefixes only the
    engine writes, refused at external ingest by `events/emit.py`'s
    `reserved_reason` (GitHub's checks settle and reaction watch,
    `extensions/github/events.py`);
  - `ext.api_routes(..., roles=)`: the role each route needs, read by
    `auth/policy.py` after core's admin patterns; a declared path must carry the
    extension's own name as a segment, and a declared role applies only to a
    request that matches no core route (`create_app` collects them as
    `CoreRoutes`, `app.core_routes`), so it can never set a core route's role, not
    even for a record named after the extension (`DELETE /rules/discord`).
- **Each app's integration code lives on the extension side**, one
  package per app under `culture_rules/extensions/<app>/` (`discord`,
  `github`, `jira`, `http`, `machine`, `email`, `search`, `llm`,
  `decider`, `stt`, `transcript`, `library`, `repodocs`, `newspaper`):
  its `KINDS` and `register(ext)` in `__init__.py`, its port in
  `port.py` (or one module per kind), its client in `client.py` (or the
  vendor's name, `resend.py`, `brave.py`) and its webhook receiver in
  `hooks.py`. GitHub's check settling is
  `extensions/github/checks_settle.py`; the Discord Gateway is
  `extensions/discord/gateway.py`; the contract route
  `GET /actors/{id}/discord/targets` is `extensions/discord/api.py`,
  mounted through the registry's `api_routes`. Core (everything else,
  the generic built-ins in `node/actions/` included) imports no app:
  `tests/test_extension_boundary.py` checks it, pins the few imports
  between apps and checks that no core string literal (docstrings aside)
  spells an app's kind, built-in, collection or event namespace, except the
  pairs pinned in `APP_LITERALS_ALLOWED`, each with its reason.
- **The API serves the action catalogue and the editor reads it**
  (guide `docs/operations/action-catalogue.md`): `GET /actions/kinds`
  (viewer) lists the registry's kinds in order with their typed params, the
  editor hints on `ParamSpec` (`label`, `widget`, `choices`, `options_from`,
  `needs_actor_param`, `needed`, `advanced`, `args_for`), the actor clauses,
  `declarable_by_apps` (the Actors tab offers only these) and `shown_as` (a
  legacy form shown as another kind); the CLI verb is
  `actions kinds`, the MCP tool `actions_kinds`. `web/src/rules/ActionPicker.tsx`
  builds from it (`web/src/api/actions.ts`) and keeps no table of kinds and no
  per-kind shim (the blank action is the catalogue's first kind); the
  web tests' snapshot is `web/src/fixtures/action-kinds.data.ts`
  (`python3 scripts/export-action-kinds.py --write`).
- **The building blocks and the builtin catalogue** (R2a of the no-flow-code
  plan, guide `docs/operations/building-blocks.md`):
  - generic builtins in core, every format, root, shape and rule step
    config: `json.parse` (JSON text checked against a shape from config
    only; shapes gained `nullable`, `forbid` and `ignore`), `text.join`,
    `time.add` (exact elapsed time, UTC), `date.local` (an instant in an IANA
    zone by a `strftime` format), `file.read` (text or JSON under configured
    roots, read through a descriptor bound to the checked file) and
    `list.filter` (host, dedupe, `where` and limit, counts per rule; a URL
    whose host a browser could read differently is dropped); no input of
    theirs is a required port;
  - condition ops `contains`, `host_suffix` (ASCII hosts only) and
    `any`/`all` with the `{"item": path}` operand (no CEL text form);
    describe says them in words, and the editor shows them read-only in the
    same words; every evaluation spends at most `MAX_EVAL_STEPS` steps
    (`budget_exceeded` fails it closed), and `prepare(tree)` validates once
    for many evaluations;
  - `ext.builtin(..., label=, inputs=, outputs=)` declares a builtin's
    picker label and typed ports; `GET /steps/builtins` (viewer) serves them,
    CLI `steps builtins`, MCP tool `steps_builtins`; the step editor's
    Built-in picker reads it (`web/src/api/builtins.ts`) and keeps no table;
    the web tests' snapshot is `web/src/fixtures/builtins.data.ts`
    (`python3 scripts/export-builtins.py --write`).
- **A variable can be deleted** (admin): `DELETE /variables/{name}`, CLI
  `variables delete NAME [--apply]`, MCP tool `variables_delete`. It is a dry
  run unless applied and is refused with 409 `variable_in_use` while a live,
  enabled rule references the variable (rules are the whole reference graph;
  disabled and soft-deleted referrers are listed in `not_blocking`). Applied,
  it appends a tombstone version (`deleted: true`) and one audit entry
  (`variables.delete`) in one transaction; `variables history` keeps every
  version, and the variable then reads as undefined. A per-variable guard
  document (`variable_guards`), written by the delete and by every rule write
  that leaves an enabled referrer (create, update, enable, restore, import),
  serializes them: no enabled rule can end up referencing a deleted variable,
  and enabling or restoring a referrer of one is refused (`variable_undefined`).
- **The `culture-rules` CLI is a thin layer** over the HTTP API (except
  `node run`, which is the engine and uses the store directly). Writes are
  **dry-run by default**, `--apply` commits them, and every verb takes
  `--json`.
- **The API contract is pinned in one place**, `api/openapi.json`. A test
  (`tests/server/test_openapi_contract.py`) diffs the served schema against
  it, and the web client's types compile against it.
- **The frontend lives in `web/`.** The wheel ships the build as
  `culture_rules/web_dist` (`hatch_build.py`), so serving it needs no Node.

CI notes:

- **The `web` job** in `.github/workflows/tests.yml` runs install,
  typecheck, vitest, Playwright and the webglass agent-state gate.
  `publish.yml` watches `web/**` and builds the bundle before `uv build`.
- **The `lint` job runs `markdownlint-cli2 "**/*.md"` over the whole tree.**
  Build output and `node_modules` are ignored in `.markdownlint-cli2.yaml`.
- **SonarCloud analyses JS/TS** (`sonar.sources` covers `web/src`).
- **`scripts/scan-secrets.py` runs in CI** and rejects non-localhost
  endpoints in committed files. Keep API base URLs configurable and default
  to localhost.
- **Keep `teken cli doctor . --strict` green.**

Neighbours (checked out as siblings under `../`):

- `events-cli`: the MQTT bus, the external trigger source (the `events`
  extra);
- `culture`: the mesh (the `message` action and agent enrolment); agent
  actors are not dispatched through it;
- `callsmith`: structured calls; no callsmith actor type ships;
- `workledger-cli`, `agenda`, `protocols-cli`: scoped, not integrated.

## Commands

```bash
uv sync                                    # install (dev group included)
uv run pytest -n auto                      # full suite (xdist)
uv run pytest tests/test_cli.py::test_whoami_json -v   # a single test
uv run pytest -n auto --cov=culture_rules --cov-report=term   # coverage as CI runs it (fail_under=60)

# Lint, exactly as the CI `lint` job runs it:
uv run black --check culture_rules tests
uv run isort --check-only culture_rules tests
uv run flake8 culture_rules tests
uv run bandit -c pyproject.toml -r culture_rules
markdownlint-cli2 "**/*.md" "#node_modules" "#.local" "#.claude/skills" "#.teken"
python3 scripts/scan-secrets.py
uv run teken cli doctor . --strict         # agent-first rubric gate

uv run python scripts/harness-smoke.py --stage config   # per-harness config check (CI job harness-smoke)
uv run culture-rules doctor                # identity invariants
```

Black, isort and flake8 all use line length 100. Python is `>=3.12`.

## The CLI

The CLI is cited (cite-don't-import) from teken's `python-cli` reference,
so the runtime package has **no third-party dependencies**. teken is a dev
dependency only. The verbs are the identity verbs (`whoami`, `learn`,
`explain <path>`, `overview`, `doctor`, `cli overview`), the noun groups over
the API (`rules`, `workflows`, `actors`, `machines`, `runs`, `rollout`), and `serve`,
`node run` and `mcp`. Every CLI verb has an MCP tool (`culture_rules/mcp`).

The contract for every new verb:

- **Output:** each verb supports `--json`. Results go to stdout and
  errors/diagnostics to stderr, never mixed.
- **Exit codes:** `0` ok, `1` user error, `2` environment error, `3+`
  reserved.
- **Failures:** handlers raise `CliError` (`culture_rules/cli/_errors.py`)
  rather than printing. `_dispatch` in `culture_rules/cli/__init__.py` wraps
  any other exception so no traceback leaks. Argparse errors also route
  through the structured format, honouring a `--json` anywhere in argv.
- **Registration:** a new noun group is a module under
  `culture_rules/cli/_commands/` with a `register(sub)` function, wired into
  `_build_parser()`.
- **Documentation:** every verb needs an entry in
  `culture_rules/explain/catalog.py`, and a mention in `learn`. The teken
  rubric gate checks this coverage.

The CLI self-description strings (argparse description, `learn`, the `explain`
root entry) use culture-rules wording; keep them in step with this file when
verbs land.

## Identity and the four harnesses

`culture.yaml` declares `suffix: culture-rules`, `backend: claude`. That
makes **this file the mesh-resident prompt**. `doctor` and `steward doctor`
check **prompt-file-present** and **backend-consistency** (`claude` ↔
`CLAUDE.md`).

The root also carries one prompt file per interactive harness. Each file is
read by exactly one harness, and there is **deliberately no `AGENTS.md`**:

| Harness | File |
|---------|------|
| Claude Code | `CLAUDE.md` |
| Pi / associate | `AGENTS.override.md` (context) + `.pi/SYSTEM.md` (system prompt) |
| colleague | `AGENTS.colleague.md` |
| Qwen Code | `QWEN.md` |

Rules for editing these files:

- **Keep all four in step** when the project's description changes. They
  must not drift from this file.
- **Some phrases are load-bearing.** The live probes in
  `docs/harness-invocations.yaml` depend on them:
  - `CLAUDE.md` and `QWEN.md` must describe the project as `culture-rules`.
  - The lobes-cli `associate` attribution must stay in `.pi/SYSTEM.md` and
    **only** there. It must never appear in `AGENTS.override.md`.
- A bare `AGENTS.md` fails the smoke check. It would shadow the Pi/colleague
  cascades.
- `.qwen/skills`, `.pi/skills` and `.colleague/skills` are relative symlinks
  onto `.claude/skills`. There is one skill tree.

`docs/harness-selection.md` explains why the interactive harness and the
mesh resident are two separate selections. `docs/automation-contract.md`
covers force-selecting a harness without touching tracked files.

## Skills

`.claude/skills/` vendors 19 skills cite-don't-import, mostly from
guildmaster. The devague workflow skills (`scope`, `think`, `challenge`,
`spec-to-plan`, `assign-to-workforce`, `deviate`, `validate-delivery`,
`summarize-delivery`) originate in devague. `ask-colleague` comes straight
from colleague. **Never edit vendored skill files.** Fixes go upstream, then
re-sync per `docs/skill-sources.md`.

PATH prerequisites:

- `devex` for `cicd`;
- `agtag` for `communicate`;
- `devague` for the workflow skills;
- `colleague` (optional) for `ask-colleague`.

## Conventions

- **Every PR bumps the version**, even docs-only ones. Use the
  `version-bump` skill, which updates `pyproject.toml` and `CHANGELOG.md`.
  CI's `version-check` blocks merge otherwise. Pushing to `main` publishes
  to PyPI through Trusted Publishing, and same-repo PRs publish a
  `.devN` build to TestPyPI.
- **PRs go through the `cicd` skill** (`devex pr` plus SonarCloud gating).
  Its scripts sign posts as `- culture-rules (Claude)` automatically, so
  don't sign bodies by hand there.
- **Reach for `ask-colleague` reflexively.** Run `review` before opening a
  PR on a non-trivial diff, and `explore` for a fresh read of an unfamiliar
  area. Both are read-only, in a throwaway worktree. `write --apply` /
  `--pr` needs the user's go-ahead. Treat the output as a second opinion to
  verify, not as authority.
- **Persistent worktrees live in `../.worktrees.culture-rules/<name>/`**,
  with branch prefixes scoped to the work (e.g. `rules/t3`, not
  `agent/t3`):
  - This overrides the shared `../worktrees/` path and the `agent/<id>`
    branches in the vendored `assign-to-workforce` example.
  - `ask-colleague`'s self-deleting `${TMPDIR}` worktrees are exempt.
  - Remove a worktree with `git worktree remove`, never `rm -rf`.
- **Memory: `/recall` before non-trivial work, `/remember` when something
  non-obvious surfaces.** The wrapper scripts default to
  `--scope culture-rules --visibility public`, which lands records in the
  committed, in-repo `.eidetic/memory/`. Pass `--visibility private` to keep
  a record in `$HOME/.eidetic/memory`.
  - The vendored SKILL.md descriptions still say "private, home-dir". The
    scripts are authoritative (see `remember.sh`'s POLICY OVERRIDE).
  - Don't store what the repo already records.
- **Docs describe what is on disk today.** Anything ahead of reality is
  marked *planned*.
