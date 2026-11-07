from contextlib import contextmanager
import threading

from grundfos_engine.group_config import adapter_key, validate_devices
from src.models.grundfos import GrundfosConfig
from src.sensors.grundfos.emulator import AdapterGroup, PumpTransportError, device_key
from src.sensors.grundfos.points import POINTS, SIMULATION_FIELDS, validate_edit
from src.sensors.grundfos.profiles import CONTROLLER_PUMP_PROFILES


class GrundfosConfigConflict(ValueError):
    pass


class GrundfosManager:
    def __init__(self, config: GrundfosConfig):
        self.config = config
        self.groups = {}
        self.lock = threading.RLock()
        self.write_sink = None
        self.schedule_previous = {}

    def _on_write(self, pid, data):
        if isinstance(pid, str):
            text = pid[1:] if pid.startswith('g') else pid
            if not text.isdigit():
                return
            pid = int(text)
        if type(pid) is int and self.write_sink:
            self.write_sink(pid, data)

    def _configs(self, config=None):
        return validate_devices([d.model_dump() for d in (config or self.config).devices])

    @contextmanager
    def configuration_update(self, config):
        with self.lock:
            next_groups = self._configs(config)
            for port, group in self.groups.items():
                if group.alive() and next_groups.get(port) != group.configs:
                    raise GrundfosConfigConflict(f"Stop adapter group {port} before changing its devices or startup settings")
            yield
            self.config = config
            # Discard stale snapshots when stopped devices are edited or removed.
            for port, group in list(self.groups.items()):
                if not group.alive() and next_groups.get(port) != group.configs:
                    group.stop()
                    del self.groups[port]

    def _device(self, pid):
        for device in self.config.devices:
            if device.pump.id == pid:
                return device
        raise KeyError(f"Unknown pump ID {pid}")

    def start_group(self, pid):
        with self.lock:
            port = adapter_key(self._device(pid).model_dump())
            previous = self.groups.get(port)
            if previous and previous.alive():
                if previous.error:
                    raise PumpTransportError(previous.error)
                return {"started": True, "serial_port": port}
            if previous:
                previous.stop()
            group = AdapterGroup(port, self._configs()[port], on_write=self._on_write)
            self.groups[port] = group
            group.start()
            return {"started": True, "serial_port": port}

    def prepare_for_schedule(self, pump_ids):
        """Start each configured trunk once and enable acknowledged BusControl."""
        with self.lock:
            devices = [self._device(pid) for pid in sorted(set(pump_ids))]
            representatives = {}
            for device in devices:
                representatives.setdefault(adapter_key(device.model_dump()), device.pump.id)
            for pid in representatives.values():
                self.start_group(pid)
            for device in devices:
                self.set_value(device.pump.id, 'command_bus_control', 1)
            state = {d['id']: d for d in self.snapshot()['devices']}
            bad = [d.pump.id for d in devices if not state.get(d.pump.id, {}).get('live')
                   or state[d.pump.id].get('values', {}).get('binaryInput,0') != 1]
            if bad:
                raise PumpTransportError(f'Grundfos startup did not confirm live BusControl=1 for pump IDs {bad}')
            return {'adapter_groups': list(representatives), 'bus_control_pumps': [d.pump.id for d in devices]}

    def stop_group(self, pid):
        with self.lock:
            port = adapter_key(self._device(pid).model_dump())
            if port in self.groups:
                self.groups[port].stop()
            return {"stopped": True, "serial_port": port}

    def set_value(self, pid, field, value):
        field, value = validate_edit(field, value)
        with self.lock:
            port = adapter_key(self._device(pid).model_dump())
            group = self.groups.get(port)
            if not group:
                raise PumpTransportError("Start the adapter group before applying live values")
            return group.edit(device_key("grundfos", pid), field, value)

    def stop_all(self):
        with self.lock:
            for group in self.groups.values():
                group.stop()

    def set_schedule_values(self, pid, values):
        validated = dict(validate_edit(field, value) for field, value in values.items())
        if any(not field.startswith("ai_") for field in validated):
            raise ValueError("Scheduling owns measurement inputs only")
        with self.lock:
            port = adapter_key(self._device(pid).model_dump())
            group = self.groups.get(port)
            if not group:
                raise PumpTransportError(f"Pump {pid}: adapter group is stopped")
            if pid not in self.schedule_previous:
                snapshot = group.snapshot()["devices"].get(device_key("grundfos", pid), {})
                overrides = snapshot.get("overrides", [])
                self.schedule_previous[pid] = {field: snapshot.get("values", {}).get(f"analogInput,{field[3:]}")
                                               if field in overrides else None for field in validated}
            return group.measure(device_key("grundfos", pid), validated)

    def clear_schedule_values(self, pid):
        with self.lock:
            previous = self.schedule_previous.get(pid, {})
            port = adapter_key(self._device(pid).model_dump())
            group = self.groups.get(port)
            if not group or not group.alive():
                self.schedule_previous.pop(pid, None)
                return  # A stopped worker has already discarded its overrides.
            for field, value in previous.items():
                self.set_value(pid, field, value)
            self.schedule_previous.pop(pid, None)

    def snapshot(self):
        with self.lock:
            available, message = AdapterGroup.availability()
            groups = {port: group.snapshot() for port, group in self.groups.items()}
            devices = []
            for device in self.config.devices:
                port = adapter_key(device.model_dump())
                group = groups.get(port, {})
                state = group.get("devices", {}).get(device_key("grundfos", device.pump.id), {})
                devices.append(dict(id=device.pump.id, serial_port=port,
                                    active=group.get("active", False), running=group.get("running", False),
                                    live=state.get("live", False), error=group.get("error"),
                                    values=state.get("values", {}), simulation=state.get("simulation", {}),
                                    overrides=state.get("overrides", [])))
            return dict(transport_available=available, message=message, devices=devices,
                        groups=[{k: v for k, v in g.items() if k != "devices"} for g in groups.values()],
                        points=POINTS, simulation_fields=SIMULATION_FIELDS, pump_presets=CONTROLLER_PUMP_PROFILES)
