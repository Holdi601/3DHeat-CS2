"""
Which agent (player model) a player wears, from the demo: the pawn's model handle
(`CCSPlayerPawn.CBodyComponentBaseAnimGraph.m_hModel`) is the game's 64-bit id of the model's resource name,
MurmurHash64B of the name (`characters/models/ctm_sas/ctm_sas.vmdl`, lower case, without `_c`) with the seed
0xEDABCDEF. The id is turned back into the model's file name (`ctm_sas`) - the key the CS2 model pack files the
agent under - by hashing the names it can be: every agent model of the install where one is found, and the
factions' known name patterns where none is. An id none of them gives stays unnamed ("").
"""

from __future__ import annotations

import os
from functools import lru_cache

#: The seed the game hashes resource names with.
SEED = 0xEDABCDEF

#: The demo's field and the table's column.
FIELD = "CCSPlayerPawn.CBodyComponentBaseAnimGraph.m_hModel"

#: Agent model folders, CT and T, with every way their variants are named.
FACTIONS = [
    "ctm_diver", "ctm_fbi", "ctm_gendarmerie", "ctm_gign", "ctm_gsg9", "ctm_heavy", "ctm_idf", "ctm_sas", "ctm_st6",
    "ctm_swat", "tm_anarchist", "tm_balkan", "tm_jumpsuit", "tm_jungle_raider", "tm_leet", "tm_phoenix",
    "tm_phoenix_heavy", "tm_pirate", "tm_professional", "tm_separatist",
]
VARIANTS = (
    [""]
    + [f"_variant{c}" for c in "abcdefghijklmn"]
    + ["_variantb2", "_variantf2"]
    + [f"_var{i}" for i in range(1, 6)]
    + ["_varf"] + [f"_varf{i}" for i in range(1, 6)]
    + [f"_var{c}" for c in "ghij"]
)
FOLDERS = ("characters/models", "agents/models")

_M = 0x5BD1E995
_U32 = 0xFFFFFFFF


def murmur64b(data: bytes, seed: int = SEED) -> int:
    """MurmurHash64B (the 32-bit variant of MurmurHash2's 64-bit hash), as the game hashes resource names."""

    def mix(h: int, k: int) -> int:
        k = (k * _M) & _U32
        k ^= k >> 24
        k = (k * _M) & _U32
        return ((h * _M) & _U32) ^ k

    h1 = (seed ^ len(data)) & _U32
    h2 = (seed >> 32) & _U32
    i, n = 0, len(data)
    while n >= 8:
        h1 = mix(h1, int.from_bytes(data[i:i + 4], "little"))
        h2 = mix(h2, int.from_bytes(data[i + 4:i + 8], "little"))
        i += 8
        n -= 8
    if n >= 4:
        h1 = mix(h1, int.from_bytes(data[i:i + 4], "little"))
        i += 4
        n -= 4
    if n == 3:
        h2 ^= data[i + 2] << 16
    if n >= 2:
        h2 ^= data[i + 1] << 8
    if n >= 1:
        h2 ^= data[i]
        h2 = (h2 * _M) & _U32
    h1 ^= h2 >> 18
    h1 = (h1 * _M) & _U32
    h2 ^= h1 >> 22
    h2 = (h2 * _M) & _U32
    h1 ^= h2 >> 17
    h1 = (h1 * _M) & _U32
    h2 ^= h1 >> 19
    h2 = (h2 * _M) & _U32
    return (h1 << 32) | h2


def model_id(name: str) -> int:
    """The game's id of a resource name (`characters/models/ctm_sas/ctm_sas.vmdl`)."""
    name = name.lower().replace("\\", "/")
    if name.endswith("_c"):
        name = name[:-2]
    return murmur64b(name.encode("utf-8"))


def known_names() -> list[str]:
    """The agent model names the factions' patterns give."""
    return [f"{folder}/{f}/{f}{v}.vmdl" for folder in FOLDERS for f in FACTIONS for v in VARIANTS]


def install_names() -> list[str]:
    """Every agent model of the CS2 install, where one is found (HEAT3D_CS2_GAME or the Steam libraries); else none."""
    if os.environ.get("HEAT3D_CS2_NO_GAME"):
        return []
    try:
        from .gear import find_game
        from .vpk import Vpk

        vpk = Vpk(find_game(os.environ.get("HEAT3D_CS2_GAME") or None) / "pak01_dir.vpk")
    except Exception:  # noqa: BLE001 - no install (a server, a container): the known patterns only
        return []
    return [n for n in vpk.names("", ".vmdl_c") if n.startswith(FOLDERS)]


@lru_cache(maxsize=1)
def table() -> dict[int, str]:
    """Model id -> the model's file name (`ctm_sas`), for every name known here."""
    out: dict[int, str] = {}
    for name in known_names() + install_names():
        out[model_id(name)] = name.rsplit("/", 1)[-1].split(".", 1)[0]
    return out


@lru_cache(maxsize=1)
def _by_float() -> dict[float, str]:
    # A column with gaps comes as floats: the ids rounded to 53 bits, still one per name among a few hundred.
    return {float(k): v for k, v in table().items()}


def agent_of(handle: object) -> str:
    """The agent's model name of a pawn's model handle, "" where unknown or missing."""
    if handle is None:
        return ""
    try:
        if isinstance(handle, float):
            return "" if handle != handle else _by_float().get(handle, "")
        return table().get(int(handle), "")
    except (TypeError, ValueError, OverflowError):
        return ""
