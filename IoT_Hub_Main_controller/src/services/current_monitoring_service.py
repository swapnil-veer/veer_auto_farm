import threading
import time
from collections import deque
from statistics import mean
from logging_config import logger


class CurrentMonitoringService:

    SAMPLE_INTERVAL_SEC = 10

    RAW_SAMPLE_COUNT = 3


    def __init__(
        self,
        sensor,
        current_repo,
        saftey_policy_manager,
        event_emitter,
        config,
    ):
        self.sensor = sensor
        self.current_repo = current_repo
        self.saftey_policy_manager = saftey_policy_manager
        self.event_emitter = event_emitter
        self.config = config

        self._running = False
        self._thread = None
        self._command_id = None
        self._recent_readings = deque(
            maxlen=config.dry_run_window_count
        )

    # ----------------------------------
    # Lifecycle
    # ----------------------------------

    def start(
        self,
        command_id:int,
    ):

        if self._running:
            return

        self._command_id = command_id
        self._running = True

        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name="Current Monitor",
        )

        self._thread.start()

    def stop(self):

        self._running = False

        if self._thread:
            self._thread.join(timeout=2)

    # ----------------------------------
    # Sampling
    # ----------------------------------

    def _take_snapshot(self):

        samples = []

        for _ in range(self.config.raw_sample_count):

            samples.append(self.sensor.read_amp())

            time.sleep(0.2)

        avg_current = mean(samples)
        self._recent_readings.append(avg_current)

        # Reading history is useful for diagnostics, but the safety decision
        # must still be made when the database is unavailable.
        try:
            self.current_repo.save(reading_amp=round(avg_current, 2))
        except Exception:
            logger.exception("Could not persist current reading")


        return avg_current

    # ----------------------------------
    # Monitor Loop
    # ----------------------------------

    def _run_loop(self):

        while self._running:

            self._take_snapshot()

            self._check_dry_run()

            time.sleep(self.config.sample_interval_sec)

    # ----------------------------------
    # Dry Run Detection
    # ----------------------------------

    def _check_dry_run(self):
        if len(self._recent_readings) < self.config.dry_run_window_count:
            return

        below_threshold = all(
            reading <= self.config.dry_run_threshold_amp
            for reading in self._recent_readings
        )

        if below_threshold and not self.saftey_policy_manager.is_dry_run_locked():
            self.saftey_policy_manager.handle_dry_run()


    # ----------------------------------
    # Motor Stop Verification
    # ----------------------------------

    def verify_motor_stopped(self,command_id:int):

        time.sleep(self.config.motor_stop_delay_sec)

        samples = []

        for _ in range(self.RAW_SAMPLE_COUNT):
            samples.append(self.sensor.read_amp())
            time.sleep(0.2)

        avg_current = mean(samples)

        if (avg_current<= self.config.motor_stop_threshold_amp):
            self.event_emitter.emit("MOTOR_STOP_VERIFIED",
                {
                    "command_id": command_id,
                    "current_amp": round(avg_current,2,),
                },
            )

            return True

        self.event_emitter.emit(
            "MOTOR_STOP_FAILURE",
            {
                "command_id": command_id,
                "current_amp": round(avg_current,2,),
            },
        )
        return False
