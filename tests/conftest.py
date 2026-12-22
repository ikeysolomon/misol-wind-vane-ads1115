import pytest


@pytest.fixture(autouse=True)
def no_location_from_the_host(monkeypatch):
    """Keep setup tests independent of the machine's time zone."""
    from misol_vane import setup_workflow

    monkeypatch.setattr(setup_workflow, "detect_declination", lambda: None)
