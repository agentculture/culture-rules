# QWEN.md

This file provides guidance to Qwen Code when working with code in this
repository. Qwen Code's context loader reads exactly `QWEN.md` and
`AGENTS.md` in a directory. This repo deliberately ships only `QWEN.md`;
there is no `AGENTS.md` here, because each harness gets its own file (see
"Prompt files by harness" below). This file is therefore the sole source of
project guidance for a Qwen Code session.

## What this project is

`culture-rules` is the **rules engine for the AgentCulture mesh**: rules →
conditions → workflows → actions, carried out by actors (agents, humans,
code, services, robots, …). It ships as the PyPI distribution
`culture-rules`, whose import package is `culture_rules`. The backend is
Python, and the visual editor in `web/` is a Node.js + React Flow app with
four tabs: **Workflows | Actors | Variables | Statistics**.
There is no Rules tab: each rule is shown and edited as an entry point
of the workflow it starts. A workflow opens in a Simple (its description
and a plain-language paragraph), Detailed (notes, the steps canvas and the
entry-point editors) or Debug (ports and references) view.

**Status: the first mile is shipped on `main` (PR #4); the second
mile (issues #5–#7) is built on `rules/second-mile`.** guildmaster provisioned the
repo from `culture-agent-template`, and the build followed the devague plan.
On disk today:

- the library `culture_rules` (model, engine, actors, events, machines, ops,
  store, io, auth);
- the engine node daemon, `culture-rules node run`;
- the HTTP API (`culture_rules/server`, the `server` extra), whose contract
  is pinned in `api/openapi.json`;
- the CLI noun groups `rules`, `workflows`, `actors`, `actions`, `steps`, `machines`, `runs` and
  `rollout`, plus `serve`, `node` and `mcp`;
- the MCP server, `culture-rules mcp` (the `mcp` extra), with the same verbs
  as the CLI;
- the web editor in `web/`, shipped in the wheel as `culture_rules/web_dist`;
- ops docs in `docs/operations/` and the executed walkthrough
  `docs/demo.md`;
- the second mile (spec `docs/specs/2026-10-03-culture-rules-second-mile.md`):
  typed `event`/`schedule`/`probe` triggers, `app` actors for GitHub, Jira
  and Discord (webhooks at `POST /hooks/github` and `POST /hooks/jira`, a
  Discord Gateway listener), real action kinds dispatched through the actor
  in `params.actor` (a mesh `message` is separate from `discord.message`),
  direct workflow runs, and the editor's pickers and
  Workflows-tab editors;
- the daily newspaper (#53, spec `docs/specs/2026-10-11-daily-newspaper.md`,
  setup `docs/operations/newspaper.md`): `email` and `search` app surfaces;
  the action kinds `email.send` (Resend), `search.web` (Brave),
  `llm.complete` (an OpenAI-compatible endpoint, a brief from the actor's configuration, no tools)
  and `library.push` (an EPUB to the library its actor describes); the step option
  `config.on_error: "skip"`; and the disabled bundle `docs/rules/newspaper`.
- the model actors (spec
  `docs/specs/2026-10-19-model-actors-in-the-cli-and-mcp.md`, setup
  `docs/operations/model-actors.md`): `actors enrol-models --gateway MACHINE
  --match GLOB` (repeatable; admin) plans, then with `--apply` writes, one
  endpoint actor per matched model served by the gateways in the shared
  variable `model_gateways` (a list of `"machine=URL"` strings, the
  allowlist; the grant is resolved only after it passes), `actors references
  ID` lists what names an actor, `actors disable ID [--force]` is refused with
  `actor_in_use` while an enabled workflow or rule uses it, and `workflows
  repoint-actor WF --from A --to B` moves a workflow. The model rule: one enabled endpoint actor (one with
  `params.base_url`) per model (409 `model_taken`, and again at run time in
  `llm.complete`); mesh agents without `base_url` are outside it. The verbs
  are MCP tools, the Actors page has Add models, Used by with Move, and
  Disable anyway, an older server answers exit 2, and the newspaper bundle
  summarises on `cortex-spark2`.
- file-in transcription (#73 part A, spec
  `docs/specs/2026-10-22-file-in-transcription.md`, setup
  `docs/operations/pocket-transcribe.md`): the action kind `audio.transcribe`
  sends a given audio file to an agent actor's OpenAI-compatible
  `/v1/audio/transcriptions`, only under the actor's `audio_root` and
  `output_root`; ffmpeg windows of at most 480 s, resume on retry, a
  model-suffixed result file, scalar outputs, and the disabled bundle
  `docs/rules/pocket-transcribe` fired by `pocketsync.recording.landed`.
- transcripts on the reader (spec
  `docs/specs/2026-10-23-transcripts-on-the-reader.md`, setup
  `docs/operations/transcripts-on-the-reader.md`): the action kind
  `transcript.render` (one deterministic EPUB, `<YYYY-MM-DD> <HHMM> <word>`, summary
  then transcript, right to left unless `en`), `llm.complete`'s `brief:
  transcript` and `content_path` + `content_root` (the transcript text never
  enters run state), `library.push`'s `kind`, and the disabled rule
  `pocket-to-reader` with the workflow `transcript-to-reader`; the fold reads
  an OR of one predecessor per branch as continuing from either.
- the decider step (spec `docs/specs/2026-10-24-decider-step-in-workflows.md`,
  guide `docs/actors/decider.md`): the action kind `decider.assess` (the mesh's
  decider on the lobes gateway; `answers` and `picks` for a later step's `when`;
  the domain is the actor's; one decider actor per domain, held as `clef@general`)
  and the `decider` actor bundle `docs/rules/decider`.
- the library as configuration (culture-rules#86, guide `docs/actors/library.md`):
  `library.push`'s actor holds `upload_path`, the `kinds` and `visibilities` it
  accepts and an optional `queue_path`; each push names its `kind`; the bundles push
  to culture-library, the newspaper `public` and transcripts `private`.
- library items (guide `docs/operations/library-items.md`): `library.push`
  `format` and replace by `item_id`; a `recording` brief with an `answer` shape and an answer
  cache; `transcript.render` `format: md`; the builtins `json.read` and
  `checklist.merge|set|render|bind`; `audio.transcribe` without a hash. The
  flows that use them are configured live, never committed.
- Discord surfaces, Releases 1-3 (guide `docs/actors/discord.md`): any number of
  Discord bots, one app actor each; a per-actor delivery id; `guild_id` as one id
  or a list; `discord.*` trigger filters (`include_bots`, `channels`, `users`,
  `roles`); only selected channels stored, for 30 days; `discord.read` and the
  builtin `markdown.render`; the bundle `docs/rules/discord-library` (disabled);
  Release 2: `discord.reaction.added` with an `emoji` filter, `discord.react`,
  `user_roles` on events, and `attachment.fetch` (pdf/epub/Markdown saved as files on the
  node, read by `library.push`'s `content_path`, d7); Release 3: application
  commands configured per actor (`params.commands`, d12), `discord.reply`, `discord.sweep` with the generic
  `cursor.advance`, and a builtin's `config.with` (d8).
- the workflow phrases (#69, spec
  `docs/specs/2026-10-17-workflow-connecting-phrases.md`): plain-language
  `description` plus an optional technical `notes` on workflows and steps,
  `workflows migrate-notes [--apply]` (the committed `docs/rules` workflows
  are migrated), `workflows describe` returning the description and a
  paragraph from one phrase table (`culture_rules/model/paragraph.py`, no
  AI), a server-owned workflow `revision` checked on save, v1 and v2 workflow
  digests (nothing pins a workflow), and `rules migrate-orphans [--apply]`. The wheel ships `release.json`
  (`culture_rules/deploy_data`) and no rule bundle: `rollout seed` and `rollout import`
  take `--bundle DIR` (exit 1 without it).
- The API serves the action catalogue (guide `docs/operations/action-catalogue.md`):
  `GET /actions/kinds` (viewer), CLI `actions kinds`, MCP tool `actions_kinds`; the editor's
  action picker is built from it and keeps no table of kinds, so an extension's kind needs
  no editor change. No per-kind shim either: the Actors tab offers the kinds marked
  `declarable_by_apps`, a legacy form is shown through `shown_as`, and the command widgets
  pair through `args_for`.
- The building blocks (guide `docs/operations/building-blocks.md`): the generic builtins
  `json.parse` (a shape check; shapes gained `nullable`, `forbid` and `ignore`), `text.join`,
  `time.add`, `date.local`, `file.read` and `list.filter`, every rule step config; the
  condition ops `contains`, `host_suffix` and `any`/`all` with the `{"item": path}` operand,
  read in words. The API serves the builtin catalogue (`GET /steps/builtins`, viewer; CLI
  `steps builtins`, MCP tool `steps_builtins`) from each builtin's registered label and typed
  ports, and the step editor's Built-in picker is built from it, keeping no table. `json.parse`'s
  shape is config only, `host_suffix` compares ASCII hosts only, and every condition
  evaluation has a step budget (`budget_exceeded` fails it closed).
- `variables delete NAME [--apply]` (admin; `DELETE /variables/{name}`, MCP tool
  `variables_delete`) is a dry run unless applied, refused with 409 `variable_in_use` while
  a live, enabled rule references the variable (disabled and soft-deleted referrers are
  listed in `not_blocking`); applied, it appends a tombstone version and one audit entry,
  and `variables history` keeps every version. A per-variable guard document
  (`variable_guards`), written by the delete and by every rule write that leaves an enabled
  referrer, serializes them: no enabled rule can end up referencing a deleted variable, and
  enabling or restoring a referrer of one is refused (`variable_undefined`).
- State between runs (guide `docs/operations/keysets.md`): `keyset.filter` and
  `keyset.add` keep named key sets for a configured window (one document per key, TTL
  index, config-only rules); admin verbs `keysets list|show|clear`.
- Green PR merge prompt (guide `docs/operations/green-pr-merge.md`): one merge kind,
  fenced by an operator click and a one-time button code: `github.merge` (squash at a
  required `sha`) runs only in a run a `discord.button.clicked` event started, as an `app`
  actor (`actor_not_app`), with the clicked button's unused code bound to that repo, number
  and sha (`code_not_found`, `code_mismatch`, `code_used`; d3); no workflow is pinned, both
  are configuration; `github.pr` reads a PR; `discord.message` `buttons` (`code: true`),
  the `custom_id` prefix filter and `discord.reply` complete it. A button's optional
  `value` is kept in the store (`discord_buttons`, with `posted_by` and the code) and
  carried by its click as `data.value`, `data.posted_by` and `data.code`, so no id is
  parsed. Rules are configured live, never committed.
- Repo documents (guide `docs/operations/repodocs.md`): `repodocs.sync` pushes each
  top-level repo's devague record (default-branch versions, working drafts, tombstones,
  spec links) to culture-library; the bundle `docs/rules/repodocs` runs it every 15
  minutes (disabled).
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

GitHub issue #1 was the build brief, and #2 the product model and UX. The
spec is `docs/specs/2026-10-03-culture-rules-engine-editor.md`; the operator
added **Statistics** as the fourth tab. The design canvas
(<https://claude.ai/artifact/Jgm3JPnAhKWpeiCxFXvNBi>, row "Chosen") is the
visual source of truth. For new work the order is `/scope` → `/think` →
`/spec-to-plan` → code.

## Domain model

- **Rule** says *when* work happens, and reads as `Trigger → Condition →
  Workflow → Action`; condition and workflow are optional, the action is
  required. A rule may follow another rule (*must run after* / *may run
  after*) or supersede one, and that relationship defines which upstream
  outputs it sees. A rule is placed on a machine, an actor or a capability
  requirement, which decides where its trigger and condition evaluate.
- **Condition** is a typed JSON predicate over the trigger and context,
  evaluated deterministically. It is **never `eval()` of user Python**. The
  common cases are edited graphically; a CEL-style text form is advanced.
- **Workflow** is reusable *how*: inputs, internal variables, steps (logic,
  AI call, code run, actor task, loops), typed ports, per-step placement
  and outputs. It does not know what triggered it.
- **Action** is a concrete side effect: comment, ticket transition,
  message, service call, run code, ask a human.
- **Actor** is *who/what* can do the work: agent, human, service/daemon,
  runner, robot, each with capabilities. It is **not** a stage in the rule
  chain.

Further settled constraints:

- **Persisted run state** in MongoDB. Human actors make runs long-running
  and asynchronous.
- **Explicit exported variables.** Prefer them over a global mutable bag.
- **One pinned API contract**, `api/openapi.json`, shared by frontend and
  backend.
- **Exactly four primary tabs: Workflows | Actors | Variables | Statistics.**
  There is no Rules tab: rules keep their stored shape in the engine, API,
  CLI and MCP, and the editor shows each one as a workflow's entry point
  (a sentence in Simple, an editor in Detailed) or a continuation. Statistics is per-machine state and work. Runs, history and
  debugging appear only in context, never as a tab.

## Prompt files by harness

This repo's root carries one prompt file per agent harness. Each is read by
exactly one harness, and there is no shared base file to inherit from:

- **Claude Code** → [`CLAUDE.md`](CLAUDE.md), the fullest write-up. Read it
  first if you are new to the repo.
- **Pi / associate** → [`AGENTS.override.md`](AGENTS.override.md) for
  context, plus [`.pi/SYSTEM.md`](.pi/SYSTEM.md) for its system prompt.
- **colleague** → [`AGENTS.colleague.md`](AGENTS.colleague.md).
- **Qwen Code** → this file.

## Identity

Declared in `culture.yaml`:

```yaml
agents:
- suffix: culture-rules
  backend: claude
```

`backend: claude` fixes the *mesh resident* prompt file to `CLAUDE.md`. The
mesh runtime reads that file, not this one. A Qwen Code session working in
this repo is a separate, local tool session: it reads `QWEN.md` whatever
`culture.yaml` declares, and running Qwen Code here neither requires nor
changes that declaration. The declaration and the resident prompt together
satisfy the two invariants `steward doctor` verifies:

- **prompt-file-present**;
- **backend-consistency** (`claude` ↔ `CLAUDE.md`).

## The CLI

The CLI is cited (cite-don't-import) from teken's `python-cli` reference
(`teken cli cite`), so the runtime package has **no third-party
dependencies**. teken (a.k.a. `afi-cli`) is a dev dependency only. The
agent-first verbs:

- `culture-rules whoami` — identity from `culture.yaml`.
- `culture-rules learn` — structured self-teaching prompt.
- `culture-rules explain <path>` — markdown docs for any noun/verb.
- `culture-rules overview` — descriptive snapshot of the agent.
- `culture-rules doctor` — check the agent-identity invariants.
- `culture-rules cli overview` — describe the CLI surface itself.

The engine verbs, over the HTTP API:

- `culture-rules rules|workflows|actors|machines` — `list`, `show`,
  `create`, `update`, `enable`, `disable`, `delete`, `restore`, `purge`
  (plus `export`/`import`, `run`/`replay` and `drain`/`undrain` where they
  apply).
- `culture-rules runs` — `list`, `show`, `cancel`, `pause`, `resume`.
- `culture-rules serve` — the HTTP API (`server` extra).
- `culture-rules node run` — this host's engine node (`--once` for one
  cycle).
- `culture-rules mcp` — the same verbs as MCP tools over stdio (`mcp`
  extra).

The contract for every verb:

- Every command supports `--json`.
- Results go to stdout, and errors and diagnostics to stderr, never mixed.
- Exit codes are `0` success, `1` user error, `2` environment error, `3+`
  reserved.
- Writes (rule/workflow/actor/machine verbs) are dry-run by default, with
  `--apply` to commit them.

CI enforces the agent-first rubric with `teken cli doctor . --strict`.

## Skills

`.claude/skills/` vendors the guildmaster skill kit: 19 skills,
cite-don't-import, including the devague workflow skills. Provenance and
the re-sync procedure live in `docs/skill-sources.md`. Do not reformat or
edit vendored scripts; re-sync from guildmaster instead.

## Conventions

- **Every PR bumps the version**, even docs/config/CI ones. Use the
  `version-bump` skill; the `version-check` CI job blocks merge otherwise.
- **Tests**: `uv run pytest -n auto`. Run a single test with
  `uv run pytest tests/test_cli.py::test_whoami_json`.
- **Lint**: black, isort, flake8 (line length 100), bandit, markdownlint,
  `scripts/scan-secrets.py`.
- **Deploy**: pushing to `main` publishes to PyPI via Trusted Publishing
  (`.github/workflows/publish.yml`); PRs do a TestPyPI dry-run.
- **Frontend** lives in `web/`. CI has a `web` job, markdownlint ignores
  its build output, and SonarCloud covers `web/src`.

## Layout

```text
culture_rules/   library + agent-first CLI (CLI cited from teken's python-cli)
  cli/                    parser, error/output contract, _commands/ (verbs)
  engine/ model/ actors/  the rules engine, its model and actor adapters
  events/ machines/ ops/  event ingest, machines, backup and logs
  store/ io/ auth/        MongoDB + memory stores, export/import, access
  server/ node/ mcp/      HTTP API, engine node daemon, MCP server
  extensions/             the registry, and one package per app (its integration code)
                          (apps register validators, trigger filters, phrases, health
                          sections, event reservations and route roles there too)
  explain/                markdown catalog for `explain`
web/                      the React Flow editor (built into culture_rules/web_dist)
api/openapi.json          the pinned API contract
docs/                     spec, demo.md, operations/, harness docs
tests/                    pytest suite
.claude/skills/           vendored guildmaster skill kit (cite-don't-import)
docs/skill-sources.md     skill provenance ledger
culture.yaml              mesh identity (suffix + backend)
.github/workflows/        tests + deploy (PyPI Trusted Publishing)
```

This file describes the repository **as it exists on disk today**. When
you edit, keep claims grounded in checked-in reality. If a section drifts
ahead of reality, mark it *planned*. For the
full workflow conventions (worktree layout, memory discipline,
`ask-colleague` usage), see [`CLAUDE.md`](CLAUDE.md). Those conventions
apply to work in this repo whichever harness is doing it.
