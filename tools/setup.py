"""Terminal side of setup and recovery. Everything here can also be done in the browser,
except getting back in after a lost password or a lost authenticator.

    uv run python tools/setup.py                  # create the account, pick the folder and port
    uv run python tools/setup.py --yes            # no questions: "admin", a generated password, first free port
    uv run python tools/setup.py --web            # no account here: print the code for the browser setup page
    uv run python tools/setup.py --setup-code     # print that code again
    uv run python tools/setup.py --reset-password # new password; every device is signed out
    uv run python tools/setup.py --reset-2fa      # turn two-factor off and remove all passkeys
    uv run python tools/setup.py --show           # host, port and whether an account exists (for scripts)

The password is stored as a PBKDF2 hash in the private state folder, never in plain text.
"""

import argparse
import getpass
import os
import secrets
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

try:  # an older install: pick up ROOT_DIR / PORT from .env once
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from app import config
from app.services import auth_service as auth

WORDS = [
    "amber",
    "birch",
    "cedar",
    "delta",
    "ember",
    "fjord",
    "grove",
    "harbor",
    "indigo",
    "juniper",
    "kelp",
    "lumen",
    "maple",
    "nectar",
    "onyx",
    "pebble",
    "quartz",
    "river",
    "sable",
    "tundra",
    "umber",
    "violet",
    "willow",
    "zephyr",
]


def tty():
    """Questions are read from the terminal even when the installer itself is piped (curl … | sh)."""
    if sys.stdin.isatty():
        return sys.stdin
    try:
        return open("/dev/tty")
    except OSError:
        return None


def ask(stream, question: str, default: str) -> str:
    sys.stdout.write(f"  {question} [{default}]: ")
    sys.stdout.flush()
    return stream.readline().strip() or default


def generate_password() -> str:
    """Four random words and a number: easy to type on a phone, about 60 bits."""
    return (
        "-".join(secrets.choice(WORDS) for _ in range(4))
        + f"-{secrets.randbelow(9000) + 1000}"
    )


def ask_password(username: str) -> tuple[str, bool]:
    while True:
        try:
            password = getpass.getpass(
                f"  Password ({auth.MIN_PASSWORD}+ characters, Enter = generate one): "
            )
            if not password:
                return generate_password(), True
            problem = auth.password_problem(password, username)
            if problem:
                print(f"    {problem}")
                continue
            if getpass.getpass("  Type it again to confirm: ") != password:
                print("    The two passwords do not match.")
                continue
        except EOFError, KeyboardInterrupt:
            raise SystemExit("\nSetup cancelled.") from None
        return password, False


def free_port(preferred: int) -> int:
    for port in range(preferred, preferred + 50):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return preferred


def lan_address() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(
                ("192.0.2.1", 9)
            )  # no packet is sent; only picks the outgoing interface
            return probe.getsockname()[0]
    except OSError:
        return None


def english() -> None:
    from app.i18n import current_lang

    current_lang.set("en")


def reset_password() -> int:
    if not auth.is_setup():
        print("There is no account yet. Run the setup first.")
        return 1
    print(f"\n  New password for '{auth.username()}'\n")
    password, generated = ask_password(auth.username())
    auth.set_password(password)
    signed_out = auth.sessions.revoke_others()
    print(f"\n  Password changed. {signed_out} device(s) were signed out.")
    if generated:
        print(f"    Password : {password}\n               ↑ shown only this once.")
    return 0


