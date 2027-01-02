"""
The made-up example the packed program runs on a clean machine (tools/check_package.py): a small map, and a demo
of two rounds played on it by one player a side. Nothing in it comes from the game.

The map goes through a stand-in for Source2Viewer's command line: a script that copies what the real program
would export from the folder `exports`, by the name of the folder asked for.
"""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from fixtures import bitstream, demo_file, pb  # noqa: E402 - the folder is put on the path above

MAP = "de_alpha"
TICKS = 1000
#: A Steam id no account has: the first two after the base.
STEAM = 0x0110000100000001


class Bits:
    """Bits written as Source 2 reads them: the lowest first."""

    def __init__(self) -> None:
        self.value = self.size = 0

    def put(self, value: int, size: int) -> Bits:
        self.value |= (value & ((1 << size) - 1)) << self.size
        self.size += size
        return self

    def raw(self, data: bytes) -> Bits:
        return self.put(int.from_bytes(data, "little"), 8 * len(data))

    def varint(self, v: int) -> Bits:
        while v > 0x7F:
            self.put(v & 0x7F | 0x80, 8)
            v >>= 7
        return self.put(v, 8)

    def ubit(self, v: int) -> Bits:
        """Source 2's short integer: four bits, then which of 0, 4, 8 or 28 more follow."""
        k = 0 if v < 1 << 4 else 1 if v < 1 << 8 else 2 if v < 1 << 12 else 3
        return self.put(v & 15 | k << 4, 6).put(v >> 4, (0, 4, 8, 28)[k])

    def bytes(self) -> bytes:
        return self.value.to_bytes((self.size + 7) // 8, "little")


#: A field's type in the send tables, and how its value is written.
KINDS = {
    "uint": ("uint32", lambda b, v: b.varint(v)),
    "int": ("int32", lambda b, v: b.varint(v << 1 ^ v >> 31)),
    "long": ("uint64", lambda b, v: b.varint(v)),
    "float": ("float32", lambda b, v: b.raw(struct.pack("<f", v))),
    "bool": ("bool", lambda b, v: b.put(int(v), 1)),
    "text": ("CUtlString", lambda b, v: b.raw(v.encode() + b"\0")),
    "angles": ("QAngle", lambda b, v: b.raw(struct.pack("<3f", *v))),
}
BODY, RULES = "CBodyComponentBaseAnimGraph.", "CCSGameRules."
MONEY, COUNTS = "CCSPlayerController_InGameMoneyServices.", "CCSPlayerController_ActionTrackingServices."
CLASSES = {
    "CCSPlayerController": {
        "m_iszPlayerName": "text", "m_steamID": "long", "m_iTeamNum": "uint", "m_hPlayerPawn": "uint",
        MONEY + "m_iAccount": "int", COUNTS + "m_iKills": "int", COUNTS + "m_iDeaths": "int"},
    "CCSPlayerPawn": {
        **{f"{BODY}m_cell{a}": "uint" for a in "XYZ"}, **{f"{BODY}m_vec{a}": "float" for a in "XYZ"},
        "m_angEyeAngles": "angles", "m_iHealth": "int", "m_ArmorValue": "int", "m_iTeamNum": "uint", "m_lifeState": "uint",
        "m_szLastPlaceName": "text", "m_unCurrentEquipmentValue": "uint", "CCSPlayer_WeaponServices.m_hActiveWeapon": "uint"},
    "CCSGameRulesProxy": {
        RULES + "m_totalRoundsPlayed": "int", RULES + "m_iRoundWinStatus": "int", RULES + "m_eRoundWinReason": "int",
        RULES + "m_bWarmupPeriod": "bool", RULES + "m_bFreezePeriod": "bool", RULES + "m_gamePhase": "int",
        RULES + "m_nOvertimePlaying": "int"},
    "CCSTeam": {"m_iTeamNum": "uint", "m_iScore": "int", "m_szClanTeamname": "text", "m_szTeamname": "text"},
    "CAK47": {"m_iItemDefinitionIndex": "uint"},
}  # fmt: skip
#: The game events the demo announces: name -> its fields and their types (1 text, 4 short, 5 byte, 6 yes or no).
EVENTS = {
    "round_announce_match_start": {},
    "round_prestart": {},
    "round_freeze_end": {},
    "weapon_fire": {"userid": 4, "weapon": 1},
    "player_hurt": {"userid": 4, "attacker": 4, "health": 5, "dmg_health": 4, "weapon": 1},
    "player_death": {"userid": 4, "attacker": 4, "weapon": 1, "headshot": 6},
}


def _fields(b: Bits, cls: str, values: dict) -> Bits:
    """Every field of the class in order: one 0 bit each ("the next field"), 10 for the end, then the values."""
    fields = CLASSES[cls]
    b.put(0, len(fields)).put(1, 2)
    for name, kind in fields.items():
        KINDS[kind][1](b, values[name])
    return b


def entities(before: dict, now: dict) -> bytes:
    """A svc_PacketEntities of {entity index: (class, values)}: new ones created, the others written whole."""
    b, last = Bits(), -1
    for index, (cls, values) in sorted(now.items()):
        b.ubit(index - last - 1)
        last = index
        if index in before:
            b.put(0, 2)
        else:
            # The class takes as many bits as the number of classes needs: three for five of them.
            b.put(2, 2).put(list(CLASSES).index(cls), 3).put(1, 17).varint(0)
        _fields(b, cls, values)
    return pb(2, len(now)) + pb(3, int(bool(before))) + pb(7, b.bytes())


def _send_tables() -> bytes:
    symbols: list[str] = []

    def symbol(text: str) -> int:
        if text not in symbols:
            symbols.append(text)
        return symbols.index(text)

    serializers = fields = b""
    count = 0
    for cls, kinds in CLASSES.items():
        serializer = pb(1, symbol(cls)) + pb(2, 0)
        for name, kind in kinds.items():
            bits = pb(3, 32) if kind in ("float", "angles") else b""
            fields += pb(3, pb(1, symbol(KINDS[kind][0])) + pb(2, symbol(name)) + bits)
            serializer += pb(3, count)
            count += 1
        serializers += pb(1, serializer)
    data = serializers + b"".join(pb(2, s) for s in symbols) + fields
    return pb(1, Bits().varint(len(data)).raw(data).bytes())


def _string_table(name: str, rows: list[tuple[str, bytes]]) -> bytes:
    b = Bits()
    for key, value in rows:
        b.put(0b011, 3).raw(key.encode() + b"\0").put(1, 1).put(len(value), 17).raw(value)
    return pb(1, name) + pb(2, len(rows)) + pb(7, b.bytes())


def _event_list() -> bytes:
    return b"".join(
        pb(1, pb(1, k) + pb(2, name) + b"".join(pb(3, pb(1, t) + pb(2, f)) for f, t in fields.items()))
        for k, (name, fields) in enumerate(EVENTS.items(), 1))


def _event(name: str, **values) -> tuple[int, bytes]:
    """A game event: its number and its fields, each in the place its type has in the message."""
    fields = b"".join(pb(3, pb(1, t) + pb(t + 1, values[f])) for f, t in EVENTS[name].items())
    return 207, pb(1, name) + pb(2, list(EVENTS).index(name) + 1) + fields


def _place(x: float, y: float, z: float) -> dict:
    """A place as the game sends it: which 512-unit cell, and where in it."""
    out = {}
    for axis, v in zip("XYZ", (x, y, z)):
        cell = int((v + 16384) // 512)
        out[f"{BODY}m_cell{axis}"], out[f"{BODY}m_vec{axis}"] = cell, v + 16384 - cell * 512
    return out


def _world(tick: int) -> dict:
    """What stands where at a tick: two rounds won by the first team; in the first the second player dies."""
    rounds = int(tick >= 450) + int(tick >= 900)
    decided = 450 <= tick < 520 or tick >= 900
    out = {40: ("CCSGameRulesProxy", {
        RULES + "m_totalRoundsPlayed": rounds, RULES + "m_iRoundWinStatus": 2 * decided, RULES + "m_eRoundWinReason": 9 * decided,
        RULES + "m_bWarmupPeriod": False, RULES + "m_bFreezePeriod": tick < 64 or 520 <= tick < 580, RULES + "m_gamePhase": 2,
        RULES + "m_nOvertimePlaying": 0})}
    for k, (name, clan, side) in enumerate((("ace", "Alpha", "TERRORIST"), ("bob", "Bravo", "CT"))):
        dead = k == 1 and 400 <= tick < 520
        out[1 + k] = ("CCSPlayerController", {
            "m_iszPlayerName": name, "m_steamID": STEAM + k, "m_iTeamNum": 2 + k, "m_hPlayerPawn": 20 + k | 1 << 14,
            MONEY + "m_iAccount": 800, COUNTS + "m_iKills": int(k == 0 and tick >= 400), COUNTS + "m_iDeaths": int(k == 1 and tick >= 400)})
        out[20 + k] = ("CCSPlayerPawn", {
            **_place((1 - 2 * k) * (tick % 520 - 600), 50, 8), "m_angEyeAngles": (0.0, 180.0 * k, 0.0), "m_iHealth": 0 if dead else 100,
            "m_ArmorValue": 100, "m_iTeamNum": 2 + k, "m_lifeState": int(dead), "m_szLastPlaceName": "Middle",
            "m_unCurrentEquipmentValue": 800, "CCSPlayer_WeaponServices.m_hActiveWeapon": 30 + k | 1 << 14})
        out[30 + k] = ("CAK47", {"m_iItemDefinitionIndex": 7})
        out[50 + k] = ("CCSTeam", {"m_iTeamNum": 2 + k, "m_iScore": rounds * (k == 0), "m_szClanTeamname": clan, "m_szTeamname": side})
    return out


def demo(path: Path) -> Path:
    def steam(number: int, k: int) -> bytes:
        return bytes([number << 3 | 1]) + (STEAM + k).to_bytes(8, "little")

    users = [(str(k), pb(1, name) + steam(2, k) + pb(3, k) + steam(4, k)) for k, name in enumerate(("ace", "bob"))]
    # Each class' defaults: no field set (the two bits that end the list of fields).
    defaults = [(str(k), b"\1") for k in range(len(CLASSES))]
    signon = [(6, pb(1, pb(1, pb(1, "mp_maxrounds") + pb(2, "24")))),
              (40, pb(11, 8) + pb(13, 1 / 64) + pb(14, "/srv/csgo") + pb(15, MAP)),
              (44, _string_table("instancebaseline", defaults)), (44, _string_table("userinfo", users)), (205, _event_list())]
    classes = b"".join(pb(1, pb(1, k) + pb(2, cls) + pb(3, cls)) for k, cls in enumerate(CLASSES))
    header = pb(1, "PBDEMS2\0") + pb(2, 14100) + pb(3, "example") + pb(4, "SourceTV Demo") + pb(5, MAP) + pb(6, "/srv/csgo")
    frames = [(1, 0, header, False), (8, 0, pb(3, bitstream(signon)), False), (4, 0, _send_tables(), True), (5, 0, classes, False)]
    before: dict = {}
    for tick in range(0, TICKS + 1, 4):
        now = _world(tick)
        said = [(4, pb(1, tick)), (55, entities(before, now))]
        if tick == 4:
            said.append(_event("round_announce_match_start"))
        if tick in (64, 580):
            said.append(_event("round_freeze_end"))
        if tick == 520:
            said.append(_event("round_prestart"))
        if tick in (384, 392, 400):
            said.append(_event("weapon_fire", userid=0, weapon="weapon_ak47"))
            said.append(_event("player_hurt", userid=1, attacker=0, health=(400 - tick) * 4, dmg_health=34, weapon="ak47"))
        if tick == 400:
            said.append(_event("player_death", userid=1, attacker=0, weapon="ak47", headshot=1))
        frames.append((7, tick, pb(3, bitstream(said)), False))
        before = now
    body = demo_file(frames)
    end = demo_file([(2, TICKS, pb(1, TICKS / 64) + pb(2, TICKS) + pb(3, TICKS), False), (0, TICKS, b"", False)])
    path.write_bytes(body[:8] + struct.pack("<ii", len(body), 0) + body[16:] + end[16:])
    return path


# ------------------------------------------------------------------ the map


def _gl(points):
    """Game units (Z up) -> Source2Viewer's glTF metres (Y up)."""
    import numpy as np

    from heat3d_cs2.mapexport import INCH

    return (np.asarray(points, float) * INCH)[:, [1, 2, 0]]


def _textured(path: Path) -> None:
    """The map's world as Source2Viewer exports it: one textured ground, its texture as a PNG beside."""
    import numpy as np
    from PIL import Image

    path.parent.mkdir(parents=True)
    Image.new("RGBA", (16, 16), (150, 130, 100, 255)).save(path.parent / "sand_color.png")
    pos = _gl([[-1000, -1000, 0], [1000, -1000, 0], [1000, 1000, 0], [-1000, 1000, 0]]).astype(np.float32).tobytes()
    uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32).tobytes()
    blob = pos + uv + np.array([0, 1, 2, 0, 2, 3], np.uint32).tobytes()
    text = json.dumps({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "sand", "mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}]}],
        "materials": [{"name": "sand", "extras": {"vmat": {
            "Name": "materials/sand.vmat", "ShaderName": "csgo_complex.vfx", "TextureParams": {"g_tColor": "sand_color.vtex"}}}}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
                      {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC2"},
                      {"bufferView": 2, "componentType": 5125, "count": 6, "type": "SCALAR"}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 48}, {"buffer": 0, "byteOffset": 48, "byteLength": 32},
                        {"buffer": 0, "byteOffset": 80, "byteLength": 24}],
        "buffers": [{"byteLength": len(blob)}],
    }).encode()
    text += b" " * (-len(text) % 4)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(blob)) + struct.pack("<II", len(text), 0x4E4F534A) + text
                     + struct.pack("<II", len(blob), 0x004E4942) + blob)


