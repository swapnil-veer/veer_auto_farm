import json
import math
import os
import tempfile
from dataclasses import fields
from pathlib import Path

from config.app_config import AppConfig, config
from logging_config import logger


CACHE_SCHEMA_VERSION = 1
CONFIG_CACHE_ENV = "APP_CONFIG_CACHE_PATH"


class ConfigurationUnavailableError(RuntimeError):
    """Raised when no valid DB, cached, or built-in configuration exists."""


def _module_enabled(modules, module_type):
    module = modules.get(module_type)
    return bool(
        module
        and module.get("is_installed")
        and module.get("is_enabled")
    )


def _module_settings(modules, module_type):
    module = modules.get(module_type, {})
    return {
        setting["setting_key"]: setting["config_value"]
        for setting in module.get("settings", [])
    }


def _setting(settings, key, default):
    return settings.get(key, default)


def _parse_i2c_address(value):
    address = int(value, 0) if isinstance(value, str) else int(value)
    if not 0x03 <= address <= 0x77:
        raise ValueError("LCD I2C address must be a valid 7-bit address")
    return address


def _validate(candidate):
    if type(candidate.lcd_enabled) is not bool:
        raise ValueError("lcd_enabled must be a boolean")
    if type(candidate.current_monitor_enabled) is not bool:
        raise ValueError("current_monitor_enabled must be a boolean")
    if type(candidate.lcd_i2c_address) is not int or not 0x03 <= candidate.lcd_i2c_address <= 0x77:
        raise ValueError("lcd_i2c_address must be a valid 7-bit address")

    integer_fields = (
        "lcd_refresh_interval_sec",
        "lcd_event_timeout_sec",
        "raw_sample_count",
        "sample_interval_sec",
        "dry_run_window_count",
        "max_retries",
        "motor_stop_delay_sec",
    )
    for field_name in integer_fields:
        if type(getattr(candidate, field_name)) is not int:
            raise ValueError(f"{field_name} must be an integer")

    numeric_fields = (
        "dry_run_threshold_amp",
        "retry_hours",
        "motor_stop_threshold_amp",
    )
    for field_name in numeric_fields:
        value = getattr(candidate, field_name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{field_name} must be a finite number")

    if candidate.raw_sample_count < 1:
        raise ValueError("raw_sample_count must be at least 1")
    if candidate.sample_interval_sec < 1:
        raise ValueError("sample_interval_sec must be at least 1")
    if candidate.dry_run_window_count < 1:
        raise ValueError("dry_run_window_count must be at least 1")
    if candidate.retry_hours <= 0:
        raise ValueError("retry_hours must be greater than 0")
    if candidate.max_retries < 0:
        raise ValueError("max_retries cannot be negative")
    if candidate.dry_run_threshold_amp < 0:
        raise ValueError("dry_run_threshold_amp cannot be negative")
    if candidate.motor_stop_threshold_amp < 0:
        raise ValueError("motor_stop_threshold_amp cannot be negative")
    if candidate.motor_stop_delay_sec < 0:
        raise ValueError("motor_stop_delay_sec cannot be negative")
    if candidate.lcd_refresh_interval_sec < 1:
        raise ValueError("lcd_refresh_interval_sec must be at least 1")
    if candidate.lcd_event_timeout_sec < 1:
        raise ValueError("lcd_event_timeout_sec must be at least 1")


def _database_config(module_configuration_service):
    module_rows = module_configuration_service.list_modules()
    if not module_rows:
        raise ValueError("No module configuration rows were returned")
    modules = {module["module_type"]: module for module in module_rows}
    lcd_settings = _module_settings(modules, "LCD")
    current_settings = _module_settings(modules, "CURRENT_MONITOR")

    candidate = AppConfig(
        configuration_source="database",
        lcd_enabled=_module_enabled(modules, "LCD"),
        current_monitor_enabled=_module_enabled(modules, "CURRENT_MONITOR"),
        lcd_i2c_address=_parse_i2c_address(
            _setting(lcd_settings, "i2c_address", "0x27")
        ),
        lcd_refresh_interval_sec=int(
            _setting(lcd_settings, "refresh_interval_sec", 2)
        ),
        lcd_event_timeout_sec=int(
            _setting(lcd_settings, "event_timeout_sec", 15)
        ),
        dry_run_threshold_amp=float(
            _setting(current_settings, "dry_run_threshold_amp", 5.0)
        ),
        raw_sample_count=int(
            _setting(current_settings, "raw_sample_count", 3)
        ),
        sample_interval_sec=int(
            _setting(current_settings, "sample_interval_sec", 10)
        ),
        dry_run_window_count=int(
            _setting(current_settings, "dry_run_window_count", 2)
        ),
        retry_hours=float(_setting(current_settings, "retry_hours", 2)),
        max_retries=int(_setting(current_settings, "max_retries", 1)),
        motor_stop_threshold_amp=float(
            _setting(current_settings, "motor_stop_threshold_amp", 1.0)
        ),
        motor_stop_delay_sec=int(
            _setting(current_settings, "motor_stop_delay_sec", 2)
        ),
    )
    _validate(candidate)
    return candidate


def _cache_path(cache_path=None):
    if cache_path is not None:
        return Path(cache_path)
    configured_path = os.getenv(CONFIG_CACHE_ENV)
    if configured_path:
        return Path(configured_path).expanduser()
    return Path(__file__).resolve().parents[1] / "data" / "last_known_good_config.json"


def _config_values(candidate):
    return {
        field.name: getattr(candidate, field.name)
        for field in fields(AppConfig)
        if field.name != "configuration_source"
    }


def _write_cache(candidate, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": CACHE_SCHEMA_VERSION,
        "configuration": _config_values(candidate),
    }
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f"{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as cache_file:
            temp_path = Path(cache_file.name)
            json.dump(document, cache_file, indent=2, sort_keys=True)
            cache_file.flush()
            os.fsync(cache_file.fileno())
        os.replace(temp_path, path)
    except Exception:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove temporary config cache")
        raise


def _read_cache(path):
    with path.open("r", encoding="utf-8") as cache_file:
        document = json.load(cache_file)
    if document.get("schema_version") != CACHE_SCHEMA_VERSION:
        raise ValueError("Unsupported configuration cache schema version")
    values = document.get("configuration")
    if not isinstance(values, dict):
        raise ValueError("Configuration cache has no configuration object")

    expected = {
        field.name
        for field in fields(AppConfig)
        if field.name != "configuration_source"
    }
    if set(values) != expected:
        raise ValueError("Configuration cache fields do not match AppConfig")

    candidate = AppConfig(**values, configuration_source="cache")
    _validate(candidate)
    return candidate


def load_config(module_configuration_service, cache_path=None):
    """Select validated DB, cached, or built-in configuration in that order."""
    path = _cache_path(cache_path)

    try:
        loaded = _database_config(module_configuration_service)
    except Exception:
        logger.exception("Database configuration unavailable or invalid")
        try:
            loaded = _read_cache(path)
            logger.warning("Using validated last-known-good config from %s", path)
        except Exception:
            logger.exception("Last-known-good configuration unavailable or invalid")
            loaded = AppConfig(configuration_source="defaults")
            try:
                _validate(loaded)
            except Exception as exc:
                raise ConfigurationUnavailableError(
                    "Database, cached, and built-in configurations are invalid"
                ) from exc
    else:
        try:
            _write_cache(loaded, path)
        except Exception:
            # A valid DB configuration remains usable if cache storage fails.
            logger.exception("Could not update last-known-good config cache")

    # Keep the shared object stable for services that imported it at startup.
    config.__dict__.update(loaded.__dict__)
    return config
