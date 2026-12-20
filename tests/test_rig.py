"""An agent's `rig` (rig.py, gear.agent_rig) from a made-up skeleton glb; no game file."""

import json
import struct

import numpy as np

from heat3d_cs2 import gear, rig

#: A Source 2 biped in the glTF export's frame (metres, Y up, facing +Z, the left on +X), arms held out low.
BONES = {
    "pelvis": (0, 1.0, 0), "spine_0": (0, 1.05, 0), "spine_3": (0, 1.35, 0), "neck_0": (0, 1.5, 0), "head_0": (0, 1.6, 0),
    "leg_upper_L": (0.1, 0.95, 0), "leg_lower_L": (0.1, 0.5, 0.02), "ankle_L": (0.1, 0.08, 0), "ball_L": (0.1, 0.02, 0.1),
    "leg_upper_R": (-0.1, 0.95, 0), "leg_lower_R": (-0.1, 0.5, 0.02), "ankle_R": (-0.1, 0.08, 0),
    "clavicle_L": (0.05, 1.45, 0), "arm_upper_L": (0.2, 1.45, 0), "arm_lower_L": (0.35, 1.2, 0), "hand_L": (0.5, 0.95, 0),
    "clavicle_R": (-0.05, 1.45, 0), "arm_upper_R": (-0.2, 1.45, 0), "arm_lower_R": (-0.35, 1.2, 0),
    "hand_R": (-0.5, 0.95, 0), "arm_lower_L_twist0": (0.4, 1.1, 0), "weapon_hand_R": (-0.5, 0.95, 0.05),
}


def _glb(path, bones: dict, root_up: float = 0.0) -> None:
    """A glb of only nodes: a root (raised `root_up`) with every bone under it, as translations."""
    names = list(bones)
    nodes = [{"name": "agent", "translation": [0.0, root_up, 0.0], "children": list(range(1, len(names) + 1))}]
    nodes += [{"name": n, "translation": list(map(float, bones[n]))} for n in names]
    js = json.dumps({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes}).encode()
    js += b" " * (-len(js) % 4)
    path.write_bytes(struct.pack("<III", 0x46546C67, 2, 20 + len(js)) + struct.pack("<II", len(js), 0x4E4F534A) + js)


def test_agent_rig_from_the_bind_pose_skeleton(tmp_path):
    p = tmp_path / "agent.glb"
    _glb(p, BONES, root_up=0.25)
    # the mesh's lowest point was 0.25 m up (lift): the joints are stood on the feet with it
    r = gear.agent_rig(p, 0.25)
    assert r is not None and r["format"] == 1 and r["pose"] == "apose" and r["armed"] is False
    pts = r["points"]
    assert pts["hip_l"] == [0.0, 0.95, -0.1] and pts["hip_r"] == [0.0, 0.95, 0.1]
    assert pts["knee_l"] == [0.02, 0.5, -0.1] and pts["wrist_r"] == [0.0, 0.95, 0.5] and pts["head"] == [0.0, 1.6, 0.0]
    assert r["bones"]["shoulder_l"] == "arm_upper_L" and r["bones"]["wrist_l"] == "hand_L" and r["bones"]["spine"] == "spine_0"
    assert set(pts) == set(rig.JOINTS)


def test_arms_level_is_a_t_pose_and_a_prop_gets_no_rig(tmp_path):
    p = tmp_path / "t.glb"
    _glb(p, dict(BONES, arm_lower_L=(0.45, 1.45, 0), hand_L=(0.7, 1.44, 0), arm_lower_R=(-0.45, 1.45, 0),
                 hand_R=(-0.7, 1.44, 0)))
    assert gear.agent_rig(p, 0.0)["pose"] == "tpose"
    _glb(p, {"root": (0, 0, 0), "barrel": (0, 0, 0.5), "magazine": (0, -0.1, 0.1)})
    assert gear.agent_rig(p, 0.0) is None


def test_node_worlds_compose_the_hierarchy(tmp_path):
    p = tmp_path / "h.glb"
    nodes = [{"name": "a", "translation": [0, 1, 0], "children": [1]},
             {"name": "b", "translation": [0, 1, 0], "rotation": [0, 0, 0.7071068, 0.7071068], "children": [2]},
             {"name": "c", "translation": [1, 0, 0]}]
    js = json.dumps({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes}).encode()
    js += b" " * (-len(js) % 4)
    p.write_bytes(struct.pack("<III", 0x46546C67, 2, 20 + len(js)) + struct.pack("<II", len(js), 0x4E4F534A) + js)
    w = gear.node_worlds(p)
    # c is 1 m along b's x, which b turned a quarter about z: straight up
    assert np.allclose(w["c"][:3, 3], [0, 3, 0], atol=1e-6)
