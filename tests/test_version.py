from importlib.metadata import PackageNotFoundError, version

import misol_vane
import pytest


def test_installed_package_version_matches_public_version():
    try:
        installed_version = version("misol-wind-vane")
    except PackageNotFoundError:
        pytest.skip("Package metadata unavailable; install the package to check its version")
    assert installed_version == misol_vane.__version__
