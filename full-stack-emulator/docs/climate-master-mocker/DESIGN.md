# ClimateMaster ↔ controller-mocker: operator surface

End state of the ClimateMaster slice of the emulator/mocker connection. Source of
truth for the contract itself is the `controller-mocker` repository; the emulator-side
brief is `controller-mocker/docs/CM_EMULATOR_CONNECT.md`. Where this file and the code
disagree, the code is right.

---

## 1. What was already there, and what this adds

The wire between the emulator scheduler and the mocker
and is complete for ClimateMaster. It is not re-described here. In short:

| Concern | Where | Direction |
| --- | --- | --- |
| Push four `cm.*` measured keys per row | `src/scheduler/rig.py` → `MeasuredPusher` | emulator → mocker |
| Poll the write log, own the cursor, fail on a gap | `src/scheduler/mocker_client.py` → `WriteTap` | mocker → emulator |
| Map a write-log entry to one of eight actuator ids | `mocker_client.ACTUATOR_IDS` / `step_value_for` | — |
| Run control, health gate before arming | `RunControl`, `MockerClient.check_ready` | emulator → mocker |
| Feed the engine's wire check | `src/managers/sync_scheduling_manager.py` | — |

What that wire does **not** provide is any way to look down it. Everything the UI
could previously show about ClimateMaster came from the scheduler's own record:
`output_values.mocker` is the last value the emulator *pushed*, and
`mocker_commands` is what its tap *observed*. Neither is evidence that the mocker
currently holds anything. A push that has aged past its `valid_for_s` reads
`no_response "expired"` on Controller's side while the emulator's record still shows the
last number it sent — the exact divergence an operator needs to see.

This slice adds the read-back: a read-only view of `GET /v1/health` and
`GET /v1/state`, and a ClimateMaster tab built on it.

---

## 2. Shape

```
browser                      emulator backend                     controller-mocker
  │                                │                                   │
  ├─ GET /api/runtime/              │                                   │
  │    climate-master/mocker ──────►│                                   │
  │       (every 2 s, tab mounted)  ├── GET /v1/health ────────────────►│
  │                                 ├── GET /v1/state  ────────────────►│
  │                                 │                                   │
  │                                 ├── scheduler snapshot              │
  │                                 │     .mocker_commands (local)      │
  │◄── one merged view ─────────────┤                                   │
```

Three sources merged into one payload:

1. **The bundled contract catalog** (`src/scheduler/contracts/mocker-points.json`)
   supplies the inventory: which points exist, their class, type, unit, CSV column
   and `replayable` flag. Static, so the page renders the full ClimateMaster
   surface even when the mocker is unreachable.
2. **`GET /v1/state`** supplies the live half per point: `value`, `unreadable`,
   `expires_in_s`, `last_writer`, `last_write_age_s`.
3. **The scheduler snapshot** supplies `observed_write` — what this run's write tap
   saw Controller send, with its `seq`. Deliberately a separate field from `value`:
   they are different claims and conflating them is how a replay starts lying.

---

## 3. Decisions

**3.1 Read-only, with no write route at all.** There is no POST, PUT, PATCH or
DELETE on `/api/runtime/climate-master`. The write log is the only evidence a
ClimateMaster wire check has; a surface that could inject an entry would make every
ClimateMaster step passable for the wrong reason. A test asserts the absence of
every write verb in the route module, so the property cannot erode silently.

**3.2 The point inventory is derived, never hand-maintained.** `CM_EMULATOR_CONNECT.md`
lists 24 dark points, 16 command/echo columns and 8 actuators. None of those lists
is transcribed. `replayable` in the catalog already encodes "the emulator has a
recorded column to push from", and `ACTUATOR_IDS` already encodes the actuator map.
A transcribed list drifts from the contract and the drift is invisible; a derived
one fails a test the day the contract changes.

**3.3 `unreadable` is a reason, not a flag.** The mocker's `PointStore.snapshot`
returns the `NoValue` reason string — `"never set"`, `"never written"`, `"expired"`,
`"echo rule did not produce a value"` — or `null`. The reason is the useful half:
`expired` on a replayed point means the scheduler stalled, while `never set` on a
dark point is simply the truth. Both are surfaced.

