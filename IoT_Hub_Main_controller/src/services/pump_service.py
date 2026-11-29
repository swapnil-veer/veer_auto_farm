# services/pump_service.py
from services.runtime_support import logger

class PumpService:
    def __init__(self, gpio, repository, pump_id, system_state):
        self.gpio = gpio
        self.repo = repository
        self.current_run_id = None
        self.pump_id = pump_id
        self.system_state = system_state
        self.logger = logger

    def start(self, command_id=None):
        if self.gpio.is_on():
            self.logger.warning("Pump already running")
            self.system_state.set_pump_state(True)
            return self.current_run_id

        try:
            self.gpio.on()
            self.system_state.set_pump_state(True)
        except Exception:
            self.current_run_id = None
            raise

        # Pump operation is local; run-history persistence is best effort.
        run_id = None
        if self.repo is not None:
            try:
                run_id = self.repo.start_run(
                    pump_id=self.pump_id,
                    command_id=command_id,
                )
            except Exception:
                self.logger.exception("Could not persist pump run start")

        self.current_run_id = run_id
        return run_id

    def stop(self, run_id=None):
        rid = run_id or self.current_run_id
        # Always de-energize hardware before attempting history persistence.
        if self.gpio.is_on():
            self.gpio.off()
        self.system_state.set_pump_state(False)
        self.current_run_id = None

        if rid and self.repo is not None:
            try:
                self.repo.stop_run(rid)
            except Exception:
                self.logger.exception("Could not persist pump run stop")

    def is_running(self):
        running = self.gpio.is_on()
        self.system_state.set_pump_state(running)
        return running
