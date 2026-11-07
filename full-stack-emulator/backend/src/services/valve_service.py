from typing import Any, Dict, Optional

from src.managers.emulator_manager import emulator_manager
from src.services.rig_access import manual_rig_write


class ValveService:
    @manual_rig_write
    def set_input_override(self, valve_id: str, voltage: Optional[float]) -> Dict[str, Any]:
        emulator_manager.sync_scheduling_manager.require_manual_access()
        emulator_manager.valve_manager.set_input_override(valve_id, voltage)
        return {"valve_id": valve_id, "override_voltage": voltage}


valve_service = ValveService()
