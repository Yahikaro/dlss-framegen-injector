"""Find installed games: Steam, Epic, GOG, Xbox app, EA app, Ubisoft and user folders."""
from __future__ import annotations

import json
import os
import re
import string
import sys
from dataclasses import dataclass
from pathlib import Path

from . import detect


@dataclass
class Game:
    name: str
    path: Path
    source: str           # Steam | Epic | GOG | Xbox | EA | Ubisoft | Своя папка

    @property
    def key(self) -> str:
        return os.path.normcase(str(self.path))


# Steam tools/runtimes that are not games
STEAM_SKIP = re.compile(r"(steamworks|redistributable|proton|steam linux runtime|"
                        r"directx|vc\+\+|dedicated server|sdk)", re.I)


# ---------------------------------------------------------------- VDF / ACF
def parse_vdf(text: str) -> dict:
    """Parse Valve's KeyValues text format into nested dicts."""
    tokens = re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', text)
    stack: list[dict] = [{}]
    key = None
    for quoted, brace in tokens:
        if brace == "{":
            new: dict = {}
            stack[-1][key if key is not None else ""] = new
            stack.append(new)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        else:
            val = quoted.replace("\\\\", "\\")
            if key is None:
                key = val
            else:
                stack[-1][key] = val
                key = None
    return stack[0]


def _ci(d: dict, key: str):
    for k, v in d.items():
        if k.lower() == key.lower():
            return v
    return None


# ---------------------------------------------------------------- registry
def _reg_value(hive_name: str, subkey: str, value: str) -> str | None:
    if sys.platform != "win32":
        return None
    import winreg

    hive = getattr(winreg, hive_name)
    try:
        with winreg.OpenKey(hive, subkey) as k:
            return str(winreg.QueryValueEx(k, value)[0])
    except OSError:
        return None


def _reg_subkeys(hive_name: str, subkey: str) -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg

    hive = getattr(winreg, hive_name)
    out = []
    try:
        with winreg.OpenKey(hive, subkey) as k:
            i = 0
            while True:
                try:
                    out.append(winreg.EnumKey(k, i))
                except OSError:
                    break
                i += 1
    except OSError:
        pass
    return out


def _drives() -> list[Path]:
    if sys.platform != "win32":
        return []
    return [Path(f"{d}:\\") for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]


# ---------------------------------------------------------------- Steam
def steam_roots() -> list[Path]:
    cands = [
        _reg_value("HKEY_CURRENT_USER", r"Software\Valve\Steam", "SteamPath"),
        _reg_value("HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        r"C:\Program Files (x86)\Steam",
    ]
    return [Path(c) for c in cands if c and Path(c).is_dir()]


def steam_games(steam_root: Path) -> list[Game]:
    libs = {Path(steam_root)}
    vdf = Path(steam_root) / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        data = parse_vdf(vdf.read_text(encoding="utf-8", errors="replace"))
        folders = _ci(data, "libraryfolders") or {}
        for v in folders.values():
            p = _ci(v, "path") if isinstance(v, dict) else v
            if isinstance(p, str):
                libs.add(Path(p))
    games = []
    for lib in libs:
        apps = lib / "steamapps"
        if not apps.is_dir():
            continue
        for acf in apps.glob("appmanifest_*.acf"):
            try:
                st = _ci(parse_vdf(acf.read_text(encoding="utf-8", errors="replace")), "AppState") or {}
            except OSError:
                continue
            name, inst = _ci(st, "name"), _ci(st, "installdir")
            if not name or not inst or STEAM_SKIP.search(name):
                continue
            path = apps / "common" / inst
            if path.is_dir():
                games.append(Game(name, path, "Steam"))
    return games


# ---------------------------------------------------------------- Epic
def epic_games(manifest_dir: Path | None = None) -> list[Game]:
    if manifest_dir is None:
        pd = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
        manifest_dir = Path(pd) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    games = []
    if not manifest_dir.is_dir():
        return games
    for item in manifest_dir.glob("*.item"):
        try:
            d = json.loads(item.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        name, loc = d.get("DisplayName"), d.get("InstallLocation")
        cats = [c.lower() for c in d.get("AppCategories", [])]
        if cats and "games" not in cats:
            continue
        if name and loc and Path(loc).is_dir():
            games.append(Game(name, Path(loc), "Epic"))
    return games


# ---------------------------------------------------------------- GOG / EA / Ubisoft (registry)
def gog_games() -> list[Game]:
    base = r"SOFTWARE\WOW6432Node\GOG.com\Games"
    games = []
    for sub in _reg_subkeys("HKEY_LOCAL_MACHINE", base):
        name = _reg_value("HKEY_LOCAL_MACHINE", f"{base}\\{sub}", "gameName")
        path = _reg_value("HKEY_LOCAL_MACHINE", f"{base}\\{sub}", "path")
        if name and path and Path(path).is_dir():
            games.append(Game(name, Path(path), "GOG"))
    return games


def ubisoft_games() -> list[Game]:
    base = r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs"
    games = []
    for sub in _reg_subkeys("HKEY_LOCAL_MACHINE", base):
        path = _reg_value("HKEY_LOCAL_MACHINE", f"{base}\\{sub}", "InstallDir")
        if path and Path(path).is_dir():
            games.append(Game(Path(path).name, Path(path), "Ubisoft"))
    return games


def folder_games(folder: Path, source: str) -> list[Game]:
    """Every subfolder of ``folder`` that contains an .exe somewhere is a game."""
    games = []
    if not folder.is_dir():
        return games
    for sub in sorted(folder.iterdir()):
        if not sub.is_dir() or sub.name.startswith((".", "$")):
            continue
        content = sub / "Content" if (sub / "Content").is_dir() else sub  # Xbox layout
        if _has_exe(content):
            games.append(Game(sub.name, content, source))
    return games


def _has_exe(folder: Path, depth: int = 4) -> bool:
    try:
        for p, dirnames, files in detect._walk(folder, depth):
            if any(f.lower().endswith(".exe") for f in files):
                return True
    except OSError:
        pass
    return False


def default_folders() -> list[tuple[Path, str]]:
    out = []
    for d in _drives():
        out.append((d / "XboxGames", "Xbox"))
        out.append((d / "Program Files" / "EA Games", "EA"))
        out.append((d / "Games", "Папка Games"))
    return out


# ---------------------------------------------------------------- all together
def find_all(extra_folders: list[str] | None = None, extra_games: list[str] | None = None) -> list[Game]:
    games: list[Game] = []
    for root in steam_roots():
        games += _safe(steam_games, root)
    games += _safe(epic_games)
    games += _safe(gog_games)
    games += _safe(ubisoft_games)
    for folder, src in default_folders():
        games += _safe(folder_games, folder, src)
    for f in extra_folders or []:
        games += _safe(folder_games, Path(f), "Своя папка")
    for g in extra_games or []:
        p = Path(g)
        if p.is_dir():
            games.append(Game(p.name, p, "Добавлено"))
    # dedupe by path, keep the first (launcher name beats folder name)
    seen, out = set(), []
    for g in games:
        if g.key not in seen:
            seen.add(g.key)
            out.append(g)
    return sorted(out, key=lambda g: g.name.lower())


def _safe(fn, *args):
    try:
        return fn(*args)
    except OSError:
        return []


# ---------------------------------------------------------------- settings
def config_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(Path.home(), ".config")
    p = Path(base) / "FGInjector"
    p.mkdir(parents=True, exist_ok=True)
    return p / "config.json"


def load_config() -> dict:
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"extra_folders": [], "extra_games": []}


def save_config(cfg: dict) -> None:
    config_path().write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
