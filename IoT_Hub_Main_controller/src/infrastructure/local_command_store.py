"""File-backed command store for deployments without SQLite.

The public API matches ``CommandStore`` and uses the same plain command
dictionaries as the SQLite repository. JSON is only the on-disk format; the
in-memory command data remains ordinary Python dictionaries and strings.
"""

import json
import os
import time

from domain.commands import CommandMode, CommandStatus, CommandType
from services.command_store import CommandStore
from services.runtime_support import create_lock


class LocalCommandStore(CommandStore):
    """Persist the live command queue to a local file.

    The file is replaced through a temporary file and a backup file so a
    restart during a write can recover the previous complete snapshot.
    Completed command history is bounded to avoid unbounded flash growth.
    """

    FILE_VERSION = 1
    _TERMINAL_STATUSES = (
        CommandStatus.COMPLETED,
        CommandStatus.ABORTED,
        CommandStatus.TERMINATED,
        CommandStatus.FAILED,
    )
    _UPDATABLE_FIELDS = (
        "ctype",
        "mode",
        "status",
        "priority",
        "runtime_sec",
        "target_duration_sec",
        "in_progress",
        "start_time",
        "created_at",
        "completed_at",
        "user_id",
        "sms_id",
        "sender_phone",
        "sender",
        "terminated_by",
    )

    def __init__(self, path="/commands.json", terminal_history_limit=20):
        self.path = path
        self.backup_path = path + ".bak"
        self.temporary_path = path + ".tmp"
        self.terminal_history_limit = max(0, int(terminal_history_limit))
        self._commands = []
        self._next_id = 1
        self._loaded_from_backup = False
        self._lock = create_lock()
        self._load()

    def create(self, **fields):
        with self._lock:
            return self._create(**fields)

    def _create(self, **fields):
        sms_id = fields.get("sms_id")
        if sms_id is not None:
            existing = self._find_by_sms_id(sms_id)
            if existing is not None:
                return self._copy_record(existing)

        ctype = fields.get("ctype")
        if ctype not in CommandType.VALUES:
            raise ValueError("Unsupported command type: {}".format(ctype))

        mode = fields.get("mode")
        if mode is not None and mode not in CommandMode.VALUES:
            raise ValueError("Unsupported command mode: {}".format(mode))

        status = fields.get("status", CommandStatus.CREATED)
        if status not in CommandStatus.VALUES:
            raise ValueError("Unsupported command status: {}".format(status))

        record = {
            "id": self._next_id,
            "ctype": ctype,
            "mode": mode,
            "status": status,
            "priority": fields.get("priority", 1),
            "runtime_sec": fields.get("runtime_sec"),
            "target_duration_sec": fields.get("target_duration_sec"),
            "in_progress": fields.get("in_progress", False),
            "start_time": fields.get("start_time"),
            "created_at": fields.get("created_at", self._timestamp()),
            "completed_at": fields.get("completed_at"),
            "user_id": fields.get("user_id"),
            "sms_id": sms_id,
            "sender": fields.get("sender_phone", fields.get("sender", "")),
            "terminated_by": fields.get("terminated_by"),
            # Stable local ordering is independent of RTC/NTP availability.
            "_created_order": self._next_id,
        }

        candidate = self._copy_records()
        candidate.append(record)
        candidate = self._prune_terminal_history(candidate)
        next_id = self._next_id + 1
        self._commands = self._write_snapshot(candidate, next_id)
        self._next_id = next_id
        return self._copy_record(record)

    def get(self, command_id):
        with self._lock:
            record = self._find_by_id(command_id)
            return self._copy_record(record) if record is not None else None

    def update(self, command_id, **updates):
        with self._lock:
            return self._update(command_id, **updates)

    def _update(self, command_id, **updates):
        unknown = [key for key in updates if key not in self._UPDATABLE_FIELDS]
        if unknown:
            raise ValueError("Unsupported command fields: {}".format(unknown))

        candidate = self._copy_records()
        for record in candidate:
            if record["id"] != command_id:
                continue

            for key, value in updates.items():
                if key == "sender_phone":
                    record["sender"] = value
                else:
                    record[key] = value

            if record.get("status") not in CommandStatus.VALUES:
                raise ValueError(
                    "Unsupported command status: {}".format(record.get("status"))
                )
            if record.get("ctype") not in CommandType.VALUES:
                raise ValueError(
                    "Unsupported command type: {}".format(record.get("ctype"))
                )
            if record.get("mode") is not None and record.get("mode") not in CommandMode.VALUES:
                raise ValueError(
                    "Unsupported command mode: {}".format(record.get("mode"))
                )

            candidate = self._prune_terminal_history(candidate)
            self._commands = self._write_snapshot(candidate, self._next_id)
            return self._copy_record(record)

        return None

    def get_active_command(self, exclude_ids=()):
        return self._first_by_status(CommandStatus.RUNNING, exclude_ids)

    def get_waiting_for_water(self, exclude_ids=()):
        return self._first_by_status(CommandStatus.WAITING_FOR_WATER, exclude_ids)

    def get_waiting_for_power(self, exclude_ids=()):
        return self._first_by_status(CommandStatus.WAITING_FOR_POWER, exclude_ids)

    def get_next_queued(self, exclude_ids=()):
        return self._first_by_status(CommandStatus.QUEUED, exclude_ids)

    def _first_by_status(self, status, exclude_ids):
        with self._lock:
            excluded = set(exclude_ids)
            matches = [
                record
                for record in self._commands
                if record.get("status") == status and record["id"] not in excluded
            ]
            if not matches:
                return None

            matches.sort(
                key=lambda record: (
                    record.get("priority", 1),
                    record["_created_order"],
                )
            )
            return self._copy_record(matches[0])

    def _find_by_id(self, command_id):
        for record in self._commands:
            if record["id"] == command_id:
                return record
        return None

    def _find_by_sms_id(self, sms_id):
        for record in self._commands:
            if record.get("sms_id") == sms_id:
                return record
        return None

    def _copy_records(self):
        return [dict(record) for record in self._commands]

    @staticmethod
    def _copy_record(record):
        # Keep the public shape aligned with Command._to_dict() in the SQLite
        # adapter. Internal ordering and deduplication fields stay private.
        keys = (
            "id",
            "ctype",
            "user_id",
            "sender",
            "status",
            "runtime_sec",
            "target_duration_sec",
            "start_time",
            "created_at",
            "completed_at",
        )
        return {key: record.get(key) for key in keys}

    def _prune_terminal_history(self, records):
        terminal = [
            record
            for record in records
            if record.get("status") in self._TERMINAL_STATUSES
        ]
        if len(terminal) <= self.terminal_history_limit:
            return records

        terminal.sort(key=lambda record: record["_created_order"])
        keep_ids = set(
            record["id"]
            for record in terminal[-self.terminal_history_limit:]
        ) if self.terminal_history_limit else set()

        return [
            record
            for record in records
            if record.get("status") not in self._TERMINAL_STATUSES
            or record["id"] in keep_ids
        ]

    def _load(self):
        found_file = False
        for path in (self.path, self.backup_path):
            try:
                os.stat(path)
                found_file = True
            except OSError:
                continue

            try:
                with open(path, "r") as file_handle:
                    payload = json.load(file_handle)
                commands = payload["commands"]
                next_id = int(payload["next_id"])
                if payload.get("version") != self.FILE_VERSION:
                    raise ValueError("Unsupported command store file version")
                if not isinstance(commands, list):
                    raise ValueError("Command store 'commands' must be a list")
                self._validate_loaded_records(commands)
                self._commands = commands
                self._next_id = max(
                    next_id,
                    max([record["id"] for record in commands] + [0]) + 1,
                )
                self._loaded_from_backup = path == self.backup_path
                return
            except (OSError, ValueError, TypeError, KeyError):
                continue

        if found_file:
            raise ValueError("Command store and backup are unreadable")

    def _validate_loaded_records(self, records):
        for record in records:
            if not isinstance(record, dict):
                raise ValueError("Command store records must be dictionaries")
            if record.get("ctype") not in CommandType.VALUES:
                raise ValueError("Command store contains an unknown command type")
            if record.get("status") not in CommandStatus.VALUES:
                raise ValueError("Command store contains an unknown command status")
            if record.get("mode") is not None and record.get("mode") not in CommandMode.VALUES:
                raise ValueError("Command store contains an unknown command mode")
            if "id" not in record or "_created_order" not in record:
                raise ValueError("Command store record is missing its order fields")

    def _timestamp(self):
        current = time.gmtime()
        return "{:04d}-{:02d}-{:02d}T{:02d}:{:02d}:{:02d}".format(
            current[0],
            current[1],
            current[2],
            current[3],
            current[4],
            current[5],
        )

    def _write_snapshot(self, commands, next_id):
        safe_commands = self._json_safe(commands)
        payload = {
            "version": self.FILE_VERSION,
            "next_id": next_id,
            "commands": safe_commands,
        }
        with open(self.temporary_path, "w") as file_handle:
            json.dump(payload, file_handle)
            flush = getattr(file_handle, "flush", None)
            if flush:
                flush()

        moved_primary = False
        if self._loaded_from_backup:
            # Keep the known-good backup until the new primary is installed.
            self._remove_if_present(self.path)
        elif self._path_exists(self.path):
            self._remove_if_present(self.backup_path)
            os.rename(self.path, self.backup_path)
            moved_primary = True

        try:
            os.rename(self.temporary_path, self.path)
        except Exception:
            if moved_primary:
                try:
                    os.rename(self.backup_path, self.path)
                except OSError:
                    pass
            raise

        self._loaded_from_backup = False
        return safe_commands

    def _path_exists(self, path):
        try:
            os.stat(path)
            return True
        except OSError:
            return False

    def _remove_if_present(self, path):
        try:
            os.remove(path)
        except OSError:
            pass

    def _json_safe(self, value):
        if isinstance(value, dict):
            return {
                key: self._json_safe(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self._json_safe(item) for item in value]
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        isoformat = getattr(value, "isoformat", None)
        if isoformat:
            return isoformat()
        raise TypeError("Unsupported command value for local storage: {}".format(type(value)))

