# Local scheduler configuration

Mode JSON files describe physical valve routing and stay private. Supply
`tes_hot_modes.json`, `tes_cold_modes.json`, `nordic_modes.json`, and
`climatemaster_modes.json` locally before synchronized replay. Missing documents
block preparation with a readable error; ordinary manual controls remain available.

Each document has a `modes` list. A mode has `mode_name`, `mode_config` (actuator
names mapped to 0 or 1), and optionally `baseline: true`. Mark the baseline
explicitly or name it starting with `Service Mode`. Agree on the same baseline
with the external controller.

Map module actuator roles to stable target IDs in local `startup_bindings.json`,
or in the `startup_bindings` section of local `backend/emulator_config.json`.
For example, a synthetic role `CM.CV1` might map to `valve:CV1`. Supported targets
are `valve:<id>`, `pump:<id>`, `mocker:<point-key>`, and `controller`.
Emulator configuration overrides the local defaults. There are no public default
wiring assignments. These JSON files are ignored by Git and excluded from exports.
