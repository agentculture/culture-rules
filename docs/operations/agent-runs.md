# Operations: running the agent run actor on a node

The agent run actor submits a workflow step to culture-agents' core as a run.
This page is the operator's side: the order to roll it out, where its state
lives, and what to check after a restart. How to configure the actor and write
the step is [../actors/agents.md](../actors/agents.md).

The acceptance of this feature on a real machine has **not been run**, so
nothing here is a measured result of one.

## Rollout order

The actor is pinned to one machine (the example node is `thor`), and the core
runs on that machine under the same user as the node.

1. **culture-agents' core at control API 4.2 first**, on the pinned machine
   (culture-agents 0.20.0 or newer, with its `agents` CLI built from the same
   checkout). Put the allow-list entry for the agent, the harness and the
   checkout in place, and make sure the checkout holds the commits the
   workflows will name.
2. **Actor configuration first**, as [rollout.md](rollout.md) requires for any
   release that adds something the code reads from configuration: create the
   stored actor (with its `machine` pin) while the release in use is still
   running. An older node ignores the kind and, with no pin, would build a
   colleague actor from the document, which is why the pin is mandatory and
   the save refuses an unpinned actor.
3. **This release on the pinned node**: `pause`, `upgrade`, as in
   [rollout.md](rollout.md). Every other node can take the release at its turn;
   a node on another machine leaves the actor and its runs alone.
4. **Then the workflows**: move a step to the new actor by naming its id, while
   the rules are paused (after `import`, before `enable`). To go back, name the
   bridge actor again; it stays until D6 (planned).

A rollback runs the other way (see "Rollback" in [rollout.md](rollout.md)); the
actor configuration can stay, because the previous release ignores it. Runs
already submitted keep running at the core; the previous release does not read
their records.

## State on the node

| What | Where | Notes |
|---|---|---|
| Run records | the store, collection `agent_run_records` | one per step attempt, written before the submit; never holds a token; included in the store backup and restored with the runs |
| Run tokens | `${XDG_STATE_HOME:-$HOME/.local/state}/culture-rules/run-tokens/` | directory mode 0700, one file per run, mode 0600, never under `/tmp`; the node has no setting for another place |
| Run branches | `runs/<run id>` in the checkout on the core's machine | stay until `agents branches remove` |

The token files are only on the pinned machine and are not worth backing up: a
lost token is handled (the node cancels as the socket's owner). If the node runs as
a systemd user unit, make sure its `HOME` or `XDG_STATE_HOME` is the same on
every start, or tokens written before a change are not found (the sweep removes
files nothing names after an hour; the run is then cancelled without a token).

## What to check after a restart

- **The node**: `culture-rules node run` logs no stage error for the delivery or
  cancel stage. A waiting step reads its run again on the next cycle. In the
  workflow run (`culture-rules runs show <id>`), the step's `agent_run` shows
  the run id and its status.
- **The core**: `agents runs list` on the core's machine lists the runs; a run
  that ran across the restart is taken back by the core (culture-agents,
  `docs/d2/part-one.md`). A worker's survival across a restart of the unit with
  a real run is NOT VERIFIED.
- **The socket**: the node and the core run under the same user and the socket
  path matches the actor's `socket_path` or the default. A refused or missing
  socket makes steps wait (blocked), not fail, until the run deadline the step
  first sent has passed (about its timeout less a minute); then the step fails.
- **Open records**: any record whose actor was deleted or pinned elsewhere is
  left alone; its step ends by its own deadline.
- **Branches**: `agents branches list --repo <checkout>` on a schedule you
  choose. culture-rules removes no run branch.

## MongoDB versions (culture-rules issue 155)

MongoDB 8.0.21 to 8.0.36 cannot start on the newer kernel. Before an
acceptance, or any rollout that touches a store member, **check each member's
mongod version** and replace one in that range first. The replica set is
described in [replica-set.md](replica-set.md). This is a note from the issue,
not something this feature changes.

## Limits to plan for

- A run's question inside a workflow is not supported yet (planned).
- A store write that fails right after the core created a run leaves the step
  blocked: it asks again as the same attempt with the same key, and the core
  answers with the same run. No second run is started.
- A submit whose answer is not the contract's (after the core may have created
  the run) fails the step, not retried; such a run is not tracked and ends by
  its own deadline.
- Each of the node's two stages for agent runs (read and deliver; cancel) starts
  no further record after 20 seconds in one cycle and goes on from there in the
  next; the record in hand is finished first (up to about 45 seconds more).
- A run's reads and its cancel go to the control socket its submit went to,
  also after the actor's `socket_path` was edited.
- Do not edit an actor's machine or `socket_path` while one of its steps is
  blocked before its submit was answered. After a move to another machine the
  repeat's run is read and cancelled by no node; after a socket edit a run the
  first submit may have made on the old core is not tracked. Either ends by its
  own deadline.
- A step needs at least 60 seconds left to submit; the run's deadline is the
  step's less 60 seconds.
- Nothing fetches a commit into the checkout.
- A cancel the core answers with `unavailable` counts as a try, like a core
  that does not answer: it is asked again on later cycles, a few times in all,
  and after that the run ends by its own deadline. Any other refusal of a
  cancel is final.
- One submit may hold a node cycle for about half a minute when the core is
  slow: three attempts of ten seconds each, with at most two seconds between.
