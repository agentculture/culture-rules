# The agent run actor (a step run as a culture-agents run)

A workflow step can hand its work to an agent through **culture-agents'
control plane**. The step submits a run to the culture-agents core, waits for
the run's terminal state, and resumes with the run's result. culture-rules
never owns the agent's session: the run is a run of the control plane, so you
can list, watch and cancel it there with the `agents` CLI.

This guide is for the operator who configures the actor and the author who
writes the step. It covers the prerequisites, the stored actor, the step, what
a step receives, the deadline, what is refused, watching and cancelling, the
token, restarts and outages, the run branches, and a walk-through against a
stub core.

**State of this feature.** It is built and tested against a fake core and
against a real culture-agents core running its stub harness (see
[Try it against a stub core](#try-it-against-a-stub-core)). The acceptance of
delivery gate D4 on a real machine has **not been run**, and a real harness
(Claude Code or OpenCode) through this actor is **NOT VERIFIED**. A real
harness on aarch64 is NOT VERIFIED in culture-agents itself.

## When to use it

An `agent` actor in culture-rules is one of three kinds, chosen by its
`params`, never guessed:

| Kind | Marked by | What a step does |
|---|---|---|
| Bridge actor | `params.bridge_url` | posts to a cultureagent bridge |
| **Agent run actor (this guide)** | any of `agent_id`, `harness`, `checkouts`, `caller` | submits a run to the culture-agents core |
| Colleague actor | none of the above | one-shot `colleague work` |

- A workflow **moves to the new actor by naming another actor id** in the
  step's placement. To go back, name the bridge actor again. Nothing else in
  the workflow changes.
- The **bridge actor stays until D6** (planned). Both live side by side.
- The **Jira conversation with the `operate` role stays on the cultureagent
  bridge**: the control plane has no unsandboxed role. An answer for it is a
  follow-up (planned).
- **A run's question inside a workflow is not supported yet** (planned). Claude
  Code and OpenCode have no ask path in culture-agents, and a question is not
  shown as a culture-rules ask. A step has no steer or answer call either.
- The old mesh actor was removed in 0.48.0 and is not described here.

## Prerequisites on the core's machine

1. **culture-agents' core at control API 4.2**, built and running. A 4.1 core
   is refused by this actor (`incompatible_version`). culture-agents 0.20.0 is
   the first release that speaks 4.2; build the core and the `agents` CLI from
   the same checkout.
2. The core runs **under the same user as the culture-rules node**. The core's
   control socket is mode 0600 in a 0700 directory, with no network transport,
   so only a process of the core's own user can reach it. The node finds the
   socket from the actor's `socket_path`, else `$CULTURE_AGENTS_SOCKET`, else
   `$XDG_RUNTIME_DIR/culture-agents/core.sock`, else
   `${XDG_STATE_HOME:-$HOME/.local/state}/culture-agents/core.sock`.
3. **An allow-list entry on the core** for exactly the agent, the harness and
   the checkout. Dispatch is denied by default; no request, task or prompt can
   add an entry, and only the core's operator edits the file. The file is
   `${XDG_CONFIG_HOME:-$HOME/.config}/culture-agents/allowlist.json`:

   ```json
   {
     "version": 1,
     "entries": [
       {
         "agent_id": "thor-culture-agents",
         "harness": "claude-code",
         "repo": "/srv/repos/demo"
       }
     ]
   }
   ```

   `agent_id`, `harness` and `repo` must match the actor's `agent_id`,
   `harness` and the **checkout path** the actor maps the clone URL to (the
   core compares real paths, with no wildcards). One entry per agent,
   harness and checkout. A step with no matching entry fails `denied`. The core
   reads the file on each request (`allow-list ok, N entries` is logged at
   start), so no restart is needed after an edit.
4. **The checkout exists on that machine and already holds the commit a step
   names.** Nothing fetches: if the commit is missing the step fails
   `base_commit_missing` and no run is created. Whoever owns the workflow keeps
   the checkout current (for example `git -C /srv/repos/demo fetch`).

## The stored actor

Create it as an admin, before any workflow names it. Every parameter:

| Param | Required | Meaning |
|---|---|---|
| `agent_id` | yes | the mesh id of the agent the core runs, as the allow-list names it |
| `harness` | yes | the harness id the core runs (`claude-code`, `opencode`, or `stub` for tests) |
| `checkouts` | yes | map from **clone URL** to the **checkout path on the core's machine**; the lookup is an exact string match (a trailing slash or `.git` is a different URL) |
| `caller` | yes | the node's one agent principal: the mesh id the core records as the run's owner. A label, not a proof: the core does not authenticate it, and whoever may edit the actor chooses it |
| `socket_path` | no | the core's control socket, when it is not at the default places above. A step attempt keeps the socket of its first try: its repeats, and its run's reads and cancel, go there. An edit here applies from the step's next attempt |

`agent_id` and `caller` must be mesh ids (`<node>-<agent>`, lowercase) and
`harness` a harness id (lowercase words joined by `-`), as the control API
defines them; anything else is refused when the actor is saved (code
`run_agent_format`) and again at dispatch.

And one field of the actor itself:

- **`machine` is mandatory.** Pin the actor to the machine whose node and core
  serve it (`thor` here). An actor with no machine runs on any node, and a node
  running code from before this actor would build a *colleague* actor from the
  same document. Only a pin keeps it on a node that knows the kind. A node on
  another machine leaves the actor and its runs alone. A move to another
  machine applies from the step's next attempt: an attempt keeps the machine
  of its first try (see [Refusals and outages](#refusals-and-outages)).

All four of `agent_id`, `harness`, `checkouts` and `caller` are required once
one is present; a document with only some is refused.

### Refusals at save

| Code | Path | Why |
|---|---|---|
| `required` | `params.<name>` | one of the four required params is missing or empty (the missing one is named) |
| `run_agent_and_bridge` | `params.bridge_url` | `bridge_url` beside a run-agent param: an actor is the bridge or the run-agent kind, never both |
| `run_agent_checkouts` | `params.checkouts` | not a map of non-empty strings, clone URL to checkout path |
| `run_agent_unpinned` | `machine` | no `machine` set |

An unpinned actor saved before the rule, or written around it, is refused at
dispatch too: the step fails, not retried, with the same code, and nothing is
submitted.

### Create it

Save the actor as `actor.json` (the example node is `thor`):

```json
{
  "id": "thor-agent-run",
  "name": "Agent runs on thor",
  "kind": "agent",
  "machine": "thor",
  "params": {
    "agent_id": "thor-culture-agents",
    "harness": "claude-code",
    "checkouts": {
      "https://github.com/agentculture/demo": "/srv/repos/demo"
    },
    "caller": "thor-rules"
  }
}
```

Then, as an admin (writes are dry-run until `--apply`):

```bash
culture-rules actors create --body @actor.json            # dry run: shows what would be written
culture-rules actors create --body @actor.json --apply    # write it
```

The machine `thor` must be enrolled (`culture-rules machines list`), as for any
pinned actor. The same actor can be created in the editor's **Actors** tab.

## A step

A step is an `actor_task` placed on the actor. Its **inputs**:

| Input | Required | Meaning |
|---|---|---|
| `instruction` | yes | the task, in words. The first non-empty of `instruction`, `prompt`, `task`, `text` is used. At most 100000 characters in all, never cut: over it the step is refused |
| `repo` | yes | the **clone URL** the actor's `checkouts` maps (the input first, then `config.repo`) |
| `head_sha` | yes | the **full 40-character commit id** the run starts from (the input first, then `config.head_sha`). A branch name or a short id is refused. The run starts from that commit even if a branch moves later |
| anything else | no | every other input with a value is passed to the agent as **one JSON block** after the instruction, under the heading `## Bound inputs (engine-resolved, verbatim)` |

The inputs `head_branch`, `model`, `async` and `working_path` are not passed in
that block; `model` and `working_path` are refused (below).

Its **config**:

- `require_commit: true` makes a run that succeeded with **no commit** fail the
  step (`no_commit`, not retried). It must be true or false.
- `idempotent: true` is the mark that lets the step's retry policy run again
  when the outcome is unknown: after a run that ended `unknown` (see the table
  below), and after an attempt that ended with no run id while a try of its
  submit may have reached the core (see
  [Refusals and outages](#refusals-and-outages)). Leave it off unless running
  the task twice is harmless.

Settings the step **refuses**: `model`, `sandbox`, `mode` and `working_path`,
whether on the input or in the config. They are the core's operator
configuration, so a step that sets one fails (not ignored), naming the field.

A complete workflow with one such step (`workflow.json`; the placement names the
actor above):

```json
{
  "id": "agent-task-flow",
  "name": "Run an agent task",
  "inputs": [
    {"name": "instruction", "type": "string"},
    {"name": "repo", "type": "string"},
    {"name": "head_sha", "type": "string"}
  ],
  "steps": [
    {
      "id": "work",
      "kind": "actor_task",
      "name": "Agent does the task",
      "inputs": [
        {"name": "instruction", "type": "string"},
        {"name": "repo", "type": "string"},
        {"name": "head_sha", "type": "string"}
      ],
      "outputs": [
        {"name": "run_id", "type": "string", "required": false},
        {"name": "state", "type": "string", "required": false},
        {"name": "final_message", "type": "any", "required": false},
        {"name": "branch", "type": "string", "required": false},
        {"name": "commits", "type": "any", "required": false}
      ],
      "placement": {"actor": "thor-agent-run"},
      "timeout_s": 1800,
      "config": {"require_commit": true}
    }
  ],
  "edges": [
    {"source": "inputs", "source_port": "instruction", "target": "work", "target_port": "instruction"},
    {"source": "inputs", "source_port": "repo", "target": "work", "target_port": "repo"},
    {"source": "inputs", "source_port": "head_sha", "target": "work", "target_port": "head_sha"}
  ],
  "outputs": [
    {"name": "final_message", "type": "any", "source": "steps.work.outputs.final_message"},
    {"name": "branch", "type": "string", "source": "steps.work.outputs.branch"}
  ]
}
```

```bash
culture-rules workflows create --body @workflow.json --apply
```

Give the step a `timeout_s` of its own: the run's deadline comes from it (see
[The deadline](#the-deadline)).

## What a step receives

When the run **succeeds**, the step completes with these outputs:

| Output | Value |
|---|---|
| `run_id` | the culture-agents run id |
| `state` | `succeeded` |
| `final_message` | the agent's text after its last tool output; `null` when the run has none (never the summary) |
| `branch` | `runs/<run id>`, the branch in the checkout that holds the run's commits |
| `commits` | the list of commit ids the run made |

`succeeded` means the agent's turn ended cleanly. It does not mean the task was
done: read `final_message`, and use `require_commit` when the task must leave a
commit.

Every other end **fails the step**:

| Run state | Step | Retried by the step's retry policy |
|---|---|---|
| `failed` | fails | yes |
| `timed_out` | fails | yes |
| `cancelled` | fails | no (stopped on purpose). The node's own cancel of a run whose step attempt is already over is not delivered at all: it never uses up a retry |
| `unanswered` | fails | no (the operator's time to answer passed) |
| `unknown` | fails, "its outcome is not assumed" | only with `config.idempotent: true` |
| `succeeded` with no commit and `require_commit` | fails `no_commit` | no |

A failed step keeps no outputs, so **for a failed run the branch and commit ids
are in the error message** (`...; branch runs/<id>, commits <ids>`), not in the
outputs.

### In a loop

A `for_each` loop gives each body step the current item as an input named
`item`. The actor reads the instruction only from `instruction`, `prompt`,
`task` or `text`, so an item is not the instruction by itself: give the loop an
`instruction` input (the same text for every iteration), and declare both
`instruction` and `item` as inputs of the body step. A body step receives only
the loop inputs it declares by name, so `repo` and `head_sha` are declared the
same way, on the loop and on the body step (or set in the body step's `config`).
The item then reaches the agent in the JSON block of the other inputs, after
the instruction. Each iteration is its own culture-agents run with its own
branch. The actor does not take the item as the instruction; a per-item
instruction needs a body step before this one that outputs it as `instruction`
(not tried).

## The deadline

The run's deadline is **the step's deadline less 60 seconds**
(`DEADLINE_MARGIN_S` in `culture_rules/actors/run_mapping.py`). The step's
deadline is its start plus `timeout_s`. The margin lets the run end
`timed_out` at the core, and that state reach the step, before the step times
out itself. A step with **less than 60 seconds left is refused before any
submit** (not retried, nothing created at the core): a run needs that margin to
reach its end in time. The deadline is fixed by the attempt's first try and
kept on its record; a repeat of the same attempt sends the identical request,
so the core replays the first run. When that deadline passes while the step is
still blocked, the attempt ends (see
[Refusals and outages](#refusals-and-outages)); the next attempt, if the
step's retry policy has one left, has a deadline of its own.

## Refusals and outages

At submit time (the step has just asked the core to run):

| What happened | The step |
|---|---|
| `limit_reached`, `admission_held` | **blocked**: no attempt is used, asked again later. The core recorded nothing under the key, so when no earlier try of the attempt may have reached the core the repeat sends a new run deadline; otherwise it keeps the first one (the key may be on record from that earlier try). The engine's queue bound (twice `timeout_s`) then applies: past it the step fails `queue_timeout`, not retried |
| `unavailable`, or the core does not answer | **blocked**, asked again with the same idempotency key and the same run deadline |
| an answer that is not the contract's (a body that is not an object, a submit answer with no run or no run id, an error with no typed body, a typed error whose code the contract does not list), or `internal`, after the submit was sent | **blocked**, as a lost answer: the core may have made the run (`internal` can come after the run was made), so the same attempt asks again with the same key, the core's replay names the run and the record learns its id. A replay has no token, so the run is cancelled as the socket's owner |
| `denied` (no allow-list entry) | fails, not retried |
| `invalid` (for example a bad field) | fails, not retried |
| `invalid` on `/base_commit` | fails `base_commit_missing`, not retried; the commit is not in the checkout |
| `unsupported`, `not_found`, `conflict` | fails, not retried |
| `internal` at the version read, before any submit | fails, not retried |
| `incompatible_version` (a 4.1 core) | fails, not retried |
| before any submit: a setting the step may not set, a URL with no checkout, a `head_sha` that is not a full commit id, no instruction, a task over the limit, less than 60 seconds left | fails, not retried; nothing is submitted |

A refusal that fails the step (`denied`, `invalid`, `unsupported`,
`incompatible_version`, a version answer outside the contract) closes the
attempt's record `not_submitted` only when no try of the attempt may have reached
the core. When an earlier try may have (its answer was lost, for example), a run
may exist from it: the record is closed `abandoned`, and the step's message ends
with "a try of this attempt may have reached the core earlier, so a run may exist;
it ends by its own deadline".

A **store error** once a try of the attempt may have reached the core (a send was
attempted, or the record says an earlier try may have) never fails or retries the
step: writing the run id, noting how a try ended, closing a refused record, the
`conflict` branch, or reading the record on a repeat leave the step **blocked**
(message `store_error:`), and the same attempt asks again with the same key. A new
attempt would send a new key and the core would make a second run. A store error
while no try can have reached the core is reported to the engine as before (no
acknowledgement, retried by the step's policy); nothing was submitted.

A blocked attempt **ends** when a repeat finds one of these; nothing is
submitted again:

| What the repeat finds | Message starts with |
|---|---|
| the run deadline of the attempt's first try has passed (the step was blocked for about its `timeout_s` less a minute) | how its last try ended: `core_unreachable:`, `unanswered:`, `unavailable:`, `bad_answer:` or `internal:` |
| the actor is now pinned to another machine than the attempt's first try | `moved:` |

Such an end follows one rule, the rule for an unknown outcome:

- if **no try of the attempt can have reached the core** (each try met a
  missing socket or a refused connection, or failed at the version read before
  any submit was sent), no run exists: the step fails **retryable**, and its
  retry policy starts a new attempt with a new idempotency key and a new run
  deadline (on the actor's machine and socket as they are then);
- if **any try may have reached the core** (it was sent and its answer was
  lost, the core answered `unavailable` or `internal`, or it answered outside the
  contract), a run may exist and its id is not known: the step is retried only
  when it is declared `config.idempotent: true`; otherwise it fails, not retried.

Whether a try may have reached the core is kept on the attempt's record, so the
decision is the same after a restart of the node: `submit_sending` is true from
just before a try is sent until how it ended is noted (a node that dies mid-send
leaves a record that counts as reached), `submit_may_have_reached` says whether a
try that ended may have reached the core, and `submit_last_try` how the last
blocked try ended. `submit_may_have_reached` is written false before the first
send and only ever written true after that: once true, it stays true. A record
written by 0.49 has no such field; it counts as reached when it holds a
`step_key` (0.49 wrote it before each send, and could clear the deadline after a
lost answer, so the deadline proves nothing), and as never reached otherwise.

A move to another machine is handled by the machine that finds it: when no try
of the attempt may have reached the core, that machine closes the record
`not_submitted` at once (no run can exist), so nothing is left open on a machine
whose node may never run again. When a try may have, the record stays open for
the node of its first machine, which closes it as `abandoned` once the attempt
is over. An attempt whose record already names its run is not ended by a move:
the first machine's node reads that run, delivers its end to the step, or
cancels it when the attempt is over.

While the step waits (the node reads the run each cycle):

| What happened | The step |
|---|---|
| the core does not answer, or its answer cannot be read at all | **nothing changes**; no state is invented; it asks again next cycle |
| a result that can be read but has a state or `commits` outside the contract | fails as `unrecognised`, not retried |
| `limit_reached`, `admission_held`, `unavailable` | nothing changes |
| `not_found` (the run's directory was removed) and any other refusal | fails, not retried. After another refusal the node still asks the core to cancel the run, which may be active |
| the step's attempt ended some other way (it timed out, a newer attempt runs) | the run's late result is not delivered; the node cancels the run and closes its record |

A step that waits past its own deadline times out by the engine's rules, as any
step does.

## Watching and cancelling

While a step waits, a read of the workflow run through the API
(`culture-rules runs show <workflow run id>`, or `GET /runs/{id}`) carries
`agent_run` on that step: the run id, its `status` (`submitting`, `submitted` or
`terminal`), `terminal_state`, the `machine`, the `actor` and the `attempt`. A
step inside a loop carries the record of its own iteration (its key, such as
`loop[0]/work`), latest attempt. The run token is never in it.

`terminal_state` is usually the run's state at the core (`succeeded`, `failed`,
`timed_out`, `cancelled`, `unanswered`, `unknown`). It can also be one of these,
which are not a run's state:

| `terminal_state` | Run id | Meaning |
|---|---|---|
| `not_submitted` | none | no run was started, and no try of the attempt may have reached the core: the core refused the submit (`denied` by the allow-list, `invalid`, a commit the checkout does not have, an incompatible version, or a version answer outside the contract), the attempt's first run deadline passed, or the actor moved to another machine |
| `abandoned` | none | the attempt ended while its record named no run and a try of it may have reached the core: its answers stayed lost, `unavailable`, `internal` or outside the contract until its run deadline, the core said wait until the attempt was over, the run id could not be stored, the actor moved to another machine, or the core refused a later try for good (`denied`, `invalid`, `unsupported`, an incompatible version). A run the core may hold for it ends by its deadline, which has passed or is close |
| `refused:<code>` | yes | the core refused the read of the run, for example `refused:not_found` when the run's directory was removed |
| `unrecognised` | yes | the result carried no state |

A record closed as `not_submitted` or `abandoned` is open again if its run id
arrives later. A step refused before any submit (a short commit id, no checkout
for the clone URL) has no record, so no `agent_run` at all.

A step that is blocked because the core did not answer, or said wait, shows
`status` `submitting` with no run id and no `terminal_state`: nothing is over,
and the step asks again.

The editor shows the same on the run's canvas (open a run of the workflow in
the Detailed view): under the step's "waiting on thor" line, the card says
**agent run** with the run id as monospace text that selects whole on a click,
and the record's status (`submitted`, or `terminal · <terminal_state>`). Before
the core named the run it says "submitting, no run id yet". A loop has one card:
it shows the run of its body's latest iteration that started one, labelled with
how many its iterations started (**agent run 3 of 3**); the earlier iterations'
runs are in `GET /runs/{id}` (each iteration's key, such as `loop[0]/work`). A
card with the line is laid out taller, so a wrapped run id never covers the card
below it.

With the run id, the operator uses the `agents` CLI on the core's machine:

```bash
agents runs show <run id>      # state
agents runs attach <run id>    # follow its events until it ends
agents runs cancel <run id> --without-token --reason "operator stop"
```

The CLI keeps its own tokens for runs it submitted. A run this node submitted
has its token in the node's token file, not the CLI's, so the operator cancels
it **as the socket's owner** with `--without-token`; the core accepts that only
on its own control socket and records it as made without the token. Steering
and answering need the token and are not offered to a step.

**The node cancels too.** Each cycle, for each of its own records whose step
attempt is over (the step was cancelled, timed out or failed, the workflow run
ended, or a newer attempt of the step runs), the node cancels the run. It uses
the kept token, or, when none is usable, cancels as the socket's owner. It
takes run ids **only from its own records**, never from the core's list, so it
never cancels a run another caller started beside it. It asks the core up to
5 times for one run; after that, a core that stays down leaves the run to end
by its own deadline.

## The token

The core returns a run's `run_token` **once**, in the answer to the submit, and
never on a replay. The node keeps it in a file:

- the directory is `<state dir>/run-tokens/`, where the state directory is
  `${XDG_STATE_HOME:-$HOME/.local/state}/culture-rules` (the node has no setting
  for another). The directory is mode 0700, each file mode 0600 and named by the
  run id. A state directory under `/tmp` is refused.
- it is **never** in the store (which every replica member reads), a log line,
  an error message, the audit log, an API answer or a step's output.
- it is removed when the run is terminal. A **sweep** each cycle also removes a
  token file older than one hour that no open record names. Nothing is swept
  while an open record of the node's own machine has no run id yet (its submit
  may have kept a token the record does not name yet). Another machine's open
  record does not hold the sweep back: a token file is only saved by a submit on
  the record's own machine, and a repeat on another machine submits nothing. This
  assumes each machine has its own state directory; a state directory shared
  between machines (for example a home directory on a network file system) is
  not supported.
- a lost token is lost: the run is still found by its key, and the node cancels
  it as the socket's owner. The token file is the one place to protect. It lives
  on the pinned machine, which is the same machine as the core.

## Restarts and outages

The node keeps one record per submitted run in the store (collection
`agent_run_records`), written **before** the submit, and reads every open record
of its machine each cycle. Nothing is held only in memory.

- **A restart of the node** loses no step: it reads its records and resumes. A
  node that dies between the submit and the write of the run id repeats the
  attempt with the same key and the core replays the first run, so there is one
  run. Stopping the node leaves a running run running.
- **A restart of the core** (the unit's workers survive, culture-agents'
  `docs/core-service.md`): while the core does not answer, a waiting step
  changes nothing and a submit is blocked. When it is back, the next cycle reads
  the run. A run's worker across a restart of the unit is NOT VERIFIED in
  culture-agents.
- **A store outage** fails the stage for the cycle; the node records it and the
  next cycle retries.

Limits an operator must know:

- A store error **once a try may have reached the core** (right after the core
  created a run, while noting how a try ended, while closing a refused record,
  or reading the record on a repeat) leaves the step blocked: it asks again as
  the same attempt with the same key, the core answers with the same run, and
  its id is recorded then. No second run.
- A submit answered with something that is **not the contract's**, or with
  **`internal`**, after it was sent is treated as a lost answer: the step stays
  blocked and asks again with the same key, and the core's replay names the
  run. If the answers stay so until the attempt's run deadline, the step fails
  with a message saying so (`bad_answer:` or `internal:`), retried only when it
  is declared idempotent; a run the core holds for it then ends by its deadline,
  which has passed.
- With a core that is **slow to answer**, each of the two stages (read and
  deliver; cancel) starts no further record after 20 seconds in a cycle and
  goes on from there in the next. The record in hand is finished first, so a
  stage can run longer by one record's requests (up to about 45 seconds).
- A repeated submit the core answers with **`conflict`** (its answer was lost
  and the actor or the inputs changed since) fails the step, not retried; the
  node then cancels the run the core holds under the key.
- A step that stays **blocked until the run deadline it first sent has passed**
  (the core down for about the step's timeout less a minute) ends that attempt
  at its next repeat (within about a minute: blocked repeats back off from 5 to
  60 seconds). A core that was never reached (no socket, connection refused)
  makes it retryable, so the step's retry policy starts a new attempt with a new
  key and a new deadline; a core that may have seen a submit makes it retryable
  only for an idempotent step. With no attempt left, the step fails.
- A record whose **actor was deleted, disabled or unpinned** is left alone: its
  step ends by its own deadline and its run by the run's. A record whose actor
  was **pinned to another machine** since is still read, delivered, cancelled
  and closed by the node of the record's machine, where its token file and its
  socket are.
- A record with **no run id** whose attempt is over (the submit never answered)
  is closed as `abandoned`; a run the core may hold for it ends by its deadline.
  A step that is blocked (the core did not answer, or said wait) is not over:
  its record stays open and the step asks again with the same key.
- A step that is **blocked before its submit was answered** keeps the machine
  and socket of its attempt's first try. After an edit of the actor's
  **`socket_path`**, the repeat still goes to the first socket, with the same
  key, so the core that may have made the run replays it. After the actor was
  **pinned to another machine**, the repeat on the new machine submits nothing:
  the attempt fails `moved:` (retryable when no try reached the core, otherwise
  only when idempotent). With no try that may have reached the core, the new
  machine closes the record `not_submitted` there; otherwise the first machine's
  node closes it. The next attempt runs on the new machine with a record of its
  own.
- A step in a loop shows the record of **its own iteration**, latest attempt, in
  `GET /runs/{id}`; the loop's card on the canvas shows the latest iteration's
  run and how many there were.
- Neither the node nor a step steers, answers or supervises a run.

## Run branches stay until you remove them

culture-rules removes **no** run branch. The `runs/<run id>` branches of
finished steps, including a run that ended after its step was over, **stay in
the checkout** until the operator removes them on the core's machine:

```bash
agents branches list --repo /srv/repos/demo            # each runs branch, its run's state, the git evidence
agents branches remove --repo /srv/repos/demo --dry-run   # what would be deleted
agents branches remove --repo /srv/repos/demo             # delete what is safe
```

The repository must be one the allow-list names. `remove` deletes a branch only
when its run is finished and readable, and git shows its commits reachable from
**another ref**: merge or push the work first, or the branch is skipped with the
reason (its commits would be lost). Every skipped branch is listed.

## Try it against a stub core

There are two honest ways, and one more that needs a database.

### 1. Start a core with the stub harness (checked)

The stub harness needs no sandbox and no model. It writes the files its task
names (`files: a.txt, b.txt`) and commits them. This needs a **built**
culture-agents core (`npm ci && npm run build` in its `core/`; skip this when `core/dist/` is already built); set `CORE` to
its checkout. The socket directory must be mode 0700 and the socket path short
(under about 100 characters), so it is made under your cache directory, not
`/tmp`.

```bash
CORE=/path/to/culture-agents            # a built checkout of culture-agents
mkdir -p "$HOME/.cache"
STUB=$(mktemp -d "$HOME/.cache/ca-stub.XXXXXX")       # mode 0700, short path
: "${STUB:?no temporary directory was made: stop here}"
mkdir -p "$STUB/config/culture-agents" "$STUB/state" "$STUB/demo-repo"

# a checkout with one commit
git -C "$STUB/demo-repo" init -q -b main
echo hi > "$STUB/demo-repo/README"
git -C "$STUB/demo-repo" add README
git -C "$STUB/demo-repo" -c user.name=t -c user.email=t@t.invalid commit -qm one
SHA=$(git -C "$STUB/demo-repo" rev-parse HEAD); echo "$SHA"

# the core's own configuration: the server name, the allow-list entry, the stub harness
printf 'server:\n  name: thor\n' > "$STUB/server.yaml"
cat > "$STUB/config/culture-agents/allowlist.json" <<EOF
{"version":1,"entries":[{"agent_id":"thor-culture-agents","harness":"stub","repo":"$STUB/demo-repo"}]}
EOF
echo '{"stub":true,"dockerBin":"/nonexistent/docker","openshellBin":"/nonexistent/openshell"}' \
  > "$STUB/config/culture-agents/harness.json"

# start the core (these variables apply to this one process only)
env CULTURE_AGENTS_SOCKET="$STUB/core.sock" CULTURE_AGENTS_STATE_DIR="$STUB/state" \
    CULTURE_SERVER_YAML="$STUB/server.yaml" XDG_CONFIG_HOME="$STUB/config" \
    XDG_STATE_HOME="$STUB/state" \
    node "$CORE/core/dist/src/daemon/main.js" > "$STUB/core.out" 2> "$STUB/core.err" &
echo $! > "$STUB/core.pid"; sleep 3; cat "$STUB/core.err"
```

`core.err` should say `listening on .../core.sock ... allow-list ok, 1 entries`.
The allow-list's `repo` must be the directory the checkout is in: a submit for a
path that does not resolve to it is `denied`, and the message names the agent,
the harness and the path it was asked for.
Check the core and send it one run by hand, with the culture-agents CLI (run
from the culture-agents checkout, `uv run agents ...`):

```bash
export CULTURE_AGENTS_SOCKET="$STUB/core.sock"
cd "$CORE"
uv run agents agents list
uv run agents runs submit --agent thor-culture-agents --harness stub \
  --repo "$STUB/demo-repo" --task "files: hello.txt" --base-commit "$SHA"
sleep 2
uv run agents runs list
uv run agents branches list --repo "$STUB/demo-repo"
uv run agents branches remove --repo "$STUB/demo-repo" --dry-run   # skipped: not reachable from another ref
```

To stop the core: `kill "$(cat "$STUB/core.pid")"`. Remove `$STUB` when you are
done. Change back to the culture-rules checkout before part 3 (the `cd "$CORE"`
above moved you).

### 2. The actor against a fake core (checked)

The repository's own tests run the node, the actor and a fake core on a Unix
socket, including a step that resumes when its run ends, a cancel, a restart of
the node and an outage. No database and no running core is needed:

```bash
uv sync
uv run pytest tests/actors/test_run_agent.py tests/actors/test_run_agent_hooks.py \
  tests/actors/test_run_agent_hooks_outages.py tests/node/test_run_agent_kind.py \
  tests/server/test_run_agent_run_id.py -q
```

`tests/actors/test_run_agent_hooks.py` has the step-resumes cases
(`test_a_terminal_state_is_delivered_to_the_step_once` and the others).

### 3. A real node against the stub core

The full path is the real API, a real node and a MongoDB replica set. The
repository's CLI cannot use the in-memory store, so it needs MongoDB and
Docker. This part was run end to end on 2026-12-09 by a reader with only this
guide (one machine, the stub harness): the step waited, then resumed with its
five outputs.

Run the commands from this checkout. Where `culture-rules` is not on your PATH,
write `uv run culture-rules` in its place. Keep `actor.json` and `workflow.json`
outside the checkout, for example in `$STUB`.

First the store and the API, as steps 1 and 2 of [`docs/demo.md`](../demo.md)
give them. The dev identity below is unauthenticated and makes everyone an
admin, so it is for a laptop only:

```bash
# a disposable single-node replica set on 127.0.0.1:27118; it writes an env.sh
# that sets only CULTURE_RULES_MONGO_URI, CULTURE_RULES_MONGO_TLS_CA_FILE and
# CULTURE_RULES_API_URL
bash docs/demo/mongo.sh up /tmp/culture-rules-demo
source /tmp/culture-rules-demo/env.sh

# the API on port 8791 (pick another free port if it is taken, and set
# CULTURE_RULES_API_URL to match)
export CULTURE_RULES_INSECURE_DEV_IDENTITY=1 CULTURE_RULES_IDENTITY=ori
culture-rules serve --port 8791 --admin ori &
export CULTURE_RULES_API_URL=http://127.0.0.1:8791
curl -s "$CULTURE_RULES_API_URL/health"   # "degraded" is right: no node has beaten yet
```

Then, with the stub core from part 1 still running (`$STUB` and `$SHA` as set
there):

```bash
# the machine the actor is pinned to, and the node's name for it
culture-rules machines create --apply \
  --body '{"name":"thor","platform":"linux-x86_64","roles":["engine_node","runner"]}'

# the actor, pointing at the stub core's socket; the clone URL maps to the stub checkout
cat > actor.json <<EOF
{"id":"thor-agent-run","name":"Agent runs on thor","kind":"agent","machine":"thor",
 "params":{"agent_id":"thor-culture-agents","harness":"stub",
  "checkouts":{"https://github.com/agentculture/demo":"$STUB/demo-repo"},
  "caller":"thor-rules","socket_path":"$STUB/core.sock"}}
EOF
culture-rules actors create --body @actor.json --apply

# the workflow from "A step" above, saved as workflow.json, then a direct run
culture-rules workflows create --body @workflow.json --apply
culture-rules workflows run agent-task-flow --apply \
  --input instruction="files: from-rules.txt" \
  --input repo=https://github.com/agentculture/demo \
  --input head_sha="$SHA"

# drive the node a few cycles, then read the run
for i in 1 2 3 4 5; do culture-rules node run --once --host thor; sleep 1; done
culture-rules runs list
culture-rules runs show <the workflow run id>
```

`node run` may warn that the optional events extra is not installed; that is
expected here. The stub ends a run within a few seconds, so by the time you
read the run the step's `agent_run` usually says `terminal` already; with a
real harness it says `submitted` while the step waits. After the step resumes
its outputs are: `state` `succeeded`, a `final_message`, the branch
`runs/<id>` and one commit id. In the stub checkout,
`agents branches list --repo "$STUB/demo-repo"` then shows that branch, which is
still there until you remove it.

When you are done: stop the API and the stub core (the processes you started),
run `bash docs/demo/mongo.sh down /tmp/culture-rules-demo`, and remove `$STUB`.

## What is not built, and what is not verified

- A run's **question inside a workflow**, and steer from a step: not built
  (planned); Claude Code and OpenCode have no ask path in culture-agents.
- A **person** owning a run through chat: not built (planned).
- The Jira conversation's `operate` role on the control plane: not built
  (planned); it stays on the cultureagent bridge.
- **Automatic placement** across hosts and a core on each node machine: not
  built (planned). The actor, the core and the checkout are on one machine.
- The **acceptance on a real machine** is NOT VERIFIED, as is a **real harness**
  through this actor.
- Part 3 above was run with the stub harness on one machine and a disposable
  MongoDB; a waiting step's `submitting` and `submitted` states were not seen
  there, because the stub ends too quickly.
