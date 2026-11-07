# Synchronized controller scheduling

The Scheduling tab replays recorded measurements while an external controller
runs the corresponding procedure. A prepared dataset owns the rig until it is
cleared, and manual configuration/output changes are blocked during that time.
The controller feed determines replay boundaries; the emulator does not start or
stop controller procedures.

## Local setup

1. Install the backend requirements and build the Grundfos engine as described
   in `GRUNDFOS_SETUP.md`.
2. Configure your actual devices, adapters and network settings locally. Public
   pump presets contain example identities; they do not discover an installation.
3. Supply private mode documents and startup bindings as described in
   `src/scheduler/modes/README.md`. Missing tables or bindings block preparation.
4. Start the external controller-mocker if selected families require it. Its
   families must match `MOCKER_FAMILIES`. An Arctic mocker serves the ESP32 HTTP
   surface; Modbus register commands still use the emulator's wired RTU server.
5. Make the controller feed and procedure endpoints reachable from the emulator.

Environment variables are read when the backend is constructed:

| Variable | Default |
| --- | --- |
| `CONTROLLER_BASE_URL` | `http://localhost:8001` |
| `MOCKER_BASE_URL` | `http://localhost:8090` |
| `MOCKER_FAMILIES` | `arctic,climate_master,cm_circulation` |
| `LIBRARY_PATH` | `~/controller-test-library` |
| `CSV_TIME_COLUMN` | `Timestamp` |
| `SYNC_LOG_DIR` | `~/emulator-sync-logs` |

Keep real addresses, recorded CSVs, wiring, calibration, procedure libraries and
logs outside public Git history. See `../PUBLIC_RELEASE.md` for privacy checks.

## Replay workflow

1. Select the source YAML and matching CSV, plus an accelerated YAML if needed.
   Uploads are snapshots; the emulator does not update the external library.
2. Choose **Validate & preview**. The preview checks timestamps, procedure
   semantics, actuator mappings, conditions, output bindings and startup state.
   Resolve every blocker before preparing. Unreadable temperatures are not
   converted to zero; explicitly excluded sensors retain their manual output.
3. Choose **Prepare synchronized run**. Preparation starts configured adapter
   groups, checks readiness, enables pump bus control, asserts the locally defined
   baseline, and applies recorded row-zero measurements.
4. Start the matching procedure on the controller. The emulator follows fresh
   feed events and checks observed writes against expected commands. It does not
   write row-zero target commands on the controller's behalf.
5. Watch the active step, held row, feed health and output evidence. **Stop & hold**
   freezes data advancement. Stop the controller before **Clear & release**,
   which restores prior RTD output sources and releases pump overrides.

The startup preview separates the baseline actually asserted from the state the
controller must command next. Bindings use stable IDs and remain independent of
editable display names. Save startup-binding changes locally and validate again.
There are no public physical-routing defaults or recorded installation examples.

## Runtime behavior

The Live Overview shows configured devices, output ownership, readback, command
feedback and stale-data status. Estimated board temperatures are not independent
measurements. A missing value remains unavailable; zero and false remain valid
readings. Mocker output snapshots show the emulator's last successful push and
observed writes, rather than a fresh read of the remote service.

Only one snapshot request runs at a time. Timeouts, failed polls and stale data
are surfaced. Replay uses monotonic deadlines rather than synchronized wall
clocks. Feed cursor errors, missing evidence and partial output failures block
advancement instead of silently skipping verification.

The old binary-code CSV player and its looping timers are retired. Manual RTD
controls remain available after clearing a synchronized dataset. Old playback
routes return HTTP 410.