#: The stand-in for Source2Viewer: finds `-o <folder>` and copies `exports/<that folder's name>` there; for a folder of
#: another name (`movemap` asks for a temporary one) `exports/physics`.
CMD = """@echo off\r
:next\r
if "%~1"=="" exit /b 1\r
if "%~1"=="-o" goto found\r
shift\r
goto next\r
:found\r
set "from=exports\\%~nx2"\r
if not exist "%from%" set "from=exports\\physics"\r
xcopy /e /i /q /y "%from%" "%~2"\r
exit /b 0\r
"""
SH = """while [ $# -gt 0 ] && [ "$1" != -o ]; do shift; done
from="exports/$(basename "$2")"
[ -e "$from" ] || from=exports/physics
mkdir -p "$2"
cp -R "$from/." "$2/"
exit 0
"""


def game(folder: Path) -> str:
    """A made-up install with one map, and what the stand-in exports from it; returns `--source2viewer`'s value.

    Elsewhere than on Windows the stand-in is /bin/sh, called as `sh -i <package> ...`: the made-up map's package is
    the script, as a file handed over by GitHub loses the right to be run itself."""
    import numpy as np
    from test_standalone_cs2 import real_install

    from heat3d_cs2 import glb

    csgo = real_install(folder / "cs2") / "game" / "csgo"
    (csgo / "maps" / f"{MAP}.vpk").write_bytes(SH.encode())
    exports = folder / "exports"
    (exports / "physics").mkdir(parents=True)
    quad = np.array([[0, 1, 2], [0, 2, 3]])
    floor = _gl([[-1000, -1000, 0], [1000, -1000, 0], [1000, 1000, 0], [-1000, 1000, 0]])
    wall = _gl([[-200, 200, 0], [200, 200, 0], [200, 200, 300], [-200, 200, 300]])
    glb.write(exports / "physics" / "world_physics.glb",
              [("physics_group_concrete", floor, quad), ("physics_group_wood", wall, quad)])
    _textured(exports / "world" / "maps" / MAP / "world.glb")
    if sys.platform != "win32":
        return "/bin/sh"
    (folder / "tool").mkdir()
    (folder / "tool" / "source2viewer.cmd").write_text(CMD, encoding="ascii", newline="")
    return "tool/source2viewer.cmd"


