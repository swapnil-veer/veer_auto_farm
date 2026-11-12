from datetime import datetime, timedelta
from threading import RLock

from database.models.saftey_lock import SafetyLockType
from logging_config import logger


class SafetyPolicyManager:
    """Keep active safety interlocks in memory; persist lock history best-effort."""

    def __init__(self, safety_lock_repo, event_emitter, config, system_state):
        self.safety_lock_repo = safety_lock_repo
        self.event_emitter = event_emitter
        self.config = config
        self.system_state = system_state
        self.logger = logger
        self._lock = RLock()

        # Retry bookkeeping belongs to policy; active conditions live in
        # SystemState and are the runtime source of truth.
        self._dry_run_retry_count = 0
        self._dry_run_retry_date = None
        self._dry_run_db_lock_id = None

        self.logger.info("SafetyPolicyManager initialized")

    def _persist(self, operation, *args, **kwargs):
        """Persist safety history without allowing storage failures to alter safety."""
        try:
            return operation(*args, **kwargs)
        except Exception:
            self.logger.exception("Could not persist safety history")
            return None

    def handle_dry_run(self):
        now = datetime.utcnow()
        today = now.date()
        with self._lock:
            retry_count = (
                self._dry_run_retry_count + 1
                if self._dry_run_retry_date == today
                else 1
            )
            retry_at = now + timedelta(hours=self.config.retry_hours)

            if retry_count > self.config.max_retries:
                end_of_day = now.replace(
                    hour=23, minute=59, second=59, microsecond=0
                )
                retry_at = (
                    end_of_day
                    if end_of_day > now
                    else now.replace(
                        hour=0, minute=0, second=0, microsecond=0
                    ) + timedelta(days=1)
                )

            self._dry_run_retry_count = retry_count
            self._dry_run_retry_date = today
            # Apply the interlock before attempting any database operation.
            self.system_state.set_safety_condition(
                SafetyLockType.DRY_RUN.value,
                True,
                valid_until=retry_at,
                reason="Dry run detected",
            )

        self.event_emitter.emit("DRY_RUN_DETECTED")

        lock = self._persist(
            self.safety_lock_repo.create_dry_run_lock,
            valid_until=retry_at,
            reason="Dry run detected",
        )
        if lock:
            self._dry_run_db_lock_id = lock.get("id")
        if lock and retry_count > self.config.max_retries:
            self._persist(
                self.safety_lock_repo.update,
                lock_id=lock["id"],
                valid_until=retry_at,
            )

    def handle_lock_expired(self, lock):
        self._persist(self.safety_lock_repo.release, lock.id)
        self.system_state.set_safety_condition(lock.lock_type, False)
        self.logger.debug("Safety lock expired: %s", lock.id)
        self.event_emitter.emit(
            "DRY_RUN_RETRY_STARTED",
            {"retry_count": self._dry_run_retry_count},
        )

    def handle_power_lost(self):
        self._persist(
            self.safety_lock_repo.create,
            lock_type=SafetyLockType.POWER.value,
            valid_until=None,
            retry_count=0,
            reason="Power unavailable",
        )

    def handle_power_restored(self):
        lock = self._persist(self.safety_lock_repo.get_active_lock)
        if lock and lock.lock_type == SafetyLockType.POWER.value:
            self._persist(self.safety_lock_repo.release, lock.id)

    def can_execute(self):
        self.expire_due_locks()
        state = self.system_state.snapshot()
        return (
            state["power_available"] is True
            and not state["safety_conditions"]
        )

    def expire_due_locks(self):
        now = datetime.utcnow()
        with self._lock:
            condition = self.system_state.get_safety_condition(
                SafetyLockType.DRY_RUN.value
            )
            if not condition or not condition["valid_until"]:
                return
            if condition["valid_until"] > now:
                return

            self.system_state.set_safety_condition(
                SafetyLockType.DRY_RUN.value, False
            )
            retry_count = self._dry_run_retry_count
            lock_id = self._dry_run_db_lock_id
            self._dry_run_db_lock_id = None

        if lock_id is not None:
            self._persist(self.safety_lock_repo.release, lock_id)
        self.event_emitter.emit(
            "DRY_RUN_RECOVERED", {"retry_count": retry_count}
        )

    def is_power_locked(self):
        return self.system_state.snapshot()["power_available"] is not True

    def is_dry_run_locked(self):
        self.expire_due_locks()
        return self.system_state.get_safety_condition(
            SafetyLockType.DRY_RUN.value
        ) is not None
