"""Compile the baseline to assert and the row-zero state to expect.

The emulator asserts a baseline from private local mode documents and bindings.
The controller must command subsequent transitions itself.

Row zero stays in the plan as the target the setup steps must reach, for
preview and validation. It is never written: a pre-positioned actuator lets
Controller confirm a move that never happened.
"""
import json
from pathlib import Path
import unicodedata

from .column_map import flag
from .conditions import number
from .mocker_client import ARCTIC_WORKING_MODES
from .rig import CATALOG, pump_recording_prefixes
from src.sensors.grundfos.points import validate_edit

MODE_FILES = {
    'TESH': ('TESH_Control_Mode', 'tes_hot_modes.json'),
    'TESC': ('TESC_Control_Mode', 'tes_cold_modes.json'),
    'NORD': ('NORD_Control_Mode', 'nordic_modes.json'),
    'CM': ('CM_Control_Mode', 'climatemaster_modes.json'),
}
MODE_DIRECTORY = Path(__file__).parent / 'modes'

# A private document may explicitly mark its baseline to avoid relying on names.
BASELINE_NAME_PREFIXES = ('service mode',)


def baseline_mode(document, filename):
    """The module's baseline mode, by Controller's naming rule. ('name', config).

    Raises rather than falling back, exactly as Controller's baseline_mode_name does:
    a module with no baseline mode is a rig configuration problem, and skipping
    it would leave that module starting from an unknown state.
    """
    for mode in document.get('modes', []):
        name = (mode.get('mode_name') or '').strip()
        if mode.get('baseline') is True or name.lower().startswith(BASELINE_NAME_PREFIXES):
            return name, mode['mode_config']
    raise ValueError(
        "no baseline mode in {}: no mode name starts with {}. Modes present: {}".format(
            filename, ' or '.join(repr(prefix) for prefix in BASELINE_NAME_PREFIXES) + ' or baseline=true',
            [m.get('mode_name') for m in document.get('modes', [])]))


def default_bindings():
    """Load installation defaults locally; the public source contains no wiring."""
    filename = MODE_DIRECTORY / 'startup_bindings.json'
    if not filename.exists():
        return {}
    result = json.loads(filename.read_text(encoding='utf-8-sig'))
    if not isinstance(result, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                           for k, v in result.items()):
        raise ValueError('local startup bindings must map role names to target strings')
    return result


def _name(value):
    return unicodedata.normalize('NFC', str(value)).strip()


def _command_value(point, value):
    if value is None or str(value).strip() in ('', '--'):
        return None
    family, name = point['family'], point['name']
    if point['type'] == 'binary':
        parsed = flag(value)
    elif family == 'arctic' and name == 'unit_onoff':
        parsed = flag(value)
        parsed = int(parsed) if parsed is not None else None
    elif family == 'arctic' and name == 'working_mode':
        parsed = {text: code for code, text in ARCTIC_WORKING_MODES.items()}.get(str(value))
        if parsed is None and number(value) in ARCTIC_WORKING_MODES:
            parsed = int(number(value))
    elif point['type'] == 'text':
        parsed = str(value).strip().upper()
        if name == 'esp32_mode' and parsed not in ('REAL', 'EMUL'):
            parsed = None
    else:
        parsed = number(value)
    if parsed is None:
        raise ValueError(f"{point['csv_column']}: invalid initial command {value!r}")
    return parsed


