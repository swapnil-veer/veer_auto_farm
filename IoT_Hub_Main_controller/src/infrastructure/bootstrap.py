from app import db
from sqlalchemy import text
from logging_config import logger

from infrastructure.gpio_seed import (
    seed_gpio_config,
    seed_pumps_from_gpio,
)

from infrastructure.module_configuration_repository import (
    ModuleConfigurationRepository,
)

from infrastructure.module_configuration_seed import (
    seed_module_configuration,
)


def bootstrap_database(app):

    with app.app_context():

        db.create_all()
        _ensure_command_sms_unique_index()

        seed_gpio_config(app)

        seed_pumps_from_gpio(app)

        configuration_repo = ModuleConfigurationRepository(app)

        seed_module_configuration(configuration_repo)


def _ensure_command_sms_unique_index():
    """Add idempotency protection to an existing create_all-managed DB."""
    duplicate = db.session.execute(
        text(
            "SELECT sms_id FROM command "
            "WHERE sms_id IS NOT NULL "
            "GROUP BY sms_id HAVING COUNT(1) > 1 LIMIT 1"
        )
    ).first()
    if duplicate:
        logger.error(
            "Cannot add unique command.sms_id index: duplicate SMS IDs exist. "
            "CommandRepository will still deduplicate within this process."
        )
        return

    try:
        db.session.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_command_sms_id "
                "ON command (sms_id)"
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception(
            "Could not create unique command.sms_id index; "
            "in-process SMS deduplication remains active"
        )
