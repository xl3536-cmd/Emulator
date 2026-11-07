# Backend

This backend is a FastAPI runtime for the full-stack hardware emulator. It owns persisted configuration, live runtime state, CSV scheduling, and hardware-facing adapter code for RTD, ball valve, leak sensor, and Arctic heat pump emulator domains.

See [SCHEDULING.md](SCHEDULING.md) for synchronized Controller replay, the supplied test
formats, mocker integration, pump presets, verification coverage and offline checks.

## Entry Point

`app.py` creates the FastAPI app, installs CORS middleware, mounts all API routers, and starts the emulator runtime loop through `emulator_manager` during application lifespan startup.

Main route groups:

- `/api/config`: read and replace persisted emulator configuration.
- `/api/runtime`: get the complete live runtime snapshot.
- `/api/runtime/scheduling`: synchronized status, preview/prepare/stop/clear, and run-log download.
- `/api/runtime/rtd`: manually set RTD board bits when synchronized scheduling has released the rig.
- `/api/runtime/valves`: set or clear CV valve input voltage overrides.
- `/api/runtime/leak-sensors`: write configured leak sensor output voltage.
- `/api/runtime/arctic-hp`: start/stop the Arctic Modbus server and edit device registers.
- `/api/runtime/grundfos/{card_id}/start` and `/stop`: start/stop the selected pump's adapter group.
- `/api/runtime/grundfos/{card_id}/values/{field}`: apply a live value (`{"value": number}`) or release a command/measurement override (`{"value": null}`).

Grundfos follows the same route/controller/service/manager/sensor layers. Configuration persists in `grundfos.devices`; `/api/runtime` includes its snapshots under `grundfos`. The sensor adapter owns the bundled C engine processes. See [the setup guide](../GRUNDFOS_SETUP.md) for build instructions and emulator compatibility with the unchanged top-level controller src.

## Runtime Flow

The backend has a deliberately layered request path:

```text
routes -> controllers -> services -> managers -> sensors/hardware adapters
```

The runtime loop is owned by `src/managers/emulator_manager.py`. Every 0.5 seconds it:

1. Ticks ball valve logic so CV and OV states follow detector inputs and feedback timing.
2. Saves persisted CV runtime state when needed.
Synchronized scheduling runs in its own serialized actor, which observes the Controller feed and applies recorded measurement rows through the existing device managers. There is no separate CSV playback timer.

Configuration updates go through `ConfigService`, are validated by Pydantic models, are persisted to `emulator_config.json`, and are hot-applied to managers.

## Persistence

- `emulator_config.json`: full user-editable configuration.
- `emulator_runtime.json`: small persisted runtime state for CV valves. It is still written, but
  not read back at startup: every CV starts closed (see below).

Both files are handled by `src/config`.

## CV Feedback

- **Feedback is always on the wire.** A CV holds its last position voltage (2-10 V) even when its
  relay detector is off. A real LRB24-SR reads about 0 V unpowered; the emulator deliberately
  does not, so Controller's 0.1 s power-pulse discovery finds every CV no matter when this loop ticks.
- **Power still gates movement.** With the detector off the valve does not move; a ramp cut by
  power loss freezes where it is and resumes toward the command when power returns.
- **Every CV starts closed.** On backend start each CV is set to `v_min` (2.0 V) and that voltage
  is written on the first tick. A config save from the UI keeps current positions.
- Tests: `tests/test_cv_valve_state.py`.

See [relay hardware and bulk configuration](RELAY_HARDWARE.md) for mux wiring, operator controls, and hardware-free checks.

## Hardware Boundary

Hardware-specific code lives under `src/sensors`. Managers use those adapters but keep business logic and snapshots centralized. Missing Python hardware libraries or missing boards should degrade into runtime error/status fields instead of crashing the backend.

Ball valve relay detector hardware is shared by CV and OV valves through `src/sensors/ball_valve/relay_hardware.py`. The relay detector data remains part of the valve runtime/config block because the frontend card needs detector status together with valve control state.

## Documentation Map

Each backend package has a local README:

- `src/config/README.md`
- `src/controllers/README.md`
- `src/managers/README.md`
- `src/models/README.md`
- `src/routes/README.md`
- `src/scheduling data/README.md`
- `src/sensors/README.md`
- `src/services/README.md`
- `src/utils/README.md`
