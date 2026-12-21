from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import re

import misol_vane
import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_installed_package_version_matches_public_version():
    try:
        installed_version = version("misol-wind-vane")
    except PackageNotFoundError:
        pytest.skip("Package metadata unavailable; install the package to check its version")
    assert installed_version == misol_vane.__version__


def test_release_version_references_are_consistent():
    expected = misol_vane.__version__
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    installer = (ROOT / "scripts" / "install-linux.sh").read_text(encoding="utf-8")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    checks = {
        "README release": re.findall(r"current \*\*v([^*]+)\*\* release", readme),
        "README installer URL": re.findall(r"raw\.githubusercontent\.com/\S+?/v([^/]+)/scripts/install-linux\.sh", readme),
        "installer default": re.findall(r'MISOL_VANE_REPOSITORY_REF:-v([^}]+)', installer),
        "installer help": re.findall(r"Tag or branch to install \(default v([^)]+)\)", installer),
    }
    for label, versions in checks.items():
        assert versions == [expected], f"{label}: expected {expected}, found {versions}"
    releases = re.findall(r"^## (\d+\.\d+\.\d+)\s*$", changelog, re.MULTILINE)
    assert releases and releases[0] == expected
