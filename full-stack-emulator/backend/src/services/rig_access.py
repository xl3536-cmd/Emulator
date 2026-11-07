"""Serialize manual rig mutations against synchronized ownership acquisition."""
from functools import wraps

from src.managers.emulator_manager import emulator_manager


def manual_rig_write(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with emulator_manager.sync_scheduling_manager.manual_access():
            return function(*args, **kwargs)
    return wrapped
