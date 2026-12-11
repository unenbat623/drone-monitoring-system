"""Optional in-process host observation runner for live health and history."""

from threading import Event as Signal, Thread
from time import sleep

from platform_adapters.registry import PlatformFactory

from observation.dashboard.history import HistorySink


class DashboardRuntime:
    def __init__(self, profile, history, *, factory=None):
        self.factory = factory if factory is not None else PlatformFactory()
        self.profile = profile
        self.adapters = self.factory.open(profile)
        self.history = history
        self.sink = HistorySink(history) if history else None
        self.engine = self.adapters.engine(on_detection=self.sink)
        self.health = self.engine.health()
        self.devices = self.factory.capabilities(profile, adapters=self.adapters, health=self.health)
        self.stop = Signal()
        self.thread = Thread(target=self._run, daemon=True, name="dashboard-observation")

    def start(self):
        self.thread.start()

    def close(self, timeout=3):
        self.stop.set()
        self.thread.join(max(0, timeout - 1))
        if self.sink:
            self.sink.close(timeout=min(1, timeout))
        return not self.thread.is_alive()

    def _update(self):
        self.health = self.engine.health()
        self.devices = self.factory.capabilities(self.profile, adapters=self.adapters, health=self.health)

    def _run(self):
        cycles = 0
        while not self.stop.is_set():
            self.engine.tick()
            if cycles % 20 == 0:
                self._update()
            cycles = (cycles + 1) % 20
            self.stop.wait(0.01)
        self.engine.shutdown()
        while not self.engine.closed:
            self.engine.tick()
            sleep(0.01)
        self._update()