**3.4 An unreadable verdict outranks any value sent with it.** `_point_view`
discards `value` whenever `unreadable` is set, and the frontend renders the reason
rather than a number. A frozen plausible number is the one failure mode that makes
a replay lie about what Controller could see.

**3.5 Dark is structural and outranks liveness.** A measured point with no CSV
column is reported as dark whether or not the mocker answered, and whether or not
the mocker is reachable. It will never hold a value during a replay, so the page
must keep saying so during an outage rather than degrading to "unknown".

**3.6 Nothing live is cached.** Only the transport object is reused between
requests. A cached reading of an expiring point is precisely the failure this
surface exists to prevent.

**3.7 An unreachable mocker is data, not a 500.** `MockerUnavailable` and
`MockerContractError` are caught and returned as `reachable: false` / an `error`
string with the catalog still rendered. The operator needs to see *which* points
would be dark anyway while the mocker is down.

**3.8 `MockerClient.state()` diverges from the upstream reference client.**
`mocker_client.py` is otherwise a verbatim copy of `controller-mocker/clients/mocker_client.py`.
One method was added, marked as such in its docstring. If that file is ever
re-copied from upstream, `state()` must be re-added or this surface goes blind.

**3.9 The service defers its `emulator_manager` import.** A module-level import
constructs every hardware manager as a side effect. Deferring it into a method
keeps the module a leaf that tests load without a rig, FastAPI or pydantic — which
is why `tests/test_climate_master_mocker.py` runs on a laptop.

**3.10 Polling is 2 s, client-side, while the tab is mounted.** Both routes are
read-only and cursor-free, so polling cannot perturb a replay; `GET /v1/state` does
not touch the write log. The page is unmounted when another tab is active, so a
run with nobody watching costs nothing.

---

## 4. What this surface does not do

- **It does not verify anything.** It shows state. Wire checks stay in
  `src/scheduler/engine.py`, fed only by `TapEvent`s.
- **It does not switch families.** `MOCKER_FAMILIES` remains an environment
  variable read at startup. When ClimateMaster is not assigned to the mocker the
  page says so and makes no HTTP call.
- **It does not touch the MS/TP profile.** The local ClimateMaster BACnet engine
  (`grundfos_engine/cm_*.c`, `src/models/climate_master.py`) is untouched and still
  has no service stack. The two are independent.

---

## 5. Known limitations

1. **`/v1/state` is not contract-replay verified.** The bundled example set has no
   `/v1/state` exchange, so the test fixtures are hand-built from the mocker's own
   `PointStore.snapshot`. The other ten routes stay covered by
   `tests/test_scheduling.py`. Ask for a `11-state.json` example and this gap closes.
2. **`observed_write` is not pruned mid-run.** It is the scheduler's
   `_mocker_commands` dict, which accumulates one entry per key for the life of a
   prepared dataset. Bounded by the number of ClimateMaster keys, so it is a
   staleness question rather than a leak — which is another reason the page reads
   `last_write_age_s` from the mocker rather than trusting that record.
3. **Nothing here has run against a live mocker.** Every test is against a fake.
   The §8 checklist in `CM_EMULATOR_CONNECT.md` is the acceptance procedure and
   has not been executed.

---

## 6. Open item carried from CM_EMULATOR_CONNECT.md §4

The brief asks the emulator to confirm that the existing tap is filtered to exclude
the eight `cm.*` ids whenever `climate_master` is in `MOCKER_FAMILIES`.

**It is, by construction, and there is nothing to filter.** The engine's wire check
(`SyncEngine.verify`) matches only against `TapEvent`s. Recorded CSV columns are used
by `step_mapper.build_step_map` for *timeline alignment* — finding which row a step
begins on — and never as evidence that a write happened. There is no CSV tap to
exclude the eight ids from, so the filter cannot fail to follow the family switch.
