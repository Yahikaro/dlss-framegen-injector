import io
import zipfile
from pathlib import Path

import pytest

from fg_injector import detect, ini, installer, release


def touch(p: Path, data: bytes = b"x"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


# ---------------------------------------------------------------- detect
def make_ue_game(root: Path):
    touch(root / "Subnautica2.exe")
    touch(root / "Engine" / "Binaries" / "Win64" / "CrashReportClient.exe")
    win64 = root / "Subnautica2" / "Binaries" / "Win64"
    touch(win64 / "Subnautica2-Win64-Shipping.exe")
    touch(win64 / "sl.interposer.dll")
    touch(win64 / "sl.dlss_g.dll")
    touch(root / "Engine" / "Plugins" / "DLSS" / "Binaries" / "nvngx_dlss.dll")
    return win64


def test_detect_unreal_with_dlssg(tmp_path):
    win64 = make_ue_game(tmp_path)
    s = detect.scan(tmp_path)
    assert s.target_dir == win64
    assert s.engine == "unreal"
    assert s.has_dlss_fg and s.has_upscaler
    assert s.recommended_mode() == "dlssg"
    assert s.exes == ["Subnautica2-Win64-Shipping.exe"]
    assert s.compat == "✔ DLSS FG"


def test_detect_plain_game_and_proxy_conflict(tmp_path):
    touch(tmp_path / "bin" / "x64" / "game.exe")
    touch(tmp_path / "bin" / "x64" / "dxgi.dll")  # e.g. ReShade
    touch(tmp_path / "bin" / "x64" / "libxess.dll")
    s = detect.scan(tmp_path)
    assert s.target_dir == tmp_path / "bin" / "x64"
    assert s.recommended_mode() == "upscaler"
    assert s.existing_proxies == ["dxgi.dll"]
    assert s.free_proxy_name() == "winmm.dll"


def test_detect_missing_folder(tmp_path):
    with pytest.raises(FileNotFoundError):
        detect.scan(tmp_path / "nope")


# ---------------------------------------------------------------- ini
INI = """; header
[FrameGen]
; comment
Enabled=auto
FGInput=auto

[Spoofing]
Dxgi=auto
"""


def test_ini_set_values_keeps_comments_and_adds_missing():
    out = ini.set_values(INI, {"FrameGen": {"Enabled": "true", "FGInput": "dlssg", "FGOutput": "fsrfg"},
                               "New": {"A": "1"}})
    assert "; comment" in out and "; header" in out
    assert ini.get_value(out, "FrameGen", "FGInput") == "dlssg"
    assert ini.get_value(out, "framegen", "fgoutput") == "fsrfg"
    assert ini.get_value(out, "Spoofing", "Dxgi") == "auto"
    assert ini.get_value(out, "New", "A") == "1"
    # FGOutput goes into FrameGen, before the blank line
    fg_block = out.split("[Spoofing]")[0]
    assert "FGOutput=fsrfg" in fg_block


def test_ini_crlf_preserved():
    out = ini.set_values(INI.replace("\n", "\r\n"), {"FrameGen": {"Enabled": "true"}})
    assert "\r\n" in out and "\n" not in out.replace("\r\n", "")


# ---------------------------------------------------------------- installer
def make_payload(root: Path) -> Path:
    touch(root / "OptiScaler.dll", b"opti")
    (root / "OptiScaler.ini").write_text(INI)
    touch(root / "fakenvapi.dll")
    touch(root / "dlssg_to_fsr3_amd_is_better.dll")
    touch(root / "D3D12_Optiscaler" / "D3D12Core.dll")
    touch(root / "setup_windows.bat")
    return root


def test_install_and_uninstall_roundtrip(tmp_path):
    payload = make_payload(tmp_path / "payload")
    game = tmp_path / "game"
    touch(game / "game.exe")
    touch(game / "dxgi.dll", b"reshade")
    (game / "OptiScaler.ini").write_text("old manual install")

    m = installer.install(payload, game, "dxgi.dll", "dlssg", "v0.9.4", log=lambda *_: None)
    assert (game / "dxgi.dll").read_bytes() == b"opti"
    assert not (game / "OptiScaler.dll").exists()
    assert not (game / "setup_windows.bat").exists()
    assert (game / "D3D12_Optiscaler" / "D3D12Core.dll").exists()
    text = (game / "OptiScaler.ini").read_text()
    assert ini.get_value(text, "FrameGen", "FGInput") == "dlssg"
    assert set(m["backed_up"]) == {"dxgi.dll", "OptiScaler.ini"}
    assert installer.is_installed(game)

    with pytest.raises(installer.InstallError):
        installer.install(payload, game, "dxgi.dll", "dlssg", log=lambda *_: None)

    installer.uninstall(game, log=lambda *_: None)
    assert (game / "dxgi.dll").read_bytes() == b"reshade"
    assert (game / "OptiScaler.ini").read_text() == "old manual install"
    assert not (game / "fakenvapi.dll").exists()
    assert not (game / "D3D12_Optiscaler").exists()
    assert not (game / installer.BACKUP_DIR).exists()
    assert sorted(p.name for p in game.iterdir()) == ["OptiScaler.ini", "dxgi.dll", "game.exe"]


def test_install_rejects_bad_proxy(tmp_path):
    payload = make_payload(tmp_path / "payload")
    (tmp_path / "game").mkdir()
    with pytest.raises(installer.InstallError):
        installer.install(payload, tmp_path / "game", "evil.dll", log=lambda *_: None)


def test_install_rolls_back_on_failure(tmp_path, monkeypatch):
    payload = make_payload(tmp_path / "payload")
    game = tmp_path / "game"
    touch(game / "dxgi.dll", b"orig")
    real_copy = installer.shutil.copy2
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 4:
            raise OSError("disk full")
        return real_copy(src, dst)

    monkeypatch.setattr(installer.shutil, "copy2", flaky)
    with pytest.raises(OSError):
        installer.install(payload, game, "dxgi.dll", log=lambda *_: None)
    monkeypatch.setattr(installer.shutil, "copy2", real_copy)
    assert (game / "dxgi.dll").read_bytes() == b"orig"
    assert not installer.is_installed(game)
    assert sorted(p.name for p in game.iterdir()) == ["dxgi.dll"]


# ---------------------------------------------------------------- release
def test_pick_asset_prefers_optiscaler_archive():
    assets = [
        {"name": "OptiPatcher.asi", "size": 10},
        {"name": "Optiscaler_0.9.4-final.7z", "size": 50_000_000},
        {"name": "source.zip", "size": 90_000_000},
    ]
    assert release.pick_asset(assets)["name"] == "Optiscaler_0.9.4-final.7z"
    assert release.pick_asset([{"name": "x.txt"}]) is None


def test_extract_zip_finds_payload_root(tmp_path):
    arc = tmp_path / "Optiscaler.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("Optiscaler_0.9.4/OptiScaler.dll", b"opti")
        z.writestr("Optiscaler_0.9.4/OptiScaler.ini", "[FrameGen]\n")
    root = release.extract(arc, tmp_path / "out")
    assert root.name == "Optiscaler_0.9.4"


def test_extract_rejects_path_traversal(tmp_path):
    arc = tmp_path / "bad.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("../evil.dll", b"x")
    with pytest.raises(RuntimeError):
        release.extract(arc, tmp_path / "out")


def test_extract_7z(tmp_path):
    py7zr = pytest.importorskip("py7zr")
    src = tmp_path / "src"
    touch(src / "OptiScaler.dll", b"opti")
    arc = tmp_path / "Optiscaler.7z"
    with py7zr.SevenZipFile(arc, "w") as z:
        z.writeall(src, arcname="pkg")
    root = release.extract(arc, tmp_path / "out")
    assert (root / "OptiScaler.dll").read_bytes() == b"opti"


def _bcj2_archive(tmp_path: Path) -> Path:
    import shutil
    import subprocess

    exe = shutil.which("7z") or shutil.which("7zz")
    if not exe:
        pytest.skip("7-Zip CLI not available")
    src = tmp_path / "pkg"
    touch(src / "OptiScaler.dll", b"MZ" + b"\xe8\x00\x00\x00\x00" * 4000)
    touch(src / "D3D12_Optiscaler" / "D3D12Core.dll", b"core")
    arc = tmp_path / "Optiscaler_bcj2.7z"
    subprocess.run([exe, "a", "-bd", "-mf=BCJ2", str(arc), "."], cwd=src, check=True, capture_output=True)
    return arc


def test_extract_7z_bcj2_falls_back_to_external_tool(tmp_path):
    arc = _bcj2_archive(tmp_path)
    py7zr = pytest.importorskip("py7zr")
    with pytest.raises(Exception):
        with py7zr.SevenZipFile(arc) as z:
            z.extractall(tmp_path / "direct")
    logs = []
    root = release.extract(arc, tmp_path / "out", log=logs.append)
    assert (root / "OptiScaler.dll").read_bytes().startswith(b"MZ")
    assert (root / "D3D12_Optiscaler" / "D3D12Core.dll").exists()
    assert any("Распаковываю через" in m for m in logs)


def test_extract_7z_reports_all_failures(tmp_path, monkeypatch):
    arc = _bcj2_archive(tmp_path)
    monkeypatch.setattr(release, "seven_zip_tools", lambda: [])
    monkeypatch.setattr(release.sys, "platform", "linux")
    with pytest.raises(RuntimeError, match="Установи 7-Zip"):
        release.extract(arc, tmp_path / "out")


def test_real_optiscaler_archive(tmp_path):
    """Set OPTISCALER_ARCHIVE to a downloaded release .7z to run this."""
    import os

    p = os.environ.get("OPTISCALER_ARCHIVE")
    if not p:
        pytest.skip("OPTISCALER_ARCHIVE not set")
    root = release.extract(Path(p), tmp_path / "out")
    for f in ("OptiScaler.dll", "OptiScaler.ini", "fakenvapi.dll", "dlssg_to_fsr3_amd_is_better.dll"):
        assert (root / f).exists(), f
    game = tmp_path / "game"
    touch(game / "game.exe")
    installer.install(root, game, "dxgi.dll", "dlssg", "real", log=lambda *_: None)
    assert ini.get_value((game / "OptiScaler.ini").read_text(encoding="utf-8"), "FrameGen", "FGInput") == "dlssg"
    installer.uninstall(game, log=lambda *_: None)
    assert sorted(x.name for x in game.iterdir()) == ["game.exe"]
