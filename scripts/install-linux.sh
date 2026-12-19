#!/usr/bin/env bash
set -euo pipefail

REPOSITORY_URL="${MISOL_VANE_REPOSITORY_URL:-https://github.com/ikeysolomon/misol-wind-vane-ads1115.git}"
REPOSITORY_REF="${MISOL_VANE_REPOSITORY_REF:-v0.2.1}"
SOURCE_DIR="${MISOL_VANE_SOURCE_DIR:-$HOME/.local/src/misol-wind-vane-ads1115}"
VENV_DIR="${MISOL_VANE_VENV_DIR:-$HOME/.local/share/misol-wind-vane-venv}"
BIN_DIR="${MISOL_VANE_BIN_DIR:-$HOME/.local/bin}"
I2C_BUS="${MISOL_VANE_I2C_BUS:-1}"
I2C_DEVICE="${MISOL_VANE_I2C_DEVICE:-/dev/i2c-$I2C_BUS}"
TTY_DEVICE="${MISOL_VANE_TTY_DEVICE:-/dev/tty}"
INSTALLED_COMMIT_FILE="$VENV_DIR/.misol-vane-source-commit"
INSTALLED_REF_FILE="$VENV_DIR/.misol-vane-source-ref"
RUN_SETUP=0
DRIVER_ONLY=0
RELOGIN_REQUIRED=0

usage() {
    cat <<'EOF'
Install the MISOL wind-vane ADS1115 tool on Raspberry Pi OS or Debian.

Usage:
  bash install-linux.sh [--setup | --driver-only]

Options:
  --setup  Start the eight-primary-position `misol-vane setup` after install.
  --driver-only  Install an uncalibrated nominal table without starting setup.
  -h       Show this help.

Environment overrides:
  MISOL_VANE_SOURCE_DIR  Source checkout destination
  MISOL_VANE_REPOSITORY_REF  Tag or branch to install (default v0.2.1)
  MISOL_VANE_VENV_DIR    Virtual environment destination
  MISOL_VANE_BIN_DIR     Directory for the misol-vane command link
  MISOL_VANE_I2C_BUS     Bus used for setup (default 1)
  MISOL_VANE_I2C_DEVICE  Device probed before setup (default /dev/i2c-<bus>)
  MISOL_VANE_TTY_DEVICE  Terminal used for interactive setup (default /dev/tty)
EOF
}

canonical_git_url() {
    local url="$1"
    url="${url%/}"
    url="${url%.git}"
    case "$url" in
        git@*:*)
            url="${url#git@}"
            url="${url/:/\/}"
            ;;
        ssh://git@*)
            url="${url#ssh://git@}"
            ;;
        https://*|http://*)
            url="${url#*://}"
            ;;
    esac
    printf '%s\n' "$url"
}

check_python_version() {
    if ! command -v python3 >/dev/null 2>&1; then
        echo "Python 3.11 or newer is required, but python3 was not found." >&2
        return 1
    fi
    if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
        echo "Python 3.11 or newer is required; found $(python3 --version 2>&1 || true). Upgrade Python or use a newer OS." >&2
        return 1
    fi
}

while (($#)); do
    case "$1" in
        --setup) RUN_SETUP=1 ;;
        --driver-only) DRIVER_ONLY=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

if ((RUN_SETUP && DRIVER_ONLY)); then
    echo "--setup and --driver-only cannot be combined." >&2
    exit 2
fi

if [[ "$(uname -s)" != "Linux" ]]; then
    echo "This installer supports Linux only." >&2
    exit 1
fi

if [[ "$(id -u)" -eq 0 ]]; then
    echo "Do not run this installer as root or with sudo; it elevates system commands itself." >&2
    exit 1
fi

if [[ ! "$I2C_BUS" =~ ^[0-9]+$ ]]; then
    echo "MISOL_VANE_I2C_BUS must be a non-negative whole number." >&2
    exit 2
fi

if [[ -e "$SOURCE_DIR" ]]; then
    if [[ ! -d "$SOURCE_DIR/.git" && ! -f "$SOURCE_DIR/.git" ]]; then
        echo "Source destination exists but is not a Git checkout: $SOURCE_DIR" >&2
        exit 1
    fi
    if ! command -v git >/dev/null 2>&1; then
        echo "git is required to verify the existing checkout at $SOURCE_DIR." >&2
        exit 1
    fi
    if ! git -C "$SOURCE_DIR" rev-parse --git-dir >/dev/null 2>&1; then
        echo "Source destination is not a valid Git checkout: $SOURCE_DIR" >&2
        exit 1
    fi
    if ! existing_remote="$(git -C "$SOURCE_DIR" remote get-url origin 2>/dev/null)"; then
        echo "Existing checkout has no origin remote: $SOURCE_DIR" >&2
        exit 1
    fi
    if [[ "$(canonical_git_url "$existing_remote")" != "$(canonical_git_url "$REPOSITORY_URL")" ]]; then
        echo "Refusing to update $SOURCE_DIR: its origin is $existing_remote" >&2
        echo "Expected the MISOL wind-vane repository: $REPOSITORY_URL" >&2
        exit 1
    fi
fi