def make(folder: Path) -> dict:
    demo(folder / "one.dem")
    root = "cs2/Counter-Strike Global Offensive"
    where = ["--game", root, "--source2viewer", game(folder)]
    # Two weapons' numbers, as Source2Viewer prints them: given by file, so the catalogue asks nothing of it.
    (folder / "weapons.vdata").write_text(
        "{\n\tweapon_ak47 = \n\t{\n\t\tm_nPrice = 2700\n\t\tm_flCycleTime = [ 0.1 ]\n\t}\n}\n", encoding="utf-8")
    # The steps of detail are another package of ours (heat3d_gamefiles): only where it is installed.
    steps = [] if importlib.util.find_spec("heat3d_gamefiles") else ["--no-lod-steps"]
    return {
        "games": {"cs2": root},
        "run": [
            ["info", "one.dem", "--json"],
            ["heat3d_cs2", "map", MAP, "-o", f"levels/cs2/{MAP}.glb", *steps, *where],
            # After the map: what the hits went through and who saw whom is traced in it.
            ["convert", "one.dem", "-o", "out"],
            ["heat3d_cs2", "movemap", MAP, *where],
            ["heat3d_cs2", "catalog", "-o", "levels/cs2", "--vdata", "weapons.vdata", *where],
        ],
        "expect": ["out/*/*.3dheat", f"levels/cs2/{MAP}.glb", f"levels/cs2/{MAP}.movemap.bin", "levels/cs2/catalog.json"],
    }
