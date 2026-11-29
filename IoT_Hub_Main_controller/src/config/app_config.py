class AppConfig:
    """Plain configuration object shared by CPython and MicroPython services."""

    DEFAULTS = {
        "lcd_enabled": False,
        "current_monitor_enabled": False,
        "configuration_source": "defaults",
        "lcd_i2c_address": 0x27,
        "lcd_refresh_interval_sec": 2,
        "lcd_event_timeout_sec": 15,
        "dry_run_threshold_amp": 5.0,
        "raw_sample_count": 3,
        "sample_interval_sec": 10,
        "dry_run_window_count": 2,
        "retry_hours": 2.0,
        "max_retries": 1,
        "motor_stop_threshold_amp": 1.0,
        "motor_stop_delay_sec": 2,
    }
    FIELD_NAMES = tuple(DEFAULTS.keys())
    CACHE_FIELDS = tuple(
        name for name in FIELD_NAMES if name != "configuration_source"
    )

    def __init__(self, **values):
        unknown = [name for name in values if name not in self.DEFAULTS]
        if unknown:
            raise TypeError("Unknown configuration fields: {}".format(unknown))
        for name in self.FIELD_NAMES:
            setattr(self, name, values.get(name, self.DEFAULTS[name]))


config = AppConfig()
