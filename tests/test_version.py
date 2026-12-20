from importlib.metadata import version

import misol_vane


def test_installed_package_version_matches_public_version():
    assert version("misol-wind-vane") == misol_vane.__version__
