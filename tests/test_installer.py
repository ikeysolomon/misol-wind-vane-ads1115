"""Exercise installer control flow with mocked system, Git, and package commands.

These tests do not replace an installation on Raspberry Pi OS or hardware checks.
"""

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from misol_vane import __version__


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="installer tests use Linux paths")

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-linux.sh"
DEFAULT_REMOTE = "https://github.com/ikeysolomon/misol-wind-vane-ads1115.git"
DEFAULT_REF = f"v{__version__}"


def _executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


def _run_installer(
    tmp_path: Path,
    *,
    args=(),
    piped=False,
    existing=False,
    worktree=False,
    invalid_worktree=False,
    remote=DEFAULT_REMOTE,
    i2c_available=False,
    regular_i2c_file=False,
    tty_available=False,
    tty_unopenable=False,
    i2c_group_exists=False,
    in_i2c_group=False,
    current_in_i2c_group=False,
    break_entry=False,
    break_link=False,
    root_run=False,
    repeat_run=False,
    break_entry_before_repeat=False,
    previous_ref_before_repeat=None,
    unsupported_python=False,
    python_breaks_after_apt=False,
    defaults_fail=False,
    apt_fail=None,
    pip_fail=False,
    invalid_destination=False,
    upgrade_ref=None,
):
    mock_bin = tmp_path / "mock-bin"
    mock_bin.mkdir()
    calls = tmp_path / "calls"
    source = tmp_path / "source"
    venv = tmp_path / "venv"
    bindir = tmp_path / "bin"

    for name, body in {
        "uname": '#!/usr/bin/env bash\nprintf "Linux\\n"\n',
        "id": r'''#!/usr/bin/env bash
case "${1:-}" in
    -u) printf "%s\n" "${MOCK_UID:-1000}" ;;
    -un) printf "testuser\n" ;;
    -nG)
        printf "users"
        if [[ -n "${2:-}" && "${MOCK_IN_I2C_GROUP:-0}" == "1" ]] ||
           [[ -z "${2:-}" && "${MOCK_CURRENT_IN_I2C_GROUP:-0}" == "1" ]]; then
            printf " i2c"
        fi
        printf "\n"
        ;;
esac
''',
        "sudo": r'''#!/usr/bin/env bash
case "${1:-}" in
    apt-get|raspi-config|usermod) exec "$@" ;;
    *) printf "unexpected privileged command: %s\n" "$*" >&2; exit 2 ;;
esac
''',
        "apt-get": '#!/usr/bin/env bash\nprintf "apt-get %s\\n" "$*" >> "$MOCK_CALLS"\n'
                   'if [[ "${1:-}" == "${MOCK_APT_FAIL:-}" ]]; then '
                   'echo "simulated apt failure" >&2; exit 42; fi\n'
                   'if [[ "${1:-}" == "install" ]]; then touch "$MOCK_APT_INSTALLED"; fi\n',
        "raspi-config": '#!/usr/bin/env bash\nprintf "raspi-config %s\\n" "$*" >> "$MOCK_CALLS"\n',
        "getent": r'''#!/usr/bin/env bash
if [[ "${MOCK_I2C_GROUP_EXISTS:-0}" == "1" && "${1:-}" == "group" && "${2:-}" == "i2c" ]]; then
    printf "i2c:x:111:testuser\n"
    exit 0
fi
exit 2
''',
        "usermod": '#!/usr/bin/env bash\nprintf "usermod %s\\n" "$*" >> "$MOCK_CALLS"\n',
        "git": r'''#!/usr/bin/env bash
if [[ "${1:-}" == "clone" ]]; then
    mkdir -p "${@: -1}/.git"
    printf "clone %s ref=%s\n" "${@: -2:1}" "$3" >> "$MOCK_CALLS"
elif [[ "${1:-}" == "-C" && "${3:-}" == "remote" ]]; then
    printf '%s\n' "$MOCK_REMOTE_URL"
elif [[ "${1:-}" == "-C" && "${3:-}" == "rev-parse" ]]; then
    if [[ "${MOCK_INVALID_WORKTREE:-0}" == "1" ]]; then
        exit 1
    fi
    printf '%s\n' "${MOCK_GIT_COMMIT:-current-commit}"
    exit 0
elif [[ "${1:-}" == "-C" && "${3:-}" == "fetch" ]]; then
    printf "fetch %s\n" "$*" >> "$MOCK_CALLS"
elif [[ "${1:-}" == "-C" && "${3:-}" == "checkout" ]]; then
    printf "checkout %s\n" "$*" >> "$MOCK_CALLS"
else
    printf "unexpected git arguments: %s\n" "$*" >&2
    exit 2
fi
''',
        "python3": r'''#!/usr/bin/env bash
if [[ "${1:-}" == "--version" ]]; then
    printf "Python 3.9.2\n"
elif [[ "${1:-}" == "-c" ]]; then
    if [[ "${MOCK_UNSUPPORTED_PYTHON:-0}" == "1" ]] ||
       [[ "${MOCK_PYTHON_BREAKS_AFTER_APT:-0}" == "1" && -e "$MOCK_APT_INSTALLED" ]]; then
        exit 1
    fi
elif [[ "${1:-}" == "-m" && "${2:-}" == "venv" ]]; then
    mkdir -p "$3/bin"
    cat > "$3/bin/python" <<'PYTHON'
#!/usr/bin/env bash
printf "python %s\n" "$*" >> "$MOCK_CALLS"
if [[ "${MOCK_PIP_FAIL:-0}" == "1" ]]; then
    echo "simulated pip failure" >&2
    exit 43
fi
exit 0
PYTHON
    chmod +x "$3/bin/python"
    cat > "$3/bin/misol-vane" <<'VANE'
#!/usr/bin/env bash
if [[ "${1:-}" == "--help" && "${MOCK_BROKEN_ENTRY:-0}" == "1" ]]; then
    exit 1
fi
answer=
if [[ "${1:-}" == "setup" ]]; then
    IFS= read -r answer || true
fi
printf "misol-vane %s answer=%s\n" "$*" "$answer" >> "$MOCK_CALLS"
if [[ "${1:-}" == "install-defaults" && "${MOCK_DEFAULTS_FAIL:-0}" == "1" ]]; then
    echo "Can't install default table: simulated write failure" >&2
    exit 1
fi
VANE
    if [[ "${MOCK_BROKEN_ENTRY:-0}" == "1" ]]; then
        chmod -x "$3/bin/misol-vane"
    else
        chmod +x "$3/bin/misol-vane"
    fi
else
    printf "unexpected python arguments: %s\n" "$*" >&2
    exit 2
fi
''',
        "ln": r'''#!/usr/bin/env bash
if [[ "${MOCK_BROKEN_LINK:-0}" == "1" ]]; then
    exit 0
fi
exec "$MOCK_SYSTEM_LN" "$@"
''',
    }.items():
        _executable(mock_bin / name, body)

    if invalid_destination:
        source.mkdir()
        (source / "keep.txt").write_text("do not modify")
    elif existing and worktree:
        source.mkdir(parents=True)
        (source / ".git").write_text("gitdir: /tmp/worktree-metadata\n")
    elif existing:
        (source / ".git").mkdir(parents=True)
    i2c_device = tmp_path / "i2c-device"
    if regular_i2c_file:
        i2c_device.touch()
    elif i2c_available:
        i2c_device = Path("/dev/null")
    tty_device = tmp_path / "tty"
    terminal_socket = None
    if tty_available:
        tty_device.write_text("connected\n")
    elif tty_unopenable:
        terminal_socket = socket.socket(socket.AF_UNIX)
        terminal_socket.bind(str(tty_device))

    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("MISOL_VANE_", "MOCK_")) and key != "SUDO_USER"
    }
    env.update(
        {
            "PATH": f"{mock_bin}:{env['PATH']}",
            "HOME": str(tmp_path / "home"),
            "MOCK_CALLS": str(calls),
            "MOCK_REMOTE_URL": remote,
            "MOCK_BROKEN_ENTRY": "1" if break_entry else "0",
            "MOCK_BROKEN_LINK": "1" if break_link else "0",
            "MOCK_SYSTEM_LN": shutil.which("ln"),
            "MOCK_UID": "0" if root_run else "1000",
            "MOCK_I2C_GROUP_EXISTS": "1" if i2c_group_exists else "0",
            "MOCK_IN_I2C_GROUP": "1" if in_i2c_group else "0",
            "MOCK_CURRENT_IN_I2C_GROUP": "1" if current_in_i2c_group else "0",
            "MOCK_INVALID_WORKTREE": "1" if invalid_worktree else "0",
            "MOCK_UNSUPPORTED_PYTHON": "1" if unsupported_python else "0",
            "MOCK_PYTHON_BREAKS_AFTER_APT": "1" if python_breaks_after_apt else "0",
            "MOCK_DEFAULTS_FAIL": "1" if defaults_fail else "0",
            "MOCK_APT_FAIL": apt_fail or "",
            "MOCK_PIP_FAIL": "1" if pip_fail else "0",
            "MOCK_APT_INSTALLED": str(tmp_path / "apt-installed"),
            "MISOL_VANE_SOURCE_DIR": str(source),
            "MISOL_VANE_VENV_DIR": str(venv),
            "MISOL_VANE_BIN_DIR": str(bindir),
            "MISOL_VANE_I2C_BUS": "987",
            "MISOL_VANE_I2C_DEVICE": str(i2c_device),
            "MISOL_VANE_TTY_DEVICE": str(tty_device),
        }
    )
    command = ["bash", "-s", "--", *args] if piped else ["bash", str(INSTALLER), *args]
    try:
        result = subprocess.run(
            command,
            cwd=ROOT,
            env=env,
            input=INSTALLER.read_text() if piped else None,
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
        if repeat_run:
            assert result.returncode == 0, result.stderr
            if break_entry_before_repeat:
                _executable(venv / "bin" / "misol-vane", "#!/usr/bin/env bash\nexit 1\n")
            if previous_ref_before_repeat is not None:
                (venv / ".misol-vane-source-ref").write_text(previous_ref_before_repeat)
            if upgrade_ref is not None:
                env["MISOL_VANE_REPOSITORY_REF"] = upgrade_ref
                env["MOCK_GIT_COMMIT"] = "upgraded-commit"
            calls.write_text("")
            result = subprocess.run(
                command,
                cwd=ROOT,
                env=env,
                input=INSTALLER.read_text() if piped else None,
                text=True,
                capture_output=True,
                check=False,
                timeout=30,
            )
    finally:
        if terminal_socket is not None:
            terminal_socket.close()
    log = calls.read_text() if calls.exists() else ""
    return result, log, bindir / "misol-vane"


def test_installer_fresh_install_verifies_command(tmp_path):
    result, log, command = _run_installer(tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"clone {DEFAULT_REMOTE} ref={DEFAULT_REF}" in log
    assert "misol-vane --help" in log
    assert command.is_symlink()
    assert os.access(command, os.X_OK)
    assert "Installed misol-vane" in result.stdout
    detected = shutil.which("i2cdetect")
    expected = detected or "/usr/sbin/i2cdetect"
    assert f"{expected} -y 987" in result.stdout
    assert "pip install --upgrade pip" not in log
    assert f"python -m pip install {tmp_path / 'source'}" in log
    assert (tmp_path / "venv" / ".misol-vane-source-commit").read_text() == "current-commit\n"
    assert (tmp_path / "venv" / ".misol-vane-source-ref").read_text() == f"{DEFAULT_REF}\n"


def test_installer_rejects_old_python_before_system_changes(tmp_path):
    result, log, _ = _run_installer(tmp_path, unsupported_python=True)
    assert result.returncode == 1
    assert "Python 3.11 or newer is required; found Python 3.9.2" in result.stderr
    assert "apt-get" not in log
    assert "clone" not in log


def test_installer_rechecks_python_after_installing_packages(tmp_path):
    result, log, _ = _run_installer(tmp_path, python_breaks_after_apt=True)
    assert result.returncode == 1
    assert "Python 3.11 or newer is required" in result.stderr
    assert "apt-get install" in log
    assert "clone" not in log


def test_installer_refuses_to_run_as_root(tmp_path):
    result, log, _ = _run_installer(tmp_path, root_run=True)
    assert result.returncode == 1
    assert "Do not run this installer as root or with sudo" in result.stderr
    assert "apt-get" not in log


def test_installer_updates_existing_correct_checkout(tmp_path):
    result, log, _ = _run_installer(tmp_path, existing=True)
    assert result.returncode == 0, result.stderr
    assert f"fetch --force origin {DEFAULT_REF}" in log
    assert "checkout --detach FETCH_HEAD" in log


def test_installer_upgrades_an_existing_installation(tmp_path):
    result, log, command = _run_installer(tmp_path, repeat_run=True, upgrade_ref="upgrade-ref")
    assert result.returncode == 0, result.stderr
    assert "clone " not in log
    assert "fetch --force origin upgrade-ref" in log
    assert "checkout --detach FETCH_HEAD" in log
    assert f"python -m pip install {tmp_path / 'source'}" in log
    assert command.is_symlink() and os.access(command, os.X_OK)
    assert (tmp_path / "venv" / ".misol-vane-source-commit").read_text() == "upgraded-commit\n"
    assert (tmp_path / "venv" / ".misol-vane-source-ref").read_text() == "upgrade-ref\n"


def test_installer_rejects_non_checkout_destination_before_system_changes(tmp_path):
    result, log, command = _run_installer(tmp_path, invalid_destination=True)
    assert result.returncode == 1
    assert "Source destination exists but is not a Git checkout" in result.stderr
    assert log == ""
    assert (tmp_path / "source" / "keep.txt").read_text() == "do not modify"
    assert not command.exists()


@pytest.mark.parametrize("stage", ["update", "install"])
def test_installer_stops_when_apt_fails(tmp_path, stage):
    result, log, command = _run_installer(tmp_path, apt_fail=stage)
    assert result.returncode == 42
    assert "simulated apt failure" in result.stderr
    assert f"apt-get {stage}" in log
    if stage == "update":
        assert "apt-get install" not in log
    assert "raspi-config" not in log
    assert "clone " not in log
    assert "python -m pip" not in log
    assert "Installed misol-vane at" not in result.stdout
    assert not command.exists()


def test_installer_stops_when_pip_fails(tmp_path):
    result, log, command = _run_installer(tmp_path, pip_fail=True)
    assert result.returncode == 43
    assert "simulated pip failure" in result.stderr
    assert "python -m pip install" in log
    assert "misol-vane --help" not in log
    assert "Installed misol-vane at" not in result.stdout
    assert not (tmp_path / "venv" / ".misol-vane-source-commit").exists()
    assert not (tmp_path / "venv" / ".misol-vane-source-ref").exists()
    assert not command.exists()


def test_driver_only_installs_nominal_defaults_without_running_setup(tmp_path):
    result, log, command = _run_installer(tmp_path, args=("--driver-only",))
    assert result.returncode == 0, result.stderr
    assert "misol-vane install-defaults --bus 987" in log
    assert "misol-vane setup --bus" not in log
    assert "uncalibrated" in result.stdout.lower()
    assert command.is_symlink() and os.access(command, os.X_OK)


def test_driver_only_reports_default_table_failure(tmp_path):
    result, log, _ = _run_installer(tmp_path, args=("--driver-only",), defaults_fail=True)
    assert result.returncode != 0
    assert "misol-vane install-defaults --bus 987" in log
    assert "simulated write failure" in result.stderr
    assert "Installed misol-vane at" not in result.stdout


def test_driver_only_and_setup_are_mutually_exclusive(tmp_path):
    result, log, _ = _run_installer(tmp_path, args=("--driver-only", "--setup"))
    assert result.returncode == 2
    assert "cannot be combined" in result.stderr
    assert "apt-get" not in log


def test_installer_updates_linked_git_worktree(tmp_path):
    result, log, _ = _run_installer(tmp_path, existing=True, worktree=True)
    assert result.returncode == 0, result.stderr
    assert "fetch --force origin" in log


def test_installer_rejects_invalid_linked_git_worktree_before_system_changes(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        existing=True,
        worktree=True,
        invalid_worktree=True,
    )
    assert result.returncode == 1
    assert "is not a valid Git checkout" in result.stderr
    assert "apt-get" not in log
    assert "usermod" not in log
    assert "raspi-config" not in log


def test_installer_refuses_unrelated_existing_checkout(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        existing=True,
        remote="https://github.com/example/unrelated.git",
    )
    assert result.returncode == 1
    assert "Refusing to update" in result.stderr
    assert "fetch --force" not in log
    assert "apt-get" not in log
    assert "usermod" not in log
    assert "raspi-config" not in log


@pytest.mark.parametrize("regular_i2c_file", [False, True])
def test_installer_does_not_launch_setup_without_i2c_device(
    tmp_path, regular_i2c_file
):
    result, log, command = _run_installer(
        tmp_path,
        args=("--setup",),
        regular_i2c_file=regular_i2c_file,
    )
    assert result.returncode == 0, result.stderr
    assert "setup --bus 987" not in log
    assert "i2c-device is not available yet" in result.stdout
    assert "Reboot to activate I2C" in result.stdout
    assert command.is_symlink() and os.access(command, os.X_OK)


def test_installer_launches_setup_when_i2c_device_exists(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        args=("--setup",),
        i2c_available=True,
        tty_available=True,
    )
    assert result.returncode == 0, result.stderr
    assert "misol-vane setup --bus 987" in log
    assert "is not available yet" not in result.stdout


def test_installer_already_installed_setup_skips_system_and_package_work(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        args=("--setup",),
        i2c_available=True,
        tty_available=True,
        repeat_run=True,
    )
    assert result.returncode == 0, result.stderr
    assert "already installed at the current source commit" in result.stdout
    assert "apt-get" not in log
    assert "fetch --force" not in log
    assert "python -m pip" not in log
    assert "misol-vane --help" in log
    assert "misol-vane setup --bus 987" in log


def test_installer_reinstalls_when_requested_ref_changed(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        args=("--setup",),
        i2c_available=True,
        tty_available=True,
        repeat_run=True,
        previous_ref_before_repeat="v0.1.0\n",
    )
    assert result.returncode == 0, result.stderr
    assert "already installed at the current source commit" not in result.stdout
    assert f"fetch --force origin {DEFAULT_REF}" in log
    assert "python -m pip install" in log
    assert "misol-vane setup --bus 987" in log


def test_installer_repairs_unrunnable_entry_point_before_setup(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        args=("--setup",),
        i2c_available=True,
        tty_available=True,
        repeat_run=True,
        break_entry_before_repeat=True,
    )
    assert result.returncode == 0, result.stderr
    assert "already installed at the current source commit" not in result.stdout
    assert "failed its health check; reinstalling" in result.stderr
    assert "apt-get install" in log
    assert "fetch --force" in log
    assert "python -m pip install" in log
    assert "misol-vane setup --bus 987" in log


def test_piped_installer_gives_setup_the_terminal_stdin(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        args=("--setup",),
        piped=True,
        i2c_available=True,
        tty_available=True,
    )
    assert result.returncode == 0, result.stderr
    assert "misol-vane setup --bus 987 answer=connected" in log


def test_installer_explains_when_no_interactive_terminal_exists(tmp_path):
    result, log, command = _run_installer(
        tmp_path,
        args=("--setup",),
        i2c_available=True,
    )
    assert result.returncode == 0, result.stderr
    assert "setup --bus 987" not in log
    assert "An interactive terminal is not available" in result.stdout
    assert command.is_symlink() and os.access(command, os.X_OK)


def test_installer_handles_readable_but_unopenable_terminal(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        args=("--setup",),
        i2c_available=True,
        tty_unopenable=True,
    )
    assert result.returncode == 0, result.stderr
    assert "setup --bus 987" not in log
    assert "An interactive terminal is not available" in result.stdout


def test_installer_defers_setup_until_i2c_group_membership_is_active(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        args=("--setup",),
        i2c_available=True,
        tty_available=True,
        i2c_group_exists=True,
    )
    assert result.returncode == 0, result.stderr
    assert "usermod -aG i2c testuser" in log
    assert "setup --bus 987" not in log
    assert "Log out and back in" in result.stdout


def test_installer_detects_i2c_group_membership_not_active_in_session(tmp_path):
    result, log, _ = _run_installer(
        tmp_path,
        args=("--setup",),
        i2c_available=True,
        tty_available=True,
        i2c_group_exists=True,
        in_i2c_group=True,
        current_in_i2c_group=False,
    )
    assert result.returncode == 0, result.stderr
    assert "usermod -aG i2c" not in log
    assert "setup --bus 987" not in log
    assert "membership is not active in this session" in result.stdout


@pytest.mark.parametrize("broken", ["entry", "link"])
def test_installer_rejects_broken_installed_command(tmp_path, broken):
    result, _, _ = _run_installer(
        tmp_path,
        break_entry=broken == "entry",
        break_link=broken == "link",
    )
    assert result.returncode == 1
    assert "not executable or runnable" in result.stderr or (
        "does not resolve to an executable" in result.stderr
    )
