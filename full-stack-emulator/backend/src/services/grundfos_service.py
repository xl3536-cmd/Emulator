from src.managers.emulator_manager import emulator_manager
from src.services.rig_access import manual_rig_write


class GrundfosService:
    @manual_rig_write
    def start_group(self, device_id):
        emulator_manager.sync_scheduling_manager.require_manual_access()
        return emulator_manager.grundfos_manager.start_group(device_id)

    @manual_rig_write
    def stop_group(self, device_id):
        emulator_manager.sync_scheduling_manager.require_manual_access()
        return emulator_manager.grundfos_manager.stop_group(device_id)

    @manual_rig_write
    def set_value(self, device_id, field, value):
        emulator_manager.sync_scheduling_manager.require_manual_access()
        return emulator_manager.grundfos_manager.set_value(device_id, field, value)


grundfos_service = GrundfosService()
