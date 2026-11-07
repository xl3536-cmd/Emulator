"""Validate adapter groups without opening any hardware.

A group is one RS-485 adapter. It may hold Grundfos pumps, ClimateMaster heat
pumps, or both: on the real rig they share a trunk behind one BASrouter, so the
emulator models them the same way. Device kind changes the object model and the
worker binary, never the transport.
"""
import copy
from pathlib import Path

try:
    from .run import number, prepare
    from .cm_run import cm_prepare
except ImportError:  # Direct CLI invocation
    from run import number, prepare
    from cm_run import cm_prepare

MAX_GROUP_DEVICES = 32
GROUP_SETTINGS = ("baud", "max_master", "router_mac")

GRUNDFOS = "grundfos"
CLIMATE_MASTER = "climate_master"

# kind -> (identity key in the config, human noun, env builder)
KINDS = {
    GRUNDFOS: ("pump", "pump", prepare),
    CLIMATE_MASTER: ("heat_pump", "heat pump", cm_prepare),
}


def device_kind(config):
    """Configs without an explicit kind are Grundfos pumps, as they always were."""
    kind = config.get("kind", GRUNDFOS)
    if kind not in KINDS:
        raise ValueError(f"Unknown device kind {kind!r}")
    return kind


def identity(config):
    """The identity block for this config, whichever kind it is."""
    return config[KINDS[device_kind(config)][0]]


def adapter_key(config):
    # Resolve /dev/serial/by-id symlinks so aliases cannot bypass the port lock.
    return str(Path(config["serial_port"]).expanduser().resolve())


def device_config(config):
    cfg = copy.deepcopy(config)
    kind = device_kind(cfg)
    key, noun, build_env = KINDS[kind]
    cfg["kind"] = kind
    # The user's BASrouter status page shows MAC 40. Editable for other trunks.
    cfg.setdefault("router_mac", 40)
    build_env(cfg)
    block = cfg[key]
    block["id"] = number(block["id"], "profile ID", 1, 1000000, True)
    # prepare() accepts integral JSON floats; normalize them before forming
    # integer-only hub arguments and per-device control prefixes.
    for field in ("mac", "device_id"):
        block[field] = int(block[field])
    for field in ("baud", "max_master", "max_info_frames"):
        cfg[field] = int(cfg[field])
    router = cfg["router_mac"] = number(cfg["router_mac"], "BASrouter MAC", 0, 127, True)
    if block["mac"] == router:
        raise ValueError(f"{noun.capitalize()} MAC conflicts with the BASrouter MAC")
    if cfg["max_master"] < router:
        raise ValueError("Max Master must include the BASrouter MAC")
    return cfg


def validate_devices(configs):
    """Return canonical adapter path -> independent device configurations.

    Profile IDs are unique per kind, because the Grundfos page numbers pumps
    1..N and the ClimateMaster page numbers units 1..N independently -- exactly
    as Controller does. BACnet device instances and MS/TP MACs are not: instances must
    be unique everywhere, MACs unique per adapter across BOTH kinds, since one
    trunk is one address space.
    """
    groups, ids, instances = {}, {}, set()
    for raw in configs:
        cfg = device_config(raw)
        kind = cfg["kind"]
        noun = KINDS[kind][1]
        block = identity(cfg)
        pid, instance = block["id"], block["device_id"]
        if pid in ids.setdefault(kind, set()) or instance in instances:
            raise ValueError("Profile IDs and BACnet device IDs must be unique across all adapters")
        ids[kind].add(pid)
        instances.add(instance)
        port = adapter_key(cfg)
        group = groups.setdefault(port, [])
        if group:
            for field in GROUP_SETTINGS:
                if cfg[field] != group[0][field]:
                    raise ValueError(f"All devices on {port} must use the same {field}")
            if any(identity(other)["mac"] == block["mac"] for other in group):
                raise ValueError(f"Duplicate {noun} MAC {block['mac']} on {port}")
        group.append(cfg)
        if len(group) > MAX_GROUP_DEVICES:
            raise ValueError(f"At most {MAX_GROUP_DEVICES} devices per adapter")
    return groups
