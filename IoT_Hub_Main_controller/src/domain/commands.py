"""Command vocabulary shared by application logic and persistence models."""

from enum import Enum


class CommandType(Enum):
    MANUAL_ON = "MANUAL_ON"
    AUTO_ON = "AUTO_ON"
    DELETE_ONE = "DELETE_ONE"
    DELETE_ALL = "DELETE_ALL"


class CommandMode(Enum):
    MANUAL = "manual"
    AUTO = "auto"


class CommandStatus(Enum):
    CREATED = "created"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_FOR_POWER = "waiting_for_power"
    WAITING_FOR_WATER = "waiting_for_water"
    COMPLETED = "completed"
    ABORTED = "aborted"
    TERMINATED = "terminated"
    FAILED = "failed"

