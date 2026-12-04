<h1 align="center">Linuxplorer</h1>

<p align="center">
  <b>Your server's files in any browser: desktop, tablet or phone.</b><br>
  A self-hosted web file explorer with passkeys, two-factor sign-in and share links. No config file to edit.
</p>

<p align="center">
  <a href="https://www.yojun.dev/linuxplorer/">Website</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#features">Features</a> ·
  <a href="#settings">Settings</a> ·
  <a href="#security">Security</a>
</p>

<p align="center">
  <img src="./docs/assets/screens/desktop-files.png" alt="Linuxplorer: a photo folder in grid view with the preview pane" width="94%">
</p>

Linuxplorer turns one folder on your Linux server into a file manager you open in a browser. Browse, preview, edit, upload, move, compress and share files without SSH or SFTP.

It is one FastAPI process with no database, no build step and no external CDN. Everything is set up and changed in the browser: the account, the folder it shows, the port, the limits. English and Korean interface.

## Quick start

```bash
curl -fsSL https://raw.githubusercontent.com/yojun313/linuxplorer/main/install.sh | sh
```

The installer needs `git` and `curl`, and never uses sudo. It:

1. installs [uv](https://docs.astral.sh/uv/) into your home folder if it is missing,
2. downloads Linuxplorer into `~/linuxplorer` and installs its dependencies,
3. asks for a login name, a password (typed twice, or press Enter to generate one), the folder to browse, a port and whether to update automatically,
4. on a first install, registers it with [PM2](https://pm2.keymetrics.io/) so it keeps running, and prints its address. When PM2 is missing it is installed into your home folder (`~/.local`), and so is Node.js when the machine has none (official build from nodejs.org, checksum verified). If PM2 cannot be set up, the launcher starts it in the background instead.

After your first sign-in Linuxplorer offers to add a passkey and two-factor authentication.

Then manage it with the launcher:

```bash
~/linuxplorer/linuxplorer status            # is it running, and where
~/linuxplorer/linuxplorer logs              # watch the output
~/linuxplorer/linuxplorer down              # stop
~/linuxplorer/linuxplorer up                # start in the background
~/linuxplorer/linuxplorer update            # pull the latest version and restart
~/linuxplorer/linuxplorer pm2               # keep it running with PM2 (--install: add PM2 if missing)
~/linuxplorer/linuxplorer service install   # start at login with systemd (no sudo)
~/linuxplorer/linuxplorer reset-password    # lost the password
~/linuxplorer/linuxplorer reset-2fa         # lost the phone: turn two-factor off, remove passkeys
```

<details>
<summary>Create the account in the browser instead</summary>

```bash
curl -fsSL https://raw.githubusercontent.com/yojun313/linuxplorer/main/install.sh | LINUXPLORER_WEB=1 sh
```

The server starts without an account and prints a one-time **setup code**. Open the address, enter the code, choose a login name and password. Until an account exists nothing else is reachable, and the code is only shown where the server was started (`./linuxplorer setup-code` prints it again).
</details>

<details>
<summary>Manual install, PM2, unattended install</summary>

```bash
git clone https://github.com/yojun313/linuxplorer.git
cd linuxplorer
uv sync
./linuxplorer setup        # or: ./linuxplorer setup --web
./linuxplorer start        # foreground; "up" runs it in the background
```

- **PM2**: `./linuxplorer pm2 --install` (or `pm2 start ecosystem.config.cjs`). `LINUXPLORER_PM2=0` keeps the installer from installing or using PM2.
- **Automatic updates**: on by default on a new install (`LINUXPLORER_AUTO_UPDATE=0` or `./linuxplorer setup --auto-update off` turns it off); change it any time in Settings › About. Every hour (1–168 h) Linuxplorer fetches its own repository and, when there is a new version, installs the new version's modules first (`uv sync --frozen`), fast-forwards the code and restarts in place. It never touches a checkout with uncommitted changes, local commits that diverged, or a detached HEAD.
- **Unattended**: `LINUXPLORER_YES=1` (user `admin`, generated password printed once, first free port from 8003), `LINUXPLORER_SERVICE=1` (also install the systemd user service), `LINUXPLORER_DIR=/path`, `LINUXPLORER_NO_START=1`.
</details>

### Use it from other devices

Linuxplorer listens on `127.0.0.1` by default. To reach it from another computer or a phone, put it behind HTTPS: [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) or a Cloudflare Tunnel are the quickest; nginx and Caddy work too. Then open **Settings › Network**, add your domain to *Allowed domains* and turn on *HTTPS only*. The same page shows a ready nginx snippet.

On a phone, open the site and choose **Add to Home Screen**: it runs full screen with its own icon.

<table>
  <tr>
    <td align="center" width="25%"><img src="./docs/assets/screens/mobile-list.png" alt="File list on a phone" width="100%"><br><sub>Files</sub></td>
    <td align="center" width="25%"><img src="./docs/assets/screens/mobile-grid.png" alt="Photo grid on a phone" width="100%"><br><sub>Thumbnails</sub></td>
    <td align="center" width="25%"><img src="./docs/assets/screens/mobile-viewer.png" alt="Image viewer on a phone" width="100%"><br><sub>Viewer</sub></td>
    <td align="center" width="25%"><img src="./docs/assets/screens/mobile-security.png" alt="Security settings on a phone" width="100%"><br><sub>Sign-in &amp; security</sub></td>
  </tr>
</table>

## Features

### Files

| | |
|---|---|
| **Browse without reloads** | Folder tree, breadcrumbs you can type into, list and thumbnail grid, sorting, favorites, recent files. The address bar always holds a link back to the same place. |
| **Thumbnails** | Image folders show cached WebP thumbnails instead of downloading every original, so a folder with thousands of photos opens quickly. |
| **Viewer** | Images with slideshow, video and audio with seeking, PDF, and text with line numbers. |
| **Editor** | Edit text and code in place and save with `Ctrl+S`. A save is refused if the file changed on the server meanwhile, unless you choose to overwrite. |
| **File operations** | Upload (drag files or whole folders in), download (folders and multiple selections as a zip), rename, copy, cut, paste, drag to move, duplicate, compress, extract (zip / tar), SHA-256, folder size. |
| **Trash** | Deleted items go to a trash you can restore from; old entries are removed automatically after a period you choose. |
| **Search** | By name under the current folder or everywhere, ranked by relevance, time-boxed so a huge disk cannot stall it. |
| **Share links** | A download link to one file or one folder (packed as a zip) for people without an account. Always expiring, with an optional download limit and an optional access code sent separately. |

<table>
  <tr>
    <td align="center" width="50%"><img src="./docs/assets/screens/desktop-editor.png" alt="Text editor" width="100%"><br><sub>Edit code and text in place</sub></td>
    <td align="center" width="50%"><img src="./docs/assets/screens/desktop-viewer.png" alt="Image viewer" width="100%"><br><sub>Viewer with slideshow</sub></td>
  </tr>
  <tr>
    <td align="center" width="50%"><img src="./docs/assets/screens/desktop-menu.png" alt="Context menu" width="100%"><br><sub>Right-click for every action</sub></td>
    <td align="center" width="50%"><img src="./docs/assets/screens/desktop-shared-page.png" alt="The download page a visitor sees" width="100%"><br><sub>What a visitor sees behind a share link</sub></td>
  </tr>
</table>

### Sign-in

| | |
|---|---|
| **Passkeys** | Sign in with your device's fingerprint, face or PIN: no password, no code. A passkey on your phone can sign in another computer by scanning a QR code. Needs HTTPS (or `localhost`). |
| **Two-factor authentication** | Scan a QR code with an authenticator app. Ten one-time recovery codes for when the phone is not at hand. |
| **Signed-in devices** | See every session and sign any of them out, or all others at once. |
| **Activity log** | Sign-ins, failed attempts, security changes and share links, with address and device. |
| **Security review** | Settings shows what is still worth fixing: no second factor, plain HTTP on a network, missing allowed domain. |

<p align="center">
  <img src="./docs/assets/screens/desktop-settings-security.png" alt="Sign-in and security settings" width="80%">
</p>

### The rest

Works in any modern browser on desktop, tablet and phone · installable as an app · keyboard shortcuts · six themes in dark and light · English and Korean · display settings stored on the server, so every device looks the same.

## Settings

There is no `.env` to edit. **Settings** in the app covers everything and applies it at once (only the bind address and port need a restart, which the page can do for you).

| Section | What you can change |
|---|---|
| **Files** | Root folder, read-only mode, trash and its retention, thumbnails, extra names to hide |
| **Display** | Theme, light / dark, density, language, single-click open, hidden files |
| **Sign-in & security** | Password, two-factor, passkeys, devices, session lifetime, lock-out after failed sign-ins |
| **Network** | Who can connect, port, allowed domains, HTTPS only, restart |
| **Limits** | Upload size, editor size, time limit and concurrency of big jobs, extraction limits |
| **Sharing** | Share links on / off, default and maximum lifetime, require an access code, largest folder |
| **Activity** | The audit log |

Settings that change who can reach what (root folder, network, sign-in rules) ask for your password or a passkey again if you have not confirmed it in the last ten minutes.

Optional environment variables: `LINUXPLORER_STATE_DIR` (where the private state lives, default `.state/` next to the code), `LINUXPLORER_HOST` / `LINUXPLORER_PORT` (override the saved bind address for one run).

<details>
<summary>Upgrading from a version that used .env</summary>

On the first start, `ROOT_DIR`, `PORT`, `ALLOWED_HOSTS`, `COOKIE_SECURE` and the login (`ADMIN_USERNAME` / `ADMIN_PASSWORD`) are imported once: the password as a hash. After that `.env` is not read for settings any more. Delete the `ADMIN_PASSWORD` line; Settings reminds you while it is still there.
</details>

## Security

Linuxplorer can read and change every file under its root folder, so treat access to it like shell access.

- **Sign-in**: PBKDF2 password hash (600,000 rounds), TOTP that never accepts a code twice, recovery codes stored as hashes, passkeys with user verification required (only public keys are stored, challenges are single-use and server-side), lock-out per address and overall, the same answer for a wrong name and a wrong password.
- **Sessions**: a random ID in an `HttpOnly`, `SameSite=Strict` cookie (`__Host-` and `Secure` with *HTTPS only*); the server stores only its hash. Idle and absolute expiry, sign out everywhere, a password change signs other devices out.
- **Step-up**: security-relevant changes need the password or a passkey again within ten minutes, so an unlocked browser alone cannot open the server up.
- **Browser**: no external CDN, `script-src 'self'` with no inline script anywhere, same-origin `Origin` plus a CSRF token on every write, Host allow-list against DNS rebinding, no `/docs` or OpenAPI endpoints, HSTS over HTTPS.
- **Paths**: every path is resolved and checked against the root on each request. Links are followed only when their target stays inside the root. Keys and credentials (`.ssh`, `.env`, `.git`, `.aws`, `id_*`…), the app's own state and system folders are never listed, read or written.
- **Your files are shown, never run**: previews are served with a sandboxing Content-Security-Policy; scripts and stylesheets are sent as plain text; downloads as attachments.
- **Uploads and archives**: names are validated, sizes limited before the body is read, extraction refuses path traversal, links and oversized archives.
- **Share links**: 256-bit tokens stored as hashes, mandatory expiry (at most 7 days), optional download limit and access code with lock-out. One link serves one fixed file or one zip packed at sharing time; `.env`, private keys and `.git` are left out. Opening the link only shows a page, so link-preview bots neither get the file nor use up a download.
- **Responsiveness**: file work runs in bounded thread pools and big jobs in separate, time-limited processes, so one slow operation cannot freeze the app.
- **First run**: until an account exists, only the setup page answers, and it needs a code that is shown only on the server.

Found a problem? Please open a private security advisory on GitHub rather than a public issue.

## Requirements

- **Linux** (developed on Ubuntu) with `git` and `curl`. Python 3.14 is installed by uv. macOS should work but is not tested; on Windows use WSL.
- Optional: an HTTPS reverse proxy for access from other devices.

## Project structure

```
app/
  main.py, security.py, config.py, audit.py, pages.py, paths.py
  i18n/                 translation core and en.json
  routes/               auth, explorer (files), settings, share links
  services/             account and sessions, passkeys, path guard, jobs, thumbnails, shares
  templates/            the four pages: app shell, sign-in, setup, shared link
  static/               scripts, one stylesheet, icons, font (no build step)
tools/
  setup.py              terminal setup and recovery
install.sh              one-line installer
linuxplorer             launcher (up / down / status / logs / update / service …)
run.py                  server entry point
```

## Contributing

- **Translations**: Korean is the source language in the code; English lives in `app/i18n/en.json`.
- **Checks**: `uvx ruff format` and `uvx ruff check` for Python, `node --check` for scripts.
