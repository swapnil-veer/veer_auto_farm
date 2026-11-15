"""Persistent phone allowlist for standalone ESP SMS authorization."""

import json
import os


class PhoneAllowlist:
    """Load and persist authorized sender numbers in the ESP filesystem.

    The allowlist is cached in RAM for checks but is always backed by a JSON
    file. Missing or invalid files fail closed (no sender is authorized).
    """

    def __init__(self, path="/config/authorized_phones.json"):
        self.path = path
        self.phones = set()
        self.load()

    def load(self):
        for path in (self.path, self.path + ".bak"):
            try:
                with open(path, "r") as file_handle:
                    payload = json.load(file_handle)
                phones = payload.get("phones", [])
                if not isinstance(phones, list):
                    raise ValueError("allowlist 'phones' must be a list")
                self.phones = set(self._normalize(phone) for phone in phones)
                self.phones.discard("")
                return True
            except (OSError, ValueError, TypeError, AttributeError):
                pass

        self.phones = set()
        return False

    def is_authorized(self, phone):
        normalized = self._normalize(phone)
        return bool(normalized) and normalized in self.phones

    def replace(self, phones):
        """Persist a complete allowlist replacement before updating RAM."""
        normalized = sorted(set(self._normalize(phone) for phone in phones))
        normalized = [phone for phone in normalized if phone]
        directory = self.path.rsplit("/", 1)[0] if "/" in self.path else "."
        try:
            os.mkdir(directory)
        except OSError:
            pass

        temporary_path = self.path + ".tmp"
        backup_path = self.path + ".bak"
        with open(temporary_path, "w") as file_handle:
            json.dump({"phones": normalized}, file_handle)
            file_handle.flush()

        # Keep a previous valid copy so a restart between the two renames can
        # still load the existing allowlist. This is also fail-closed if the
        # new file cannot be installed.
        try:
            os.remove(backup_path)
        except OSError:
            pass

        moved_old = False
        try:
            os.rename(self.path, backup_path)
            moved_old = True
        except OSError:
            pass

        try:
            os.rename(temporary_path, self.path)
        except OSError:
            if moved_old:
                try:
                    os.rename(backup_path, self.path)
                except OSError:
                    pass
            raise

        self.phones = set(normalized)

    def _normalize(self, phone):
        if phone is None:
            return ""
        return "".join(str(phone).split())

