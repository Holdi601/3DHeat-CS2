"""The model pack's levels of detail: the game's finest level whole, its own coarser levels, splitting big parts."""
import json
import struct

import numpy as np

from heat3d_cs2.gear import game_levels, parse_model_blocks
from heat3d_cs2.modelpack import FAR_MIN, VERT_CAP, fit16, lod_chain, split_part, tris, write_unit_glb


def grid(n: int, x0: float = 0.0, h: float = 0.05):
    """A wavy n x n sheet: (n-1)^2 * 2 triangles, n^2 vertices."""
    x, z = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
    v = np.stack([x.ravel() + x0, h * np.sin(7 * x.ravel()) * np.cos(5 * z.ravel()), z.ravel()], 1)
    a = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)[None, :]).ravel()
    return v, np.concatenate([np.stack([a, a + n, a + 1], 1), np.stack([a + 1, a + n, a + n + 1], 1)])


# What Source2Viewer prints for `-b DATA,CTRL` of a model, cut down to the lines read (synthetic).
BLOCKS = """--- Data for block "CTRL" ---
{
	embedded_meshes =
	[
		{
			m_Name = "thirdperson_body"
			m_nMeshIndex = 0
			m_nDataBlock = 4
		},
		{
			m_Name = "firstperson_arms"
			m_nMeshIndex = 1
		},
		{
			m_Name = "defusekit"
			m_nMeshIndex = 2
		},
		{
			m_Name = "body_far"
			m_nMeshIndex = 3
		},
	]
}
--- Data for block "DATA" ---
{
	m_refMeshes = [  ]
	m_refMeshGroupMasks =
	[
		12, 16, 2,
		4,
	]
	m_refPhysGroupMasks = [  ]
	m_refLODGroupMasks =
	[
		1, 1, 255,
		2,
	]
	m_lodGroupSwitchDistances = [ 0.0, 40.0 ]
	m_meshGroups = [ "a_@0_#&hidden", "a_@1_#&visible" ]
	m_nDefaultMeshGroupMask = 5
}
"""


def test_model_blocks_name_what_is_drawn():
    info = parse_model_blocks(BLOCKS)
    assert info["default"] == 5 and info["levels"] == 2
    assert [(m["name"], m["groups"], m["lods"]) for m in info["meshes"]] == [
        ("thirdperson_body", 12, 1), ("firstperson_arms", 16, 1), ("defusekit", 2, 255), ("body_far", 4, 2)]
    # Meshes in separate files (not named in CTRL): not read, the caller keeps its own choice.
    assert parse_model_blocks(BLOCKS.replace('m_Name = "defusekit"', 'm_Other = "x"')) is None
    assert parse_model_blocks("nothing here") is None
    # A mask of all 64 bits.
    big = BLOCKS.replace("m_nDefaultMeshGroupMask = 5", "m_nDefaultMeshGroupMask = 18446744073709551615")
    assert parse_model_blocks(big)["default"] == (1 << 64) - 1


def test_game_levels_take_the_default_meshes_per_level():
    info = parse_model_blocks(BLOCKS)
    body, far = grid(10), grid(4)
    arms = (grid(6)[0] + [0, 5, 0], grid(6)[1])
    kit = (grid(3)[0] - [0, 3, 0], grid(3)[1])
    meshes = [("m.thirdperson_body", *body), ("m.firstperson_arms", *arms), ("m.defusekit", *kit),
              ("m.body_far", *far)]
    levels = game_levels("person", meshes, info)
    assert [src for src, _ in levels] == ["lod0", "lod1"]
    # LOD 0: the body only (the first-person arms and the defuse kit are not in the default mesh groups).
    assert tris(levels[0][1]) == len(body[1]) and tris(levels[1][1]) == len(far[1])
    # Stands on its feet: the finest level's lowest point at 0, the same lift for every level.
    assert np.isclose(levels[0][1]["hull"][0][:, 1].min(), 0)
    # A gun: `body_hd` is the default, `body_legacy` (another build) is no level of it.
    gun = parse_model_blocks(BLOCKS.replace('"thirdperson_body"', '"body_hd"').replace('"firstperson_arms"', '"body_legacy"')
                             .replace("m_lodGroupSwitchDistances = [ 0.0, 40.0 ]", "m_lodGroupSwitchDistances = [  ]"))
    gl = game_levels("weapon", [("w.body_hd", *body), ("w.body_legacy", *arms)], gun, "rifle")
    assert len(gl) == 1 and tris(gl[0][1]) == len(body[1])
    # Exported meshes named otherwise than the blocks: the model is not lost, it is taken as `unit_parts` takes it.
    gl = game_levels("weapon", [("w.mesh_a", *body)], gun, "rifle")
    assert len(gl) == 1 and tris(gl[0][1]) == len(body[1])


