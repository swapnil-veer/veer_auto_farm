# services/phase_monitor.py
import time
import threading
from datetime import datetime
from logging_config import logger

class PhaseMonitor:
    def __init__(
        self,
        gpio_reader,
        repository,
        event_emitter,
        saftey_policy_manager,
        system_state,
        poll_interval=1,
    ):
        self.gpio = gpio_reader
        self.repo = repository
        self.saftey_policy_manager = saftey_policy_manager
        self.system_state = system_state
        self.event_emitter = event_emitter
        self.poll_interval = poll_interval
        self.logger = logger

        self._running = False
        self._thread = None
        self.get_initial_state()

    # ---------- Public API (for MainController / PowerStatusService) ----------

    def start(self):
        if self._running:
            return

        self._running = True
        self._thread = threading.Thread(name="Phase Monitor",target=self._loop, daemon=True )
        self._thread.start()

        self.logger.info("PhaseMonitor started")

    def is_power_available(self) -> bool:
        return self.system_state.snapshot()["power_available"] is True

    def get_status(self) -> str:
        phase = self.system_state.snapshot()["phase_state"]
        if phase["green"]:
            return "power_ok"
        if phase["yellow"]:
            return "power_wait"
        return "power_fault"

    def get_current_state(self) -> dict:
        return self.system_state.snapshot()["phase_state"]

    # ---------- Internal loop ----------

    def _loop(self):
        while True:
            try:
                raw = self.gpio.read()
                self._handle_sample(raw)
            except Exception as e:
                self.logger.exception(f"PhaseMonitor error: {e}")
                time.sleep(self.poll_interval)

    def _handle_sample(self, raw: dict):
        green, yellow, red = raw["green"], raw["yellow"], raw["red"]

        previous = self.system_state.snapshot()["phase_state"]
        changed = (
            green != previous["green"]
            or yellow != previous["yellow"]
            or red != previous["red"]
        )

        if not changed:
            return

        now = datetime.utcnow()
        self.system_state.update_phase_state(green, yellow, red, now)

        if green:
            self.saftey_policy_manager.handle_power_restored()
            self.event_emitter.emit(event_type  = "POWER_RESTORED")
        else:
            self.saftey_policy_manager.handle_power_lost()
            self.event_emitter.emit(event_type = "POWER_LOST")

        
        self.logger.info(
            f"Phase change | G={green} Y={yellow} R={red}"
            )

        # Persist (side effect)
        self.repo.save(green, yellow, red, now)

    def get_initial_state(self):
        inital = self.gpio.read()
        self.system_state.update_phase_state(
            inital["green"],
            inital["yellow"],
            inital["red"],
            datetime.utcnow(),
        )

        if inital["green"]:
            self.saftey_policy_manager.handle_power_restored()
        else:
            self.saftey_policy_manager.handle_power_lost()
