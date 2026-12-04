"""Copy the mod into a game folder with a full backup, and undo it."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from . import ini
from .detect import PROXY_NAMES

BACKUP_DIR = "_fg_injector_backup"
MANIFEST = "manifest.json"

# Files from the release archive that should not land in the game folder
SKIP_FILES = {"setup_windows.bat", "setup_linux.sh"}


class InstallError(RuntimeError):
    pass


def manifest_path(target: Path) -> Path:
    return Path(target) / BACKUP_DIR / MANIFEST


def is_installed(target: Path) -> bool:
    return manifest_path(target).exists()


def read_manifest(target: Path) -> dict:
    return json.loads(manifest_path(target).read_text(encoding="utf-8"))


def _payload_files(payload: Path) -> list[Path]:
    files = []
    for p in sorted(payload.rglob("*")):
        if p.is_file() and p.name.lower() not in SKIP_FILES and not p.name.startswith("!!"):
            files.append(p.relative_to(payload))
    return files


def install(payload: Path, target: Path, proxy_name: str = "dxgi.dll",
            mode: str = "manual", version: str = "", log=print) -> dict:
    payload, target = Path(payload), Path(target)
    if proxy_name.lower() not in PROXY_NAMES:
        raise InstallError(f"Неподдерживаемое имя DLL: {proxy_name}")
    if mode not in ini.MODES:
        raise InstallError(f"Неизвестный режим: {mode}")
    if not target.is_dir():
        raise InstallError(f"Папка игры не найдена: {target}")
    if is_installed(target):
        raise InstallError("Мод уже установлен этой программой. Сначала нажми «Удалить».")
    if not (payload / "OptiScaler.dll").exists():
        raise InstallError("В пакете нет OptiScaler.dll")

    backup = target / BACKUP_DIR
    backup.mkdir()
    manifest = {
        "tool": "fg-injector",
        "optiscaler_version": version,
        "proxy_name": proxy_name,
        "mode": mode,
        "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "files": [],        # relative paths we wrote into the game folder
        "backed_up": [],    # relative paths whose originals live in backup/
        "created_dirs": [],
    }

    def save():
        manifest_path(target).write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    save()
    try:
        for rel in _payload_files(payload):
            dest_rel = Path(proxy_name) if str(rel).lower() == "optiscaler.dll" else rel
            dest = target / dest_rel
            # remember directories we create so we can remove them later
            missing = []
            d = dest.parent
            while d != target and not d.exists():
                missing.append(d)
                d = d.parent
            for d in reversed(missing):
                d.mkdir()
                manifest["created_dirs"].append(str(d.relative_to(target)))
            if dest.exists():
                bpath = backup / dest_rel
                bpath.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, bpath)
                manifest["backed_up"].append(str(dest_rel))
                log(f"бэкап: {dest_rel}")
            shutil.copy2(payload / rel, dest)
            manifest["files"].append(str(dest_rel))
            save()
        log(f"OptiScaler.dll -> {proxy_name}")

        ini_path = target / "OptiScaler.ini"
        if ini.MODES[mode] and ini_path.exists():
            text = ini_path.read_text(encoding="utf-8", errors="replace")
            ini_path.write_text(ini.set_values(text, ini.MODES[mode]), encoding="utf-8")
            log(f"OptiScaler.ini: режим «{mode}»")
    except Exception:
        log("ошибка, откатываю изменения…")
        uninstall(target, log=log)
        raise
    save()
    return manifest


def uninstall(target: Path, log=print) -> None:
    target = Path(target)
    if not is_installed(target):
        raise InstallError("Установка этой программой не найдена в этой папке.")
    m = read_manifest(target)
    backup = target / BACKUP_DIR
    for rel in m["files"]:
        p = target / rel
        if p.exists():
            p.unlink()
    for rel in m["backed_up"]:
        src = backup / rel
        if src.exists():
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target / rel)
            log(f"восстановлен: {rel}")
    for rel in sorted(m["created_dirs"], key=lambda r: -len(Path(r).parts)):
        d = target / rel
        # OptiScaler may write logs/caches here; only remove what is empty
        try:
            d.rmdir()
        except OSError:
            log(f"папка не пустая, оставлена: {rel}")
    shutil.rmtree(backup)
    log("мод удалён, оригинальные файлы на месте")
