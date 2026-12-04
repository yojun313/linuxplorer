#!/usr/bin/env sh
# Linuxplorer installer.
#
#   curl -fsSL https://raw.githubusercontent.com/yojun313/linuxplorer/main/install.sh | sh
#
# What it does, in order:
#   1. checks git and curl (tells you the one command to install them if missing; never uses sudo itself)
#   2. installs uv (the Python manager) into your home folder if you do not have it
#   3. downloads Linuxplorer into ~/linuxplorer (or updates it if it is already there)
#   4. installs the Python dependencies into ~/linuxplorer/.venv
#   5. asks for a login name, a password, the folder to browse, a port and whether to update automatically
#   6. on a first install, registers it with PM2 so it keeps running, and prints its address. PM2 is installed
#      first when it is missing, into your home folder (~/.local), and so is Node.js when the machine has none
#      (official build from nodejs.org, checksum verified). No sudo. If PM2 cannot be set up, it is started
#      in the background by the launcher instead.
#
# Options (environment variables):
#   LINUXPLORER_DIR=/some/path   install somewhere else
#   LINUXPLORER_YES=1            ask nothing: user "admin", generated password, your home folder, first free port from 8003
#   LINUXPLORER_WEB=1            create the account in the browser instead (a one-time setup code is printed)
#   LINUXPLORER_NO_START=1       install and configure only, do not start
#   LINUXPLORER_SERVICE=1        install a systemd user service instead of PM2, so it starts at login
#   LINUXPLORER_PM2=0            do not install or use PM2 (the launcher keeps it in the background)
#   LINUXPLORER_AUTO_UPDATE=0    do not update automatically (default on a new install: on; also asked during setup)
set -eu

REPO="${LINUXPLORER_REPO:-https://github.com/yojun313/linuxplorer.git}"
DIR="${LINUXPLORER_DIR:-$HOME/linuxplorer}"

say() { printf '%s\n' "$*"; }
step() { printf '\n\033[1;34m==>\033[0m \033[1m%s\033[0m\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

case "$(uname -s)" in
  Linux) ;;
  Darwin) say "Note: Linuxplorer is developed on Linux. macOS should work but is not tested; continuing." ;;
  *) die "Linuxplorer runs on Linux (on Windows, use WSL)." ;;
esac
[ "$(id -u)" -ne 0 ] || say "Note: you are installing as root. Linuxplorer can read and change every file the account running it can, so a normal user account is safer."

step "Checking requirements"
missing=""
command -v git >/dev/null 2>&1 || missing="$missing git"
command -v curl >/dev/null 2>&1 || missing="$missing curl"
if [ -n "$missing" ]; then
  say "Missing:$missing"
  if command -v apt-get >/dev/null 2>&1; then say "Install with:  sudo apt-get install -y$missing"
  elif command -v dnf >/dev/null 2>&1; then say "Install with:  sudo dnf install -y$missing"
  elif command -v pacman >/dev/null 2>&1; then say "Install with:  sudo pacman -S$missing"
  elif command -v apk >/dev/null 2>&1; then say "Install with:  sudo apk add$missing"
  elif command -v brew >/dev/null 2>&1; then say "Install with:  brew install$missing"
  fi
  die "Install the missing tools, then run this installer again."
fi
say "git and curl are installed."

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  step "Installing uv (Python manager) into your home folder"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  command -v uv >/dev/null 2>&1 || die "uv was installed but is not on PATH. Open a new terminal and run this installer again."
fi

first_install=1
if [ -d "$DIR/.git" ]; then
  first_install=0
  step "Updating Linuxplorer in $DIR"
  git -C "$DIR" pull --ff-only || say "Could not update automatically (local changes?). Continuing with the version on disk."
elif [ -e "$DIR" ]; then
  die "$DIR already exists and is not a Linuxplorer checkout. Set LINUXPLORER_DIR to another folder."
else
  step "Downloading Linuxplorer into $DIR"
  git clone --depth 1 "$REPO" "$DIR"
fi

step "Installing Python dependencies (the first run takes a minute)"
cd "$DIR"
uv sync
chmod +x linuxplorer

step "Setting up"
if [ "${LINUXPLORER_WEB:-0}" = "1" ]; then ./linuxplorer setup --web
elif [ "${LINUXPLORER_YES:-0}" = "1" ]; then ./linuxplorer setup --yes
else ./linuxplorer setup
fi

if [ "${LINUXPLORER_NO_START:-0}" = "1" ]; then
  say ""
  say "Installed. Start it with:  $DIR/linuxplorer up"
  exit 0
fi

step "Starting Linuxplorer"
if [ "${LINUXPLORER_SERVICE:-0}" = "1" ]; then ./linuxplorer service install
elif [ "$first_install" = "1" ] && [ "${LINUXPLORER_PM2:-auto}" != "0" ]; then
  # registered with PM2 right away; PM2 (and Node.js) go into the home folder when missing
  ./linuxplorer pm2 --install || ./linuxplorer up
else ./linuxplorer up
fi
say ""
say "Open the address above in your browser and sign in."
say "Manage it later with:  $DIR/linuxplorer {status|logs|down|update|pm2|service install|reset-password}"
