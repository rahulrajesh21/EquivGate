# EquivGate Pilot on Windows, with WSL

EquivGate Pilot and the server run in Ubuntu inside Windows (WSL 2). Its windows open on the Windows desktop. The same steps work on a computer with Ubuntu 22.04 or newer. You need Windows 11, or Windows 10 with the newest WSL from the Microsoft Store.

Type everything below in the Ubuntu terminal, and keep all folders in Ubuntu's own home folder (`~`). Below `/mnt/c` everything is much slower.

## 1. Install once

```bash
sudo apt update
sudo apt install build-essential curl file git perl pkg-config python3-tk rsync sqlite3 xdg-utils \
  libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev
```

Then the three tools that have their own installers. Close the terminal afterwards and open a new one:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain none
```

```bash
nvm install 24
```

A browser inside Ubuntu is needed to sign in to an AI provider, and to compare pages of web apps. On a computer with an Intel or AMD chip:

```bash
curl -LO https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
sudo apt install ./google-chrome-stable_current_amd64.deb
```

## 2. Set up EquivGate

This also updates a folder `~/EquivGate` that you already have (then `git clone` first says that it exists), and keeps its `.env`:

```bash
git clone https://github.com/rahulrajesh21/EquivGate.git ~/EquivGate || git -C ~/EquivGate pull
cd ~/EquivGate
uv sync
[ -f .env ] || cp .env.example .env
grep -q '^JWT_VERIFICATION_KEY=.' .env || sed -i "s|^JWT_VERIFICATION_KEY=.*|JWT_VERIFICATION_KEY=$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))')|" .env
.venv/bin/python -m plugins.notion_workspace.fixtures.seed_data
```

## 3. Build EquivGate Pilot

River Pilot's source must be at the commit that EquivGate's part was tested with:

```bash
git clone https://github.com/riverai-org/river-pilot.git ~/river-pilot
git -C ~/river-pilot checkout 0ddf0a45cf84bc33a65c93eb3af2b9c015d90662
RIVER_PILOT_SRC=~/river-pilot sh ~/EquivGate/integrations/river-pilot/equivgate-pilot/build-app.sh
```

If something is missing, it says so at the start and names the packages. The result is the folder `integrations/river-pilot/equivgate-pilot/dist/equivgate-pilot-linux`.

**Memory and time.** Compiling one part of River Pilot takes about 5 GB of memory, so Ubuntu needs 8 GB. WSL gives it half of the computer's memory: on a computer with 16 GB, close other programs during the build; with less, raise `memory` in `.wslconfig` ([Microsoft's page](https://learn.microsoft.com/windows/wsl/wsl-config)). The first build can take half an hour or more, and all folders together need about 15 GB. If it ends with "Killed", put `CARGO_BUILD_JOBS=1` before the command. After the build, `~/river-pilot` is only needed to build again.

Install the `/migrate` skill once:

```bash
mkdir -p ~/.agents/skills
cp -R ~/EquivGate/integrations/river-pilot/migrate ~/.agents/skills/
```

## 4. Start it, each time

The server, in one terminal that stays open:

```bash
cd ~/EquivGate && .venv/bin/python app.py
```

The app, in a second one:

```bash
~/EquivGate/integrations/river-pilot/equivgate-pilot/dist/equivgate-pilot-linux/equivgate-pilot
```

If its window stays empty or does not appear, start it with `WEBKIT_DISABLE_DMABUF_RENDERER=1` before the command, and if that is not enough, with `WEBKIT_DISABLE_COMPOSITING_MODE=1` too.

From here on it works as in [With River Pilot](../README.md#with-river-pilot).

**Tested so far** in Ubuntu 24.04 in Docker, on an ARM processor: the build, the tests, a check from the command line, the server, approving a rule in its window, and opening the app. Not tested yet: WSL itself, an Intel or AMD processor, and a team of agents with a real AI provider on Linux.

## What is different from a Mac

| | On a Mac | On Linux and in WSL |
|---|---|---|
| Files and network of the code that is checked | Blocked by the system | **Not blocked.** Check only code you trust, or use the Docker sandbox (`EQUIVGATE_SANDBOX=docker`) |
| The window that approves a rule | Another program can press its button only with a permission you gave | Any program that runs as you can press it, agents included |
| Keys of AI providers | In the keychain | In a file that only your user can read |
| The server | Can start at login | Started by hand |

WSL also lets programs in Ubuntu open the files of Windows below `/mnt/c`, so the agents can too.
