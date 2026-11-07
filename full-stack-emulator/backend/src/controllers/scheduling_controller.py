from src.services.scheduling_service import scheduling_service


class SchedulingController:
    def status(self):
        return scheduling_service.status()

    async def preview(self, payload):
        return await scheduling_service.preview(payload)

    async def prepare(self, payload):
        return await scheduling_service.prepare(payload)

    async def stop(self):
        return await scheduling_service.stop()

    async def clear(self):
        return await scheduling_service.clear()


scheduling_controller = SchedulingController()