run_setup_if_requested() {
    ((RUN_SETUP)) || return 0
    echo
    if ((RELOGIN_REQUIRED)); then
        echo "Setup was not started because the new i2c group membership is not active yet."
        echo "Log out and back in, then run:"
        echo "  misol-vane setup --bus $I2C_BUS"
    elif [[ ! -c "$I2C_DEVICE" ]]; then
        echo "$I2C_DEVICE is not available yet, so setup was not started."
        echo "The installation is complete. Reboot to activate I2C, then run:"
        echo "  misol-vane setup --bus $I2C_BUS"
    elif { : < "$TTY_DEVICE"; } 2>/dev/null; then
        "$VENV_DIR/bin/misol-vane" setup --bus "$I2C_BUS" < "$TTY_DEVICE"
    else
        echo "An interactive terminal is not available at $TTY_DEVICE, so setup was not started."
        echo "Run setup directly from a terminal:"
        echo "  misol-vane setup --bus $I2C_BUS"
    fi
}

if ((RUN_SETUP)) &&
   [[ -x "$VENV_DIR/bin/misol-vane" && -f "$INSTALLED_COMMIT_FILE" && -f "$INSTALLED_REF_FILE" ]] &&
   [[ -d "$SOURCE_DIR/.git" || -f "$SOURCE_DIR/.git" ]]; then
    source_commit="$(git -C "$SOURCE_DIR" rev-parse HEAD)"
    installed_commit="$(<"$INSTALLED_COMMIT_FILE")"
    installed_ref="$(<"$INSTALLED_REF_FILE")"
    if [[ "$source_commit" == "$installed_commit" && "$installed_ref" == "$REPOSITORY_REF" ]]; then
        if "$VENV_DIR/bin/misol-vane" --help >/dev/null 2>&1; then
            echo "misol-vane is already installed at the current source commit; starting setup."
            run_setup_if_requested
            exit 0
        fi
        echo "Installed misol-vane failed its health check; reinstalling." >&2
    fi
fi

if command -v python3 >/dev/null 2>&1; then
    check_python_version
fi

if ! command -v apt-get >/dev/null 2>&1; then
    echo "apt-get is required. Install git, python3, python3-venv, python3-pip and i2c-tools manually." >&2
    exit 1
fi

SUDO=()
if [[ "$(id -u)" -ne 0 ]]; then
    if ! command -v sudo >/dev/null 2>&1; then
        echo "sudo is required to install apt packages and enable I2C." >&2
        exit 1
    fi
    SUDO=(sudo)
fi

"${SUDO[@]}" apt-get update
"${SUDO[@]}" apt-get install -y git curl python3 python3-venv python3-pip i2c-tools
check_python_version

INSTALL_USER="${SUDO_USER:-$(id -un)}"
SESSION_USER="$(id -un)"
if [[ "$INSTALL_USER" != "root" &&
      "$INSTALL_USER" == "$SESSION_USER" ]] &&
   command -v getent >/dev/null 2>&1 &&
   getent group i2c >/dev/null 2>&1; then
    database_groups="$(id -nG "$INSTALL_USER")"
    session_groups="$(id -nG)"
    if [[ " $session_groups " != *" i2c "* ]]; then
        if [[ " $database_groups " != *" i2c "* ]]; then
            "${SUDO[@]}" usermod -aG i2c "$INSTALL_USER"
            echo "Added $INSTALL_USER to the i2c group; log out and back in before using I2C."
        else
            echo "$INSTALL_USER is in the i2c group database, but that membership is not active in this session."
        fi
        RELOGIN_REQUIRED=1
    fi
fi

if command -v raspi-config >/dev/null 2>&1; then
    "${SUDO[@]}" raspi-config nonint do_i2c 0
else
    echo "raspi-config is unavailable; enable I2C using this host's normal method."
fi

if [[ -d "$SOURCE_DIR/.git" || -f "$SOURCE_DIR/.git" ]]; then
    git -C "$SOURCE_DIR" fetch --force origin "$REPOSITORY_REF"
    git -C "$SOURCE_DIR" checkout --detach FETCH_HEAD
elif [[ -e "$SOURCE_DIR" ]]; then
    exit 1
else
    mkdir -p "$(dirname "$SOURCE_DIR")"
    git clone --branch "$REPOSITORY_REF" --depth 1 "$REPOSITORY_URL" "$SOURCE_DIR"
fi

python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/python" -m pip install "$SOURCE_DIR"
git -C "$SOURCE_DIR" rev-parse HEAD > "$INSTALLED_COMMIT_FILE"
printf '%s\n' "$REPOSITORY_REF" > "$INSTALLED_REF_FILE"

mkdir -p "$BIN_DIR"
ln -sfn "$VENV_DIR/bin/misol-vane" "$BIN_DIR/misol-vane"

if [[ ! -x "$VENV_DIR/bin/misol-vane" ]] ||
   ! "$VENV_DIR/bin/misol-vane" --help >/dev/null 2>&1; then
    echo "Installed misol-vane entry point is not executable or runnable." >&2
    exit 1
fi
if [[ ! -L "$BIN_DIR/misol-vane" || ! -x "$BIN_DIR/misol-vane" ]]; then
    echo "Command link does not resolve to an executable: $BIN_DIR/misol-vane" >&2
    exit 1
fi

if ((DRIVER_ONLY)); then
    echo "Installing uncalibrated reference defaults (0x48, A0 vane, assumed 3.3 V supply)."
    "$VENV_DIR/bin/misol-vane" install-defaults --bus "$I2C_BUS"
fi

cat <<EOF

Installed misol-vane at $BIN_DIR/misol-vane.
Ensure $BIN_DIR is on PATH, then verify I2C after a reboot:

  $(command -v i2cdetect || printf /usr/sbin/i2cdetect) -y $I2C_BUS
  misol-vane setup --bus $I2C_BUS
  misol-vane read --json --count 20
EOF

if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    echo "Add it for this shell with: export PATH=\"$BIN_DIR:\$PATH\""
fi

run_setup_if_requested
