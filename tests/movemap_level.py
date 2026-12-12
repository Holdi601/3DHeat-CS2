"""
A made-up level for the movement map, in the level's frame (x, y up, z), game
units: a 480 x 480 floor with a box to jump onto (40 high), one to
crouch-jump onto (60), one too high for either (100, only to drop from), a
wall with a door, a low tunnel one crouches through, and a 200 high tower
one gets onto only by its ladder. Small enough to know
every answer; the same level writes the parity fixture the viewer's tests read
(`tools/movemap_parity.py`).
"""

from __future__ import annotations

import numpy as np

from heat3d_cs2 import movemap as mm


def box(x0, y0, z0, x1, y1, z1) -> np.ndarray:
    """A closed box as 12 triangles."""
    p = np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], dtype=float)
    # Corners: index = 4*xi + 2*yi + zi.
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tris = []
    for a, b, c, d in faces:
        tris += [(a, b, c), (a, c, d)]
    return p[np.array(tris)]


def level() -> np.ndarray:
    parts = [
        box(0, -12, 0, 480, 0, 480),  # the floor
        box(60, 0, 60, 156, 40, 156),  # 40 high: a jump
        box(240, 0, 60, 336, 60, 156),  # 60 high: a crouch-jump
        box(60, 0, 300, 156, 100, 396),  # 100 high: too high to climb, a drop from it
        # A wall across x = 400..412 with a door at z 216..288 (72 wide).
        box(400, 0, 0, 412, 160, 216),
        box(400, 0, 288, 412, 160, 480),
        # A tunnel through the wall's south part: its roof 60 above the floor (crouch only), z 96..168.
        box(420, 60, 96, 480, 72, 168),
        box(240, 0, 300, 336, 200, 396),  # a tower, only climbed by its ladder
        LADDER,
    ]
    return np.concatenate(parts)


#: The tower's ladder, on its south face (a thin solid box, as the game's ladder collision is).
LADDER = box(276, 0, 296, 300, 200, 300)


def graph(ladders: bool = True) -> mm.Graph:
    g = mm.bake(level(), bounds=(0, 0, 480, 480))
    return g.with_links(*mm.ladder_links(g, mm.ladder_boxes(LADDER))) if ladders else g


#: The parity case: from this point, at this profile, the seconds to these points.
SOURCE = (24.0, 0.0, 24.0)
TARGETS = {
    "far corner": (456.0, 0.0, 456.0),
    "on the 40 box": (108.0, 40.0, 108.0),
    "on the 60 box": (288.0, 60.0, 108.0),
    "past the door": (444.0, 0.0, 252.0),
    "in the tunnel": (444.0, 0.0, 132.0),
    "under the 100 box's edge": (180.0, 0.0, 348.0),
    "on the tower": (288.0, 200.0, 348.0),
}
PROFILE = mm.Profile(speed=250.0)


def runs_of(rows) -> mm.Runs:
    """rows: (run, t, x, y, z, side, cls, place)."""
    a = np.array(rows, dtype=float)
    places = ["Alpha", "Bravo"]
    return mm.Runs(a[:, 2:5], a[:, 0].astype(np.int64), a[:, 1], a[:, 5].astype(np.int64), a[:, 6].astype(np.int64),
                   a[:, 7].astype(np.int64), places, 1, 1)


def synthetic_observed(g) -> mm.Observed:
    rows = []
    # Three T players run along z = 30 from x 30 to x 270 at 240 units a second; the third starts 1 s late.
    for run, delay in ((0, 0.0), (1, 0.0), (2, 1.0)):
        for k in range(17):
            x = 30 + 15 * k
            rows.append((run, delay + k * 15 / 240, x, 0, 30, 0, 1, 0 if x < 150 else 1))
    return mm.observe(runs_of(rows), g, "pro")
