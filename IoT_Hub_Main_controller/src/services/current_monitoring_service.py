import time

from services.runtime_support import logger, utc_now


class CurrentMonitoringService:
    """Cooperatively sample current while a pump command is executing.

    ``poll`` is called by CommandEngine's execution loop. This avoids a
    background-thread requirement on MicroPython while preserving periodic
    sampling and local dry-run decisions on the Pi.
    """

    RAW_SAMPLE_COUNT = 3

    def __init__(
        self,
        sensor,
        current_repo,
        saftey_policy_manager,
        event_emitter,
        config,
        system_state,
    ):
        self.sensor = sensor
        self.current_repo = current_repo
        self.saftey_policy_manager = saftey_policy_manager
        self.event_emitter = event_emitter
        self.config = config
        self.system_state = system_state

        self._running = False
        self._available = sensor is not None
        self._command_id = None
        self._last_sample_at = None
        self._recent_readings = []

    def start(self, command_id=None):
        if self._running:
            return

        self._command_id = command_id
        self._running = self._sensor_is_available()
        self._last_sample_at = None
        self.system_state.set_current_monitor_status(
            "RUNNING" if self._running else "DISABLED"
        )

    def stop(self):
        self._running = False
        self._last_sample_at = None
        self.system_state.set_current_monitor_status(
            "IDLE" if self._available else "DISABLED"
        )

    def poll(self):
        """Take a sample when due; call regularly from the command loop."""
        if not self._running:
            return

        now = time.time()
        interval = self.config.sample_interval_sec
        if (
            self._last_sample_at is not None
            and now - self._last_sample_at < interval
        ):
            return

        self._last_sample_at = now
        try:
            self._take_snapshot()
            self._check_dry_run()
        except Exception:
            logger.exception("Current monitoring cycle failed")
            self.system_state.set_current_monitor_status("ERROR")

    def _sensor_is_available(self):
        if self.sensor is None:
            self._available = False
            return False
        check = getattr(self.sensor, "is_available", None)
        if check is not None:
            try:
                if not check():
                    self._available = False
                    return False
            except Exception:
                logger.exception("Current sensor availability check failed")
                self._available = False
                return False
        self._available = True
        return True

    def _take_snapshot(self):
        samples = []
        for _ in range(self.config.raw_sample_count):
            samples.append(self.sensor.read_amp())
            time.sleep(0.2)

        avg_current = sum(samples) / len(samples)
        self._recent_readings.append(avg_current)
        if len(self._recent_readings) > self.config.dry_run_window_count:
            self._recent_readings.pop(0)

        reading = round(avg_current, 2)
        self.system_state.update_current_state(
            reading_amp=reading,
            sampled_at=utc_now(),
            status="OK",
        )

        # History is optional; local safety decisions already used the sample.
        if self.current_repo is not None:
            try:
                self.current_repo.save(reading_amp=reading)
            except Exception:
                logger.exception("Could not persist current reading")

        return avg_current

    def _check_dry_run(self):
        if len(self._recent_readings) < self.config.dry_run_window_count:
            return

        below_threshold = all(
            reading <= self.config.dry_run_threshold_amp
            for reading in self._recent_readings
        )
        if (
            below_threshold
            and not self.saftey_policy_manager.is_dry_run_locked()
        ):
            self.saftey_policy_manager.handle_dry_run()

    def verify_motor_stopped(self, command_id):
        if not self._sensor_is_available():
            return None

        time.sleep(self.config.motor_stop_delay_sec)
        samples = []
        for _ in range(self.RAW_SAMPLE_COUNT):
            samples.append(self.sensor.read_amp())
            time.sleep(0.2)

        avg_current = sum(samples) / len(samples)
        reading = round(avg_current, 2)
        if avg_current <= self.config.motor_stop_threshold_amp:
            self.event_emitter.emit(
                "MOTOR_STOP_VERIFIED",
                {"command_id": command_id, "current_amp": reading},
            )
            return True

        self.event_emitter.emit(
            "MOTOR_STOP_FAILURE",
            {"command_id": command_id, "current_amp": reading},
        )
        return False
