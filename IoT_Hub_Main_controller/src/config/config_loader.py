import json
import math
import os

from config.app_config import AppConfig, config
from services.runtime_support import logger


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
        return str(cache_path)
    getenv = getattr(os, "getenv", None)
    configured_path = getenv(CONFIG_CACHE_ENV) if getenv else None
    if configured_path:
        if configured_path.startswith("~/") or configured_path.startswith("~\\"):
            home = (getenv("HOME") or getenv("USERPROFILE")) if getenv else None
            if home:
                return home.rstrip("/\\") + "/" + configured_path[2:]
        return configured_path

    source_file = globals().get("__file__", "config/config_loader.py")
    source_dir = source_file.replace("\\", "/").rsplit("/", 1)[0]
    source_root = source_dir.rsplit("/", 1)[0]
    if source_root:
        return source_root.rstrip("/") + "/data/last_known_good_config.json"
    return "data/last_known_good_config.json"


def _config_values(candidate):
    return {
        name: getattr(candidate, name)
        for name in AppConfig.CACHE_FIELDS
    }


def _write_cache(candidate, path):
    _make_parent_directories(path)
    document = {
        "schema_version": CACHE_SCHEMA_VERSION,
        "configuration": _config_values(candidate),
    }
    temp_path = path + ".tmp"
    backup_path = path + ".bak"
    moved_primary = False
    try:
        with open(temp_path, "w") as cache_file:
            json.dump(document, cache_file)
            cache_file.flush()
        if _path_exists(path):
            _remove_if_present(backup_path)
            os.rename(path, backup_path)
            moved_primary = True
        os.rename(temp_path, path)
    except Exception:
        _remove_if_present(temp_path)
        if moved_primary and not _path_exists(path):
            try:
                os.rename(backup_path, path)
            except OSError:
                logger.exception("Could not restore previous config cache")
        raise


def _parent_path(path):
    normalized = path.replace("\\", "/")
    if "/" not in normalized:
        return ""
    return normalized.rsplit("/", 1)[0]


def _make_parent_directories(path):
    parent = _parent_path(path)
    if not parent:
        return

    current = ""
    for component in parent.split("/"):
        if not component:
            current = "/" if not current else current
            continue
        current = component if not current else current.rstrip("/") + "/" + component
        if not _path_exists(current):
            try:
                os.mkdir(current)
            except OSError:
                if not _path_exists(current):
                    raise


def _path_exists(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False


def _remove_if_present(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _read_cache_file(path):
    with open(path, "r") as cache_file:
        document = json.load(cache_file)
    if document.get("schema_version") != CACHE_SCHEMA_VERSION:
        raise ValueError("Unsupported configuration cache schema version")
    values = document.get("configuration")
    if not isinstance(values, dict):
        raise ValueError("Configuration cache has no configuration object")

    expected = {
        name for name in AppConfig.CACHE_FIELDS
    }
    if set(values) != expected:
        raise ValueError("Configuration cache fields do not match AppConfig")

    candidate = AppConfig(**values, configuration_source="cache")
    _validate(candidate)
    return candidate


def _read_cache(path):
    for candidate_path in (path, path + ".bak"):
        try:
            return _read_cache_file(candidate_path)
        except (OSError, ValueError, TypeError, KeyError):
            pass
    raise ValueError("Last-known-good configuration and backup are unreadable")


def load_config(module_configuration_service=None, cache_path=None):
    """Select validated DB, cached, or built-in configuration in that order."""
    path = _cache_path(cache_path)

    try:
        if module_configuration_service is None:
            raise ValueError("No database configuration provider was supplied")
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
                )
    else:
        try:
            _write_cache(loaded, path)
        except Exception:
            # A valid DB configuration remains usable if cache storage fails.
            logger.exception("Could not update last-known-good config cache")

    # Keep the shared object stable for services that imported it at startup.
    config.__dict__.update(loaded.__dict__)
    return config
