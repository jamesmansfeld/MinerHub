# MinerHub

MinerHub is a standalone desktop application for managing GPU mining on Linux and Windows. It provides a PySide6 GUI plus a command-line interface for starting, stopping and switching mining workloads while keeping one coin on the GPU at a time.

The application is licensed under the **GNU General Public License v3.0 or later** (`GPL-3.0-or-later`). See [LICENSE](LICENSE).

Source: <https://github.com/jamesmansfeld/MinerHub>

## Table of contents

- [Safety and custody model](#safety-and-custody-model)
- [Features](#features)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Automatic updates](#automatic-updates)
- [Command-line interface](#command-line-interface)
- [Configuration](#configuration)
- [How MinerHub works](#how-minerhub-works)
- [Custody vault and in-app sending](#custody-vault-and-in-app-sending)
- [GUI page reference](#gui-page-reference)
- [Repository layout](#repository-layout)
- [Development and testing](#development-and-testing)
- [Known limitations](#known-limitations)
- [License](#license)

## Safety and custody model

MinerHub has two deliberately separate modes of handling wallet data:

1. **Watch-only mode (default).** The Dashboard, Coins, Pools, Portfolio and Wallet settings pages only require a public receiving address. MinerHub validates obvious mistakes (it rejects seed-phrase-shaped input, 64-character private-key-shaped input and Dendra addresses with the wrong prefix) and reads public balances from explorers, but it does not create wallets or generate keys.

2. **Custody vault mode (opt-in).** The **Vault** page can store a 12-, 15- or 24-word recovery phrase for an active wallet in an encrypted, administrator-protected vault. The Vault and Send pages use that phrase inside a privileged helper process to sign transactions for Ethereum Classic (ETC) and Dendra (DNDR). The Vault page never unlocks automatically; it must be unlocked with the vault password and administrator authorisation.

MinerHub runs only official external miners and wallet tools. It does not contain mining/hashing implementations, does not export private keys, and does not ask for a seed phrase on any page except the explicitly labelled Vault secret form.

## Features

- **Dashboard** with active coin, start/stop controls, accurate PID, uptime, "Mined this session" count, copyable miner ID for coins that expose one, live miner log (including Dendra connection and usage streams), wallet balance/worth, GPU utilisation, VRAM, temperature, fan speed, power, cumulative energy and thermal-throttle status.
- **Coins** page to add, edit, enable/disable and operate configured coins.
- **Pools** page for choosing mining pools and estimating net returns.
- **Portfolio** page showing public addresses, on-chain balances, AUD prices and total portfolio value.
- **Wallet settings** page for saving one public receiving address per coin, with links to official wallet creation tools.
- **Custody Vault** page with encrypted storage for wallet recovery phrases and administrator-only helper access.
- **Send** page for signed ETC and DNDR transactions from vault-stored recovery phrases.
- **Dry-run mode**, enabled by default in fresh configurations, which shows the commands that would run without starting or stopping any process.
- **Single-GPU lock**: MinerHub checks the live state of configured runners and refuses to start another coin while one is running; `switch` stops and confirms the previous coin before starting the next.
- **Thermal protection**: pauses/resumes the active miner process above 70 °C and below 60 °C, and releases the pause when GPU monitoring fails or the coin is stopped.
- **Automatic updates** for packaged builds: detects newer EXE/ZIP or AppImage assets in GitHub Releases, downloads them with checksum verification, and installs automatically.
- **Windows and Linux launchers**, platform-specific autostart, and PyInstaller/AppImage packaging.

## Requirements

### Runtime

- Python 3.11 or newer to run from source.
- PySide6, PyYAML, nvidia-ml-py, psutil, pyqtgraph, cryptography, eth-account, eth-keys, eth-utils and rlp (declared in `pyproject.toml`).
- NVIDIA GPU and NVML (`pynvml`) for GPU monitoring. `nvidia-smi` is used for the power-sampling energy estimate.
- **SRBMiner-Multi** for the `srbminer` runner. It is not bundled in the repository; MinerHub installs the official build automatically on the first live start of an SRBMiner coin on both Windows and Linux (see [Automatic dependency installation](#automatic-dependency-installation)).
- **Dendra official kit** (`dendra-network`, including `deploy/mainnet-miner/install.sh`), Docker and Docker Compose for the `dendra` runner. The Dendra runner uses `bash`; on Windows the prerequisite installers and kit clone are bootstrapped automatically (Docker Desktop/WSL 2 must be running), and on Linux missing git/curl/ssh-keygen/bash/Docker/Compose packages and a missing kit clone are installed automatically when possible.
- Administrator access for Vault operations:
  - Linux: `pkexec` (preferred) or `sudo`.
  - Windows: the application must be running as Administrator.

### Packaging and development

- Python 3.11, 3.12 or 3.13 for the Windows build script.
- Python 3.11+ for the Linux build (the current Linux build used Python 3.12 with PySide6 6.9.3).
- PyInstaller (included in the `dev` extra).
- `appimagetool` for AppImage creation.

PySide6 is pinned to `>=6.8,<6.10` on Python below 3.14 because PySide6 6.10+ Windows wheels currently fail to import `QtCore` due to a missing `icuuc.dll`. Python 3.14 uses PySide6 6.10+ on Linux, where that Windows issue does not apply; the Windows build script therefore requires Python 3.11–3.13.

## Quick start

### Run from source

```bash
cd MinerHub
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv-win\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m minerhub                 # GUI
```

The installed console commands are:

```bash
minerhub-gui                       # GUI
minerhub                           # CLI
```

You can also start the GUI with `python -m minerhub.gui.app`.

### Linux AppImage

The Linux AppImage is a single executable file:

```bash
chmod +x MinerHub-1.1.3-x86_64.AppImage
./MinerHub-1.1.3-x86_64.AppImage
```

It bundles the logo as the application icon and desktop entry metadata. The AppImage built for this release was built on Ubuntu 24.04 (glibc 2.39); rebuild it on an older base distribution if you need to support older glibc systems.

The AppImage does not contain a miner binary. Configure SRBMiner-Multi and/or the Dendra kit in **Settings** after launching it.

To run it from a terminal as `minerhub`, put it on `PATH` (for example `ln -sf "$PWD/MinerHub-1.1.3-x86_64.AppImage" ~/.local/bin/minerhub`); every AppImage version reads the same canonical `~/.config/minerhub` data directory described in [Configuration directory](#configuration-directory).

### Windows

Windows releases ship a single standalone executable, not a zip:

```text
windows\MinerHub.exe
```

Run it directly. Version 1.1.3 contains the Windows standalone EXE hotfixes and background auto-update support. The EXE uses the Windows GUI subsystem, sets an explicit AppUserModelID, and launches every background probe/helper process (`docker compose`, `nvidia-smi`, `icacls`, the PowerShell updater) with `CREATE_NO_WINDOW` plus a hidden `STARTUPINFO`, so no console/terminal window flashes during periodic polling. For Vault and Send operations, right-click `MinerHub.exe` and choose **Run as administrator**. A non-elevated process reports that administrator access is unavailable and asks for a restart as Administrator. Vault operations in the standalone build invoke the same executable with `--vault-helper` and communicate through private temporary request/response files, so no separate helper executable or `_internal` folder is required.

To rebuild the Windows executable on Windows (PowerShell, from the repository root):

```powershell
powershell -ExecutionPolicy Bypass -File .\windows\build.ps1
```

The script creates `.venv-win`, installs the project and dev dependencies, and runs PyInstaller with `windows\MinerHubOneFile.spec`. Output is:

```text
windows\MinerHub.exe
```

The onefile spec embeds `windows\minerhub.ico` (generated from `assets\minerhub-icon.png`) as the executable icon, `windows\version_info.txt` as the PE version resource, `windows\MinerHub.manifest` as the application manifest (asInvoker, Windows 7-11 compatibility, PerMonitorV2 DPI awareness, long paths, UTF-8 code page) and bundles `assets/`, including the runtime PNG/SVG icon, header logo, and the same Arimo/DejaVu fonts used by the Linux build. At startup `apply_theme()` forces Qt's Fusion style, registers the bundled fonts and sets the application font stack to Arimo with DejaVu Sans fallback, and the log views use bundled DejaVu Sans Mono. This keeps Windows layout, typography and the em dash/bullet/star symbols aligned with the Linux version and avoids missing-glyph boxes. The onedir `windows\MinerHub.spec` remains available for Linux/AppImage builds and legacy package documentation.

### Build an AppImage

The Linux package can be rebuilt with PyInstaller and `appimagetool`:

```bash
python -m PyInstaller --noconfirm --clean \
  --distpath dist/_appimage/pyinstaller \
  --workpath build/appimage \
  windows/MinerHub.spec
```

Then create an AppDir with this layout:

```text
MinerHub.AppDir/
  AppRun                              # exec "$HERE/usr/bin/MinerHub" "$@"
  minerhub.desktop                    # Exec=MinerHub, Icon=minerhub
  minerhub.png                        # 512x512 icon from assets/minerhub-icon.png
  usr/bin/MinerHub
  usr/bin/_internal/
  usr/share/applications/minerhub.desktop
  usr/share/icons/hicolor/512x512/apps/minerhub.png
```

Package it with:

```bash
ARCH=x86_64 appimagetool --no-appstream MinerHub.AppDir MinerHub-1.1.3-x86_64.AppImage
```

## Automatic dependency installation

When a coin is started in **live** mode and its required miner/tooling is missing, `MiningManager` runs `minerhub/dependencies.py` before invoking the runner on both Windows and Linux. Dry-run mode does not install anything. Progress and errors are appended to the coin's log as `[minerhub] ...` lines and failures are shown in the normal action result. When the binary/kit already exists, the checks return immediately and no network access is performed.

### Windows

- **SRBMiner coins** (Pearl, Xelis, Zano, Ergo, Quai, Neurai, Ravencoin, Ethereum Classic, Quantus):
  - If the configured `miner_paths.srbminer` binary does not exist, MinerHub appends `.exe` when needed and downloads the latest official `doktor83/SRBMiner-Multi` Windows x64 ZIP from GitHub Releases.
  - The download is checked against the GitHub asset size and SHA-256 digest before extraction. The official pinned fallback `SRBMiner-Multi-4-0-0-win64.zip` is used if the release API is unavailable.
  - The archive is extracted into a private temporary directory, `SRBMiner-MULTI.exe` is copied to the configured binary path, and companion files (`WinRing0x64.sys`, `Help/`, `ReadMe.txt`) are installed alongside it in the same directory.
  - If `vcruntime140.dll` is missing from `%SystemRoot%\System32`, winget installs `Microsoft.VCRedist.2015+.x64` first. If winget is unavailable or the install cannot complete, the Start action fails with an explanatory message.
  - The default fresh Windows path is `~/miners/SRBMiner-MULTI.exe`. Subsequent starts skip the download because the binary exists.
- **Dendra coins**:
  - If the configured kit directory/install script is missing, MinerHub installs Git for Windows with winget when `git` is unavailable, then clones `https://github.com/DendraNetwork/dendra-network.git` into the configured `dendra_kit` directory.
  - If Docker is unavailable, winget installs `Docker.DockerDesktop`. If the Docker engine is not running, MinerHub attempts to start Docker Desktop and waits up to 90 seconds for `docker version` to succeed; if it still is not ready, Start fails with instructions to finish WSL 2/Docker Desktop setup and retry.
  - Bash for the Dendra installer is resolved from `PATH` or the Git for Windows installation (`C:\Program Files\Git\bin\bash.exe` etc.) and used for the Dendra install command.
- **Permissions:** winget installers may require elevation/UAC and a restart (especially Docker Desktop/WSL 2). MinerHub runs these helpers with no console window; a failed or cancelled UAC prompt is reported as a dependency error rather than hanging silently.

### Linux

- **SRBMiner coins:** if the configured `miner_paths.srbminer` binary is missing, MinerHub downloads the latest official `doktor83/SRBMiner-Multi` Linux x64 `.tar.gz`, verifies its GitHub size/SHA-256 digest, safely extracts it (rejecting absolute/traversal paths and non-regular entries), copies `SRBMiner-MULTI` plus companion files into the binary's directory, and marks the binary executable (`0755`). The pinned `SRBMiner-Multi-4-0-0-Linux.tar.gz` is used as an offline fallback if the release API fails.
- **Dendra coins:** if the kit directory/install script is missing, MinerHub ensures `git`, `curl`, `ssh-keygen` and `bash` are available (installing missing packages with `apt-get`, `dnf` or `pacman` through root, `pkexec` or passwordless `sudo`), clones `https://github.com/DendraNetwork/dendra-network.git` into `dendra_kit`, then verifies Docker and Docker Compose v2. Missing `docker.io`/`docker-compose-v2` (or distro equivalents) are installed with the detected package manager and `systemctl enable --now docker` is attempted when the daemon is not running. If elevation cannot be obtained non-interactively or the daemon still is not running, Start fails with a clear message instead of hanging.
- Existing kits with `install.sh` already present skip the clone path; Dendra then reports its normal first-time `sudo`/terminal guidance if required.

## Automatic updates

Packaged builds check for newer releases from the public GitHub Releases API (`jamesmansfeld/MinerHub/releases`). The check runs automatically about two seconds after startup and then every six hours. A clickable update control is always shown in the application header; in a source checkout it performs the same check on demand, while packaged builds also download, install, verify, restart, and resume automatically in the background.

### Separate Windows and Linux releases

Windows and Linux artifacts are published as separate GitHub Releases:

- **Windows release:** tag `v<version>-windows` (for example `v1.1.3-windows`) with a single standalone `MinerHub.exe` asset.
- **Linux release:** tag `v<version>-linux` (for example `v1.1.3-linux`) with a single `MinerHub-<version>-x86_64.AppImage` asset.

The updater reads `/repos/jamesmansfeld/MinerHub/releases?per_page=100`, ignores drafts and prereleases, and only considers releases whose tag has the platform suffix for the current operating system. It ignores generic/mixed `v1.2.0` releases, ignores Linux releases while running on Windows, ignores Windows releases while running on Linux, ignores zips entirely, and requires an `.AppImage` asset in the selected Linux release or an `.exe` asset in the selected Windows release. If no matching platform release with the right asset exists, the result is **no update available** (no misleading update prompt).

### Background update, restart and session resume

The update flow (`minerhub/updater.py`) is:

1. Fetch the release list and choose the highest-version published platform release matching the running OS; compare its semantic version with `minerhub.__version__`.
2. Choose the platform asset from that release: `.AppImage` only on Linux (preferring `x86_64`/`amd64` and matching ARM assets) and `.exe` only on Windows.
3. Download in the background to a temporary file while streaming and computing SHA-256. GitHub asset size and `sha256:` digest are verified when provided; mismatches remove the file and fail the update.
4. Install automatically in the background:
   - **Linux AppImage:** downloads beside the running AppImage, verifies it, marks it executable (`0755`), atomically replaces the AppImage via `os.replace`, then relaunches the new AppImage with the original command-line arguments (for example `--config-dir`) and exits the old process.
   - **Windows EXE:** stages the new EXE under `%LOCALAPPDATA%\MinerHub\updates\<version>`, writes `relaunch_args.json` with the current arguments, and starts a hidden PowerShell helper that waits for the current process to exit, replaces the running EXE, and starts it again with the saved arguments. A legacy onedir installation rejects a raw EXE because its `_internal` files would not be updated.
5. Restart and resume active sessions: the old GUI closes without stopping SRBMiner processes or Dendra containers, writes/flushes state and energy, and releases thermal suspension. The new process starts automatically, detects the still-running miner from `state.json`/PID/container state, reattaches PID and uptime, restarts the Dendra log follower if needed, reapplies thermal monitoring and continues from the same Mined this session baseline. No mining process is killed by the GUI restart.
6. Header status: `Checking…`, `Up to date`, `Downloading vX.Y.Z…`, `Update vX.Y.Z available` (source mode or no install support), `Restart to update vX.Y.Z` if automatic restart is disabled or fails, and descriptive tooltips for offline/rate-limit/checksum/non-writable-folder errors. Automatic background failures are silent apart from the tooltip; manual checks show a warning dialog.

The Windows helper lives under `%LOCALAPPDATA%\MinerHub\updates\<version>\apply_update.ps1`, reads `relaunch_args.json`, and logs to `update.log` beside it. After a successful background update it relaunches MinerHub automatically.

Release requirements for automatic updates:

- Use source versions in tags: `v<version>-windows` for the Windows release and `v<version>-linux` for the Linux release. The version must be newer than the installed package version.
- Upload assets to published (non-draft, non-prerelease) GitHub Releases.
- Put `.exe` assets only in the `-windows` release and `.AppImage` assets only in the `-linux` release. Generic tags and zip files are ignored.
- Let GitHub compute asset SHA-256 digests; the updater verifies them when present.

## Command-line interface

The CLI and GUI share the same configuration, state files and process manager. Commands that change state accept `--dry-run` or `--live` to override `settings.yaml`.

```bash
minerhub --config-dir ./config status
minerhub status --json
minerhub coins
minerhub coins --json
minerhub start pearl
minerhub start pearl --dry-run
minerhub stop pearl
minerhub switch ethereum-classic
```

- `status` prints the active coin and every configured coin with running/stopped/unknown state, PID, uptime, `miner_id` when the runner exposes one (Dendra's `blocks.identity.id`) and any status-probe error.
- `coins` lists configured coins, runner, enabled state and whether a public wallet address is set.
- `start`, `stop` and `switch` print planned/executed commands and messages. Exit code `0` means the action succeeded, `1` means the action failed, and `2` is a configuration or state error.
- `--config-dir` must appear before the subcommand.

## Configuration

### Configuration directory

Resolution order:

1. `--config-dir` CLI argument or `MINERHUB_CONFIG_DIR` environment variable.
2. When running from source, `./config` if it exists, otherwise `<repository>/config`.
3. When running as a frozen/packaged application, all packaged versions (including every AppImage) read and write the same canonical per-user directory:
   - Linux: `~/.config/minerhub` with state in `~/.config/minerhub/state`
   - Windows: `%APPDATA%\MinerHub` with state in `%APPDATA%\MinerHub\state`

Fresh configurations include `state_dir: state`, so config (`settings.yaml`, `coins/`) and runtime data (`state/`: state.json, logs, energy.json, session_mined.json, update_seen.json) stay together in that one directory. Older packaged releases that support `state_dir` also read the same state directory because the path is stored in `settings.yaml`. To share the same data across source and AppImage runs, launch source runs with `--config-dir ~/.config/minerhub` (or set `MINERHUB_CONFIG_DIR`).

If `settings.yaml` or `coins/*.yaml` is missing, MinerHub creates default files. The defaults include ten coins: Pearl, Dendra, Xelis, Zano, Ergo, Quai, Neurai, Ravencoin, Ethereum Classic and Quantus. Fresh default settings use dry-run mode and blank wallet addresses.

### `settings.yaml`

```yaml
dry_run: true
worker_name: rig
temp_limit_c: 80
autostart: false
stop_timeout_s: 15
miner_paths:
  srbminer: ~/miners/SRBMiner-MULTI
  dendra_kit: ~/dendra-network
  oystercli: ~/.local/bin/oystercli
state_dir: state           # keeps state inside this canonical data directory
```

| Key | Meaning |
|---|---|
| `dry_run` | When true, start/stop/switch only plan and display commands. |
| `worker_name` | Worker suffix appended to the wallet for SRBMiner (`<address>.<worker>`). |
| `temp_limit_c` | Stored temperature-limit setting (default 80 °C; validated to 1–120). The current thermal guard uses its own 70 °C/60 °C thresholds; see [GPU, power and thermal control](#gpu-power-and-thermal-control). |
| `autostart` | Login autostart preference; off by default. |
| `stop_timeout_s` | Seconds to wait for a process to stop before forcibly killing it. |
| `miner_paths.srbminer` | Path to the official SRBMiner-Multi binary. |
| `miner_paths.dendra_kit` | Path to the cloned Dendra official kit directory. |
| `miner_paths.oystercli` | `oystercli` command name or full path for the official Pearl wallet tool. |
| `state_dir` | State directory; relative paths resolve against the config directory. Fresh configs use `state` so state lives in `<config_dir>/state` alongside config. |

Paths support `~` and environment-variable expansion. Relative miner paths resolve against the configuration directory. If `state_dir` is omitted (legacy config files), state falls back to a `state` directory next to the configuration directory (`<config_dir>/../state`).

### Coin YAML files

Each coin is a file in `config/coins/<id>.yaml`.

SRBMiner coin example:

```yaml
id: pearl
name: Pearl
ticker: PRL
runner: srbminer
enabled: true
wallet: ""
algorithm: pearlhash
pool: pearl.herominers.com:1200
pool_id: herominers
auto_pool: true
```

Dendra example:

```yaml
id: dendra
name: Dendra
ticker: DNDR
runner: dendra
enabled: true
wallet: ""
network: mainnet
model: text-8gb
judge: 'off'
project: dendra-miner-mainnet
install_script: deploy/mainnet-miner/install.sh
```

Required fields for every coin are `id`, `name`, `ticker` and `runner`. Coin IDs must match `^[a-z0-9][a-z0-9_-]*$`. `srbminer` requires `algorithm` and `pool`; optional `pool_id` and `auto_pool` control pool selection. `dendra` requires `network`, `model`, `judge` (`on`, `off` or `auto`), `project` and `install_script`.

### Runtime files

`<state_dir>` contains:

- `state.json` — active coin and recorded running process/container metadata (PID, start ticks, start time, command).
- `minerhub.lock` — inter-process file lock. On Linux this uses `fcntl.flock`; on Windows it uses `msvcrt.locking`.
- `energy.json` — per-session energy in kWh keyed by `session_key` (`PID:started_at`); a new session resets the counter and stopping a coin removes its entry.
- `session_mined.json` — current-session wallet-balance baseline and accumulated mined amount per running coin.
- `logs/<coin>.log` — miner output read by the Dashboard.
- `logs/<coin>.console.log` — SRBMiner stdout/stderr capture.

State writes use a temporary file plus atomic replace, and operations that modify state take an exclusive lock so CLI and GUI do not race each other.

## How MinerHub works

### Process and threading model

The GUI uses Qt's main thread for all widgets. Slow or blocking work is moved to `BackgroundTask` instances (a `QThread` wrapper) so the window stays responsive. The main window runs these periodic tasks:

| Interval | Task |
|---|---|
| 1 s | Coin/status refresh (`MiningManager.status`) |
| 1 s | GPU statistics (`read_gpu_stats` via NVML) |
| 0.5 s | Dashboard log tail read |
| 0.1 s | Thermal throttle duty-cycle tick |
| 4 s | NVIDIA power sampling and energy accounting |
| 20 s | Wallet balance and price refresh |
| 60 s | Pool evaluation refresh |

Actions that change mining state (start, stop, switch) are serialised through the manager's file lock and shown in the action output. Errors are displayed in the GUI rather than terminating the application.

### Coin lifecycle and single-GPU lock

`MiningManager` is the central controller. Its responsibilities are:

- Loading config and creating a runner object for each coin (`PearlRunner` for `srbminer` coins, `DendraRunner` for `dendra` coins).
- Maintaining `state.json` and the lock file.
- Confirming the **live** state of runners before and after actions.
- Refusing to start a coin when another coin is detected as running.
- Implementing `start`, `stop` and `switch`, with dry-run variants.

A live `start` performs these steps:

1. Acquire the state lock and load `state.json`.
2. Probe every runner's live state. Stale entries are cleaned from state.
3. If more than one coin reports running, refuse to start and report the conflict.
4. If the target is already running, mark it active and return success.
5. If another coin is running, refuse and tell the user to stop it or use `switch`.
6. Call the target runner's `start()`.
7. Record the returned entry (PID/start ticks/command or container metadata) and mark the coin active.
8. Re-confirm that the runner is still running after start; if not, report the failure and point at the log.

`stop` checks the live state first, asks the runner to stop, re-checks that it is really stopped, removes its state entry, and clears `active_coin` if it was active. `switch` stops every other running coin, confirms they are stopped, then starts the target through the same checks.

If the GUI is closed while a miner is running, the miner process is not implicitly stopped; its recorded state remains in `state.json` so the next launch and the CLI can detect and stop it. Use **Stop** (or `minerhub stop <coin>`) before closing if you want the miner stopped.

### SRBMiner runner (`runner: srbminer`)

Despite the class name `PearlRunner`, this runner handles every coin whose `runner` is `srbminer`. Startup checks:

- The coin has a non-empty wallet address.
- The configured SRBMiner binary exists and is executable.
- The process stays alive for a short settle period (`0.15 s`) after spawning.

The Dashboard/CLI PID for an SRBMiner coin is the direct spawned process PID. It is validated with the recorded start ticks before being reported, so a recycled PID is never shown as the miner. Uptime is calculated from the recorded start timestamp.

The command shape is:

```text
<SRBMiner-MULTI>
  --disable-cpu
  --algorithm <coin algorithm>
  --pool <coin pool>
  --wallet <wallet address>.<worker_name>
  --log-file <state_dir>/logs/<coin>.log
```

The process is spawned with stdin detached, stdout/stderr appended to `<coin>.console.log`, and start time/PID recorded. On Linux it is placed in a new session; on Windows it is created with a new process group and no console window. Process liveness uses `/proc` on Linux and `psutil` on Windows. Stop sends SIGCONT/SIGTERM and waits up to `stop_timeout_s` before SIGKILL on Linux; on Windows it asks `psutil` to terminate and then kill if needed.

### Dendra runner (`runner: dendra`)

Dendra uses the official `dendra-network` kit rather than a bundled miner binary. Startup requires an existing `dendra1...` wallet address and a present kit directory and install script. It runs:

```text
bash <install_script>
  --network <network>
  --model <model>
  --judge <judge>
  --wallet <wallet>
  --no-auto-stake
  --yes
```

`--wallet` comes from the coin's saved Wallet settings address. `--no-auto-stake` keeps Dendra's automatic stake builder from holding mining income on the machine key: the on-chain payout address is aligned to the configured wallet address instead. The trade-off is that the required DNDR stake must be added manually before the chain deadline. If an existing Dendra installation still has a saved `auto-stake.json` policy, run `dendra-miner stake auto-stake off` once and restart the miner so the payout switches immediately.

For Dendra, status uses `docker compose -p <project> ps --status running --quiet miner` so only the `miner` service counts as the running miner. The displayed PID is the host PID of that container's main process, read from `docker inspect --format '{{.State.Pid}}|{{.State.StartedAt}}'`, and uptime is derived from the container's `StartedAt` timestamp. Container restarts therefore show the new PID and a reset uptime instead of stale state-file values.

The command runs inside the configured `dendra_kit` directory, and output is appended to the coin log. Running state is confirmed with:

```text
docker compose -p <project> ps --status running --quiet
```

Stopping runs `docker compose -p <project> stop` and then confirms the container is no longer running. The status display probes:

```text
docker compose -p <project> exec -T miner dendra-miner status --json
```

If the installer reports that it needs `sudo` and passwords/terminals, MinerHub reports that the first-time Dendra setup must be run manually; it does not capture or handle a sudo password.

#### Dendra live logs, connections and usage

When Dendra starts, MinerHub also launches a detached log follower (`minerhub/dendra_logs.py`; in frozen builds this is the application executable invoked with `--dendra-log-follower`). It writes a live, readable stream to `<state_dir>/logs/dendra.log` while Docker Compose is running. If a running Dendra kit is detected from an older state file that has no follower PID, the next status refresh attaches a follower automatically and saves its PID in `state.json`.

The follower runs `docker compose -p <project> logs --follow --tail 0 --no-color --timestamps` in the kit's compose directory and filters the combined service stream so connection and usage events stay visible without the high-volume consensus block spam:

- **miner** — every line from the `miner` service is kept (relay polling and errors, availability proofs, capacity reports, registration, job delivery, model declarations, hardware reports).
- **node** — lines from modules `p2p`, `pex`, `addrbook`, `rpc`, `blocksync` and `statesync` are kept, plus connection-related messages (peers, dial/listen, inbound/outbound, external addresses). Routine consensus, state, tx-index and baseapp block lines are dropped.
- **ollama** — HTTP request lines (`[GIN]`, including `/api/generate`, `/api/embeddings`, `/api/ps` and status/duration), token-generation timing lines (`print_timing` with prompt/eval/total times, token counts and tokens/second) and `serve-guard` lines are kept as inference usage evidence.
- **upnp** — UPnP forwarding messages are kept when the message changes; identical repeated lines are suppressed.
- **other services** (`node-observer`, `node-net`, `hw-reader`, model init) — low-volume lifecycle and error lines are kept; duplicate Compose warnings are collapsed.

In addition, a status publisher thread polls `dendra-miner status --json` every 30 seconds and appends structured snapshot lines under `[minerhub] connection ...` and `[minerhub] usage ...` prefixes. Initial snapshots contain all connection and usage blocks; later polls append only blocks whose content changed, with a full snapshot refresh every five minutes:

- **Connection blocks:** `identity` (miner ID, payout address, active/network node), `p2p` (advertised address, height, incoming/outgoing peers, process state), `registration`, `telemetry` (miner/node health, heartbeat, inventory and measurement acknowledgement counters), `capacity` (signed capacity report outcome/HTTP status) and `jobs.relay_poll` (last poll time and request count).
- **Usage blocks:** `models` (wanted/planned/declared models and in-force embedder/judge roles), `engine`, `hardware` (card count, engine speed, report outcome), `presence` (availability proof result/probe seconds/height), `jobs`, `judge`, `reveal` and `disk` (free space and floor status).

ANSI colour codes are stripped from raw lines, and the follower terminates cleanly (including its Compose child process) when Dendra is stopped or the follower receives SIGTERM/SIGINT. The log file is append-only; the Dashboard tail displays the most recent portion.

### Pools and auto-selection

Pools are defined in `minerhub/pools.py` with a static catalog per SRBMiner coin. Each `PoolDef` records name, endpoint, fee percentage, reward scheme (e.g. PPS+, PPLNS, PROP), minimum payout, website and notes.

Public data sources used by pool evaluation:

- HeroMiners pool API for Pearl, Xelis, Zano, Ergo, Quai, Ravencoin, Ethereum Classic and Quantus.
- 2Miners stats API for Pearl and Neurai.
- Pearl Fortune 24-hour rolling yield API for Pearl.
- AethelBlock pools API for Pearl (listed but excluded from auto-select because it publishes no yield history).

For pools that publish block reward and network data, gross yield is estimated as:

```text
gross coin per PH/s per day = (block reward / block time / network hashrate) * 1e15 * 86400
```

The pool fee is deducted to produce net yield. Pearl uses a common network baseline gross from HeroMiners (or 2Miners as fallback) where available, so the comparison is normalised across pools. Auto-select chooses the highest known net yield; ties prefer PPS-style schemes and then lower fees. Pools with no published yield are shown for manual selection but skipped.

The **Pools** page displays per-pool fees, schemes, minimum payouts, pool hashrate, estimated daily coin return and estimated AUD value using the current measured hashrate and coin price. Changing a pool or toggling auto-select writes `pool`, `pool_id` and `auto_pool` back to the coin YAML. Before a GUI `start` or `switch`, if auto-select is enabled and an evaluation is cached (under 120 seconds old) or can be fetched, MinerHub applies the recommended pool before launching. Pool changes therefore take effect on the next start.

The Pools page only lists coins with configured pool catalogs and a receiving address.

### Wallet balances, prices and portfolio

Wallet settings and Portfolio only use public receiving addresses. Balance lookup is per coin:

| Coin | Balance source |
|---|---|
| Pearl | Pearl Blockbook indexer (`blockbook.pearlnetwork.net`) |
| Dendra | Dendra REST bank balances (`api.dendranetwork.com`) |
| Neurai | Neurai explorer balance API |
| Ergo | Ergo Platform public API |
| Quai | Quai explorer API |
| Ravencoin | Ravencoin Explorer API |
| Ethereum Classic | Public ETC JSON-RPC endpoints (`eth_getBalance`, trying multiple endpoints) |
| Quantus | Quantus Subsocial GraphQL account lookup |
| Xelis | Not available by public address (privacy-preserving balance); shown as unavailable |
| Zano | Not available by public address without a view key; shown as unavailable |

Price sources:

- Pearl: Pearl Fortune market price API, with Kraken `PEARLUSD` fallback.
- Xelis, Zano, Ergo, Quai, Neurai, Ravencoin, Ethereum Classic and Quantus: CoinGecko simple price API (USD).
- Dendra: no documented DNDR price source is configured yet, so AUD worth is unavailable.
- AUD conversion: Frankfurter `USD -> AUD` exchange rate.

Portfolio totals sum only coins with both a known balance and a known AUD price. Values are formatted in AUD; balances use each coin's decimal precision (for example 8 decimals for Pearl, 18 for ETC, 6 for DNDR).

Address validation (`walletcheck.py`) rejects empty values, `new`, whitespace (seed-phrase shape), 64-character hex private-key shape, and enforces the `dendra1...` prefix/bech32 character pattern for Dendra. SRBMiner and other public addresses are ultimately validated by the official miner or explorer.

### GPU, power and thermal control

GPU statistics are read through `pynvml` from GPU index 0: name, utilisation, VRAM used/total, temperature, fan speeds, power usage and enforced power limit. Power sampling also runs `nvidia-smi -q -d POWER` every four seconds and parses its average power/duration section. Energy is integrated from sampled watts and elapsed time as a **per-session** counter in `energy.json` (kWh): each entry stores the session key (`PID:started_at`) and resets when a miner process/container restarts, is removed when the coin stops, and persists across GUI restarts within the same active session. The Dashboard shows `X energy this session: ... kWh`.

Thermal protection uses a `ThermalThrottle` duty cycle against the active miner PID:

- At or above **70 °C**, the miner is paused.
- Below **60 °C**, the miner is resumed.
- While throttled, the process alternates between paused (0.75 s) and active (0.25 s) phases.
- On Linux, pause/resume uses process-group `SIGSTOP`/`SIGCONT`; on Windows, it uses `psutil` suspend/resume.
- If GPU statistics fail, or the coin is stopped, any pause is released.

The `temp_limit_c` setting in `settings.yaml` is validated and displayed in Settings, with a hint that it is reserved for a future 80 °C auto-stop. It is not currently wired to the thermal guard; the active guard uses the fixed thresholds above.

### Dry-run mode and autostart

Dry-run mode is stored in `settings.yaml` (`dry_run: true` by default). In dry-run mode, start/stop/switch return `ActionResult` messages and planned commands without spawning or terminating processes. The CLI can override it with `--dry-run` or `--live`; the GUI shows a `DRY-RUN` badge in the header while dry-run is active. No `LIVE` badge is shown in normal mode.

### Session mined counter

The Dashboard status line shows `Mined this session: <amount> <ticker>` to the right of uptime. The counter is based on observed increases in the configured wallet balance for the running coin and is persisted in `<state_dir>/session_mined.json`:

- The first observed balance for a new session becomes the baseline and displays `0`.
- Any later increase adds to the session total; a decrease (for example a withdrawal) resets the baseline to the lower balance without reducing the accumulated mined total.
- A new session key (`PID:started_at`) resets the counter, so restarting a miner or a Dendra container starts from zero.
- Stopping a coin removes its session record and the Dashboard shows `—`.
- Because it tracks the configured wallet address, it is the actual balance increase credited to that address, not an estimate of pending pool rewards; a pool or network payout may take time to appear.

### Update log pop-up

On the first launch of a new version, the GUI shows a one-time "MinerHub update log" dialog describing what changed. The changelog is bundled in `minerhub/changelog.py`; `1.1.3` details the separate Windows/Linux release streams, background auto-update with restart/session resume, automatic dependency installation on both platforms, the scrollable Dashboard, and copyable Miner ID; `1.1.2` was the Windows console-flash hotfix and `1.1.1` included the wallet-address payout fix, Dendra `--no-auto-stake`, Linux-matching fonts and the header badge change. If an older seen version is recorded, all intermediate release notes are shown; on a fresh state directory the current version's notes are shown once. The dialog is marked seen in `<state_dir>/update_seen.json` after it is dismissed, so restarting the same version does not show it again. Closing the app before dismissing leaves it pending for the next launch.

Autostart is disabled by default and is applied when Settings are saved:

- **Linux:** writes `~/.config/autostart/minerhub.desktop` (or `$XDG_CONFIG_HOME/autostart/minerhub.desktop`) with `Exec`, `Icon`, `Name=MinerHub` and `X-GNOME-Autostart-enabled=true`; disabling deletes it.
- **Windows:** creates/deletes the `MinerHub` value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, pointing at the packaged executable or `python -m minerhub` for source runs.

## Custody vault and in-app sending

### Vault location and privileges

Vault files are intentionally outside the user config directory:

- **Linux:** `/var/lib/minerhub/vault.json`; the directory is owned by root with mode `0711`, and the file is root-owned with mode `0600`.
- **Windows:** `C:\ProgramData\MinerHub\vault.json`; the helper runs with administrator privileges and applies `icacls` ACLs granting only SYSTEM and Administrators full control (inheritance removed).

Every create, unlock, update and send operation runs through a separate privileged helper:

- Linux: `VaultClient` launches the helper through `pkexec` if available, otherwise through `sudo`. Sudo authentication uses the password only on stdin; the JSON request containing the vault password is sent on stdin, never in argv. The `pkexec` path uses the system polkit dialog.
- Windows: the main process must already be elevated (Run as Administrator). The standalone `MinerHub.exe` relaunches itself with `--vault-helper --request-file ... --response-file ...` so the windowed executable does not need console stdin/stdout; legacy onedir builds use the sibling `MinerHubVault.exe`. Source runs use `python -m minerhub --vault-helper`.
- Linux packaged builds reuse the same executable with `--vault-helper`; source runs execute `minerhub/vault_helper.py`.

The helper reads one JSON request from stdin and writes one JSON response to stdout. Errors are returned as `{"ok": false, "error": "..."}`. Secrets are not passed on the command line and are not logged.

### Encryption format

The vault is a JSON envelope (`format: minerhub-vault`, `version: 1`) containing:

- A random 16-byte salt and scrypt KDF parameters: `N=131072`, `r=8`, `p=1`, `dklen=32`, `maxmem=256 MiB`.
- A random 32-byte master key, encrypted (wrapped) with AES-256-GCM under the password-derived key using a random 12-byte nonce and `minerhub-vault-key-v1` AAD.
- The JSON payload encrypted with AES-256-GCM under the master key using a separate random 12-byte nonce and `minerhub-vault-payload-v1` AAD.
- Creation and update timestamps.

The payload has a `tables` object:

```json
{
  "version": 1,
  "tables": {
    "coins": {
      "pearl": {
        "name": "Pearl",
        "ticker": "PRL",
        "runner": "srbminer",
        "algorithm": "pearlhash",
        "address": "",
        "key_status": "not_generated"
      }
    },
    "wallet_secrets": {
      "ethereum-classic": {
        "kind": "mnemonic",
        "word_count": 12,
        "phrase": "...",
        "updated_at": 0
      }
    }
  }
}
```

Creating a vault builds the initial `coins` table from the currently configured coins with `key_status: not_generated`. Storing a secret writes the recovery phrase into `wallet_secrets` and updates the coin row to `key_status: secret_stored` and `secret_type: mnemonic_<count>`. Unlock decrypts the payload into GUI memory only; **Lock** clears the in-memory payload and any secret-entry fields.

The GUI requires a vault password of at least 12 characters using at least three of four character classes (lowercase, uppercase, digits, symbols). The helper library enforces the 12-character minimum. There is no password recovery, password change flow or vault export/import; losing the vault password loses access to the stored secrets.

### Vault workflow

1. **Create vault** — enter and confirm a password. The helper creates the vault with the initial coin table and the GUI holds the unlocked payload in memory.
2. **Unlock** — enter the vault password and satisfy administrator authentication (pkexec dialog, sudo password, or an already-elevated Windows process).
3. **Store a recovery phrase** — choose an active wallet (one with a public address), choose 12, 15 or 24 words, enter each word, and save. Saving requires the vault password and administrator authorisation and rewrites the encrypted payload atomically.
4. **Lock** — clears the decrypted payload from the GUI.

Only ETC and DNDR have in-app signing implementations. The Send page warns that other coins must use their official wallet; the vault's coin key slots remain metadata placeholders for other chains.

### Sending ETC

The Send page validates:

- The coin is `ethereum-classic`.
- The recipient is `0x` followed by 40 hex characters and is not the zero address.
- The amount is a positive decimal with at most 18 decimal places.
- The vault password is provided and administrator access is available.

The helper `send_etc_from_vault` then:

1. Decrypts the vault with the vault password and reads the stored mnemonic for the coin.
2. Derives the ETC account at `m/44'/61'/0'/0/0` using `eth_account`.
3. Verifies the derived address matches the public address configured for that wallet (if one is set).
4. Connects to the first working public ETC RPC endpoint whose `eth_chainId` is `61`.
5. Reads the pending nonce, gas price and `eth_estimateGas`; uses `max(21000, estimate)` as the gas limit.
6. Signs a legacy transaction with chain ID 61 and broadcasts it with `eth_sendRawTransaction`.
7. Polls `eth_getTransactionReceipt` up to 12 times every 5 seconds (about 55 seconds) and reports `pending`, `confirmed` or `failed`, along with the transaction hash, nonce, gas, fee and block number when available.

The fee is not user-configurable; it uses the network-reported gas price and estimate.

### Sending Dendra

The Send page validates:

- The coin is `dendra`.
- The recipient is a `dendra1...` bech32 address (38–90 bech32 characters after the prefix).
- The recipient is not the same as the configured receiving address.
- The amount is positive with at most 6 decimal places (udndr has 6 decimals).

The helper `send_dendra_from_vault` then:

1. Decrypts the vault and reads the stored mnemonic.
2. Derives the Dendra account at `m/44'/118'/0'/0/0` (secp256k1, compressed public key, RIPEMD-160(SHA-256(pubkey)), `dendra1` bech32 address).
3. Verifies the derived address matches the configured public address when one is set.
4. Queries the Dendra REST node info and checks chain ID `dendra`.
5. Looks up the on-chain account (`account_number`, `sequence`); a missing account returns an error telling the user to receive DNDR first.
6. Reads the `udndr` balance and requires enough for the amount plus the fixed `500 udndr` fee (0.0005 DNDR).
7. Builds and signs a Cosmos-style `MsgSend` transaction with gas limit `200000`, broadcasts it with `BROADCAST_MODE_SYNC`, and polls the transaction endpoint up to 8 times every 2 seconds to report `pending`, `confirmed` or `failed`.

## GUI page reference

### Dashboard

Shows the selected/active coin, state badge, PID, uptime, `Mined this session` count, copyable `Miner ID` row when available (Dendra's `dm1...` identity string, selectable and with a Copy button that copies it to the clipboard), live miner log path, coin selector, Start/Stop buttons, wallet balance and AUD worth, GPU usage/VRAM/temperature/fans/power, per-session kWh for the coin, thermal-throttle notice and an auto-refreshing live log tail. The Coins detail card also shows the same selectable Miner ID for coins that report it. The page sits inside a transparent vertical `QScrollArea` whose content enforces its minimum layout size, so the Dashboard scrolls smoothly when the window is shorter than the dashboard content on both Windows and Linux. The PID is the spawn PID for SRBMiner coins and the host PID of the Dendra container main process for Dendra; uptime uses the Dendra container `StartedAt` time. Only coins with a configured receiving address appear in the selector.

### Coins

Lists configured coins that have receiving addresses, with live state. The detail panel shows runner, wallet, enabled flag and all coin options, and provides Start, Stop and Switch to this coin actions. Add coin and Edit coin open a dialog for coin identity, runner, wallet and runner-specific options. Adding a new coin without a wallet address saves it but it will not appear in the mining selector until an address is set in Wallet settings.

### Pools

Lets you choose a coin with a pool catalog, inspect each pool's fee/scheme/minimum payout/yield/pool hashrate and choose a pool manually or enable auto-select. Changing a selection writes the coin YAML and takes effect on the next start.

### Portfolio

A watch-only table of all configured coins: coin, public receiving address, balance, AUD price, AUD worth, status, and total portfolio value. Selecting a row shows balance and price/FX source details and enables Copy address. It never handles secret data.

### Send

Sends ETC or DNDR from a recovery phrase stored in the vault. Shows the from address, fee information, recipient and amount fields, vault password, administrator status, and transaction result. All signing happens in the privileged helper; the GUI only receives the transaction result. The official wallet button opens the relevant creation/external wallet page.

### Vault

Creates, unlocks and locks the administrator-protected vault; displays the encrypted coin table and wallet-secret status; provides the 12/15/24-word secret entry form with Show/Hide words support and paste distribution. The vault password and sudo password fields are cleared after actions.

### Wallet settings

One card per configured coin with its public address field, Save address button, Create wallet button, balance/worth summary and status/error text. Create wallet opens the official tool: `oystercli` in a terminal for Pearl, the official Dendra web wallet in a browser, or the coin's official wallet page for the other supported coins.

### Settings

Edits SRBMiner path, Dendra kit directory, oystercli path, worker name, temperature-limit value, dry-run mode and autostart. Saving validates settings, applies autostart, and reloads the manager and all pages.

## Repository layout

```text
assets/                 Logo/icon SVG and PNG files
config/                 Default coin and settings YAML (blank wallets)
minerhub/
  launcher.py           Entrypoint; dispatches --vault-helper or GUI
  cli.py                Command-line interface
  config.py             YAML schema validation, settings/coin persistence
  defaults.py           Fresh config defaults
  manager.py            Single-GPU state machine, lock, start/stop/switch
  executor.py           Process spawn/run/terminate/alive abstractions
  runners.py            SRBMiner and Dendra runners
  dendra_logs.py        Dendra Compose log streamer and status publisher
  state.py              Atomic state file and file locking
  session.py            Per-session observed wallet increase tracker
  thermal.py            Thermal throttle duty cycle
  gpu.py                NVML GPU statistics
  power.py              nvidia-smi power sampling and energy store
  pools.py              Pool catalog, yield parsing and auto-selection
  wallet.py             Balance/price services and portfolio values
  walletcheck.py        Public-address validation
  wallet_creation.py    Official wallet creation guides and launchers
  vault.py              Vault client and elevation handling
  vault_helper.py       Privileged vault helper and signing implementation
  dendra_tx.py          Dendra address/tx protobuf and signing helpers
  changelog.py          Bundled release notes and one-time update log state
  dependencies.py       Windows/Linux automatic SRBMiner/Dendra dependency installer
  updater.py            GitHub release checks, download, verification, install
  autostart.py          Linux desktop entry / Windows Run registry
  theme.py              Colors, Fusion style, bundled fonts and application icon
  gui/
    app.py              QApplication startup
    main_window.py      Main window, timers and background tasks
    pages/              Dashboard, Coins, Pools, Portfolio, Send, Vault,
                        Wallet settings and Settings pages
tests/                  Pytest suite covering config, GUI, vault, send,
                        process control, pools, power, thermal, wallets,
                        automatic updates and Dendra log streaming
windows/
  MinerHub.exe          Standalone single-file Windows build (committed artifact)
  MinerHubOneFile.spec  PyInstaller onefile spec used by the Windows build
  MinerHub.spec         PyInstaller onedir spec (Linux AppImage/legacy)
  build.ps1             Windows virtualenv + onefile PyInstaller build script
  minerhub.ico          Multi-size icon generated from the logo
```

## Development and testing

Run the test suite from the repository root with the project virtual environment:

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
```

The suite currently has 237 passing tests. Tests cover configuration validation, CLI behavior, GUI pages, dry-run/live manager actions, process lifecycle, Dendra container PID/start-time resolution and miner ID extraction, pool parsing/evaluation, power/energy storage and thermal throttling, session mined-balance tracking, wallet validation and balance/price parsing, vault encryption/tamper detection, file-based self-helper protocol, ETC/Dendra transaction helpers, Dendra log filtering/status summaries/follower lifecycle, Windows/Linux dependency bootstrap, scrollable Dashboard behavior, EXE-only/AppImage-only update availability, update versioning, asset selection, checksum/size verification, AppImage replacement, Windows staging and helper commands, and one-time update-log selection/formatting. Tests that require Qt run headless with `QT_QPA_PLATFORM=offscreen`.

The Windows PyInstaller onefile spec bundles `assets/`, `LICENSE`, PySide6, cryptography and Ethereum signing libraries into a single `MinerHub.exe` (windowed GUI; helper operations use the executable's file-based `--vault-helper` mode). The Linux AppImage uses the onedir `MinerHub.spec` output in an AppDir with an `AppRun` wrapper and desktop entry.

## Known limitations

- GPU monitoring reads NVIDIA GPU index 0 only. Systems with multiple GPUs or non-NVIDIA GPUs are not fully supported by the monitoring page.
- Dendra mining depends on the official `dendra-network` kit, `bash` and Docker Compose; it is designed for Linux-style environments and is not expected to run natively on Windows.
- In-app sending is implemented only for Ethereum Classic (ETC) and Dendra (DNDR). All other coins must use their official wallets for transfers.
- The `temp_limit_c` setting is stored and displayed, but the current thermal guard uses fixed 70 °C pause and 60 °C resume thresholds. There is currently no automatic crash-restart counter or auto-stop on application close.
- Closing the GUI does not stop a running miner. Stop it explicitly from the Dashboard, Coins page or CLI. The Dendra log follower is detached, so it keeps capturing while the miner runs even if the GUI closes; stopping Dendra terminates it.
- Xelis and Zano public balance lookup is intentionally unavailable; Dendra has no configured AUD price source.
- The vault has no password recovery, password-change UI, export/import or multi-user vault support. A single vault path is used per machine.
- Automatic update installation only runs in packaged builds (the Linux AppImage and frozen Windows builds). Source checkouts can check for updates and open the release page but do not replace their own source files. The AppImage must be writable by the current user; the Windows application folder (or its parent for ZIP updates) must be writable, and Windows updates require Windows PowerShell and may inherit the current elevation level.
- Older onedir Windows installations (for example v1.1.0) cannot apply a standalone `.exe` automatically; replace them with a current standalone EXE once, after which EXE assets update normally. Platform releases with no compatible asset are treated as no update available.
- **Antivirus/code signing:** the EXE includes full PE version metadata, a standard asInvoker/compatibility manifest, the application icon, no UPX packing and no console window, which reduces heuristic suspicion. However, no build can guarantee zero Windows Defender/SmartScreen flags while it is unsigned: signing requires a trusted Authenticode certificate and reputation. `windows\build.ps1` signs the EXE with `signtool.exe` when `MINERHUB_SIGN_CERT` is set to a PFX path or 40-character certificate thumbprint (with optional `MINERHUB_SIGN_PASSWORD`), using the DigiCert timestamp server. Without that environment variable it prints an unsigned-build warning. For a persistent Defender false positive on an unsigned release, submit the file to Microsoft's false-positive portal or sign it with a certificate and build again.
- The update check uses the unauthenticated GitHub API (60 requests per hour per IP); the app checks once at startup and every six hours. It only checks the platform-specific release stream (`-windows` for EXE or `-linux` for AppImage); automatic installation is skipped if that release has no matching asset or the download/checksum fails.
- The Linux AppImage artifact built for this release targets glibc 2.39 (Ubuntu 24.04). Rebuild in an older base environment for older distributions.
- Pool yields and prices are best-effort estimates from public APIs and can be unavailable or inaccurate; MinerHub never guarantees mining profitability.

## License

MinerHub is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.

See [LICENSE](LICENSE) for the full license text. Third-party dependencies (PySide6/Qt, SRBMiner-Multi, eth-account, cryptography, pyqtgraph and others) remain under their respective licenses.
