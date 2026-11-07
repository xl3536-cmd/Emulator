from src.managers.emulator_manager import emulator_manager


class SchedulingService:
    @property
    def manager(self):
        return emulator_manager.sync_scheduling_manager

    def status(self):
        return self.manager.snapshot()

    async def preview(self, payload):
        return await self.manager.preview(payload)

    async def prepare(self, payload):
        return await self.manager.command("prepare", payload)

    async def stop(self):
        return await self.manager.command("stop")

    async def clear(self):
        return await self.manager.command("clear")


scheduling_service = SchedulingService()
