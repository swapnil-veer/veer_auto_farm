from domain.safety import SafetyLockType
from services.runtime_support import (
    after_hours,
    create_lock,
    deadline_is_due,
    end_of_utc_day,
    logger,
    today_key,
    utc_now,
)


class SafetyPolicyManager:
    """Keep active safety interlocks in memory; persist lock history best-effort."""

    def __init__(self, safety_lock_repo, event_emitter, config, system_state):
        self.safety_lock_repo = safety_lock_repo
        self.event_emitter = event_emitter
        self.config = config
        self.system_state = system_state
        self.logger = logger
        self._lock = create_lock()

        # Retry bookkeeping belongs to policy; active conditions live in
        # SystemState and are the runtime source of truth.
        self._dry_run_retry_count = 0
        self._dry_run_retry_date = None
        self._dry_run_db_lock_id = None

        self.logger.info("SafetyPolicyManager initialized")

    def _persist(self, operation_name, *args, **kwargs):
        """Persist safety history without allowing storage failures to alter safety."""
        if self.safety_lock_repo is None:
            return None
        try:
            operation = getattr(self.safety_lock_repo, operation_name)
            return operation(*args, **kwargs)
        except Exception:
            self.logger.exception("Could not persist safety history")
            return None

    def handle_dry_run(self):
        now = utc_now()
        today = today_key(now)
        with self._lock:
            retry_count = (
                self._dry_run_retry_count + 1
                if self._dry_run_retry_date == today
                else 1
            )
            retry_at = after_hours(now, self.config.retry_hours)

            if retry_count > self.config.max_retries:
                retry_at = end_of_utc_day(now)

            self._dry_run_retry_count = retry_count
            self._dry_run_retry_date = today
            # Apply the interlock before attempting any database operation.
            self.system_state.set_safety_condition(
                SafetyLockType.DRY_RUN,
                True,
                valid_until=retry_at,
                reason="Dry run detected",
            )

        self.event_emitter.emit("DRY_RUN_DETECTED")

        lock = self._persist(
            "create_dry_run_lock",
            valid_until=retry_at,
            reason="Dry run detected",
        )
        lock_id = self._get_lock_id(lock)
        if lock_id is not None:
            self._dry_run_db_lock_id = lock_id
        if lock_id is not None and retry_count > self.config.max_retries:
            self._persist(
                "update",
                lock_id=lock_id,
                valid_until=retry_at,
            )

    @staticmethod
    def _get_lock_id(lock):
        if lock is None:
            return None
        if isinstance(lock, dict):
            return lock.get("id")
        return getattr(lock, "id", None)

    def handle_lock_expired(self, lock):
        self._persist("release", lock.id)
        self.system_state.set_safety_condition(lock.lock_type, False)
        self.logger.debug("Safety lock expired: %s", lock.id)
        self.event_emitter.emit(
            "DRY_RUN_RETRY_STARTED",
            {"retry_count": self._dry_run_retry_count},
        )

    def handle_power_lost(self):
        self._persist(
            "create",
            lock_type=SafetyLockType.POWER,
            valid_until=None,
            retry_count=0,
            reason="Power unavailable",
        )

    def handle_power_restored(self):
        lock = self._persist("get_active_lock")
        if lock and lock.lock_type == SafetyLockType.POWER:
            self._persist("release", lock.id)

    def can_execute(self):
        self.expire_due_locks()
        state = self.system_state.snapshot()
        return (
            state["power_available"] is True
            and not state["safety_conditions"]
        )

    def expire_due_locks(self):
        with self._lock:
            condition = self.system_state.get_safety_condition(
                SafetyLockType.DRY_RUN
            )
            if not condition or not condition["valid_until"]:
                return
            if not deadline_is_due(condition["valid_until"]):
                return

            self.system_state.set_safety_condition(
                SafetyLockType.DRY_RUN, False
            )
            retry_count = self._dry_run_retry_count
            lock_id = self._dry_run_db_lock_id
            self._dry_run_db_lock_id = None

        if lock_id is not None:
            self._persist("release", lock_id)
        self.event_emitter.emit(
            "DRY_RUN_RECOVERED", {"retry_count": retry_count}
        )

    def is_power_locked(self):
        return self.system_state.snapshot()["power_available"] is not True

    def is_dry_run_locked(self):
        self.expire_due_locks()
        return self.system_state.get_safety_condition(
            SafetyLockType.DRY_RUN
        ) is not None
