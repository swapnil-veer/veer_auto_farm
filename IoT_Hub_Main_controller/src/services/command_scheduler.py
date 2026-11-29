import time

try:
    import threading
    if not hasattr(threading, "Thread") or not hasattr(threading, "Event"):
        threading = None
except ImportError:
    threading = None

from services.runtime_support import logger


class CommandScheduler:
    """Run shared command selection in threaded or cooperative mode.

    Raspberry Pi starts the background worker. A MicroPython firmware loop
    calls ``poll`` directly so scheduling does not require ``threading``.
    """

    def __init__(
        self,
        engine,
        command_store,
        saftey_policy_manager,
        poll_interval=30,
        power_monitor=None,
    ):
        self.engine = engine
        self.command_store = command_store
        self.saftey_policy_manager = saftey_policy_manager
        self.poll_interval = poll_interval
        self.power_monitor = power_monitor

        self._running = False
        self._thread = None
        self._wakeup_event = threading.Event() if threading else None

    def start(self):
        if self._running:
            return
        self._running = True
        if not threading:
            return

        self._thread = threading.Thread(
            name="Command scheduler",
            target=self._run_loop,
            daemon=True,
        )
        self._thread.start()
        logger.info("CommandScheduler started")

    def stop(self):
        self._running = False
        self.wakeup()
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None
        logger.info("CommandScheduler stopped")

    def wakeup(self):
        if self._wakeup_event is not None:
            self._wakeup_event.set()

    def poll(self):
        """Check safety and execute at most one selected command."""
        if (
            self.power_monitor is not None
            and getattr(self.power_monitor, "cooperative", False)
        ):
            self.power_monitor.poll()

        self.engine.retry_pending_updates()
        if not self.saftey_policy_manager.can_execute():
            return False

        locally_finished = self.engine.locally_terminal_command_ids()
        try:
            command = (
                self.command_store.get_active_command(exclude_ids=locally_finished)
                or self.command_store.get_waiting_for_water(
                    exclude_ids=locally_finished
                )
                or self.command_store.get_waiting_for_power(
                    exclude_ids=locally_finished
                )
                or self.command_store.get_next_queued(
                    exclude_ids=locally_finished
                )
            )
        except Exception:
            logger.exception("Command scheduler could not read command store")
            return False

        if command is None:
            return False

        logger.info("Executing command #%s", command["id"])
        self.engine.execute(command["id"], command=command)
        return True

    def _run_loop(self):
        while self._running:
            try:
                did_work = self.poll()
            except Exception:
                logger.exception("Command scheduler loop failed")
                did_work = False

            if did_work or not self._running:
                continue

            if self._wakeup_event is not None:
                self._wakeup_event.wait(timeout=self.poll_interval)
                self._wakeup_event.clear()
            else:
                time.sleep(self.poll_interval)
