"""Small runtime helpers shared by CPython and MicroPython services."""

import time

try:
    from datetime import datetime
    from datetime import timedelta
except ImportError:
    datetime = None
    timedelta = None

try:
    from threading import RLock

    def create_lock():
        return RLock()

except ImportError:
    try:
        import _thread
    except ImportError:
        _thread = None

    class _ThreadLock:
        def __init__(self):
            self._lock = _thread.allocate_lock() if _thread else None

        def __enter__(self):
            if self._lock:
                self._lock.acquire()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            if self._lock:
                self._lock.release()
            return False

    def create_lock():
        return _ThreadLock()

try:
    from logging_config import logger
except ImportError:
    class _NullLogger:
        def debug(self, *args, **kwargs):
            pass

        def info(self, *args, **kwargs):
            pass

        def warning(self, *args, **kwargs):
            pass

        def error(self, *args, **kwargs):
            pass

        def exception(self, *args, **kwargs):
            pass

    logger = _NullLogger()


def utc_now():
    """Return a CPython datetime or a MicroPython-friendly UTC ISO string."""
    current_datetime = _datetime_now()
    if current_datetime is not None:
        return current_datetime

    current = time.gmtime()
    return "{:04d}-{:02d}-{:02d}T{:02d}:{:02d}:{:02d}".format(
        current[0],
        current[1],
        current[2],
        current[3],
        current[4],
        current[5],
    )


def today_key(now=None):
    """Return a comparable UTC day key for retry counting."""
    if now is not None and hasattr(now, "date"):
        return now.date()
    if isinstance(now, str):
        date_parts = now[:10].split("-")
        return (int(date_parts[0]), int(date_parts[1]), int(date_parts[2]))
    if now is None:
        current_datetime = _datetime_now()
        if current_datetime is not None:
            return current_datetime.date()
    current = time.gmtime()
    return (current[0], current[1], current[2])


def after_hours(now, hours):
    """Return a deadline in the same time representation as ``utc_now``."""
    if datetime is not None and hasattr(now, "date"):
        return now + timedelta(hours=hours)
    return time.time() + (hours * 3600)


def end_of_utc_day(now):
    """Return the end of the current UTC day in the runtime's time format."""
    if datetime is not None and hasattr(now, "replace"):
        end = now.replace(hour=23, minute=59, second=59, microsecond=0)
        if end > now:
            return end
        return now.replace(
            hour=0, minute=0, second=0, microsecond=0
        ) + timedelta(days=1)

    current = time.time()
    return (int(current // 86400) + 1) * 86400


def deadline_is_due(deadline):
    """Compare an in-memory deadline represented as datetime or epoch seconds."""
    if deadline is None:
        return False
    if isinstance(deadline, (int, float)):
        return time.time() >= deadline
    return utc_now() >= deadline


def _datetime_now():
    datetime_now = getattr(datetime, "utcnow", None)
    if datetime_now:
        return datetime_now()
    return None
