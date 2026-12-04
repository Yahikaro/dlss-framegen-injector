"""Download and unpack the latest OptiScaler release from GitHub at runtime.

We never ship OptiScaler (GPL-3.0) or any NVIDIA/AMD/Intel binaries with this
app: the user's machine fetches the official release archive directly.
"""
from __future__ import annotations

import json
import os
import shutil
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

REPO = "optiscaler/OptiScaler"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
USER_AGENT = "fg-injector"
ARCHIVE_EXT = (".7z", ".zip")


@dataclass
class Release:
    tag: str
    asset_name: str
    url: str
    size: int
    page: str


def pick_asset(assets: list[dict]) -> dict | None:
    archives = [a for a in assets if a.get("name", "").lower().endswith(ARCHIVE_EXT)]
    named = [a for a in archives if "optiscaler" in a["name"].lower()]
    pool = named or archives
    if not pool:
        return None
    # prefer the biggest archive: the full package, not a sidecar/plugin
    return max(pool, key=lambda a: a.get("size", 0))


def _get(url: str, timeout: float = 30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch_latest() -> Release:
    with _get(API_LATEST) as r:
        data = json.load(r)
    asset = pick_asset(data.get("assets", []))
    if asset is None:
        raise RuntimeError(f"В релизе {data.get('tag_name')} нет архива OptiScaler")
    return Release(
        tag=data["tag_name"],
        asset_name=asset["name"],
        url=asset["browser_download_url"],
        size=asset.get("size", 0),
        page=data.get("html_url", f"https://github.com/{REPO}/releases"),
    )


def cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(Path.home(), ".cache")
    p = Path(base) / "FGInjector" / "cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def download(rel: Release, progress: Callable[[int, int], None] | None = None) -> Path:
    dest_dir = cache_dir() / rel.tag
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / rel.asset_name
    if dest.exists() and (rel.size == 0 or dest.stat().st_size == rel.size):
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    with _get(rel.url, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or rel.size or 0)
        done = 0
        while chunk := r.read(1 << 16):
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    tmp.replace(dest)
    return dest


def _safe_target(base: Path, name: str) -> Path:
    target = (base / name).resolve()
    if not str(target).startswith(str(base.resolve()) + os.sep) and target != base.resolve():
        raise RuntimeError(f"Подозрительный путь в архиве: {name}")
    return target


def extract(archive: Path, out_dir: Path) -> Path:
    """Unpack ``archive`` into a fresh ``out_dir`` and return the payload root
    (the folder that holds OptiScaler.dll)."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    name = archive.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                _safe_target(out_dir, n)
            z.extractall(out_dir)
    elif name.endswith(".7z"):
        import py7zr

        with py7zr.SevenZipFile(archive) as z:
            for n in z.getnames():
                _safe_target(out_dir, n)
            z.extractall(out_dir)
    else:
        raise RuntimeError(f"Неизвестный формат архива: {archive.name}")
    return find_payload_root(out_dir)


def find_payload_root(out_dir: Path) -> Path:
    for p in sorted(out_dir.rglob("*"), key=lambda x: len(x.parts)):
        if p.is_file() and p.name.lower() == "optiscaler.dll":
            return p.parent
    raise RuntimeError("В архиве не найден OptiScaler.dll")
