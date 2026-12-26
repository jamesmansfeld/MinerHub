# MinerHub build plan

Build a standalone Linux desktop app called "MinerHub" that manages GPU mining.
My machine: Linux x86_64, NVIDIA RTX 4060 (8 GB).

**How to use this checklist:** work one stage at a time. After each stage, repeat the Progress list, marking `[x]` only for work that is written and that I have tested. Then stop and wait.

## Stack
Python 3.11+, PySide6, PyYAML, nvidia-ml-py, psutil, QProcess (GUI must never freeze), pyqtgraph, pytest, PyInstaller + appimagetool (single AppImage).

## Rules (apply to every stage)
- Do not write mining or hashing code. Run official miners only.
- Never ask for, read, log or store seed phrases or private keys.
- Never invent commands, flags or APIs. Ask me for official docs.
- Ask me before anything installs, downloads or uses sudo.

## Branding
Files in `assets/`: `minerhub-icon.png` / `.svg` (window, taskbar, AppImage), `minerhub-header.svg` (header). Colors: background `#10233F`, accent `#5FD3C6`, highlight `#F2C86B`, text `#F4F7FB`.

## Coin commands
Pearl (PRL), SRBMiner-Multi:

```bash
./SRBMiner-MULTI --disable-cpu --algorithm pearlhash --pool global.pearlfortune.org:8888 --wallet <ADDRESS>.<WORKER>
```

Dendra (DNDR), official kit at github.com/DendraNetwork/dendra-network. Verify these against the repo, including restart. Install prints a plan only until `--yes` is added.

```bash
bash deploy/mainnet-miner/install.sh --network mainnet --model text-8gb --judge off --wallet new
docker compose -p dendra-miner-mainnet exec miner dendra-miner status --json
docker compose -p dendra-miner-mainnet logs -f miner
docker compose -p dendra-miner-mainnet stop
```

## Progress

### Stage 1: process manager and configs
- [x] Project folder layout
- [x] One YAML config per coin (Pearl, Dendra)
- [x] Start, stop, switch and status
- [x] Only one coin on the GPU, confirmed stopped before switching (including containers)
- [x] Dry-run mode

### Stage 2: window, sidebar and pages
- [x] Header with logo, and app icon
- [x] Fixed sidebar where every item works
- [x] Dashboard: active coin, start/stop, status, uptime, earnings, live log
- [x] Coins: selector, start/stop/switch, add and edit
- [x] Settings: miner paths, worker name, temp limit, dry-run, autostart (off by default)
- [x] Wallet settings page for public addresses (no seed phrases or private keys)

### Stage 3: monitoring and safety
- [ ] Temps page: GPU and CPU with history graphs
- [ ] Hardware page: GPU usage, VRAM, power, clocks, fan, CPU, RAM, disk
- [ ] Auto-stop at 80°C (adjustable) with a clear warning
- [ ] At most 3 crash restarts
- [ ] All miners stop when the app closes

### Stage 4: wallets
- [ ] One Wallets page for all coins, separate address per coin
- [ ] Label, address validation and copy button
- [ ] Balance only from a documented official source
- [ ] Button to open the official wallet or explorer
- [ ] Backup reminder; no key handling or sending funds

### Stage 5: tests and packaging
- [ ] pytest tests for switching, temp limit and restarts
- [ ] PyInstaller build
- [ ] AppImage with icon
- [ ] Exact build and run instructions
