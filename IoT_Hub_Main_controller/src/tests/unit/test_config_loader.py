from config.app_config import AppConfig, config
from config.config_loader import load_config


class FailingModuleConfigurationService:
    def list_modules(self):
        raise RuntimeError("database unavailable")


def test_load_config_uses_app_defaults_when_database_read_fails(tmp_path):
    loaded = load_config(
        FailingModuleConfigurationService(),
        cache_path=tmp_path / "missing-config.json",
    )

    assert loaded is config
    assert vars(loaded) == vars(AppConfig())
