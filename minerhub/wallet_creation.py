from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import CoinConfig, Settings

DENDRA_WALLET_URL = "https://app.dendranetwork.com/wallet/"
PEARL_WALLET_REPO_URL = "https://github.com/pearl-research-labs/pearl"

PEARL_INSTRUCTIONS = (
    "Pearl's official oystercli opens in a terminal window. Choose the wallet creation option, "
    "set a passphrase, record the seed phrase offline, then open Receive and copy the prl1... "
    "receiving address. MinerHub never sees, reads or stores your seed phrase, passphrase or keys. "
    "Paste only the public address below when you have it."
)

DENDRA_INSTRUCTIONS = (
    "Dendra's official web wallet opens in your browser. Create a wallet there, back up the 24 words "
    "it shows, then copy the public dendra1... payout address. Keys stay in the browser; MinerHub "
    "never sees, reads or stores your seed phrase or keys. Paste only the public address below when "
    "you have it."
)

COIN_WALLET_GUIDES: dict[str, tuple[str, str]] = {
    "xelis": ("Xelis official wallet docs", "https://docs.xelis.io/getting-started/guides/wallet-cli"),
    "zano": ("Zano official wallets", "https://zano.org/wallets"),
    "ergo": ("Ergo official wallets", "https://ergoplatform.org/en/get-erg/"),
    "quai": ("Pelagus wallet for Quai", "https://pelaguswallet.io/"),
    "neurai": ("Neurai official wallets", "https://neurai.org/wallets"),
    "ravencoin": ("Ravencoin official wallets", "https://ravencoin.org/wallet/"),
    "ethereum-classic": (
        "Ethereum Classic official wallets",
        "https://ethereumclassic.org/services/wallets",
    ),
    "quantus": ("Quantus wallet", "https://quantus.com/wallet/"),
}


class WalletCreationError(Exception):
    pass


@dataclass
class CreationGuide:
    coin_id: str
    tool: str
    title: str
    instructions: str
    url: str | None = None
    argv: list[str] | None = None
    cwd: Path | None = None
    error: str | None = None


def resolve_oystercli(settings: Settings) -> Path:
    raw = settings.miner_paths.get("oystercli", "").strip() or "oystercli"
    expanded = Path(os.path.expandvars(raw)).expanduser()
    separators = (os.sep, os.altsep) if os.altsep else (os.sep,)
    if any(sep and sep in raw for sep in separators) or expanded.is_absolute():
        candidate = expanded
        if not candidate.is_file():
            raise WalletCreationError(
                f"oystercli not found at {candidate}. Set the correct path in Settings."
            )
        if not os.access(candidate, os.X_OK):
            raise WalletCreationError(f"oystercli at {candidate} is not executable.")
        return candidate.resolve()
    found = shutil.which(raw)
    if found:
        return Path(found).resolve()
    fallback = Path.home() / ".local" / "bin" / "oystercli"
    if fallback.is_file():
        if not os.access(fallback, os.X_OK):
            raise WalletCreationError(f"oystercli at {fallback} is not executable.")
        return fallback.resolve()
    raise WalletCreationError(
        "oystercli was not found on PATH. Install the official Pearl wallet tools from "
        f"{PEARL_WALLET_REPO_URL} or set the oystercli path in Settings."
    )


def pearl_creation_guide(settings: Settings) -> CreationGuide:
    guide = CreationGuide(
        coin_id="pearl",
        tool="oystercli",
        title="Create Pearl wallet",
        instructions=PEARL_INSTRUCTIONS,
    )
    try:
        path = resolve_oystercli(settings)
    except WalletCreationError as exc:
        guide.error = str(exc)
        return guide
    argv = [str(path)]
    oyster = path.parent / "oyster"
    if oyster.is_file() and os.access(oyster, os.X_OK):
        argv.extend(["--oysterbin", str(oyster)])
    guide.argv = argv
    guide.cwd = path.parent
    return guide


def dendra_creation_guide() -> CreationGuide:
    return CreationGuide(
        coin_id="dendra",
        tool="Dendra web wallet",
        title="Create Dendra wallet",
        instructions=DENDRA_INSTRUCTIONS,
        url=DENDRA_WALLET_URL,
    )


