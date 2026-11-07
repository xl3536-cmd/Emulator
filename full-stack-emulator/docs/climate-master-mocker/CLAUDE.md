# ClimateMaster mocker surface — what the code does

Companion to `DESIGN.md` in this folder, which covers why. This file covers the
files, the payload, the failure modes and how to run it.

---

## 1. Files

| File | Role |
| --- | --- |
| `backend/src/scheduler/mocker_client.py` | **Edited.** One method added: `MockerClient.state()` → `GET /v1/state`, role `emulator`. Everything else is the verbatim upstream reference client. |
| `backend/src/services/climate_master_service.py` | **New.** Builds the merged view. Owns the catalog index and all error handling. |
| `backend/src/controllers/climate_master_controller.py` | **New.** Thin pass-through, matching `arctic_controller`. |
| `backend/src/routes/climate_master_routes.py` | **New.** `GET /api/runtime/climate-master/mocker`. No write verbs, ever. |
| `backend/app.py` | **Edited.** Two lines: import and `include_router`. |
| `frontend/src/features/climateMaster/climateMasterMocker.js` | **New.** Pure derivations — status, formatting, grouping, connection summary. |
| `frontend/src/features/climateMaster/ClimateMasterPage.jsx` | **New.** Presentation and the 2 s poll. |
| `frontend/src/App.jsx` | **Edited.** `ClimateMaster` tab, id `climate-master`. |
| `frontend/src/api/client.js` | **Edited.** `api.getClimateMasterMocker()`. |
| `frontend/src/styles.css` | **Edited.** Appended `.cm-*` rules. |
| `backend/tests/test_climate_master_mocker.py` | **New.** 13 tests, unittest, no rig. |
| `frontend/src/features/climateMaster/climateMasterMocker.test.js` | **New.** 9 tests, `node:test`. |

Nothing in `src/scheduler/engine.py`, `rig.py`, `step_mapper.py` or
`sync_scheduling_manager.py` was modified.

---

## 2. The endpoint

```
GET /api/runtime/climate-master/mocker
```

Always 200 while the emulator itself is up. An unreachable or misbehaving mocker is
reported in the body, not as an HTTP error.

```jsonc
{
  "url": "http://127.0.0.1:8090",
  "fetched_at": "2026-11-04T17:41:02.113Z",
  "reachable": true,
  "error": null,                       // non-null = something is wrong; see §4
  "expected_families": ["arctic", "climate_master", "cm_circulation"],
  "served_families": ["arctic", "climate_master", "cm_circulation"],
  "climate_master_served": true,
  "circulation_served": true,
  "contract": 1, "contract_expected": 1, "contract_ok": true,
  "boot_id": "a1b2c3d4",
  "run": {"run_id": "run-42", "started_at": "..."},
  "devices": [
    {
      "device_id": 1,
      "measured":    [ /* 26 points: 2 replayed + 24 dark */ ],
      "commands":    [ /* 15 points: 8 with an actuator, 7 without */ ],
      "echoes":      [ /* 2 points, owned by Controller */ ],
      "circulation": [ /* 2 cm_circulation coils */ ]
    },
    { "device_id": 2, "...": "..." }
  ],
  "counts": {"points": 90, "replayable": 4, "dark": 48, "live": 3}
}
```

`counts` are across both units: 4 replayable = 2 `lwt_*` × 2 devices, 48 dark = 24 × 2.

### A point

```jsonc
{
  "key": "cm.1.emergency_shutdown",     // mocker key
  "family": "climate_master",
  "point": "emergency_shutdown",
  "class": "command",                   // measured | command | echo
  "type": "binary",
  "unit": "active | inactive",
  "csv_column": "CM1_Emergency_Shutdown",
  "replayable": false,                  // the emulator pushes this from the recording
  "address": {"object_id": "binary-value,8", "device_instance": 101034},
  "actuator": "cm.power",               // scheduler actuator id, or null

  "live": true,                         // the mocker reported this key on this read
  "value": true,                        // null whenever unreadable is set
  "display_value": "shutdown",          // ← the inversion is applied here
  "unreadable": false,
  "unreadable_reason": null,            // "never set" | "expired" | ...
  "expires_in_s": null,
  "last_writer": "controller",
  "last_write_age_s": 0.4,
  "observed_write": {"value": true, "seq": 7, "observed": 12.5}   // or null
}
```

