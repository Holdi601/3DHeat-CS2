"""The standalone spec on a synthetic CS2 install (tiny fake files, no game data)."""

from __future__ import annotations

import dataclasses
import json
import os
import struct
from pathlib import Path

import pytest

from heat3d_cs2 import cli, standalone_spec as S
from heat3d_cs2.app import entry


def glb(payload: bytes = b"") -> bytes:
    """A whole glTF 2.0 binary carrying `payload` (the app refuses an empty or broken .glb)."""
    js = b'{"asset":{"version":"2.0"}}' + b" " * 1
    b = payload + b"\0" * (-len(payload) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(b), 0x004E4942) + b
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "appdata"))
    monkeypatch.setenv("HEAT3D_LEVELS", str(tmp_path / "levels"))
    monkeypatch.setenv("HEAT3D_NO_UPDATE", "1")


def install(tmp_path: Path) -> Path:
    root = tmp_path / "Counter-Strike Global Offensive"
    csgo = root / "game" / "csgo"
    (csgo / "maps").mkdir(parents=True)
    (csgo / "pak01_dir.vpk").write_bytes(b"pak")
    (csgo / "gameinfo.gi").write_text("x")
    (csgo / "steam.inf").write_text("ClientVersion=99\nPatchVersion=1.2.3\n")
    for name in ("de_alpha", "cs_bravo", "lobby_mapveto", "de_alpha_vanity"):
        (csgo / "maps" / f"{name}.vpk").write_bytes(name.encode())
    return root


def fake_map(argv):
    """`heat3d_cs2 map|layouts` without Source2Viewer: writes a placeholder."""
    out = Path(argv[argv.index("-o") + 1])
    if argv[0] == "map":
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(glb(argv[1].encode()))
    else:
        (out / f"{argv[1]}.layouts.json").write_text("{}")
    return 0


def spec_on(root: Path):
    g = dataclasses.replace(S.SPEC.games[0], find=lambda given: root)
    return dataclasses.replace(S.SPEC, games=[g])


def test_find_maps_build(tmp_path):
    root = install(tmp_path)
    assert S._find(str(root)) == root
    assert S._find(str(root / "game" / "csgo")) == root
    assert S._find(str(tmp_path / "nowhere")) is None
    assert [m.id for m in S._maps(root)] == ["cs_bravo", "de_alpha"]
    assert S._build(root) == "1.2.3-99"


def test_extract_writes_level_and_layouts(tmp_path, monkeypatch):
    root = install(tmp_path)
    monkeypatch.setattr(cli, "main", fake_map)
    m = S._maps(root)[1]
    out = tmp_path / "levels" / "cs2"
    files = S._extract(root, m, out, print)
    assert [f.name for f in files] == ["de_alpha.glb", "de_alpha.layouts.json"]


def test_install_that_gains_a_map(tmp_path, monkeypatch, capsys):
    root = install(tmp_path)
    monkeypatch.setattr(cli, "main", fake_map)
    spec = spec_on(root)

    def status():
        entry.main(spec, ["status", "--json"])
        g = json.loads(capsys.readouterr().out)["games"][0]
        return g, {m["id"]: m["state"] for m in g["maps"]}

    g, states = status()
    assert g["found"] and g["build"] == "1.2.3-99" and states == {"cs_bravo": "new", "de_alpha": "new"}
    assert entry.main(spec, ["extract", "--new", "--progress-json"]) == 0
    capsys.readouterr()
    man = json.loads((tmp_path / "levels" / "cs2" / ".heat3d-extract.json").read_text())
    assert man["entries"]["de_alpha"]["outputs"] == ["cs2/de_alpha.glb", "cs2/de_alpha.layouts.json"]
    assert "game/csgo/maps/de_alpha.vpk" in man["entries"]["de_alpha"]["sources"]

    # A game update brings a map: it is the only new one.
    (root / "game" / "csgo" / "maps" / "de_charlie.vpk").write_bytes(b"c")
    _, states = status()
    assert states == {"cs_bravo": "current", "de_alpha": "current", "de_charlie": "new"}


