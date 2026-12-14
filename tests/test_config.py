import pytest
from pydantic import SecretStr, ValidationError

from pallas_plugin_media_link_parser.config import Config


def test_secret_config_values_are_redacted_from_repr():
    config = Config(parsehub_cookie=SecretStr("private-cookie-value"))

    assert "private-cookie-value" not in repr(config)
    assert "**********" in repr(config)


def test_limits_reject_unsafe_or_unbounded_values():
    with pytest.raises(ValidationError):
        Config(parsehub_max_media_items=0)

    with pytest.raises(ValidationError):
        Config(parsehub_max_file_mb=100_000)

    with pytest.raises(ValidationError):
        Config(parsehub_max_total_mb=513)
