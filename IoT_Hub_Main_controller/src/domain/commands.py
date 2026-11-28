"""Command vocabulary shared by application logic and persistence models.

These are string constants rather than Python Enum classes so the same domain
module can be imported by CPython and MicroPython.
"""


class CommandType:
    MANUAL_ON = "MANUAL_ON"
    AUTO_ON = "AUTO_ON"
    DELETE_ONE = "DELETE_ONE"
    DELETE_ALL = "DELETE_ALL"

    VALUES = (MANUAL_ON, AUTO_ON, DELETE_ONE, DELETE_ALL)


class CommandMode:
    # Match the labels SQLAlchemy previously stored from enum member names.
    MANUAL = "MANUAL"
    AUTO = "AUTO"

    VALUES = (MANUAL, AUTO)


class CommandStatus:
    # Keep the existing database labels (enum member names) as plain strings.
    CREATED = "CREATED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_FOR_POWER = "WAITING_FOR_POWER"
    WAITING_FOR_WATER = "WAITING_FOR_WATER"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    TERMINATED = "TERMINATED"
    FAILED = "FAILED"

    VALUES = (
        CREATED,
        QUEUED,
        RUNNING,
        WAITING_FOR_POWER,
        WAITING_FOR_WATER,
        COMPLETED,
        ABORTED,
        TERMINATED,
        FAILED,
    )

