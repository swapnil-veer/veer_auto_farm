from config.app_config import AppConfig, config
from config.config_loader import load_config


class FailingModuleConfigurationService:
    def list_modules(self):
        raise RuntimeError("database unavailable")


def test_load_config_uses_app_defaults_when_database_read_fails():
    loaded = load_config(FailingModuleConfigurationService())

    assert loaded is config
    assert vars(loaded) == vars(AppConfig())
