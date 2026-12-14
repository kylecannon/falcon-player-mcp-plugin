import pytest

from fake_fpp import FakeFpp


@pytest.fixture
def fake_fpp():
    fake = FakeFpp()
    fake.address = fake.start()
    yield fake
    fake.stop()


@pytest.fixture(autouse=True)
def no_real_keychain(monkeypatch):
    """Never read the real Keychain; subprocesses inherit this and tests that
    build a child environment add it explicitly."""
    monkeypatch.setenv("FPP_MCP_KEYCHAIN", "off")
