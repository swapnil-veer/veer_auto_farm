"""Storage contract used by command execution and scheduling.

Implementations accept and return command dictionaries. They may persist to
SQLite, ESP flash, or another local store without exposing ORM models to the
business services.
"""


class CommandStore:
    """Small command persistence interface required by the application."""

    def create(self, **fields):
        """Persist and return a command dictionary.

        If ``sms_id`` is provided, repeated creation for that SMS should return
        the existing command so delivery retries cannot enqueue it twice.
        """
        raise NotImplementedError

    def get(self, command_id):
        """Return one command dictionary, or None when it does not exist."""
        raise NotImplementedError

    def update(self, command_id, **updates):
        """Persist updates to an existing command."""
        raise NotImplementedError

    def get_active_command(self, exclude_ids=()):
        """Return a running command dictionary, if present."""
        raise NotImplementedError

    def get_waiting_for_water(self, exclude_ids=()):
        """Return the next water-waiting command dictionary, if present."""
        raise NotImplementedError

    def get_waiting_for_power(self, exclude_ids=()):
        """Return the next power-waiting command dictionary, if present."""
        raise NotImplementedError

    def get_next_queued(self, exclude_ids=()):
        """Return the next queued command dictionary, if present."""
        raise NotImplementedError

