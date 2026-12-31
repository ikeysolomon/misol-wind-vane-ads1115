"""Exercise the installed console script in a separate process."""

import json
import os
from pathlib import Path
import subprocess

import pytest

from misol_vane import __version__


@pytest.fixture
def command():
    configured = os.environ.get("MISOL_VANE_TEST_CONSOLE_SCRIPT")
    if not configured:
        pytest.skip("Set MISOL_VANE_TEST_CONSOLE_SCRIPT to the installed console script")
    executable = Path(configured)
    assert executable.is_file(), f"Console script not found: {executable}"
    return executable


def test_installed_console_script(command, tmp_path):
    env = os.environ.copy()
    env["MISOL_VANE_CALIBRATION"] = str(tmp_path / "calibration.json")
    env.pop("PYTHONPATH", None)

    def run(*args):
        return subprocess.run(
            [str(command), *args], cwd=tmp_path, env=env,
            capture_output=True, text=True, check=True,
        )

    assert run("--version").stdout.strip() == f"misol-vane {__version__}"
    assert "Vane resistance" in run("table").stdout
    assert "--mount-offset" in run("read", "--help").stdout
    for subcommand in ("setup", "calibrate"):
        help_text = run(subcommand, "--help").stdout
        assert "--samples" in help_text
        assert "--all-positions" not in help_text
        if subcommand == "setup":
            assert "--verify" in help_text
            assert "--fresh" in help_text
    result = run("install-defaults", "--bus", "2")
    assert "uncalibrated" in result.stdout
    data = json.loads((tmp_path / "calibration.json").read_text(encoding="utf-8"))
    assert data["metadata"]["bus"] == 2
    assert data["metadata"]["table_source"] == "nominal"

    invalid = tmp_path / "invalid.json"
    invalid.write_text('{"entries": [{}]}', encoding="utf-8")
    result = subprocess.run(
        [str(command), "read", "--table", str(invalid), "--count", "1"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "entries[0].heading_deg" in result.stderr