**`display_value` is the field to render, not `value`.** It is computed with
`mocker_client.step_value_for`, the same function the scheduler uses, so the one
inverted mapping in the whole set — `emergency_shutdown: true` means *shutdown* —
is applied exactly once and in one place.

---

## 3. Frontend derivations

All in `climateMasterMocker.js`, all pure, all tested.

| Function | Returns |
| --- | --- |
| `pointStatus(point)` | `'dark'` \| `'unknown'` \| `'unreadable'` \| `'readable'`, checked in that order |
| `formatPointValue(point)` | the display string; `Unreadable · expired` and friends for non-readable points |
| `formatExpiry(point)` | `'7.1 s left'`, `'expired'`, `'never set'`, `'—'` |
| `formatWriter(point)` | `'emulator · 1.9 s ago'` |
| `formatObservedWrite(point)` | `'seq 7 · true'` or `null` |
| `splitMeasured(device)` | `{replayed, dark}` |
| `actuatorCommands(device)` / `nonActuatorCommands(device)` | commands with / without an actuator id |
| `connectionSummary(view)` | `{state: 'ok'\|'warn'\|'down', label, detail, chips}` |

`pointStatus` order is load-bearing. `dark` is checked before `live` so a point with
no recording column keeps saying so during a mocker outage.

---

## 4. Failure modes, and what each looks like

| Condition | `reachable` | `error` | On screen |
| --- | --- | --- | --- |
| Mocker down / refused / timeout | `false` | `mocker unreachable at <url>: ...` | red banner; catalog still listed, every point `unknown` |
| Contract version differs | `true` | the 4xx detail | amber banner naming both versions |
| A family in `MOCKER_FAMILIES` is not served | `true` | `mocker does not serve climate_master` | amber banner |
| `climate_master` and `cm_circulation` both off | `false` | `Neither ... is in MOCKER_FAMILIES (...)` | red banner; **no HTTP call is made** |
| Emulator's own API fails | — | — | page keeps the last view and adds `Status is stale · <reason>` |
| Point past `valid_for_s` | `true` | `null` | that row only: `Unreadable · expired` |

Every caught mocker failure is logged at WARNING through `src/utils/logging.py` with
the url and reason. The service never raises into the route.

---

## 5. Running and testing

```bash
cd full-stack-emulator/backend && python3 -m unittest tests.test_climate_master_mocker -v
```

```bash
cd full-stack-emulator/frontend && node --test src/features/climateMaster/climateMasterMocker.test.js
```

```bash
cd full-stack-emulator/frontend && npm run build
```

The backend tests need only the standard library — no pydantic, FastAPI, PyYAML or
rig — because the service defers its `emulator_manager` import. The rest of
`backend/tests/` does need PyYAML and will fail to import without it.

To exercise it against a real mocker:

```bash
cd ../controller-mocker && python3 -m mocker
```

```bash
curl -s localhost:8000/api/runtime/climate-master/mocker | python3 -m json.tool | head -40
```

---

## 6. Things that will bite

- **Re-copying `mocker_client.py` from `controller-mocker` drops `state()`** and this whole
  surface goes blind with a 404-shaped `MockerContractError`. Re-add the method.
- **Do not render `value` for a binary.** `cm.power` reads backwards. Use
  `display_value`.
- **Do not treat `unreadable` as a boolean on the wire.** It is a reason string or
  null. The service normalises it into `unreadable` + `unreadable_reason`; nothing
  downstream should re-parse the raw field.
- **Do not add a write route here**, however convenient a "set a test value" button
  would be. `tests/test_climate_master_mocker.py::test_the_route_exposes_no_write`
  will fail, and it is meant to.
- **The 24 dark points per unit are not a bug.** They have no CSV column, so they
  answer every Controller read with `no_response "never set"` for the whole run. A
  pass/fail condition written against a ClimateMaster alarm state or fault counter
  is not being tested by this path.
