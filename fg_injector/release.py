"""Download and unpack the latest OptiScaler release from GitHub at runtime.

We never ship OptiScaler (GPL-3.0) or any NVIDIA/AMD/Intel binaries with this
app: the user's machine fetches the official release archive directly.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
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


SEVENZR_URL = "https://www.7-zip.org/a/7zr.exe"  # official standalone 7-Zip console (.7z only)


def _run(cmd: list[str]) -> None:
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or f"код {r.returncode}").strip()[-400:])


def seven_zip_tools() -> list[tuple[str, list[str]]]:
    """External extractors that understand .7z with BCJ2 (py7zr does not).

    Returns (label, argv prefix); the archive and output dir are appended.
    """
    tools: list[tuple[str, list[str]]] = []
    seen = set()

    def add(label, exe, kind):
        if exe and os.path.isfile(exe) and os.path.normcase(exe) not in seen:
            seen.add(os.path.normcase(exe))
            tools.append((label, [exe, kind]))

    for name in ("7z", "7zz", "7za", "7zr"):
        add(f"{name} (PATH)", shutil.which(name), "7z")
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env)
        if base:
            add("7-Zip", os.path.join(base, "7-Zip", "7z.exe"), "7z")
    cached = cache_dir().parent / "7zr.exe"
    add("7zr.exe (скачан ранее)", str(cached), "7z")
    # libarchive's tar: on Windows 11 System32\tar.exe reads 7z archives
    add("bsdtar", shutil.which("bsdtar"), "tar")
    if sys.platform == "win32":
        add("Windows tar", os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe"), "tar")
    return tools


def _extract_with(tool: list[str], archive: Path, out_dir: Path) -> None:
    exe, kind = tool
    if kind == "7z":
        _run([exe, "x", "-y", "-bd", f"-o{out_dir}", str(archive)])
    else:
        _run([exe, "-xf", str(archive), "-C", str(out_dir)])


def download_7zr(log=None) -> Path:
    dest = cache_dir().parent / "7zr.exe"
    if log:
        log("Скачиваю 7zr.exe с 7-zip.org для распаковки…")
    tmp = dest.with_suffix(".part")
    with _get(SEVENZR_URL, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if tmp.read_bytes()[:2] != b"MZ":
        tmp.unlink()
        raise RuntimeError("Скачанный 7zr.exe повреждён")
    tmp.replace(dest)
    return dest


def _reset(out_dir: Path) -> None:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)


def _check_inside(out_dir: Path) -> None:
    base = out_dir.resolve()
    for p in out_dir.rglob("*"):
        r = p.resolve()
        if r != base and not str(r).startswith(str(base) + os.sep):
            raise RuntimeError(f"Подозрительный путь в архиве: {p}")


def extract_7z(archive: Path, out_dir: Path, log=None) -> None:
    errors = []
    try:
        import py7zr

        with py7zr.SevenZipFile(archive) as z:
            for n in z.getnames():
                _safe_target(out_dir, n)
            z.extractall(out_dir)
        return
    except Exception as e:  # BCJ2 and friends are not supported by py7zr
        if isinstance(e, RuntimeError) and "Подозрительный" in str(e):
            raise
        errors.append(f"py7zr: {e}")

    tools = seven_zip_tools()
    if sys.platform == "win32" and not any("7zr" in t[0] or "7-Zip" in t[0] for t in tools):
        try:
            tools.insert(0, ("7zr.exe", [str(download_7zr(log)), "7z"]))
        except Exception as e:
            errors.append(f"скачивание 7zr.exe: {e}")
    for label, tool in tools:
        _reset(out_dir)
        try:
            if log:
                log(f"Распаковываю через {label}…")
            _extract_with(tool, archive, out_dir)
            _check_inside(out_dir)
            return
        except RuntimeError as e:
            if "Подозрительный" in str(e):
                raise
            errors.append(f"{label}: {e}")
        except OSError as e:
            errors.append(f"{label}: {e}")
    raise RuntimeError("Не удалось распаковать архив. Установи 7-Zip (7-zip.org) и попробуй снова.\n"
                       + "\n".join(errors))


def extract(archive: Path, out_dir: Path, log=None) -> Path:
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
        extract_7z(archive, out_dir, log)
    else:
        raise RuntimeError(f"Неизвестный формат архива: {archive.name}")
    return find_payload_root(out_dir)


def find_payload_root(out_dir: Path) -> Path:
    for p in sorted(out_dir.rglob("*"), key=lambda x: len(x.parts)):
        if p.is_file() and p.name.lower() == "optiscaler.dll":
            return p.parent
    raise RuntimeError("В архиве не найден OptiScaler.dll")