def coin_wallet_guide(coin: CoinConfig) -> CreationGuide | None:
    entry = COIN_WALLET_GUIDES.get(coin.id)
    if entry is None:
        return None
    tool, url = entry
    instructions = (
        f"Open the official {coin.name} wallet page in your browser. Create a new wallet there, back up "
        f"its recovery phrase offline, then copy the public {coin.ticker} receiving address. Keys stay in "
        "your wallet; MinerHub never sees, reads or stores your seed phrase or keys. Paste only the "
        "public address below when you have it."
    )
    return CreationGuide(
        coin_id=coin.id,
        tool=tool,
        title=f"Create {coin.name} wallet",
        instructions=instructions,
        url=url,
    )


def create_guide(coin: CoinConfig, settings: Settings) -> CreationGuide:
    if coin.runner == "srbminer":
        if coin.id == "pearl" or str(coin.options.get("algorithm", "")).lower() == "pearlhash":
            return pearl_creation_guide(settings)
        guide = coin_wallet_guide(coin)
        if guide is not None:
            return guide
        return CreationGuide(
            coin_id=coin.id,
            tool=coin.runner,
            title=f"Create {coin.name} wallet",
            instructions="No official wallet creation tool is configured for this coin.",
            error=f"No official wallet creation tool is known for {coin.name}.",
        )
    if coin.runner == "dendra":
        return dendra_creation_guide()
    return CreationGuide(
        coin_id=coin.id,
        tool=coin.runner,
        title=f"Create {coin.name} wallet",
        instructions="No official wallet creation tool is known for this runner.",
        error=f"No official wallet creation tool is known for runner {coin.runner}.",
    )


TERMINALS: list[tuple[str, list[str]]] = [
    ("gnome-terminal", ["--"]),
    ("konsole", ["-e"]),
    ("xfce4-terminal", ["-x"]),
    ("kitty", []),
    ("alacritty", ["-e"]),
    ("wezterm", ["start", "--"]),
    ("foot", []),
    ("xterm", ["-e"]),
    ("x-terminal-emulator", ["-e"]),
]

HOST_TERMINAL_PROBE = (
    "for t in gnome-terminal konsole xfce4-terminal kitty alacritty wezterm foot xterm "
    "x-terminal-emulator; do p=$(command -v \"$t\" 2>/dev/null) && { printf %s \"$p\"; exit 0; }; done; exit 1"
)


def _prefix_for(path: str) -> list[str]:
    name = Path(path).name
    for candidate, prefix in TERMINALS:
        if candidate == name:
            return prefix
    return []


def _flatpak_spawn() -> str | None:
    if not os.environ.get("FLATPAK_ID"):
        return None
    return shutil.which("flatpak-spawn")


def _host_terminal_command(argv: list[str]) -> list[str] | None:
    spawn = _flatpak_spawn()
    if not spawn:
        return None
    try:
        result = subprocess.run(
            [spawn, "--host", "sh", "-c", HOST_TERMINAL_PROBE],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    path = result.stdout.strip()
    if result.returncode != 0 or not path:
        return None
    return [spawn, "--host", path, *_prefix_for(path), *argv]


def terminal_command(argv: list[str]) -> list[str]:
    if os.name == "nt":
        return [os.environ.get("ComSpec", "cmd.exe"), "/c", "start", "", *argv]
    for name, prefix in TERMINALS:
        found = shutil.which(name)
        if not found:
            continue
        return [found, *prefix, *argv]
    host_command = _host_terminal_command(argv)
    if host_command is not None:
        return host_command
    raise WalletCreationError(
        "No terminal emulator was found (tried gnome-terminal, konsole, xfce4-terminal, kitty, "
        "alacritty, wezterm, foot, xterm, x-terminal-emulator)."
    )


def launch_terminal(argv: list[str], cwd: Path | None = None) -> None:
    command = terminal_command(argv)
    try:
        options = {
            "cwd": None if cwd is None else str(cwd),
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name != "nt":
            options["start_new_session"] = True
        subprocess.Popen(command, **options)
    except OSError as exc:
        raise WalletCreationError(f"Could not open a terminal: {exc}") from exc


def open_host_url(url: str) -> None:
    if os.name == "nt":
        try:
            os.startfile(url)
        except OSError as exc:
            raise WalletCreationError(f"Could not open the browser: {exc}") from exc
        return
    spawn = _flatpak_spawn()
    if spawn:
        command = [spawn, "--host", "xdg-open", url]
    else:
        opener = shutil.which("xdg-open")
        if not opener:
            raise WalletCreationError("xdg-open was not found; open the URL manually.")
        command = [opener, url]
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        raise WalletCreationError(f"Could not open the browser: {exc}") from exc
