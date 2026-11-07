from typing import Any, Dict

from src.services.climate_master_service import climate_master_service


class ClimateMasterController:
    def mocker_view(self) -> Dict[str, Any]:
        return climate_master_service.mocker_view()


climate_master_controller = ClimateMasterController()
