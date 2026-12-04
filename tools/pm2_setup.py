"""Run Linuxplorer under PM2, so it keeps running (restart after a crash, start again after a reboot).

    uv run python tools/pm2_setup.py             # start it with PM2 (the project's ecosystem.config.cjs) and save
    uv run python tools/pm2_setup.py --install   # install PM2 first when it is missing
    uv run python tools/pm2_setup.py --status    # prints "<name> <status>" and exits 0 when PM2 runs this copy

--install puts PM2 into your home folder (~/.local), never with sudo. When Node.js is missing too, the official
Node.js build for this machine is downloaded from nodejs.org, checked against its published SHA-256 and unpacked
into ~/.local/share/linuxplorer; node, npm, npx and pm2 are linked into ~/.local/bin.

Exit codes: 0 it runs under PM2 · 3 PM2 is not available · 1 it was tried and failed.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "linuxplorer"
ECOSYSTEM = ROOT / "ecosystem.config.cjs"
UNAVAILABLE = 3
NODE_LINE = (
    "latest-v24.x"  # the Node.js release line installed when the machine has none
)
NODE_DIST = f"https://nodejs.org/dist/{NODE_LINE}"
NODE_MAX_BYTES = 200 * 1024 * 1024
LOCAL = Path.home() / ".local"
LOCAL_BIN = LOCAL / "bin"


def _use_local_bin() -> None:
    """~/.local/bin is where --install puts node and pm2; a login shell may not have it on PATH yet."""
    parts = os.environ.get("PATH", "").split(os.pathsep)
    if str(LOCAL_BIN) not in parts:
        os.environ["PATH"] = os.pathsep.join([str(LOCAL_BIN), *parts])


def _link(target: Path, name: str) -> None:
    """~/.local/bin/<name> → target. A file that is already there and is not such a link is left alone."""
    LOCAL_BIN.mkdir(parents=True, exist_ok=True)
    link = LOCAL_BIN / name
    if link.is_symlink():
        link.unlink()
    elif link.exists():
        return
    link.symlink_to(target)


def _download(url: str, limit: int) -> bytes:
    if not url.startswith("https://nodejs.org/"):
        raise OSError("unexpected download address")
    request = urllib.request.Request(url, headers={"User-Agent": "installer"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise OSError("download is larger than expected")
    return data


def install_node(say=print) -> bool:
    """Official Node.js build into ~/.local/share/univdash (no sudo). False when this machine is not covered."""
    system = platform.system().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(
        platform.machine().lower()
    )
    if system not in {"linux", "darwin"} or not arch:
        say("  There is no Node.js build for this machine to install automatically.")
        return False
    if system == "linux" and platform.libc_ver()[0] != "glibc":
        say(
            "  This system does not use glibc; install Node.js with its package manager."
        )
        return False
    try:
        sums = _download(f"{NODE_DIST}/SHASUMS256.txt", 1024 * 1024).decode()
        match = re.search(
            rf"^([0-9a-f]{{64}})\s+(node-(v\d+\.\d+\.\d+)-{system}-{arch}\.tar\.gz)$",
            sums,
            re.MULTILINE,
        )
        if not match:
            say("  Could not find a Node.js build for this machine.")
            return False
        digest, filename, version = match.groups()
        say(f"  Downloading Node.js {version} into your home folder…")
        archive = _download(f"{NODE_DIST}/{filename}", NODE_MAX_BYTES)
        if hashlib.sha256(archive).hexdigest() != digest:
            say(
                "  The Node.js download does not match its published checksum. Not installed."
            )
            return False
        base = LOCAL / "share" / APP_NAME
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base, prefix=".node-") as folder:
            packed = Path(folder) / filename
            packed.write_bytes(archive)
            with tarfile.open(packed) as tar:
                tar.extractall(folder, filter="tar")  # refuses paths outside the folder
            unpacked = Path(folder) / filename.removesuffix(".tar.gz")
            target = base / f"node-{version}"
            if target.exists():
                shutil.rmtree(target)
            unpacked.rename(target)
    except (OSError, tarfile.TarError, ValueError) as error:
        say(f"  Node.js could not be installed: {error}")
        return False
    for name in ("node", "npm", "npx"):
        _link(target / "bin" / name, name)
    _use_local_bin()
    return bool(shutil.which("node") and shutil.which("npm"))


def ensure_pm2(say=print) -> bool:
    """PM2 (and Node.js when missing) installed into the home folder. True when pm2 and node can be run."""
    _use_local_bin()
    if shutil.which("pm2") and shutil.which("node"):
        return True
    if not (shutil.which("node") and shutil.which("npm")) and not install_node(say):
        return False
    say("  Installing PM2 into your home folder (~/.local)…")
    try:
        done = subprocess.run(
            [
                shutil.which("npm") or "npm",
                "install",
                "--global",
                "--prefix",
                str(LOCAL),
                "--no-fund",
                "--no-audit",
                "--loglevel=error",
                "pm2",
            ],
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        say(f"  PM2 could not be installed: {error}")
        return False
    if done.returncode != 0 or not shutil.which("pm2"):
        say((done.stderr or done.stdout).strip()[-600:])
        say("  PM2 could not be installed.")
        return False
    say("  PM2 is installed.")
    return True


def _pm2(*args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    # a server started by PM2 carries PM2's IPC variables; a child node must not inherit them
    env = {k: v for k, v in os.environ.items() if not k.startswith("NODE_")}
    return subprocess.run(
        [shutil.which("pm2") or "pm2", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=env,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
    )


def pm2_process() -> dict | None:
    """The PM2 process that runs the copy in this folder, if there is one."""
    if not shutil.which("pm2") or not shutil.which("node"):
        return None
    try:
        text = _pm2("jlist", timeout=20).stdout
        processes = json.loads(text[text.index("[") :]) if "[" in text else []
    except OSError, ValueError, subprocess.TimeoutExpired:
        return None
    for process in processes if isinstance(processes, list) else []:
        env = process.get("pm2_env") or {}
        try:
            same = Path(env.get("pm_cwd") or "").resolve() == ROOT.resolve()
        except OSError:
            same = False
        if same:
            return {"name": process.get("name"), "status": env.get("status")}
    return None


def register(say=print) -> int:
    running = pm2_process()
    if running and running.get("status") == "online":
        say(f"  PM2 already runs it as '{running['name']}'.")
    else:
        try:
            started = (
                _pm2("start", str(running["name"]))
                if running
                else _pm2("start", str(ECOSYSTEM))
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            say(f"  PM2 could not start it: {error}")
            return 1
        if started.returncode != 0:
            say((started.stderr or started.stdout).strip()[-800:])
            say("  PM2 could not start it.")
            return 1
        running = pm2_process() or {"name": APP_NAME}
        say(f"  Started with PM2 as '{running['name']}'.")
    if _pm2("save").returncode == 0:
        say("  Saved the PM2 process list (pm2 save).")
    name = running["name"]
    say("  To start it again after a reboot, run once:  pm2 startup")
    say(f"  Manage it with:  pm2 logs {name} · pm2 restart {name} · pm2 stop {name}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run this app under PM2.")
    parser.add_argument("--status", action="store_true")
    parser.add_argument(
        "--install",
        action="store_true",
        help="install PM2 (and Node.js) into the home folder when missing",
    )
    args = parser.parse_args(argv)
    _use_local_bin()
    if args.status:
        running = pm2_process()
        if running:
            print(f"{running['name']} {running['status']}")
            return 0
        return UNAVAILABLE
    if args.install and not ensure_pm2():
        return UNAVAILABLE
    if not shutil.which("pm2") or not shutil.which("node"):
        print("  PM2 is not installed. Run this again with --install.")
        return UNAVAILABLE
    return register()


if __name__ == "__main__":
    raise SystemExit(main())
