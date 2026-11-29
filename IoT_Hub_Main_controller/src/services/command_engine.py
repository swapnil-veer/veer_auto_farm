import time

from domain.commands import CommandStatus, CommandType
from services.pump_context import PumpContextManager
from services.runtime_support import create_lock, logger, utc_now


class CommandEngine:

    UPDATE_INTERVAL = 60
    STATE_UPDATE_INTERVAL = 5

    def __init__(
        self,
        pump_service,
        current_monitor,
        command_store,
        saftey_policy_manager,
        system_state,
        event_emitter,
        power_monitor=None,
    ):
        self.pump_service = pump_service
        self.current_monitor = current_monitor
        self.command_store = command_store
        self.saftey_policy_manager = saftey_policy_manager
        self.system_state = system_state
        self.event_emitter = event_emitter
        self.power_monitor = power_monitor
        self.manual_stop = False
        self.logger = logger
        self._persistence_lock = create_lock()
        self._pending_updates = {}
        self._locally_terminal_commands = set()

    # --------------------------------------------------
    # Public API
    # --------------------------------------------------

    def _create_command(
        self,
        ctype: str,
        sender: str,
        sms_id=None,
        user_id=None,
        duration_minutes=None,
        ):
        self.command_store.create(
            ctype=ctype,
            sender_phone=sender,
            sms_id=sms_id,
            user_id=user_id,
            priority = 1,
            status=CommandStatus.QUEUED
            # status = CommandStatus.CREATED
            if ctype in (CommandType.MANUAL_ON, CommandType.AUTO_ON)
            else CommandStatus.COMPLETED,
            # runtime_sec=duration_minutes * 60 if duration_minutes else None,
            target_duration_sec=duration_minutes * 60 if duration_minutes else None,
        )
        self._update_next_command_state()

    def request_manual_stop(self):
        self.manual_stop = True

    def execute(self, cmd_id: int, command=None):
        if self.is_locally_terminal(cmd_id):
            return

        # Reuse the scheduler's command snapshot so a DB outage after
        # selection does not prevent local execution.
        command_record = (
            command if command is not None else self.command_store.get(cmd_id)
        )
        cmd = self._command_view(command_record)
        if not cmd:
            return

        runtime = cmd.runtime_sec or 0

        try:

            if self.saftey_policy_manager.is_power_locked():

                result = ExecutionResult.POWER_LOSS

            else:

                self._mark_running(cmd)

                with PumpContextManager(
                    self.pump_service,
                    self.current_monitor,
                    command_id=cmd_id,
                ):
                    result, runtime = self._run_loop(cmd)

        except Exception as exc:

            self.logger.exception(
                f"Command {cmd_id} failed: {exc}"
            )

            self._handle_result(
                cmd,
                ExecutionResult.ERROR,
                error=str(exc),
                runtime=runtime,
            )

        else:

            self._handle_result(
                cmd,
                result,
                runtime=runtime,
            )

        finally:

            self.manual_stop = False

    @staticmethod
    def _command_view(command):
        if not isinstance(command, dict):
            return command
        return CommandView(command)

    def _persist_update(self, cmd_id, **updates):
        """Try to persist now; retain the latest state for scheduler retries."""
        with self._persistence_lock:
            pending = self._pending_updates.setdefault(cmd_id, {})
            pending.update(updates)
            snapshot = pending.copy()
        try:
            self.command_store.update(cmd_id, **snapshot)
        except Exception:
            self.logger.exception(
                "Command %s update failed; will retry", cmd_id
            )
            return False
        with self._persistence_lock:
            if self._pending_updates.get(cmd_id) == snapshot:
                self._pending_updates.pop(cmd_id, None)
            if snapshot.get("status") in (
                CommandStatus.WAITING_FOR_POWER,
                CommandStatus.WAITING_FOR_WATER,
            ):
                self._locally_terminal_commands.discard(cmd_id)
        return True

    def retry_pending_updates(self):
        with self._persistence_lock:
            pending_snapshot = {
                cmd_id: updates.copy()
                for cmd_id, updates in self._pending_updates.items()
            }
        for cmd_id, updates in pending_snapshot.items():
            try:
                self.command_store.update(cmd_id, **updates)
            except Exception:
                self.logger.exception(
                    "Retry of command %s update failed", cmd_id
                )
                continue
            with self._persistence_lock:
                if self._pending_updates.get(cmd_id) == updates:
                    self._pending_updates.pop(cmd_id, None)
                if updates.get("status") in (
                    CommandStatus.WAITING_FOR_POWER,
                    CommandStatus.WAITING_FOR_WATER,
                ):
                    self._locally_terminal_commands.discard(cmd_id)

    def is_locally_terminal(self, cmd_id):
        with self._persistence_lock:
            return cmd_id in self._locally_terminal_commands

    def locally_terminal_command_ids(self):
        with self._persistence_lock:
            return tuple(self._locally_terminal_commands)

    # --------------------------------------------------
    # Runtime Helpers
    # --------------------------------------------------

    def _get_total_runtime(
        self,
        session_start,
        previous_runtime,
    ):
        return previous_runtime + (
            time.time() - session_start
        )

    # --------------------------------------------------
    # Main Loop
    # --------------------------------------------------

    def _run_loop(self, cmd):

        previous_runtime = cmd.runtime_sec or 0
        session_start = time.time()

        last_persist = time.time()
        last_state_update = 0

        while True:
            if (
                self.power_monitor is not None
                and getattr(self.power_monitor, "cooperative", False)
            ):
                self.power_monitor.poll()

            poll_current = getattr(self.current_monitor, "poll", None)
            if poll_current is not None:
                poll_current()

            total_runtime = self._get_total_runtime(
                session_start,
                previous_runtime,
            )

            state = self._get_execution_state(
                cmd,
                total_runtime,
            )

            if state == ExecutionState.STOP_MANUAL:
                return (
                    ExecutionResult.STOP_MANUAL,
                    total_runtime,
                )
            
            if state == ExecutionState.DRY_RUN:
                return (
                    ExecutionResult.DRY_RUN,
                    total_runtime,
                )

            if state == ExecutionState.POWER_LOSS:
                return (
                    ExecutionResult.POWER_LOSS,
                    total_runtime,
                )

            if state == ExecutionState.COMPLETED:

                if cmd.target_duration_sec:
                    total_runtime = min(
                        total_runtime,
                        cmd.target_duration_sec,
                    )

                return (
                    ExecutionResult.COMPLETED,
                    total_runtime,
                )

            now = time.time()

            if now - last_state_update >= self.STATE_UPDATE_INTERVAL:
                self._update_active_command_state(cmd, total_runtime)
                last_state_update = now

            if now - last_persist >= self.UPDATE_INTERVAL:

                self._persist_update(
                    cmd.id,
                    runtime_sec=round(
                        total_runtime,
                        2,
                    ),
                )

                last_persist = now

            time.sleep(1)

    # --------------------------------------------------
    # State Evaluation
    # --------------------------------------------------

    def _get_execution_state(
        self,
        cmd,
        total_runtime,
    ):

        if self.manual_stop:
            return ExecutionState.STOP_MANUAL

        if self.saftey_policy_manager.is_power_locked():
            return ExecutionState.POWER_LOSS

        if self.saftey_policy_manager.is_dry_run_locked():
            return ExecutionState.DRY_RUN

        if (
            cmd.ctype != CommandType.AUTO_ON
            and cmd.target_duration_sec is not None
            and total_runtime >= cmd.target_duration_sec
        ):
            return ExecutionState.COMPLETED

        return ExecutionState.RUNNING

    # --------------------------------------------------
    # Result Handling
    # --------------------------------------------------

    def _handle_result(
        self,
        cmd,
        result,
        runtime=0,
        error=None,
    ):

        now = utc_now()
        with self._persistence_lock:
            self._locally_terminal_commands.add(cmd.id)

        if result == ExecutionResult.COMPLETED:

            self._persist_update(
                cmd.id,
                status=CommandStatus.COMPLETED,
                completed_at=now,
                runtime_sec=round(runtime, 2),
            )

            self.event_emitter.emit(
                "PUMP_COMPLETED",
                {
                    "command_id": cmd.id,
                    "sender": cmd.sender_phone,
                    "total_runtime_min": round(
                        runtime / 60
                    ),
                },
            )

        elif result == ExecutionResult.STOP_MANUAL:

            self._persist_update(
                cmd.id,
                status=CommandStatus.TERMINATED,
                runtime_sec=round(runtime, 2),
            )

            event_type = (
                "PUMP_AUTO_STOPPED"
                if cmd.ctype == CommandType.AUTO_ON
                else "PUMP_ABORTED_MANUAL_STOP"
            )

            self.event_emitter.emit(
                event_type,
                {
                    "command_id": cmd.id,
                    "sender": cmd.sender_phone,
                    "ctype": cmd.ctype,
                },
            )

        elif result == ExecutionResult.POWER_LOSS:

            self._persist_update(
                cmd.id,
                status=CommandStatus.WAITING_FOR_POWER,
                runtime_sec=round(runtime, 2),
            )

            remaining = 0

            if cmd.target_duration_sec:

                remaining = max(
                    0,
                    cmd.target_duration_sec - runtime,
                )

            self.event_emitter.emit(
                "PUMP_ABORTED_POWER_LOSS",
                {
                    "command_id": cmd.id,
                    "remaining_min": round(
                        remaining / 60
                    ),
                    "sender": cmd.sender_phone,
                },
            )

        elif result == ExecutionResult.DRY_RUN:

            self._persist_update(
                cmd.id,
                status=CommandStatus.WAITING_FOR_WATER,
                runtime_sec=round(runtime, 2),
            )

            remaining = 0

            if cmd.target_duration_sec:
                remaining = max(
                    0,
                    cmd.target_duration_sec - runtime,
                )

            self.event_emitter.emit(
                "DRY_RUN_WAIT_STARTED",
                {
                    "command_id": cmd.id,
                    "remaining_min": round(remaining / 60),
                    "sender": cmd.sender_phone,
                },
            )

        elif result == ExecutionResult.ERROR:

            self._persist_update(
                cmd.id,
                status=CommandStatus.ABORTED,
                completed_at=now,
            )

            self.event_emitter.emit(
                "PUMP_ERROR",
                {
                    "command_id": cmd.id,
                    "error": (
                        error[:100]
                        if error
                        else "Unknown error"
                    ),
                    "sender": cmd.sender_phone,
                },
            )
        self.system_state.clear_current_command()
        self._update_next_command_state()

    # --------------------------------------------------
    # Transition To Running
    # --------------------------------------------------

    def _mark_running(self, cmd):

        self._persist_update(
            cmd.id,
            status=CommandStatus.RUNNING,
            start_time=utc_now(),
        )
        self._update_active_command_state(cmd, cmd.runtime_sec or 0)
        self._update_next_command_state()

        mode = (
            "auto"
            if cmd.ctype == CommandType.AUTO_ON
            else "manual"
        )

        self.event_emitter.emit(
            "PUMP_STARTED",
            {
                "command_id": cmd.id,
                "sender": cmd.sender_phone,
                "mode": mode,
                "duration_min": (
                    cmd.target_duration_sec // 60
                    if cmd.target_duration_sec
                    else None
                ),
            },
        )

    def _update_active_command_state(self, current_cmd, runtime_sec):
        self.system_state.set_active_command(
            command_id=current_cmd.id,
            command_mode=current_cmd.ctype,
            runtime_sec=runtime_sec,
            target_duration_sec=current_cmd.target_duration_sec,
        )

    def _update_next_command_state(self):
        try:
            next_cmd = self.command_store.get_next_queued(
                exclude_ids=self.locally_terminal_command_ids()
            )
        except Exception:
            self.logger.exception("Could not refresh next-command display state")
            return

        if not next_cmd:

            self.system_state.clear_next_command()
            return

        self.system_state.set_next_command(
            command_id=next_cmd["id"],
            command_mode=next_cmd["ctype"],
        )



class CommandView:
    """Attribute view over a plain command dictionary."""

    def __init__(self, record):
        self.id = record["id"]
        self.ctype = record["ctype"]
        self.runtime_sec = record.get("runtime_sec")
        self.target_duration_sec = record.get("target_duration_sec")
        self.sender_phone = record.get("sender_phone", record.get("sender", ""))
        self.user_id = record.get("user_id")


class ExecutionState:
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    STOP_MANUAL = "STOP_MANUAL"
    DRY_RUN = "DRY_RUN"
    POWER_LOSS = "POWER_LOSS"


class ExecutionResult:
    COMPLETED = "COMPLETED"
    STOP_MANUAL = "STOP_MANUAL"
    DRY_RUN = "DRY_RUN"
    POWER_LOSS = "POWER_LOSS"
    ERROR = "ERROR"
