import json
import struct
from pathlib import Path

from fg_injector import detect, library, pe


def touch(p: Path, data: bytes = b"x"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


# ---------------------------------------------------------------- PE
def make_pe(imports: list[str], delay: list[str] = ()) -> bytes:
    """Build a minimal PE32+ with one section holding import descriptors."""
    sec_rva, sec_raw = 0x1000, 0x200
    body = bytearray(0x400)
    names_at = 0x200
    name_rvas = []
    o = names_at
    for n in list(imports) + list(delay):
        body[o:o + len(n)] = n.encode()
        name_rvas.append(sec_rva + o)
        o += len(n) + 1
    imp = b"".join(struct.pack("<IIIII", 0, 0, 0, r, 0) for r in name_rvas[:len(imports)]) + b"\0" * 20
    dly = b"".join(struct.pack("<IIIIIIII", 1, r, 0, 0, 0, 0, 0, 0)
                   for r in name_rvas[len(imports):]) + b"\0" * 32
    body[0:len(imp)] = imp
    body[0x100:0x100 + len(dly)] = dly

    hdr = bytearray(sec_raw)
    hdr[0:2] = b"MZ"
    struct.pack_into("<I", hdr, 0x3C, 0x40)
    hdr[0x40:0x44] = b"PE\0\0"
    opt_size = 240
    struct.pack_into("<HHIIIHH", hdr, 0x44, 0x8664, 1, 0, 0, 0, opt_size, 0x22)
    opt = 0x58
    struct.pack_into("<H", hdr, opt, 0x20B)
    dd = opt + 112
    struct.pack_into("<II", hdr, dd + 1 * 8, sec_rva, len(imp))
    struct.pack_into("<II", hdr, dd + 13 * 8, sec_rva + 0x100, len(dly))
    sec = opt + opt_size
    hdr[sec:sec + 8] = b".rdata\0\0"
    struct.pack_into("<IIII", hdr, sec + 8, len(body), sec_rva, len(body), sec_raw)
    return bytes(hdr) + bytes(body)


def test_pe_imports_and_api(tmp_path):
    exe = touch(tmp_path / "game.exe", make_pe(["KERNEL32.dll", "d3d12.dll"], ["vulkan-1.dll"]))
    assert pe.imported_dlls(exe) == {"kernel32.dll", "d3d12.dll", "vulkan-1.dll"}
    assert pe.graphics_apis(exe) == ["DX12", "Vulkan"]
    assert pe.graphics_apis(touch(tmp_path / "junk.exe", b"nope")) == []


def test_scan_reports_dx11_game(tmp_path):
    touch(tmp_path / "game.exe", make_pe(["d3d11.dll"]))
    touch(tmp_path / "nvngx_dlss.dll")
    s = detect.scan(tmp_path)
    assert s.apis == ["DX11"]
    assert s.compat == "~ DLSS (DX11, не DX12)"


# ---------------------------------------------------------------- Steam
LIBFOLDERS = r'''
"libraryfolders"
{
	"0"
	{
		"path"		"%s"
		"apps" { "1" "2" }
	}
	"1"
	{
		"path"		"%s"
	}
}
'''

ACF = '''
"AppState"
{
	"appid"		"%s"
	"name"		"%s"
	"installdir"		"%s"
}
'''


def test_parse_vdf_nested_and_escapes():
    d = library.parse_vdf('"a" { "path" "D:\\\\Games" "b" { "c" "1" } }')
    assert d == {"a": {"path": "D:\\Games", "b": {"c": "1"}}}


def test_steam_games_across_libraries(tmp_path):
    steam = tmp_path / "Steam"
    lib2 = tmp_path / "SteamLibrary"
    (steam / "steamapps").mkdir(parents=True)
    (lib2 / "steamapps").mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        LIBFOLDERS % (str(steam).replace("\\", "\\\\"), str(lib2).replace("\\", "\\\\")))
    for lib, appid, name, inst in [(steam, 1, "Cyberpunk 2077", "Cyberpunk 2077"),
                                   (lib2, 2, "Subnautica 2", "Subnautica2"),
                                   (lib2, 3, "Steamworks Common Redistributables", "Steamworks Shared"),
                                   (lib2, 4, "Not Installed", "Missing")]:
        (lib / "steamapps" / f"appmanifest_{appid}.acf").write_text(ACF % (appid, name, inst))
        if inst != "Missing":
            (lib / "steamapps" / "common" / inst).mkdir(parents=True)
    games = library.steam_games(steam)
    assert sorted(g.name for g in games) == ["Cyberpunk 2077", "Subnautica 2"]
    assert all(g.source == "Steam" for g in games)


# ---------------------------------------------------------------- Epic / folders
def test_epic_games(tmp_path):
    game = tmp_path / "Games" / "Alan Wake 2"
    game.mkdir(parents=True)
    man = tmp_path / "Manifests"
    man.mkdir()
    (man / "a.item").write_text(json.dumps({"DisplayName": "Alan Wake 2", "InstallLocation": str(game),
                                            "AppCategories": ["public", "games"]}))
    (man / "b.item").write_text(json.dumps({"DisplayName": "UE Editor", "InstallLocation": str(game),
                                            "AppCategories": ["engines"]}))
    (man / "c.item").write_text("{broken")
    games = library.epic_games(man)
    assert [(g.name, g.source) for g in games] == [("Alan Wake 2", "Epic")]


def test_folder_games_xbox_layout(tmp_path):
    touch(tmp_path / "Forza Horizon 5" / "Content" / "ForzaHorizon5.exe")
    touch(tmp_path / "Empty" / "readme.txt")
    games = library.folder_games(tmp_path, "Xbox")
    assert [(g.name, g.path.name) for g in games] == [("Forza Horizon 5", "Content")]


def test_find_all_dedupes_and_uses_config(tmp_path, monkeypatch):
    touch(tmp_path / "MyGames" / "Indie" / "indie.exe")
    monkeypatch.setattr(library, "steam_roots", lambda: [])
    monkeypatch.setattr(library, "epic_games", lambda: [])
    monkeypatch.setattr(library, "default_folders", lambda: [])
    games = library.find_all([str(tmp_path / "MyGames")], [str(tmp_path / "MyGames" / "Indie")])
    assert [(g.name, g.source) for g in games] == [("Indie", "Своя папка")]


def test_config_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert library.load_config() == {"extra_folders": [], "extra_games": []}
    library.save_config({"extra_folders": ["D:\\Games"], "extra_games": []})
    assert library.load_config()["extra_folders"] == ["D:\\Games"]