def test_tasks_and_tools():
    assert S.SPEC.version == (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
    argv = S.SPEC.tasks[0].argv({"src": "in", "out": "o"}, Path("levels"))
    assert argv == ["heat3d_cs2", "demos", "in", "-o", "o"]
    assert entry.run_tool(S.SPEC, "heat3d_cs2", ["--help"]) == 0


def vpk(files: dict[str, bytes]) -> bytes:
    """A version 1 Valve package holding `files` in its directory tree (each file's bytes as its preload)."""
    import struct

    tree = {}
    for path, data in files.items():
        folder, _, name = path.rpartition("/")
        stem, _, ext = name.rpartition(".")
        tree.setdefault(ext, {}).setdefault(folder or " ", []).append((stem, data))
    out = b""
    for ext, folders in tree.items():
        out += ext.encode() + b"\0"
        for folder, names in folders.items():
            out += folder.encode() + b"\0"
            for stem, data in names:
                out += stem.encode() + b"\0" + struct.pack("<IHHIIH", 0, len(data), 0x7FFF, 0, 0, 0xFFFF) + data
            out += b"\0"
        out += b"\0"
    out += b"\0"
    return struct.pack("<III", 0x55AA1234, 1, len(out)) + out


GAMEMODES = b'''"GameModes.txt" { "mapgroups" {
  "mg_active" { "maps" { "de_alpha" "" } }
  "mg_rush_001" { "maps" { "rush_001" "" } }
  "mg_lobby" { "maps" { "lobby_mapveto" "" "training1" "" } } }
  "maps" { "rush_001" { "nameID" "#SFUI_Map_rush_001" } "de_alpha" { "nameID" "#SFUI_Map_de_alpha" } } }'''
ENGLISH = b'"lang" { "Tokens" { "SFUI_Map_rush_001" "Complex" "SFUI_Map_de_alpha" "Alpha" } }'
ITEMS = b'''"items_game" { "prefabs" { "grenade" { "item_class" "weapon_hegrenade" } }
  "items" {
    "7" { "name" "weapon_ak47" "baseitem" "1" "item_name" "#SFUI_WPNHUD_AK47" }
    "44" { "name" "weapon_hegrenade" "prefab" "grenade" "baseitem" "1" }
    "55" { "name" "item_defuser" }
    "41" { "name" "weapon_knifegg" "baseitem" "0" }
    "9000" { "name" "weapon_ak47" "baseitem" "0" }
    "5036" { "name" "customplayer_ctm_sas" "model_player" "agents/models/ctm_sas/ctm_sas.vmdl" }
    "5037" { "name" "customplayer_spectator" "model_player" "models/x.vmdl" }
    "1209" { "name" "sticker" }
  } }'''


def real_install(tmp_path: Path) -> Path:
    root = install(tmp_path)
    csgo = root / "game" / "csgo"
    (csgo / "pak01_dir.vpk").write_bytes(vpk({"gamemodes.txt": GAMEMODES, "resource/csgo_english.txt": ENGLISH,
                                               "scripts/items/items_game.txt": ITEMS}))
    for name in ("rush_001", "training1", "graphics_settings", "workshop_preview_alpha"):
        (csgo / "maps" / f"{name}.vpk").write_bytes(name.encode())
    return root


def test_maps_of_the_map_groups(tmp_path):
    """A mode's map without a known prefix (Rush's `rush_001`) is a map; the lobby and training are not."""
    root = real_install(tmp_path)
    maps = {m.id: m.note for m in S._maps(root)}
    assert maps == {"cs_bravo": "", "de_alpha": "Alpha", "rush_001": "Complex"}


def test_catalogue_items_and_contents(tmp_path):
    root = real_install(tmp_path)
    # Every gun, grenade, kit item and the arms race's golden knife; each once; agents with an agent's body.
    assert S._catalog_items(root) == {"weapon": ["item_defuser", "weapon_ak47", "weapon_hegrenade", "weapon_knifegg"],
                                      "person": ["ctm_sas"]}
    contents = S._contents(root)
    assert [(c.id, c.kind) for c in contents] == [("catalog", "catalog"), ("models", "models")]
    assert contents[0].sources == [root / "game" / "csgo" / "pak01_dir.vpk"]
    out = tmp_path / "levels" / "cs2"
    assert S._existing(out, contents[0]) == [out / "catalog.json"]
    assert S._existing(out, contents[1]) == [tmp_path / "levels" / "model-packs" / "cs2" / "model-pack.json"]
    assert S._existing(out, S._maps(root)[0]) == [out / "cs_bravo.glb"]


def test_status_lists_the_new_items(tmp_path, capsys):
    """An untracked catalogue lacking an item: the catalogue is outdated and the item new."""
    root = real_install(tmp_path)
    out = tmp_path / "levels" / "cs2"
    out.mkdir(parents=True)
    (out / "catalog.json").write_text(json.dumps({"format": "3dheat-catalog", "items": [
        {"id": "weapon_ak47", "kind": "weapon"}, {"id": "weapon_hegrenade", "kind": "weapon"},
        {"id": "item_defuser", "kind": "weapon"}, {"id": "ctm_sas", "kind": "person"}]}))
    os.utime(out / "catalog.json", (1, 1))  # older than the game files: outdated
    entry.main(spec_on(root), ["status", "--json"])
    g = json.loads(capsys.readouterr().out)["games"][0]
    assert {c["id"]: c["state"] for c in g["content"]} == {"catalog": "outdated", "models": "new"}
    assert g["items"]["new"] == {"weapon": ["weapon_knifegg"]} and g["items"]["new_count"] == 1
