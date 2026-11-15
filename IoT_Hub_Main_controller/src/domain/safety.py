"""Persistence-neutral safety policy vocabulary."""

from enum import Enum


class SafetyLockType(str, Enum):
    DRY_RUN = "DRY_RUN"
    DAILY_LOCK = "DAILY_LOCK"
    POWER = "POWER"

