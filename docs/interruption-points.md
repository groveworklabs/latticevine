# The first demo's interruption points

Session A runs the nickname plan with the scripted planner and is stopped at one of six points. Session B is a fresh process whose only session input is the handoff. It reports the handoff, then resumes the thread. `tests/test_interruptions.py` reproduces each point and checks everything below.

## Running the demo

```bash
uv run latticevine checkout /tmp/demo/app --parcel-desk .parcel-desk   # prints BASE
LATTICEVINE_CRASH=after:ledger:check_started:return-nickname \
  uv run latticevine run /tmp/demo/app --base BASE --workdir /tmp/demo/work \
    --ledger /tmp/demo/ledger --parcel-desk .parcel-desk
uv run latticevine resume /tmp/demo/app --base BASE --workdir /tmp/demo/work \
  --ledger /tmp/demo/ledger
```

Set `UV_OFFLINE=1` for both sessions, or for neither. It is one of the checks' declared inputs, so changing it makes their evidence stale.

A crash point ends its process group with `SIGKILL`. Run session A as its own job, as an interactive shell does, or in a new session: from a script, its process group may include the script.

## Crash points

`LATTICEVINE_CRASH` names one point. It ends the process group just before or just after a durable commit:

- **`<before|after>:ledger:<commit>`** is a commit of the ledger's single commit function, in the verifier. `<commit>` is an event kind (`plan_accepted`, `check_started`, `check_finished` or `progress_saved`), optionally followed by a step, as in `check_started:return-nickname`. The verifier ends its own process group; the workflow sees its verifier killed and ends its own.
- **`<before|after>:checkpoint:<node>[:<n>]`** is the checkpointer's save of the writes of `node`'s n-th run in this process, the first by default. The nodes are listed in `workflow.py`'s graph.
- **`<before|after>:preview:<commit>[:<n>]`** is the preview store's n-th commit of that name in this process: `publish` for a delivery of `publish_preview`, `decision` for the review stub's. [docs/demos.md](demos.md) uses it to lose a response.

## Session A's path

With nothing stopping it, session A runs the plan:

1. It accepts the plan.
2. It makes the storage edit and runs the storage check, which passes.
3. It makes the API edit. That makes the storage evidence stale, so it reruns the storage check, which passes again, and then starts the API check.

The six points fall along this path.

## The six points

In each "Ledger after A" entry, `started` and `finished` are a check's events, with the finish's verdict.

### 1. The plan is accepted, and nothing else

- **Crash:** `after:ledger:plan_accepted`, before the thread's first checkpoint.
- **Ledger after A:** `plan_accepted`.
- **Handoff:**
  - **Next:** run check `store-nickname` for step `store-nickname`.
  - **Blocker:** none: the check has not run yet.
  - **Last reliable result:** none.
  - **Current edits:** none.
- **Session B:** finds no checkpoint for the thread, so it starts the thread, makes the storage edit and runs the storage check first.

### 2. The storage edit is saved

- **Crash:** `after:checkpoint:execute`: the storage edit is applied and its checkpoint writes are durable.
- **Ledger after A:** `plan_accepted`.
- **Handoff:**
  - **Next:** run check `store-nickname` for step `store-nickname`.
  - **Blocker:** none: the check has not run yet.
  - **Last reliable result:** none.
  - **Current edits:** added `src/parcel_desk/migrations/0004_collection_nickname.sql`, and modified `src/parcel_desk/orders.py`.
- **Session B:** keeps the saved edit. It doesn't make the edit again, and runs the storage check first.

### 3. The storage check ran, but its finish was never recorded

- **Crash:** `before:ledger:check_finished:store-nickname`.
- **Ledger after A:** `plan_accepted`, `started` `store-nickname`.
- **Handoff:**
  - **Next:** run check `store-nickname` for step `store-nickname`.
  - **Blocker:** the check was interrupted: attempt `…` started at `…` and never finished. Rerun it.
  - **Last reliable result:** none.
  - **Current edits:** as at point 2.
- **Session B:** repeats the interrupted request, which the verifier answers as interrupted, starting nothing. It then runs the storage check under a new request.

### 4. The storage check passed

- **Crash:** `after:ledger:check_finished:store-nickname`, before the workflow checkpointed the result's reference.
- **Ledger after A:** `plan_accepted`, `started` `store-nickname`, `finished` `pass`.
- **Handoff:**
  - **Next:** run check `return-nickname` for step `return-nickname`.
  - **Blocker:** none: the check has not run yet.
  - **Last reliable result:** check `store-nickname` for step `store-nickname` passed on the current files.
  - **Current edits:** as at point 2.
- **Session B:** repeats the request, and the verifier answers with the finished attempt. B makes the API edit, then reruns the storage check, which the edit made stale.

### 5. The API edit is saved, so the storage evidence is stale

- **Crash:** `after:checkpoint:execute:2`.
- **Ledger after A:** `plan_accepted`, `started` `store-nickname`, `finished` `pass`.
- **Handoff:**
  - **Next:** run check `store-nickname` for step `store-nickname`.
  - **Blocker:** its evidence is stale: workspace changed since attempt `…`. Rerun it.
  - **Warning:** names the modified `src/parcel_desk/orders.py` and `tests/test_orders.py`.
  - **Last reliable result:** none.
  - **Current edits:** as at point 2, plus modified `tests/test_orders.py`.
- **Session B:** reruns the storage check first, because the workspace changed since it passed. It leaves the edited files alone.

### 6. The API check was started and never finished

This is the brief's demo: session A passed the storage check, edited the API, and was stopped midway through its API test run.

- **Crash:** `after:ledger:check_started:return-nickname`.
- **Ledger after A:** `plan_accepted`, `started` `store-nickname`, `finished` `pass`, `started` `store-nickname`, `finished` `pass`, `started` `return-nickname`.
- **Handoff:**
  - **Next:** run check `return-nickname` for step `return-nickname`.
  - **Blocker:** the check was interrupted: attempt `…` started at `…` and never finished. Rerun it.
  - **Steps:** `store-nickname` verified; `return-nickname` interrupted; `show-nickname` missing, blocked by `return-nickname`.
  - **Last reliable result:** check `store-nickname` for step `store-nickname` passed on the current files.
  - **Current edits:** as at point 5.
- **Session B:** names the API step as the first eligible action and reports its check as interrupted, not passed or failed. It reruns the API check without touching the edited files, then finishes the plan.

## What every point shares

- Session A dies by `SIGKILL`.
- Session B's output starts with the handoff exactly as the verifier renders it.
- Until B applies its first edit, every path in the checkout, `.git` included, keeps its bytes, its mode and its modification time. The test stops B with `after:checkpoint:propose`, just before its first edit is applied, and compares the whole checkout with what A left; a second B then finishes the run.
- B leaves `.git` byte for byte as A left it.
- B ends with every step verified and its proposal waiting for review, and the checkout's files equal a clean application of the three edits: no edit is applied twice, and none is undone.
