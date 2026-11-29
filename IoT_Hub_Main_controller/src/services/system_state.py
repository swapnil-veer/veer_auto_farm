from services.runtime_support import create_lock, logger


def _copy_value(value):
    """Copy nested containers without requiring the optional ``copy`` module."""
    if isinstance(value, dict):
        return {key: _copy_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_copy_value(item) for item in value)
    return value


class SystemState:
    """Thread-safe in-memory state shared by operations and presentation."""

    def __init__(self):
        self._lock = create_lock()
        self._state = {
            # Hardware observations
            "phase_state": {
                "green": None,
                "yellow": None,
                "red": None,
                "timestamp": None,
            },
            "pump_running": False,
            "current_amp": None,
            "current_sample_time": None,
            "current_monitor_status": "UNKNOWN",

            # Active execution and safety policy
            "active_command_id": None,
            "active_command_mode": None,
            "runtime_sec": None,
            "target_duration_sec": None,
            "safety_conditions": {},

            # Communications and device/configuration status
            "sim_status": None,
            "signal_strength": None,
            "device_status": "STARTING",
            "configuration_status": "UNKNOWN",
            "configuration_source": None,

            # Presentation-only fields
            "last_event": None,
            "next_command_id": None,
            "next_command_mode": None,
        }

    def snapshot(self):
        with self._lock:
            snapshot = _copy_value(self._state)
            snapshot["safety_lock"] = next(
                iter(snapshot["safety_conditions"]), None
            )
            snapshot["pump_mode"] = (
                snapshot["active_command_mode"]
                if snapshot["pump_running"]
                else None
            )
            snapshot["power_available"] = snapshot["phase_state"]["green"]
            return snapshot

    def update_phase_state(self, green, yellow, red, timestamp):
        with self._lock:
            self._state["phase_state"] = {
                "green": bool(green),
                "yellow": bool(yellow),
                "red": bool(red),
                "timestamp": timestamp,
            }

    def set_pump_state(self, running):
        with self._lock:
            self._state["pump_running"] = bool(running)

    def update_current_state(self, reading_amp, sampled_at, status="OK"):
        with self._lock:
            self._state["current_amp"] = reading_amp
            self._state["current_sample_time"] = sampled_at
            self._state["current_monitor_status"] = status

    def set_current_monitor_status(self, status):
        with self._lock:
            self._state["current_monitor_status"] = status

    def set_safety_condition(
        self,
        condition,
        active,
        *,
        valid_until=None,
        reason=None,
    ):
        with self._lock:
            conditions = self._state["safety_conditions"]
            if active:
                details = {
                    "valid_until": valid_until,
                    "reason": reason,
                }
                conditions[condition] = details
            else:
                conditions.pop(condition, None)

    def get_safety_condition(self, condition):
        with self._lock:
            details = self._state["safety_conditions"].get(condition)
            return _copy_value(details) if details is not None else None

    def update_sim_status(self, status):
        with self._lock:
            self._state["sim_status"] = status

    def update_signal_strength(self, strength):
        with self._lock:
            self._state["signal_strength"] = strength

    def set_device_status(self, status):
        with self._lock:
            self._state["device_status"] = status

    def set_configuration_status(self, status, source=None):
        with self._lock:
            self._state["configuration_status"] = status
            self._state["configuration_source"] = source

    def handle_event(self, event: dict):
        """Maintain event display metadata; services own operational fields."""
        logger.debug("SystemState received event: %s", event)
        with self._lock:
            self._state["last_event"] = event.get("type")

    def set_active_command(
        self,
        command_id,
        command_mode,
        runtime_sec,
        target_duration_sec,
    ):
        with self._lock:
            self._state["active_command_id"] = command_id
            self._state["active_command_mode"] = command_mode
            self._state["runtime_sec"] = runtime_sec
            self._state["target_duration_sec"] = target_duration_sec

    def clear_current_command(self):
        with self._lock:
            self._state["active_command_id"] = None
            self._state["active_command_mode"] = None
            self._state["runtime_sec"] = None
            self._state["target_duration_sec"] = None

    def set_next_command(self, command_id, command_mode):
        with self._lock:
            self._state["next_command_id"] = command_id
            self._state["next_command_mode"] = command_mode

    def clear_next_command(self):
        with self._lock:
            self._state["next_command_id"] = None
            self._state["next_command_mode"] = None