def _level(n: int) -> dict:
    return {"hull": grid(n)}


def test_lod_chain_keeps_the_games_levels():
    l0, l1, l2, l3 = _level(80), _level(40), _level(20), _level(12)  # 12482, 3042, 722, 242 triangles
    chain = lod_chain([("lod0", l0), ("lod1", l1), ("lod2", l2), ("lod3", l3)], "ground")
    assert [s for _, s, _ in chain] == ["lod0", "lod1", "lod2"]
    assert [simp for _, _, simp in chain] == [False, False, False]
    assert [tris(p) for p, _, _ in chain] == [tris(l0), tris(l1), tris(l2)]
    # The far level is the first after lod1 with at least FAR_MIN triangles, else the next smaller one.
    chain = lod_chain([("lod0", l0), ("lod1", l1), ("lod2", l3)], "ground")
    assert tris(chain[2][0]) == tris(l3) and tris(l3) < FAR_MIN
    # A level no smaller than lod0 is not a coarser level.
    chain = lod_chain([("lod0", l1), ("lod1", l0)], "item")
    assert chain[0][1] == "lod0" and tris(chain[0][0]) == tris(l1) and chain[1][2]


def test_lod_chain_simplifies_only_what_the_game_lacks():
    l0 = _level(90)  # 15842 triangles, one level only
    chain = lod_chain([("lod0", l0)], "person")
    t = [tris(p) for p, _, _ in chain]
    assert t[0] == tris(l0) and not chain[0][2]  # whole
    assert chain[1][2] and chain[2][2]
    assert t[0] > t[1] >= t[2] >= FAR_MIN and t[1] <= 4000 * 1.15
    # A small model: lod1 and lod2 never under FAR_MIN, never more than the level before.
    small = _level(25)  # 1152 triangles
    t = [tris(p) for p, _, _ in lod_chain([("lod0", small)], "item")]
    assert t[0] == 1152 and FAR_MIN <= t[2] <= t[1] < t[0]
    tiny = _level(10)  # 162 triangles: kept as it is
    assert [tris(p) for p, _, _ in lod_chain([("lod0", tiny)], "item")] == [162, 162, 162]


def test_a_part_over_the_vertex_cap_is_split():
    v, f = grid(30)  # 900 vertices, 1682 triangles
    pieces = split_part(v, f, cap=200)
    assert len(pieces) > 1 and all(len(pv) <= 200 for pv, _ in pieces)
    assert sum(len(pf) for _, pf in pieces) == len(f)
    # Every triangle still has its corners: the pieces together are the same triangles.
    orig = {tuple(sorted(map(tuple, np.round(v[t], 6)))) for t in f}
    back = {tuple(sorted(map(tuple, np.round(pv[t], 6)))) for pv, pf in pieces for t in pf}
    assert orig == back
    parts = fit16({"hull": (v, f), "gun": grid(5)}, cap=200)
    assert parts["gun"][1].shape == (32, 3)
    assert {"gun", "hull", "hull.2"} <= set(parts) and all(len(pv) <= 200 for pv, _ in parts.values())


def test_a_big_finest_level_is_split_not_simplified(tmp_path):
    l0 = _level(262)  # 68644 vertices, 136242 triangles: over the 16-bit cap
    assert len(l0["hull"][0]) > VERT_CAP
    chain = lod_chain([("lod0", l0)], "item")
    lod0 = chain[0][0]
    assert {"hull", "hull.2"} <= set(lod0) and all(n == "hull" or n.startswith("hull.") for n in lod0)
    assert tris(lod0) == tris(l0) and not chain[0][2]
    assert all(len(v) <= VERT_CAP for p, _, _ in chain for v, _ in p.values())
    out = tmp_path / "u.glb"
    write_unit_glb(out, [p for p, _, _ in chain], {}, {"unit": "u"}, {"source": "test"},
                   lod_extras=[{"sourceLod": s, "simplified": x} for _, s, x in chain])
    b = out.read_bytes()
    g = json.loads(b[20:20 + struct.unpack("<I", b[12:16])[0]])
    names = {n["name"]: n for n in g["nodes"]}
    lod0n = names["lod0"]
    assert [g["nodes"][c]["name"] for c in lod0n["children"]] == ["hull"] + [f"hull.{k}" for k in range(2, len(lod0) + 1)]
    assert lod0n["extras"] == {"triangles": tris(l0), "sourceLod": "lod0", "simplified": False}
    # 16-bit indices in every part.
    assert all(a["componentType"] == 5123 for a in g["accessors"] if a["type"] == "SCALAR")
