import pytest
from splent_framework.fixtures.fixtures import *  # noqa: F401,F403

from splent_io.splent_feature_reservations import registry


@pytest.fixture(autouse=True)
def plain_form(monkeypatch):
    """These tests check the rules with the RAM given by hand. Another feature
    of the product (model_memory) may have registered a resolver that would
    ask Hugging Face about made-up models; take it out of the way."""
    monkeypatch.setattr(registry, "_resolvers", [])
    monkeypatch.setattr(registry, "_cached", [])
    monkeypatch.setattr(registry, "_normalizers", [])


@pytest.fixture
def in_english(test_app, test_client, monkeypatch):
    """The client reads the site in English (the product's default is Spanish)."""
    supported = list(test_app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    if "en" not in supported:
        monkeypatch.setitem(
            test_app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "en"]
        )
    with test_client.session_transaction() as session:
        session["locale"] = "en"
    return test_client
