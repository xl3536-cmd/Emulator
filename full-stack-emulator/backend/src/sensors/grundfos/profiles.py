"""Synthetic pump identities for the public controller integration examples.

Adapter paths are intentionally absent: USB enumeration and physical trunks are
installation settings, not properties that can be inferred from a recording.
Replace these example identities with your own local configuration.
"""
CONTROLLER_PUMP_PROFILES = [
    dict(id=1, name="Pump 1", device_id=100011, mac=11, router_group="example_group"),
    dict(id=2, name="Pump 2", device_id=100012, mac=12, router_group="example_group"),
    dict(id=3, name="Pump 3", device_id=100021, mac=21, router_group="example_group"),
    dict(id=4, name="Pump 4", device_id=100022, mac=22, router_group="example_group"),
    dict(id=5, name="Pump 5", device_id=100023, mac=23, router_group="example_group"),
    dict(id=6, name="Pump 6", device_id=100031, mac=31, router_group="example_group"),
    dict(id=7, name="Pump 7", device_id=100032, mac=32, router_group="example_group"),
    dict(id=8, name="Pump 8", device_id=100033, mac=33, router_group="example_group"),
]
