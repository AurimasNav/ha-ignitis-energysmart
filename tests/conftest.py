"""Shared test setup.

The tests here load the Home-Assistant-free modules (api, const, history) straight
from their files, so they run without Home Assistant installed. When Home
Assistant's test kit is installed, every test also fails if Home Assistant logs a
deprecation aimed at this integration (see no_ha_deprecations).
"""

from __future__ import annotations

from collections.abc import Iterator
import importlib
from pathlib import Path
import sys
import types

import pytest

DOMAIN = "ignitis_energysmart"
INTEGRATION_DIR = Path(__file__).parents[1] / "custom_components" / DOMAIN
_PURE_PACKAGE = "_ignitis_energysmart_pure"
_DEPRECATION_PREFIXES = ("Detected that ", "The deprecated ")


@pytest.fixture(autouse=True)
def no_ha_deprecations(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Fail the test if Home Assistant reported a deprecated use by this integration."""
    yield
    found = [
        record.getMessage()
        for when in ("setup", "call")
        for record in caplog.get_records(when)
        if record.getMessage().startswith(_DEPRECATION_PREFIXES) and DOMAIN in record.getMessage()
    ]
    if found:
        pytest.fail(
            "Home Assistant reported a deprecated use by this integration:\n"
            + "\n".join(f"- {message}" for message in found),
            pytrace=False,
        )


def load_pure(module: str) -> types.ModuleType:
    """Import a Home-Assistant-free module without the package __init__."""
    if _PURE_PACKAGE not in sys.modules:
        package = types.ModuleType(_PURE_PACKAGE)
        package.__path__ = [str(INTEGRATION_DIR)]
        sys.modules[_PURE_PACKAGE] = package
    return importlib.import_module(f"{_PURE_PACKAGE}.{module}")
