"""Scan a game folder: engine, upscaler/FG libraries, where to put the mod."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Library file -> human readable label
TECH_FILES = {
    "nvngx_dlss.dll": "DLSS (апскейлер)",
    "nvngx_dlssg.dll": "DLSS Frame Generation",
    "sl.interposer.dll": "NVIDIA Streamline",
    "sl.dlss_g.dll": "Streamline DLSS-G (Frame Gen)",
    "sl.dlss.dll": "Streamline DLSS",
    "libxess.dll": "Intel XeSS",
    "libxess_fg.dll": "Intel XeSS Frame Gen",
    "amd_fidelityfx_dx12.dll": "AMD FSR 3.1+",
    "amd_fidelityfx_upscaler_dx12.dll": "AMD FSR 4",
    "ffx_fsr2_api_x64.dll": "AMD FSR 2",
    "ffx_fsr2_api_dx12_x64.dll": "AMD FSR 2 (DX12)",
}

FG_FILES = {"nvngx_dlssg.dll", "sl.dlss_g.dll"}
UPSCALER_FILES = set(TECH_FILES) - FG_FILES - {"sl.interposer.dll"}

# Names OptiScaler.dll can be renamed to (from OptiScaler's setup script)
PROXY_NAMES = [
    "dxgi.dll",
    "winmm.dll",
    "version.dll",
    "dbghelp.dll",
    "d3d12.dll",
    "wininet.dll",
    "winhttp.dll",
]

SKIP_DIRS = {"engine", "_commonredist", "redist", "redistributables", "directx", "support"}
MAX_DEPTH = 7


@dataclass
class GameScan:
    root: Path
    target_dir: Path
    engine: str = "unknown"          # unreal | unity | unknown
    exes: list[str] = field(default_factory=list)
    tech: dict[str, list[Path]] = field(default_factory=dict)  # file name -> paths
    existing_proxies: list[str] = field(default_factory=list)
    optiscaler_present: bool = False
    installed_by_us: bool = False

    @property
    def has_dlss_fg(self) -> bool:
        return any(f in self.tech for f in FG_FILES)

    @property
    def has_upscaler(self) -> bool:
        return any(f in self.tech for f in UPSCALER_FILES)

    def recommended_mode(self) -> str:
        return "dlssg" if self.has_dlss_fg else "upscaler"

    def free_proxy_name(self) -> str:
        for name in PROXY_NAMES:
            if name not in self.existing_proxies:
                return name
        return PROXY_NAMES[0]


def _walk(root: Path, max_depth: int = MAX_DEPTH):
    root_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        p = Path(dirpath)
        if len(p.parts) - root_depth >= max_depth:
            dirnames[:] = []
        # never descend into our own backup folder
        dirnames[:] = [d for d in dirnames if d != "_fg_injector_backup"]
        yield p, dirnames, filenames


def _is_shipping_exe(name: str) -> bool:
    n = name.lower()
    return n.endswith(("-win64-shipping.exe", "-wingdk-shipping.exe"))


def find_target_dir(root: Path) -> tuple[Path, str]:
    """Return (folder with the game's main exe, engine guess)."""
    root = Path(root)
    exe_dirs: list[tuple[int, Path]] = []
    for p, dirnames, filenames in _walk(root):
        rel_parts = [x.lower() for x in p.relative_to(root).parts]
        in_skipped = any(x in SKIP_DIRS for x in rel_parts)
        lower = [f.lower() for f in filenames]
        if not in_skipped and any(_is_shipping_exe(f) for f in lower):
            return p, "unreal"
        if any(f.endswith(".exe") for f in lower) and not in_skipped:
            exe_dirs.append((len(rel_parts), p))
    engine = "unknown"
    if (root / "UnityPlayer.dll").exists() or any(root.glob("*_Data/Managed")):
        engine = "unity"
    if any(d.name.lower() == "engine" for d in root.iterdir() if d.is_dir()):
        engine = "unreal"
    if exe_dirs:
        exe_dirs.sort(key=lambda t: t[0])
        return exe_dirs[0][1], engine
    return root, engine


def scan(root: str | Path, target_dir: str | Path | None = None) -> GameScan:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"Папка не найдена: {root}")
    if target_dir is None:
        target, engine = find_target_dir(root)
    else:
        target = Path(target_dir)
        _, engine = find_target_dir(root)
    s = GameScan(root=root, target_dir=target, engine=engine)

    for p, _, filenames in _walk(root):
        for f in filenames:
            lf = f.lower()
            if lf in TECH_FILES:
                s.tech.setdefault(lf, []).append(p / f)

    if target.is_dir():
        names = {f.name.lower(): f for f in target.iterdir() if f.is_file()}
        s.exes = sorted(n for n in names if n.endswith(".exe"))
        s.existing_proxies = [n for n in PROXY_NAMES if n in names]
        s.optiscaler_present = "optiscaler.ini" in names
        s.installed_by_us = (target / "_fg_injector_backup" / "manifest.json").exists()
    return s