def build_startup_plan(config, timeline, families):
    row = timeline.rows[0]
    # `baseline` and `baseline_pumps` are the only keys written to hardware:
    # Controller's baseline is "all valves open, all pumps off", and asserting half of
    # it leaves its pump-stop gate reading an unknown pump. `target` and `pumps`
    # record what row zero expects, so the preview can show it and the step map
    # can be validated against it; neither is ever written.
    plan = dict(timestamp=row.timestamp, modes=[], baseline_modes=[], bindings=[],
                baseline={}, baseline_pumps={}, baseline_commands={},
                target={}, pumps={}, commands={}, errors=[], warnings=[])
    try:
        mappings = {**default_bindings(), **getattr(config, 'startup_bindings', {})}
    except (OSError, ValueError) as exc:
        plan['errors'].append(f'Local startup bindings could not be loaded: {exc}')
        return plan
    valves = {v.id: v for v in config.valves.ball_valves}
    pumps = {d.pump.id: d for d in config.grundfos.devices}
    commands = {p['key']: p for p in CATALOG['points'] if p['class'] == 'command'}
    used = {}
    for module, (column, filename) in MODE_FILES.items():
        try:
            document = json.loads((MODE_DIRECTORY / filename).read_text(encoding='utf-8-sig'))
            if not isinstance(document, dict) or not isinstance(document.get('modes'), list):
                raise ValueError('expected a mode document with a modes list')
        except (OSError, ValueError) as exc:
            plan['errors'].append(f'{module}: configure local mode file {filename} before replay ({exc})')
            continue
        # Baseline covers every module, like Controller's apply_baseline, even when
        # this recording never names the module's mode column. Controller compiles
        # against a baseline spanning the whole rig, and on the emulator
        # nothing else will put the untouched modules there.
        try:
            baseline_name, baseline_config = baseline_mode(document, filename)
            plan['baseline_modes'].append(dict(module=module, name=baseline_name))
            for actuator, value in baseline_config.items():
                destination = mappings.get(f'{module}.{actuator}', '')
                family, _, key = destination.partition(':')
                if destination == 'controller':
                    continue
                if family not in ('valve', 'pump', 'mocker'):
                    plan['errors'].append(f'{module}.{actuator}: configure a local startup binding')
                    continue
                if type(value) not in (bool, int) or value not in (0, 1):
                    plan['errors'].append(f'{module}.{actuator}: baseline states must be 0 or 1')
                    continue
                # Controller's apply_baseline stops every pump, and its own note says
                # every baseline mode has every SP at 0. Honour the mode file
                # rather than hardcoding that, but say so if it ever disagrees:
                # Controller would be compiling against a rig it thinks is idle.
                if value and family in ('pump', 'mocker'):
                    plan['warnings'].append(
                        f'{module}.{actuator}: baseline leaves this running, but Controller compiles '
                        f'as though every pump is stopped')
                if family == 'valve':
                    valve = valves.get(key)
                    if valve is None or not valve.enabled:
                        plan['errors'].append(
                            f'{module}.{actuator}: baseline valve {key!r} is missing or disabled')
                        continue
                    plan['baseline'][key] = int(value)
                elif family == 'pump':
                    pid = int(key)
                    if pid not in pumps:
                        plan['errors'].append(
                            f'{module}.{actuator}: baseline Grundfos card ID {pid} is not configured')
                        continue
                    plan['baseline_pumps'][pid] = {'command_operating_mode': 1 if value else 2}
                else:
                    # Mocker-hosted actuators -- the ClimateMaster circulation
                    # pumps. RunControl.reset seeds a starting value without
                    # emitting a write-log event, which is exactly a baseline
                    # assertion: a value Controller can read, that claims no write.
                    point = commands.get(key)
                    if point is None or point['family'] not in families:
                        plan['warnings'].append(
                            f'{module}.{actuator}: mocker command {key!r} is unknown or its '
                            f'family is disabled; not asserted at baseline')
                        continue
                    plan['baseline_commands'][key] = (
                        bool(value) if point['type'] == 'binary' else int(value))
        except (ValueError, KeyError) as exc:
            plan['errors'].append(f'{module} baseline: {exc}')
        if column not in timeline.header:
            continue
        modes = {_name(m['mode_name']): m['mode_config'] for m in document['modes']}
        mode = _name(row.values.get(column))
        if mode not in modes:
            plan['errors'].append(f'{column}: unknown first-row mode {mode!r}; select a mode defined in {filename}')
            continue
        plan['modes'].append(dict(module=module, column=column, name=mode))
        for actuator, value in modes[mode].items():
            role = f'{module}.{actuator}'
            target = mappings.get(role, '')
            entry = dict(role=role, target=target, value=value, name='', error=None)
            plan['bindings'].append(entry)
            try:
                if type(value) not in (bool, int) or value not in (0, 1):
                    raise ValueError('mode states must be 0 or 1')
                if not target:
                    raise ValueError('choose a startup target, or explicitly select Controller only')
                if target == 'controller':
                    entry['name'] = 'Controller only (no emulator feedback)'
                    plan['warnings'].append(f'{role}: controller-owned; no emulator feedback is initialized')
                    continue
                if target in used:
                    raise ValueError(f'target is already assigned to {used[target]}')
                used[target] = role
                family, key = target.split(':', 1)
                if family == 'valve':
                    valve = valves.get(key)
                    if valve is None or not valve.enabled:
                        raise ValueError(f'valve {key!r} is missing or disabled')
                    expected = actuator[:2].lower()
                    if expected in ('cv', 'ov') and valve.profile_type != expected:
                        raise ValueError(f'{actuator} requires a {expected.upper()} valve')
                    plan['target'][key] = int(value)
                    entry['name'] = valve.name
                elif family == 'pump':
                    pid = int(key)
                    if pid not in pumps:
                        raise ValueError(f'Grundfos card ID {pid} is not configured')
                    plan['pumps'][pid] = {'command_operating_mode': 1 if value else 2}
                    entry['name'] = pumps[pid].pump.name
                elif family == 'mocker':
                    point = commands.get(key)
                    if point is None or point['family'] not in families:
                        raise ValueError(f'mocker command {key!r} is unknown or its family is disabled')
                    plan['commands'][key] = bool(value) if point['type'] == 'binary' else int(value)
                    entry['name'] = key
                else:
                    raise ValueError(f'unsupported startup target {target!r}')
            except (ValueError, KeyError) as exc:
                entry['error'] = str(exc)
                plan['errors'].append(f'{role}: {exc}')
    # Row-zero command values, for the preview only -- never written. These are
    # what Controller had commanded when the recording was made, so seeding them back
    # hands Controller its own expected answer without Controller having commanded anything,
    # and the mocker reports them with no last_writer at all. The same false
    # pass the valves and pumps no longer allow.
    initial_commands = {}
    for point in commands.values():
        column = point.get('csv_column')
        if point['family'] not in families or not column or column not in timeline.header:
            continue
        try:
            value = _command_value(point, row.values.get(column))
            if value is not None:
                initial_commands[point['key']] = value
        except ValueError as exc:
            plan['errors'].append(str(exc))
    plan['commands'] = {**initial_commands, **plan['commands']}
    for key, value in plan['baseline_commands'].items():
        if key in plan['commands'] and plan['commands'][key] != value:
            plan['warnings'].append(
                f'{key}: baseline is {value!r}; row zero expects {plan["commands"][key]!r}, '
                f'which Controller must command itself')
    # Pump entries below are the row-zero target only. Nothing writes them:
    # operating mode, control mode and setpoint are all Controller's over the wire.
    prefixes = pump_recording_prefixes(config)
    for pid, device in pumps.items():
        prefix = prefixes.get(pid)
        if not prefix:
            continue
        settings = plan['pumps'].get(pid, {})
        for suffix, field in (('UserSetPoint', 'command_setpoint'), ('ActualControlMode', 'command_control_mode')):
            value = number(row.values.get(f'{prefix}_{suffix}'))
            if value is not None:
                try:
                    validate_edit(field, value)
                    settings[field] = value
                except ValueError as exc:
                    plan['errors'].append(f'{prefix}_{suffix}: {exc}')
        if settings:
            plan['pumps'][pid] = settings
    return plan
