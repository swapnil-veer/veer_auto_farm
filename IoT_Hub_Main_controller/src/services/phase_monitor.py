import time

try:
    import threading
    if not hasattr(threading, "Thread"):
        threading = None
except ImportError:
    threading = None

from services.runtime_support import logger, utc_now


class PhaseMonitor:
    """Read live power state with a shared poll path on Pi and ESP."""

    def __init__(
        self,
        gpio_reader,
        repository,
        event_emitter,
        saftey_policy_manager,
        system_state,
        poll_interval=1,
        cooperative=None,
    ):
        self.gpio = gpio_reader
        self.repo = repository
        self.saftey_policy_manager = saftey_policy_manager
        self.system_state = system_state
        self.event_emitter = event_emitter
        self.poll_interval = poll_interval

        self._running = False
        self._thread = None
        self.cooperative = (
            threading is None if cooperative is None else bool(cooperative)
        )
        self.get_initial_state()

    def start(self):
        if self._running:
            return
        self._running = True

        if self.cooperative:
            return

        self._thread = threading.Thread(
            name="Phase Monitor",
            target=self._loop,
            daemon=True,
        )
        self._thread.start()
        logger.info("PhaseMonitor started")

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def is_power_available(self):
        return self.system_state.snapshot()["power_available"] is True

    def get_status(self):
        phase = self.system_state.snapshot()["phase_state"]
        if phase["green"]:
            return "power_ok"
        if phase["yellow"]:
            return "power_wait"
        return "power_fault"

    def get_current_state(self):
        return self.system_state.snapshot()["phase_state"]

    def poll(self):
        """Read and apply one hardware sample; suitable for a firmware loop."""
        try:
            self._handle_sample(self.gpio.read())
        except Exception:
            logger.exception("PhaseMonitor error")
            previous = self.system_state.snapshot()["phase_state"]
            now = utc_now()
            self.system_state.update_phase_state(False, False, False, now)
            if previous["green"] is True:
                self.saftey_policy_manager.handle_power_lost()
                self.event_emitter.emit("POWER_LOST")

    def _loop(self):
        while self._running:
            self.poll()
            time.sleep(self.poll_interval)

    def _handle_sample(self, raw):
        green, yellow, red = raw["green"], raw["yellow"], raw["red"]
        previous = self.system_state.snapshot()["phase_state"]
        changed = (
            green != previous["green"]
            or yellow != previous["yellow"]
            or red != previous["red"]
        )
        if not changed:
            return

        now = utc_now()
        self.system_state.update_phase_state(green, yellow, red, now)
        if green:
            self.saftey_policy_manager.handle_power_restored()
            self.event_emitter.emit("POWER_RESTORED")
        else:
            self.saftey_policy_manager.handle_power_lost()
            self.event_emitter.emit("POWER_LOST")

        logger.info("Phase change | G=%s Y=%s R=%s", green, yellow, red)
        if self.repo is not None:
            try:
                self.repo.save(green, yellow, red, now)
            except Exception:
                logger.exception("Could not persist phase reading")

    def get_initial_state(self):
        initial = self.gpio.read()
        self.system_state.update_phase_state(
            initial["green"],
            initial["yellow"],
            initial["red"],
            utc_now(),
        )
        if initial["green"]:
            self.saftey_policy_manager.handle_power_restored()
        else:
            self.saftey_policy_manager.handle_power_lost()
