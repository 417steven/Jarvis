# JARVIS setup guide

How to bring JARVIS up from scratch on a new machine. For what it does, see [README.md](README.md) (Traditional Chinese).

Only two things are mandatory: a Claude login and `UI_TOKEN`. Every other integration is optional and stays off until you fill in its settings.

- [1. Requirements](#1-requirements)
- [2. Install](#2-install)
- [3. Sign in to Claude](#3-sign-in-to-claude)
- [4. Configure `.env`](#4-configure-env)
- [5. Start it and open the web UI](#5-start-it-and-open-the-web-ui)
- [6. Keep it running](#6-keep-it-running)
- [7. Optional integrations](#7-optional-integrations)
- [8. Hosts and network](#8-hosts-and-network)
- [9. Windows apps](#9-windows-apps)
- [10. Secrets and personal data](#10-secrets-and-personal-data)
- [11. Update, back up, troubleshoot](#11-update-back-up-troubleshoot)

## 1. Requirements

| | Needed for |
|---|---|
| Linux or WSL2 (x86_64) | Everything. The server uses Linux-only calls, so it does not run natively on Windows or macOS |
| Python 3.11+ with `venv` | Everything |
| [Claude Code CLI](https://claude.com/claude-code), signed in | The brain (Claude Agent SDK), and working with Claude sessions |
| `ffmpeg` | Voice input and song recognition |
| `tmux` | `scripts/start.sh` and the remote-work tools |
| `git`, `curl`, `bzip2`, `openssl` | Install, model download, HTTPS certificate for the phone page |
| About 1.5 GB of disk for voice models, plus the Python packages | Local speech |
| NVIDIA GPU (optional) | The Whisper engine and the GPU panel. Speech works on CPU without it |

Debian / Ubuntu:

```bash
sudo apt update
sudo apt install -y python3-venv git curl bzip2 openssl ffmpeg tmux
```

On WSL2, turn on systemd if you want the service in section 6. Put this in `/etc/wsl.conf`, then run `wsl --shutdown` from Windows:

```ini
[boot]
systemd=true
```

## 2. Install

```bash
git clone https://github.com/417steven/jarvis.git && cd jarvis
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
./scripts/download_voice_models.sh   # speech models, about 1.5 GB, into models/
playwright install chromium          # optional: background browser used by browse_page
```

If Chromium complains about missing system libraries, run `sudo .venv/bin/playwright install-deps chromium`.

`scripts/run_forever.sh` looks for `.venv-<hostname>` first, then `.venv`. Use the first form if several machines share one checkout.

Without the voice models the text interface still works.

## 3. Sign in to Claude

JARVIS uses the Claude login on the machine it runs on. The simplest way:

```bash
claude        # then type /login and finish in the browser
```

On an unattended machine you can set `ANTHROPIC_API_KEY` in `.env` instead. That is billed per use.

**Recommended: give JARVIS its own login folder.** The usage ring in the UI reads `data/claude-config/`, so it only works with this layout. Add the folder to `.env` with an absolute path, then sign in once with the same setting:

```bash
# .env
CLAUDE_CONFIG_DIR=/absolute/path/to/jarvis/data/claude-config
```

```bash
CLAUDE_CONFIG_DIR="$PWD/data/claude-config" claude     # then /login
```

## 4. Configure `.env`

```bash
cp .env.example .env && chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(24))"   # paste the result as UI_TOKEN
```

`.env.example` explains the common settings. `jarvis/config.py` is the complete list, with defaults.

Some secrets can be entered without echoing them or leaving them in shell history:

```bash
bash scripts/set_secret.sh GEMINI_API_KEY
```

The script accepts `ANTHROPIC_API_KEY`, `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`, `GOOGLE_MAPS_API_KEY`, `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `GITHUB_TOKEN`, `JARVIS_EMAIL_PASSWORD`, `NTU_MAIL_USER`, `NTU_MAIL_PASSWORD`, `HEALTH_MAIL_KEY`, `DISCORD_WEBHOOK_URL` and `RETELL_API_KEY`. Edit `.env` by hand for the others, such as `SIP_PASS`, `TAVILY_API_KEY` and `LITELLM_API_KEY`.

### Core settings

| Variable | Secret | Meaning |
|---|---|---|
| `UI_TOKEN` | yes | **Required.** Password for the web UI. The UI is disabled while it is empty |
| `ANTHROPIC_API_KEY` | yes | Alternative to a Claude login |
| `CLAUDE_CONFIG_DIR` | | Folder with JARVIS's own Claude login (section 3) |
| `CLAUDE_MODEL` | | Main model in automatic mode. Short questions go to Haiku |
| `TIMEZONE` | | Default `Asia/Taipei` |
| `SERVER_HOST`, `SERVER_PORT` | | Default `127.0.0.1:8787` |
| `UI_BIND`, `NETBIRD_IFACE` | | Also listen on a private-network address (section 8) |
| `DATA_DIR` | | Where personal data lives. Default `data/` |
| `WEATHER_HOME`, `MAPS_HOME` | | Your default area and starting point |

## 5. Start it and open the web UI

```bash
source .venv/bin/activate
python -m jarvis.main
```

Check it from another terminal:

```bash
curl -s http://127.0.0.1:8787/health
```

Then open these in Chrome or Edge:

| Page | Address |
|---|---|
| Desktop UI, first visit | `http://127.0.0.1:8787/ui?token=<UI_TOKEN>` (sets a cookie; afterwards `/ui` is enough) |
| Demo mode with fake data | `http://127.0.0.1:8787/ui?demo`, after you have opened the page above once |
| Phone UI | `http://127.0.0.1:8787/m` |

Allow the microphone, then say "Jarvis", hold the ring, or type. `/skills` lists the skills, and `/model` shows or changes the brain.

Browsers allow the microphone only on `localhost` or HTTPS. See section 8 for using it from another device.

## 6. Keep it running

`scripts/run_forever.sh` restarts JARVIS five seconds after a crash. Use **one** of these, not both.

**tmux (no setup):**

```bash
./scripts/start.sh                 # starts the tmux session "jarvis-bot"
tmux attach -t jarvis-bot          # look at it; detach with Ctrl+B, D
```

**systemd user service (starts at boot):** create `~/.config/systemd/user/jarvis.service` and adjust the path if the checkout is not in `~/jarvis`:

```ini
[Unit]
Description=JARVIS
After=network-online.target

[Service]
WorkingDirectory=%h/jarvis
ExecStart=/bin/bash %h/jarvis/scripts/run_forever.sh
Restart=always
RestartSec=5
KillMode=control-group
TimeoutStopSec=20
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=LANG=C.UTF-8

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now jarvis
sudo loginctl enable-linger "$USER"     # keep it running when you are logged out
systemctl --user restart jarvis         # after changing .env or any .py file
```

`PATH` must include the folder that holds `claude`. On WSL, also add `/usr/lib/wsl/lib` for `nvidia-smi`, and `/mnt/c/Windows/System32` if JARVIS should reach the Windows side.

Logs are in `data/logs/jarvis-<hostname>.log`.

**Standby machine:** two machines can share one `DATA_DIR`, for example on a NAS. The second one waits and takes over when the first stops.

## 7. Optional integrations

Restart JARVIS after changing `.env`.

| Feature | Variables | Extra step |
|---|---|---|
| Google Calendar, Gmail | `GOOGLE_CLIENT_SECRET_FILE`, `GOOGLE_TOKEN_FILE`, `CALENDAR_ID` | See below |
| Rebekah, the second assistant | `GEMINI_API_KEY` | |
| Telegram bot | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID` | Token from @BotFather, your numeric ID from @userinfobot |
| Spotify (Premium) | `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `SPOTIFY_REDIRECT_URI` | Register the redirect URI in the Spotify dashboard, then run `python scripts/spotify_login.py` |
| Phone calls (free SIP) | `SIP_USER`, `SIP_PASS`, `SIP_OWNER`, `SIP_DOMAIN` | See below |
| Travel time, leave-now alerts | `GOOGLE_MAPS_API_KEY`, `MAPS_HOME`, `MAPS_DEFAULT_MODE` | |
| More web search | `TAVILY_API_KEY`, or `GOOGLE_CSE_KEY` with `GOOGLE_CSE_CX` | Built-in search works without them |
| Extra brain through a LiteLLM gateway | `LITELLM_BASE_URL`, `LITELLM_API_KEY`, `LITELLM_MODEL` | See below |
| JARVIS's own mailbox | `JARVIS_EMAIL`, `JARVIS_EMAIL_PASSWORD`, `JARVIS_SMTP_HOST`, `JARVIS_IMAP_HOST` | |
| GitHub | `GITHUB_TOKEN`, `GITHUB_USER` | Use a fine-grained token with the least access you need |
| Discord notifications | `DISCORD_WEBHOOK_URL` | |
| NTU mail, NTU COOL | `NTU_MAIL_USER`, `NTU_MAIL_PASSWORD`; for NTU COOL run `bash scripts/set_secret.sh NTU_COOL_LOGIN` (stored in `data/`, not `.env`) | Only useful at National Taiwan University |
| Speech engine | `STT_ENGINE`, `WHISPER_MODEL`, `WHISPER_DEVICE` | Can also be switched in the UI |

### Google Calendar and Gmail

1. In the Google Cloud Console, create a project and enable the **Google Calendar API** and the **Gmail API**.
2. Set up the OAuth consent screen and add your own account as a test user.
3. Create an OAuth client of type **Desktop app** and save the downloaded file as `data/client_secret.json`.
4. Run `python scripts/google_login.py`, open the link it prints and approve.

If the server has no browser, keep `ssh -N -L 8790:localhost:8790 user@server` open on your own computer during step 4.

### Phone calls

JARVIS calls the Linphone app on your phone through free SIP accounts, one for JARVIS (`SIP_USER`) and one for you (`SIP_OWNER`).

It runs `baresip` from `~/.local/baresip/root/usr/bin/baresip`, **not** from `PATH`. With root access, install the package and link it there:

```bash
sudo apt install -y baresip-core
mkdir -p ~/.local/baresip/root && ln -s /usr ~/.local/baresip/root/usr
```

Without root access, unpack the packages into that folder:

```bash
mkdir -p ~/.local/baresip/{debs,root} && cd ~/.local/baresip/debs
apt-get download baresip-core libre1 librem1
for d in *.deb; do dpkg -x "$d" ../root; done
LD_LIBRARY_PATH=../root/usr/lib/x86_64-linux-gnu ldd ../root/usr/bin/baresip ../root/usr/lib/baresip/modules/{opus,g722,aufile,srtp}.so | grep "not found"
```

Download and unpack any library the last command lists. Package names vary between releases.

In Linphone, sign in as `SIP_OWNER` and set media encryption to SRTP. If your client cannot do that, change `SIP_SRTP`.

### LiteLLM gateway

When the URL and key are both set, a `QWEN` entry appears in the model menu, and `/model qwen` selects it. Automatic mode never picks it. The gateway must offer the Anthropic-style `/v1/messages` endpoint and a model that supports tool calls. `LITELLM_MODEL` defaults to `qwen4`.

Everything JARVIS reads while this brain is active, including mail and calendar entries, is sent to that gateway. PDFs, phone calls and gateway outages fall back to Claude.

### Stock forecast

Uses a separate environment, because it needs PyTorch. The model downloads itself on first use.

```bash
python3 -m venv .venv-chronos && .venv-chronos/bin/pip install chronos-forecasting
```

## 8. Hosts and network

### Remote machines

JARVIS can list and drive tmux, Claude Code sessions and GPUs on other hosts over SSH.

1. Add each host to `~/.ssh/config` and set up key login. `ssh <name> true` must work without a prompt.
2. Set the hosts in `.env`:

| Variable | Example | Meaning |
|---|---|---|
| `SESSION_HOSTS` | `local,server1,server2` | Hosts to watch. `local` is the JARVIS machine |
| `SHARED_HOME_HOSTS` | `server1,server2` | Which of them share one home folder (NAS). Uploads are stored once, tokens are counted once |
| `GPU_HOSTS` | `local,server1` | Hosts in the GPU panel. `Label=host` sets a display name |
| `DISK_HOSTS` | `NUC=nuc` | Hosts shown only with online status and free disk space |
| `WINDOWS_HOSTS` | `mypc` | Which of them run Windows |
| `WINDOWS_LOCAL` | `mypc` | The Windows side of the WSL machine JARVIS runs on |
| `LOG_DIRS` | `/home/` | Only logs under these paths can be read |

To work with Claude sessions on a Linux host, install Claude Code there at `~/.local/bin/claude`, which is where the native installer puts it.

### Opening the UI from another computer

The server listens on `127.0.0.1` only. Anyone with the token can control JARVIS, so do not expose the port to the internet.

- **SSH tunnel (simplest, and the microphone works):** run `ssh -N -L 8787:127.0.0.1:8787 user@server`, then open `http://127.0.0.1:8787/ui?token=<UI_TOKEN>`.
- **Private network (NetBird, Tailscale):** set `UI_BIND=netbird` to listen on the `NETBIRD_IFACE` interface, or set `UI_BIND` to the machine's private IP. The log prints the address. The connection is plain HTTP inside the private network, so an ordinary browser blocks the microphone there.

### Phone

Open `/m` at an address the phone can reach and enter either `UI_TOKEN` or a one-time code. Typing `/app` in the UI or Telegram gives you a code once a phone address is set up.

The microphone needs HTTPS. With Tailscale, `tailscale serve --bg 8787` gives you an HTTPS address with a valid certificate. Put that address, ending in `/m`, in `MOBILE_URL`. `MOBILE_HTTPS_PORT` is for the other route, relaying through a computer that runs JARVIS Desktop.

## 9. Windows apps

Everything is in `desktop/`. Details are in [desktop/README.md](desktop/README.md) (Traditional Chinese).

- **JARVIS Desktop** (`jarvis_desktop.py`): the UI in its own window, with global push-to-talk (Alt+J, Alt+K), hand gestures and full screen (F11). Run `pip install pywebview` and then `pythonw jarvis_desktop.py`, or build an `.exe` with `build_windows.bat`. The first start asks for the server address and `UI_TOKEN`.
- **Control this PC** (part of JARVIS Desktop since 1.5.0, formerly JARVIS Control): lets JARVIS use the browser, mouse and keyboard of that PC. Run `install_home_helper.bat` once for the packages. It needs Tailscale. Start it once from the gear menu, add the JARVIS machine's IP to `allow` in `%APPDATA%\JarvisDesktop\helper.json`, then reopen JARVIS Desktop. It is off every time JARVIS Desktop starts.

## 10. Secrets and personal data

Never commit these. `.gitignore` already excludes them:

- `.env`
- everything in `data/` except `data/README.md` and `data/skills/`: memory, conversations, OAuth tokens, recordings, logs, certificates
- `models/`, `bin/` and virtual environments

`data/skills/` **is** version-controlled. JARVIS can write skills itself, so read them for personal details before you push.

Before each push:

```bash
git status --short
git diff --cached --stat
git check-ignore .env data/client_secret.json data/google_token.json   # must print all three
```

If a secret does get pushed, revoke it at the provider first. Removing it from git is not enough.

## 11. Update, back up, troubleshoot

**Update:** run `./scripts/update.sh`. It pulls the latest version, installs new packages and restarts JARVIS. `--check` only looks. The same from the UI or Telegram: `/update`, then `/update now`.

- `.env`, `data/` and `models/` are not touched. Files you changed are backed up to `data/update-backup-*/` and merged where possible; your edited skills are kept as they are. If the new version does not compile, everything is put back.
- Upgrading from 1.0, which does not have the script yet: `git pull`, `pip install -r requirements.txt`, then restart.
- Not a git clone: download `JARVIS-update-*.tar.gz` from Releases, unpack it, and run `bash <unpacked folder>/scripts/update.sh <your jarvis folder>`.
- Windows desktop app: download `JARVIS-desktop-update.zip` from Releases on that PC, unpack it, and run `update_desktop.bat`.
- Files under `jarvis/ui/` need only a page refresh.

**Back up or move:** copy `.env` and `data/`. Together they are the whole state. Stop JARVIS first.

| Symptom | Check |
|---|---|
| `/ui` returns 404 | You are not signed in: open it once with `?token=…` (the cookie lasts 30 days). It is also 404 when `UI_TOKEN` is empty or wrong |
| It exits with code 75 | Another copy already uses the same `DATA_DIR` |
| No answer, or a login error | Run `claude` as the same user, with the same `CLAUDE_CONFIG_DIR` |
| Runs by hand but not as a service | The service's `PATH` lacks the folder that holds `claude` |
| No microphone | Use `localhost` or HTTPS, and check the browser's site permission |
| No voice | Run `scripts/download_voice_models.sh`, and check that `ffmpeg` is installed |
| Calls do not work | Look at `data/sipcall/baresip.log`, and check the `baresip` path in section 7 |
| Google features stop after a week | The OAuth app is still in "Testing", where logins expire after 7 days. Publish it, then run the login script again |
| A host is missing or offline | `ssh <name> true` must work without a prompt |
