from app.infra.config import Settings


def test_settings_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.access_token_ttl_seconds == 900
    assert settings.refresh_token_ttl_seconds == 604800
    assert settings.sse_ticket_ttl_seconds == 60
    assert settings.auto_advance_ms == 5000
    assert settings.task_confirm_ttl_seconds == 86400
    assert settings.reference_date == "2026-11-30"