def reset_second_factor() -> int:
    from app.services import passkeys

    if auth.totp_enabled():
        auth.totp_disable()
        print("  Two-factor authentication was turned off.")
    if passkeys.any_registered():
        passkeys._save([])
        print("  All passkeys were removed.")
    auth.sessions.revoke_others()
    print(
        "  Sign in with your password, then set them up again in Settings › Sign-in & security."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Linuxplorer setup and recovery.")
    parser.add_argument(
        "--yes", action="store_true", help="accept every default, ask nothing"
    )
    parser.add_argument(
        "--web", action="store_true", help="create the account in the browser instead"
    )
    parser.add_argument("--setup-code", action="store_true")
    parser.add_argument("--reset-password", action="store_true")
    parser.add_argument("--reset-2fa", action="store_true")
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--user", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument(
        "--root", default=None, help="the folder to browse (default: your home folder)"
    )
    args = parser.parse_args(argv)
    english()
    auth.ensure_state()

    if args.show:
        print(
            config.get("host"),
            config.get("port"),
            "ready" if auth.is_setup() else "setup",
        )
        return 0
    if args.setup_code:
        code = auth.setup_code()
        print(
            code
            if code
            else "An account already exists. (Lost the password? Use --reset-password.)"
        )
        return 0
    if args.reset_password:
        return reset_password()
    if args.reset_2fa:
        return reset_second_factor()
    if auth.is_setup():
        print(
            f"Already set up (account '{auth.username()}'). Change anything in the browser: Settings."
        )
        print("Lost the password? Run this again with --reset-password.")
        return 0

    stream = None if args.yes or args.web else tty()
    first_run = not config._store.path.exists()
    port = args.port or (
        free_port(config.get("port")) if first_run else config.get("port")
    )
    root = args.root or config.get("root_dir")
    print("\n  Linuxplorer setup\n  ─────────────────")
    lan = False
    if stream is None:
        user, password, generated = args.user or "admin", generate_password(), True
    else:
        print("  Press Enter to accept the value in [brackets].\n")
        while True:
            user = ask(stream, "Login name", args.user or "admin")
            if auth.USERNAME_RE.fullmatch(user):
                break
            print("    Use letters, digits and . _ @ - only.")
        password, generated = ask_password(user)
        while True:
            root = os.path.expanduser(ask(stream, "Folder to browse", root))
            if os.path.isdir(root):
                break
            print("    That folder does not exist.")
        while True:
            answer = ask(stream, "Port", str(port))
            if answer.isdigit() and 1024 <= int(answer) <= 65535:
                port = int(answer)
                break
            print("    Use a port number between 1024 and 65535.")
        lan = (
            ask(
                stream,
                "Open it to other devices on your network, e.g. your phone? (y/N)",
                "N",
            )
            .lower()
            .startswith("y")
        )

    from app.services.settings_service import validate_root

    try:
        config.update(
            {
                "root_dir": validate_root(root),
                "port": port,
                "host": "0.0.0.0" if lan else "127.0.0.1",
            }
        )
    except Exception as error:  # noqa: BLE001 - shown to the person at the terminal
        raise SystemExit(f"  {getattr(error, 'detail', error)}") from None

    if args.web:
        print(f"\n  Finish in your browser:  http://127.0.0.1:{port}/setup")
        print(f"    Setup code : {auth.setup_code()}")
        return 0

    auth.create_account(user, password, enforce_policy=False)
    print(
        "\n  Done. Everything is stored in the private state folder (readable only by you).\n"
    )
    print(f"    Login name : {user}")
    if generated:
        print(f"    Password   : {password}")
        print(
            "                 ↑ shown only this once. Save it in your password manager."
        )
    else:
        print("    Password   : the one you typed (stored as a hash)")
    print(f"    Folder     : {config.get('root_dir')}")
    print(f"    Address    : http://127.0.0.1:{port}")
    address = lan_address() if lan else None
    if address:
        print(f"    On your phone (same Wi-Fi / VPN): http://{address}:{port}")
        print(
            "\n  Note: plain http on a network is not encrypted. For access over the internet put Linuxplorer"
        )
        print(
            "  behind HTTPS (Tailscale, Cloudflare Tunnel, nginx or Caddy): Settings › Network explains how."
        )
    print(
        "\n  After signing in, add two-factor authentication or a passkey: Settings › Sign-in & security.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
