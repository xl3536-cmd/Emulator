# Relay hardware and bulk configuration

The valve model owns hardware configuration, the valve manager passes it to the
shared adapter, and the adapter owns I2C transactions. Routes and services do not
select mux channels. Existing CV and OV bulk editors keep their valve mappings.

## Local wiring configuration

Keep actual board inventories, calibration and channel assignments in the local
configuration. Select one mux channel at a time when checking downstream boards.
The following is a generic example, not a measured installation:

```json
"i2c_mux": {
  "enabled": true,
  "i2c_address": 112,
  "detector_channel": 0,
  "feedback_channel": 1
}
```

This object belongs under `valves`. Address 112 is hexadecimal 0x70. Each detector
row specifies its own `i2c_bus`; feedback uses `relay_output_i2c_bus`. The mux is
accessed on the bus of the target device. Old files without `i2c_mux` retain
direct-wired behavior (`enabled: false`).

## Operator controls

On Valves, use **Relay Detectors ? Configure Hardware**. Edit all detector rows
and mux settings, then press **Update** to save together. Enable All / Disable All
affect the draft only. CV and OV **Bulk Config** remain available separately for
valve assignments and behavior. Decimal and 0x-prefixed addresses are accepted.

Mux channels must be distinct and in 0?7. Detector addresses and valve IDs must
be unique. A detector address/channel pair cannot be assigned to two valve
inputs. With the mux enabled, every referenced detector board must have an
explicit configuration row; disable a board rather than deleting an assigned
board. Invalid saves return a readable 422 response before persistence.

The mux change does not change contact polarity or internal pull-up settings.
Verify those with the real detector signals before adjusting them.

All configured detector boards are polled once per runtime tick, including boards
with no assigned valves. Valves on the same board consume that tick's shared
16-channel sample. Disabled boards are reported without I2C access, and failed
boards are retried on the next tick independently of other boards.

## Transaction ownership and recovery

The adapter holds a process-wide reentrant lock across mux selection, device
construction/initialization, and all reads or writes in that transaction.
Selection is repeated for cached relay objects and initialized detectors.
A failed mux selection never falls through to downstream access. Missing
libraries, bus-open failures, and transaction errors become hardware status
messages instead of escaping into the runtime loop.

Board/pull-up/bus or mux edits invalidate affected initialization state. A failed
read clears its stale word and retries initialization on the next read. Failed
feedback writes remain pending in the valve manager and are retried on the next
tick; the output indicator reflects the last successful command.

The lock coordinates this backend process only. Run one backend worker and stop
other hardware-control scripts while it owns the bus. Diagnostic scripts such as
`relay_diag.py` are not the runtime adapter and do not use its transaction lock.

Optional installation utilities and their private spreadsheets stay local.
Review valve mappings and relay hardware settings before applying generated
configuration.

## Hardware-free regression checks

From `full-stack-emulator/backend`, with Python dependencies installed:

```bash
python -m unittest discover -s tests -p "test_valve_relay_hardware.py" -v
```

From `full-stack-emulator/frontend`:

```bash
node --test src/features/valves/configEditing.test.js
npm run build
```

On the Pi, restart the backend after updating code and open Configure Hardware to
review the saved channels. Verify that all configured detector words become available,
then test one detector and one feedback relay before the full wiring check.
