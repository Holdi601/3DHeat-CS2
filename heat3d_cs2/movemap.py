"""
Movement maps: how fast a player gets from one spot of a map to another, by
the ways players can really take, and what the demos show they took.

`python -m heat3d_cs2 movemap <map>` writes `<map>.movemap.bin` beside the
map's level (`map`): two layers the viewer's tactics board reads.

1. **The walkable graph**, from the map's collision mesh and its player
   clips (Source2Viewer's export of `world_physics`, the same the `map` verb
   reads; without the game, the level's own `collision` scene, clips
   missing). The mesh is cut into boxes (`cell` across, `vz` high), a box is
   solid where a triangle passes through it, and a spot is a place to stand
   where an upward face (at most 45.6 degrees steep, the game's 0.7) has room
   above it for a crouching player and nothing solid a player's half width
   to the side. Neighbouring spots are joined by how a player gets across:
   walking (up a step of 18 units), crouching (under 72 units of room),
   jumping (up to 56), crouch-jumping (up to 64), dropping (down to 210 without
   harm, 320 with). The numbers are the game's movement cvars (step size,
   jump impulse 301.99 at gravity 800, hull 32 x 72, 54 crouched, fall
   damage from 580 units a second).
2. **What players did**, from demo tables (`demos`): per spot of the map
   (`OBS` units square, `BAND` units high), per side from the round's start
   and per class of gun the player carried, the fastest and the median first
   arrival and how many player-rounds (n) reached it; and per pair of the
   map's call-out places, the fastest and median time from leaving one to
   entering the other. Which source the demos are (`pro`, `public`) is
   recorded so the viewer can say so.

The time a profile takes along the graph (`route`) is plain arithmetic over
the graph and the profile's speed, the same in the viewer
(`src/tactics/movemap/`); `tests/fixtures/movemap-parity.*` holds both sides
to the same numbers.
"""

from __future__ import annotations

import heapq
import json
import math
import re
import struct
import tempfile
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

MAGIC = b"H3DMOVE\0"
VERSION = 1

#: Edge kinds (high nibble of a link byte); 0 is no link.
WALK, CROUCH, JUMP, CJUMP, DROP, HURT, CLIMB, LADDER = 1, 2, 3, 4, 5, 6, 7, 8
#: CLIMB: higher than one crouch-jump, at most two, as players were seen to do it (two boxes, a ledge; only ever a
#: link players made, never one the mesh gives). LADDER: from the floor at a ladder's foot to the floor at its top
#: and back, from the map's ladder collision.
KINDS = ["none", "walk", "crouch", "jump", "crouch-jump", "drop", "hurt-drop", "climb", "ladder"]
#: Node flags.
F_CROUCH = 1
#: The eight neighbours, in the level's frame (x, z), counter-clockwise from +x.
DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
#: Observation grid: squares this wide, heights in bands this tall (game units).
OBS = 48.0
BAND = 96.0
#: Times are stored in hundredths of a second; this is "none".
NONE16 = 0xFFFF
#: The fewest player-rounds for a median, and for a fastest time, the viewer shows as measured (else: estimate).
MIN_MEDIAN, MIN_FASTEST = 10, 20


@dataclass
class Rules:
    """A game's movement, in its units: what a player can climb, fit under and fall."""

    cell: float = 12.0
    vz: float = 6.0
    step: float = 18.0
    jump: float = 56.0
    crouch_jump: float = 64.0
    stand: float = 72.0
    crouch: float = 54.0
    safe_drop: float = 210.0
    hurt_drop: float = 320.0
    walkable: float = 0.7
    #: The most floors kept in one column (a link names its target by its place in the column, 4 bits).
    layers: int = 15

    def as_json(self) -> dict:
        return {k: getattr(self, k) for k in ("cell", "vz", "step", "jump", "crouch_jump", "stand", "crouch", "safe_drop", "hurt_drop", "walkable")}


CS2 = Rules()


@dataclass
class Graph:
    """The walkable graph: spots in columns of a grid over the level's (x, z), each spot's height and links."""

    x0: float
    z0: float
    cell: float
    nx: int
    nz: int
    col_start: np.ndarray  # u32 [nx*nz + 1]
    y: np.ndarray  # f32 [N] the floor's height (level y = game z)
    flags: np.ndarray  # u8 [N]
    links: np.ndarray  # u8 [N, 8]: low nibble the target's place in its column, high nibble the kind
    rules: Rules = field(default_factory=Rules)
    #: Links beyond the eight neighbours (moves players were seen to make): from, to (spot indices), kind.
    ex_from: np.ndarray = field(default_factory=lambda: np.zeros(0, np.uint32))
    ex_to: np.ndarray = field(default_factory=lambda: np.zeros(0, np.uint32))
    ex_kind: np.ndarray = field(default_factory=lambda: np.zeros(0, np.uint8))

    @property
    def count(self) -> int:
        return len(self.y)

    def column_of(self) -> np.ndarray:
        counts = np.diff(self.col_start.astype(np.int64))
        return np.repeat(np.arange(self.nx * self.nz), counts)

    def positions(self) -> np.ndarray:
        """Every spot's (x, y, z) in the level's frame."""
        col = self.column_of()
        i, j = col % self.nx, col // self.nx
        return np.stack([self.x0 + (i + 0.5) * self.cell, self.y.astype(float), self.z0 + (j + 0.5) * self.cell], axis=1)

    def targets(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Every link as (from, to, kind)."""
        col = self.column_of()
        src, dst, kind = [], [], []
        for d, (dx, dz) in enumerate(DIRS):
            b = self.links[:, d]
            has = np.nonzero(b)[0]
            if not len(has):
                continue
            c = col[has]
            tc = (c // self.nx + dz) * self.nx + (c % self.nx + dx)
            src.append(has)
            dst.append(self.col_start[tc].astype(np.int64) + (b[has] & 15))
            kind.append(b[has] >> 4)
        src.append(self.ex_from.astype(np.int64))
        dst.append(self.ex_to.astype(np.int64))
        kind.append(self.ex_kind)
        return np.concatenate(src), np.concatenate(dst), np.concatenate(kind)

    def with_links(self, a: np.ndarray, b: np.ndarray, kind: np.ndarray) -> "Graph":
        """The graph with more links beyond the neighbours (duplicates of one already there dropped)."""
        have = set(zip(self.ex_from.tolist(), self.ex_to.tolist()))
        keep = np.array([(int(x), int(y)) not in have for x, y in zip(a, b)], dtype=bool)
        return Graph(self.x0, self.z0, self.cell, self.nx, self.nz, self.col_start, self.y, self.flags, self.links, self.rules,
                     np.r_[self.ex_from, np.asarray(a)[keep]].astype(np.uint32), np.r_[self.ex_to, np.asarray(b)[keep]].astype(np.uint32),
                     np.r_[self.ex_kind, np.asarray(kind)[keep]].astype(np.uint8))


# ---------------------------------------------------------------- geometry


def _samples(tris: np.ndarray, spacing: float, budget: int = 6_000_000):
    """Points over every triangle no farther apart than `spacing`, in batches: (points [k, 3], triangle index [k])."""
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    longest = np.maximum(np.maximum(np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1)), np.linalg.norm(a - c, axis=1))
    steps = np.maximum(1, np.ceil(longest / spacing)).astype(np.int64)
    for n in np.unique(steps):
        idx = np.nonzero(steps == n)[0]
        ii, jj = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
        keep = ii + jj <= n
        u = ii[keep] / n
        v = jj[keep] / n
        per = len(u)
        chunk = max(1, budget // per)
        for s in range(0, len(idx), chunk):
            t = idx[s : s + chunk]
            pa, pb, pc = a[t], b[t], c[t]
            pts = pa[:, None, :] + u[None, :, None] * (pb - pa)[:, None, :] + v[None, :, None] * (pc - pa)[:, None, :]
            yield pts.reshape(-1, 3), np.repeat(t, per)


def bake(tris: np.ndarray, rules: Rules = CS2, bounds: tuple[float, float, float, float] | None = None) -> Graph:
    """
    The walkable graph of triangles in the level's frame (x, y up, z), [n, 3, 3].
    `bounds` (x0, z0, x1, z1) limits it to the playable part (default: the triangles').
    """
    r = rules
    tris = np.asarray(tris, dtype=np.float64)
    if bounds is None:
        lo, hi = tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0)
        bounds = (lo[0], lo[2], hi[0], hi[2])
    x0 = math.floor(bounds[0] / r.cell) * r.cell
    z0 = math.floor(bounds[1] / r.cell) * r.cell
    nx = int(math.ceil((bounds[2] - x0) / r.cell)) + 1
    nz = int(math.ceil((bounds[3] - z0) / r.cell)) + 1
    ys = tris[:, :, 1]
    y0 = math.floor(ys.min() / r.vz) * r.vz - r.vz
    ny = int(math.ceil((ys.max() - y0 + r.stand + r.hurt_drop) / r.vz)) + 2

    e1, e2 = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    nrm = np.cross(e1, e2)
    length = np.linalg.norm(nrm, axis=1)
    up = np.divide(nrm[:, 1], length, out=np.zeros(len(length)), where=length > 0)
    # A face counts as floor seen from above whichever way it was wound (collision meshes are not all closed).
    floor_tri = np.abs(up) >= r.walkable

    solid = np.zeros((nz, nx, ny), dtype=bool)
    top = np.full((nz, nx, ny), -np.inf, dtype=np.float32)
    for pts, t in _samples(tris, min(r.cell, r.vz) * 0.5):
        i = np.floor((pts[:, 0] - x0) / r.cell).astype(np.int64)
        j = np.floor((pts[:, 2] - z0) / r.cell).astype(np.int64)
        k = np.floor((pts[:, 1] - y0) / r.vz).astype(np.int64)
        ok = (i >= 0) & (i < nx) & (j >= 0) & (j < nz) & (k >= 0) & (k < ny)
        i, j, k, pts, t = i[ok], j[ok], k[ok], pts[ok], t[ok]
        solid[j, i, k] = True
        f = floor_tri[t]
        np.maximum.at(top, (j[f], i[f], k[f]), pts[f, 1].astype(np.float32))

    # Solid counts below each box, for "nothing solid between two heights" in O(1).
    def prefix(occ: np.ndarray) -> np.ndarray:
        out = np.zeros(occ.shape[:2] + (occ.shape[2] + 1,), dtype=np.int32)
        np.cumsum(occ, axis=2, out=out[:, :, 1:])
        return out

    near = solid.copy()
    near[:, 1:] |= solid[:, :-1]
    near[:, :-1] |= solid[:, 1:]
    near[1:] |= solid[:-1]
    near[:-1] |= solid[1:]
    cs_solid, cs_near = prefix(solid), prefix(near)

    def k_of(y):
        return np.clip(np.floor((np.asarray(y) - y0) / r.vz).astype(np.int64), 0, ny)

    def free(cs, j, i, ya, yb):
        """Nothing solid in the boxes from height ya up to yb, per spot."""
        ka, kb = k_of(ya), np.maximum(k_of(ya), k_of(yb) + 1)
        kb = np.minimum(kb, ny)
        return cs[j, i, kb] - cs[j, i, ka] == 0

    # Floors: boxes with an upward face, the highest of a stack within a step kept.
    jj, ii, kk = np.nonzero(np.isfinite(top))
    fy = top[jj, ii, kk].astype(np.float64)
    order = np.lexsort((fy, ii, jj))
    jj, ii, fy = jj[order], ii[order], fy[order]
    same_col = (jj[1:] == jj[:-1]) & (ii[1:] == ii[:-1])
    covered = np.zeros(len(fy), dtype=bool)
    covered[:-1] = same_col & (fy[1:] - fy[:-1] <= r.step)
    jj, ii, fy = jj[~covered], ii[~covered], fy[~covered]
    # Room for a crouching player above it, and nothing solid a half width to the side.
    room = free(cs_near, jj, ii, fy + r.step, fy + r.crouch)
    jj, ii, fy = jj[room], ii[room], fy[room]
    crouch_only = ~free(cs_near, jj, ii, fy + r.step, fy + r.stand)

    col = jj * nx + ii
    # Columns in order, at most `layers` floors each (the highest dropped: roofs above the play space).
    order = np.lexsort((fy, col))
    col, jj, ii, fy, crouch_only = col[order], jj[order], ii[order], fy[order], crouch_only[order]
    first = np.r_[True, col[1:] != col[:-1]]
    start_idx = np.maximum.accumulate(np.where(first, np.arange(len(col)), 0))
    layer = np.arange(len(col)) - start_idx
    keep = layer < r.layers
    col, jj, ii, fy, crouch_only, layer = col[keep], jj[keep], ii[keep], fy[keep], crouch_only[keep], layer[keep]
    counts = np.bincount(col, minlength=nx * nz)
    col_start = np.zeros(nx * nz + 1, dtype=np.uint32)
    np.cumsum(counts, out=col_start[1:])
    n = len(col)
    links = np.zeros((n, 8), dtype=np.uint8)

    for d, (dx, dz) in enumerate(DIRS):
        ti, tj = ii + dx, jj + dz
        inside = (ti >= 0) & (ti < nx) & (tj >= 0) & (tj < nz)
        a_all = np.nonzero(inside)[0]
        tcol = tj[a_all] * nx + ti[a_all]
        tcount = counts[tcol]
        best = np.full(len(a_all), 255, dtype=np.uint8)
        best_byte = np.zeros(len(a_all), dtype=np.uint8)
        for lb in range(int(tcount.max(initial=0))):
            has = tcount > lb
            a = a_all[has]
            b = col_start[tcol[has]].astype(np.int64) + lb
            ya, yb = fy[a], fy[b]
            dy = yb - ya
            hi = np.maximum(ya, yb)
            ok = free(cs_solid, jj[a], ii[a], ya + r.step, hi + r.crouch) & free(cs_solid, jj[b], ii[b], yb + r.step, hi + r.crouch)
            if dx and dz:
                lo = np.minimum(ya, yb)
                ok &= free(cs_solid, jj[a], ii[a] + dx, lo + r.step, hi + r.crouch)
                ok &= free(cs_solid, jj[a] + dz, ii[a], lo + r.step, hi + r.crouch)
            kind = np.zeros(len(a), dtype=np.uint8)
            flat = np.abs(dy) <= r.step
            stand_room = free(cs_solid, jj[a], ii[a], ya + r.step, hi + r.stand) & free(cs_solid, jj[b], ii[b], yb + r.step, hi + r.stand)
            low = crouch_only[a] | crouch_only[b] | ~stand_room
            kind[flat] = np.where(low[flat], CROUCH, WALK)
            kind[(dy > r.step) & (dy <= r.jump)] = JUMP
            kind[(dy > r.jump) & (dy <= r.crouch_jump)] = CJUMP
            kind[(-dy > r.step) & (-dy <= r.safe_drop)] = DROP
            kind[(-dy > r.safe_drop) & (-dy <= r.hurt_drop)] = HURT
            kind[~ok] = 0
            # Preference: the least height change (walk/crouch, then jumps, then drops).
            pref = np.where(kind == 0, 255, np.abs(dy) / r.step).clip(0, 254).astype(np.uint8)
            where = np.nonzero(has)[0]
            better = (kind > 0) & (pref < best[where])
            w = where[better]
            best[w] = pref[better]
            best_byte[w] = (kind[better] << 4) | np.uint8(lb)
        links[a_all, d] = best_byte

    # Up onto and down off an edge two columns away: the floor right beside a box is too close to its side for a
    # player to stand, so the jump starts (and the drop lands) one column farther out, over the edge between.
    ex_a, ex_b, ex_k = [], [], []
    for d, (dx, dz) in enumerate(DIRS):
        ti, tj, mi, mj = ii + 2 * dx, jj + 2 * dz, ii + dx, jj + dz
        inside = (ti >= 0) & (ti < nx) & (tj >= 0) & (tj < nz)
        a_all = np.nonzero(inside)[0]
        tcol = tj[a_all] * nx + ti[a_all]
        mcol = mj[a_all] * nx + mi[a_all]
        tcount = counts[tcol]
        for lb in range(int(tcount.max(initial=0))):
            has = tcount > lb
            a = a_all[has]
            b = col_start[tcol[has]].astype(np.int64) + lb
            mc = mcol[has]
            ya, yb = fy[a], fy[b]
            dy = yb - ya
            hi, lo = np.maximum(ya, yb), np.minimum(ya, yb)
            want = (np.abs(dy) > r.step) & (dy <= r.crouch_jump) & (-dy <= r.hurt_drop)
            # Only over an edge: no floor in the middle column between the two heights (else the short links do it).
            mid_floor = np.zeros(len(a), dtype=bool)
            for lm in range(int(counts[mc].max(initial=0))):
                hm = counts[mc] > lm
                ym = np.where(hm, fy[np.minimum(col_start[mc].astype(np.int64) + lm, len(fy) - 1)], np.nan)
                mid_floor |= hm & (ym >= lo - r.step) & (ym <= hi + r.step)
            want &= ~mid_floor
            if not want.any():
                continue
            a, b, mc, ya, yb, dy, hi = a[want], b[want], mc[want], ya[want], yb[want], dy[want], hi[want]
            ok = free(cs_solid, jj[a], ii[a], ya + r.step, hi + r.crouch) & free(cs_solid, jj[b], ii[b], yb + r.step, hi + r.crouch)
            ok &= free(cs_solid, mc // nx, mc % nx, hi + r.step, hi + r.crouch)
            kind = np.zeros(len(a), dtype=np.uint8)
            kind[(dy > r.step) & (dy <= r.jump)] = JUMP
            kind[dy > r.jump] = CJUMP
            kind[(-dy > r.step) & (-dy <= r.safe_drop)] = DROP
            kind[-dy > r.safe_drop] = HURT
            ok &= kind > 0
            ex_a.append(a[ok])
            ex_b.append(b[ok])
            ex_k.append(kind[ok])
    cat = (lambda xs, t: np.concatenate(xs).astype(t) if xs else np.zeros(0, t))
    return Graph(x0, z0, r.cell, nx, nz, col_start, fy.astype(np.float32), np.where(crouch_only, F_CROUCH, 0).astype(np.uint8), links, r,
                 cat(ex_a, np.uint32), cat(ex_b, np.uint32), cat(ex_k, np.uint8))


def largest_parts(g: Graph, seeds: np.ndarray) -> np.ndarray:
    """Spots reachable from any of `seeds` (spot indices) along the links: what lies outside the play space is dropped."""
    src, dst, _ = g.targets()
    order = np.argsort(src, kind="stable")
    src, dst = src[order], dst[order]
    start = np.searchsorted(src, np.arange(g.count + 1))
    seen = np.zeros(g.count, dtype=bool)
    stack = [int(s) for s in seeds if 0 <= s < g.count]
    for s in stack:
        seen[s] = True
    while stack:
        a = stack.pop()
        for b in dst[start[a] : start[a + 1]]:
            if not seen[b]:
                seen[b] = True
                stack.append(int(b))
    return seen


def keep_only(g: Graph, keep: np.ndarray) -> Graph:
    """The graph with only the spots in `keep` (bool per spot), links remapped."""
    col = g.column_of()
    new_index = np.cumsum(keep) - 1
    counts = np.bincount(col[keep], minlength=g.nx * g.nz)
    col_start = np.zeros(g.nx * g.nz + 1, dtype=np.uint32)
    np.cumsum(counts, out=col_start[1:])
    links = g.links[keep].copy()
    kcol = col[keep]
    for d, (dx, dz) in enumerate(DIRS):
        b = links[:, d]
        has = np.nonzero(b)[0]
        c = kcol[has]
        tc = (c // g.nx + dz) * g.nx + (c % g.nx + dx)
        old_t = g.col_start[tc].astype(np.int64) + (b[has] & 15)
        ok = keep[old_t]
        nb = np.zeros(len(has), dtype=np.uint8)
        nt = new_index[old_t[ok]] - col_start[tc[ok]].astype(np.int64)
        nb[ok] = (b[has][ok] & 0xF0) | nt.astype(np.uint8)
        links[has, d] = nb
    ek = keep[g.ex_from] & keep[g.ex_to]
    return Graph(g.x0, g.z0, g.cell, g.nx, g.nz, col_start, g.y[keep], g.flags[keep], links, g.rules,
                 new_index[g.ex_from[ek]].astype(np.uint32), new_index[g.ex_to[ek]].astype(np.uint32), g.ex_kind[ek])


def nearest_spot(g: Graph, p, reach: float = 128.0) -> int:
    """The spot nearest a point (level frame), the floor at or just below it first; -1 if none within `reach`."""
    i = int(math.floor((p[0] - g.x0) / g.cell))
    j = int(math.floor((p[2] - g.z0) / g.cell))
    best, bd = -1, float("inf")
    rr = int(math.ceil(reach / g.cell))
    for dj in range(-rr, rr + 1):
        for di in range(-rr, rr + 1):
            ci, cj = i + di, j + dj
            if not (0 <= ci < g.nx and 0 <= cj < g.nz):
                continue
            c = cj * g.nx + ci
            for s in range(int(g.col_start[c]), int(g.col_start[c + 1])):
                cx, cz = g.x0 + (ci + 0.5) * g.cell, g.z0 + (cj + 0.5) * g.cell
                dy = p[1] - float(g.y[s])
                d = math.hypot(cx - p[0], cz - p[2]) + (abs(dy) * 3 if dy < -8 else abs(dy) * 0.5)
                if d < bd:
                    best, bd = s, d
    return best if bd <= reach * 1.5 else -1


# ---------------------------------------------------------------- time along the graph


@dataclass
class Profile:
    """How a player moves: run speed (units a second), crouch share, ground acceleration and the cost of a jump."""

    speed: float = 250.0
    crouch_share: float = 0.34
    accel: float = 5.5 * 250.0
    jump_cost: float = 0.25
    cjump_cost: float = 0.35
    drop_cost: float = 0.1
    hurt_cost: float = 0.3
    gravity: float = 800.0
    #: On a ladder: units a second up or down (never faster than the run speed), and getting on and off it.
    ladder_speed: float = 200.0
    ladder_cost: float = 0.3


def edge_seconds(length: float, dy: float, kind: int, p: Profile) -> float:
    """Seconds one link takes at a profile's speed (the parity fixture pins this formula in both languages)."""
    if kind == CROUCH:
        return length / (p.speed * p.crouch_share)
    t = length / p.speed
    if kind == JUMP:
        return t + p.jump_cost
    if kind == CJUMP:
        return t + p.cjump_cost
    if kind == CLIMB:
        return t + 2 * p.cjump_cost
    if kind == LADDER:
        return t + abs(dy) / min(p.ladder_speed, p.speed) + p.ladder_cost
    if kind in (DROP, HURT):
        fall = math.sqrt(2.0 * max(0.0, -dy) / p.gravity)
        return max(t, fall) + (p.hurt_cost if kind == HURT else p.drop_cost)
    return t


def start_seconds(p: Profile) -> float:
    """What getting up to speed from standing costs, against moving at full speed from the start."""
    return p.speed / (2.0 * p.accel)


def route(g: Graph, sources: list[int], p: Profile, limit: float = math.inf) -> tuple[np.ndarray, np.ndarray]:
    """Seconds to every spot from the nearest source (standing still at the start), and each spot's previous spot."""
    t = np.full(g.count, np.inf)
    prev = np.full(g.count, -1, dtype=np.int64)
    heap = []
    s0 = start_seconds(p)
    for s in sources:
        if 0 <= s < g.count and t[s] > s0:
            t[s] = s0
            heapq.heappush(heap, (s0, s))
    col = g.column_of()
    links, col_start, nx = g.links, g.col_start, g.nx
    lens = [g.cell * math.hypot(dx, dz) for dx, dz in DIRS]
    # Links beyond the neighbours, by their start.
    order = np.argsort(g.ex_from, kind="stable")
    ex_start = np.searchsorted(g.ex_from[order], np.arange(g.count + 1))
    ex_to, ex_kind = g.ex_to[order].astype(np.int64), g.ex_kind[order]
    while heap:
        ta, a = heapq.heappop(heap)
        if ta > t[a] or ta > limit:
            continue
        c = int(col[a])
        ci, cj = c % nx, c // nx
        ya = float(g.y[a])
        for d in range(8):
            byte = int(links[a, d])
            if not byte:
                continue
            dx, dz = DIRS[d]
            b = int(col_start[(cj + dz) * nx + ci + dx]) + (byte & 15)
            tb = ta + edge_seconds(lens[d], float(g.y[b]) - ya, byte >> 4, p)
            if tb < t[b]:
                t[b] = tb
                prev[b] = a
                heapq.heappush(heap, (tb, b))
        for e in range(int(ex_start[a]), int(ex_start[a + 1])):
            b = int(ex_to[e])
            cb = int(col[b])
            length = g.cell * math.hypot(cb % nx - ci, cb // nx - cj)
            tb = ta + edge_seconds(length, float(g.y[b]) - ya, int(ex_kind[e]), p)
            if tb < t[b]:
                t[b] = tb
                prev[b] = a
                heapq.heappush(heap, (tb, b))
    return t, prev


# ---------------------------------------------------------------- what players did


#: The class of gun a player carries (the viewer's `figures/tactical.ts` WEAPON_CLASS, same order and names).
CLASS_RULES = [
    (re.compile(r"^(awp|ssg08|scar20|g3sg1)"), "dmr"),
    (re.compile(r"^(negev|m249)"), "lmg"),
    (re.compile(r"^(nova|xm1014|mag7|sawedoff)"), "shotgun"),
    (re.compile(r"^(mp9|mac10|mp7|mp5sd|ump45|p90|ppbizon|bizon)"), "smg"),
    (re.compile(r"^(glock18|glock|usps|p2000|p250|fiveseven|tec9|cz75auto|cz75|deserteagle|deagle|dualberettas|elite|r8revolver|revolver)"), "pistol"),
    (re.compile(r"^(ak47|m4a1s|m4a1|m4a4|galilar|galil|famas|aug|sg553|sg556)"), "rifle"),
]
#: Stored per spot: every player-round whatever they carried first, then by class.
CLASSES = ["all", "rifle", "dmr", "smg", "pistol", "shotgun", "lmg"]
ORIGINS = ["T", "CT"]


def gun_class(name: str) -> str | None:
    n = re.sub(r"[^a-z0-9]", "", str(name).lower())
    for rx, c in CLASS_RULES:
        if rx.match(n):
            return c
    return None


@dataclass
class Observed:
    """Per observation spot (key = square index, height band): the call-out place, and per origin and class the
    fastest and median first arrival (hundredths of a second) and n player-rounds."""

    ncx: int
    keys: np.ndarray  # u32 square index (cz * ncx + cx)
    bands: np.ndarray  # i16
    place: np.ndarray  # u8 index into places (255: none)
    fastest: np.ndarray  # u16 [len(ORIGINS), len(CLASSES), M]
    median: np.ndarray  # u16 same
    count: np.ndarray  # u16 same
    places: list[str]
    transits: np.ndarray  # structured: from, to, cls, fastest, median, n
    source: str
    matches: int
    rounds: int
    samples: int


TRANSIT = np.dtype([("a", "u1"), ("b", "u1"), ("cls", "u1"), ("pad", "u1"), ("fastest", "<u2"), ("median", "<u2"), ("n", "<u2")])
#: Transits: only to one of the next places visited, within this many seconds of leaving.
TRANSIT_HOPS, TRANSIT_MAX = 6, 40.0
#: A move longer than this between two samples (an eighth of a second) is a respawn or a teleport, not a run.
JUMP_LIMIT = 200.0


def _tables(folder: Path, map_name: str) -> list[Path]:
    """The demo tables of a map: in its folder (by the game's id or its name, `Mirage`), or named by it."""
    from . import match_name as names

    out, called = [], {map_name.lower(), names.map_name("cs2", map_name).lower()}
    for f in sorted(Path(folder).rglob("*.parquet")):
        if f.name.count(".") == 1 and (map_name.lower() in f.stem.lower() or f.parent.name.lower() in called):
            out.append(f)
    return out


@dataclass
class Runs:
    """Position samples of one or more matches from the round's start, alive, sorted by run (a player in a round)."""

    lv: np.ndarray  # [n, 3] the level's frame
    run: np.ndarray  # int64
    t: np.ndarray  # seconds since the round started
    side: np.ndarray  # index into ORIGINS
    cls: np.ndarray  # index into CLASSES (0: no gun yet)
    place: np.ndarray  # index into places, 255 none
    places: list[str]
    matches: int
    rounds: int


def load_runs(tables: list[Path], map_name: str | None = None, log=print) -> Runs:
    """The position rows of demo tables (`demos` output) of one map."""
    import pandas as pd
    import pyarrow.parquet as pq

    cols = ["map", "roundId", "roundTime", "phase", "event", "player", "side", "x", "y", "z", "weapon", "health", "place"]
    out, places = [], {}
    matches = rounds = 0
    next_run = 0
    for path in tables:
        try:
            have = set(pq.read_schema(path).names)
            t = pq.read_table(path, columns=[c for c in cols if c in have]).to_pandas()
        except Exception as e:  # a broken table is skipped, not fatal
            log(f"  skipped {path.name}: {e}")
            continue
        if map_name and "map" in t and len(t) and str(t["map"].iloc[0]).lower() != map_name.lower():
            continue
        # The last gun held, per player and round, carried over to the position rows.
        t = t[t["roundTime"].notna()].copy()
        t["cls"] = t["weapon"].astype(str).map(gun_class).astype(object)
        t = t.sort_values(["roundId", "player", "roundTime"], kind="stable")
        t["cls"] = t.groupby(["roundId", "player"], observed=True)["cls"].ffill()
        p = t[(t["event"] == "position") & (t["roundTime"] >= 0) & (t["health"].fillna(1) > 0)]
        p = p[p["side"].astype(str).isin(ORIGINS)]
        if "phase" in p:
            # After the round is decided the players are moved back for the next one: not a run.
            p = p[p["phase"].astype(str) == "live"]
        if p.empty:
            continue
        matches += 1
        rounds += p["roundId"].nunique()
        run = pd.factorize(p["roundId"].astype(str) + "\u0000" + p["player"].astype(str))[0].astype(np.int64)
        # A jump farther than a player runs between two samples (a respawn, a teleport) starts a new run.
        lv = np.stack([p["x"].to_numpy(float), p["z"].to_numpy(float), -p["y"].to_numpy(float)], axis=1)
        moved = np.r_[False, (run[1:] == run[:-1]) & (np.linalg.norm(np.diff(lv[:, [0, 2]], axis=0), axis=1) > JUMP_LIMIT)]
        run = np.cumsum(np.r_[True, run[1:] != run[:-1]] | moved).astype(np.int64) - 1 + next_run
        next_run = int(run.max()) + 1
        pl = p["place"].astype(str).to_numpy() if "place" in p else np.full(len(p), "")
        for name in pd.unique(pl):
            if name and name not in ("nan", "None") and name not in places and len(places) < 254:
                places[name] = len(places)
        out.append(dict(
            lv=lv, run=run, t=p["roundTime"].to_numpy(float),
            side=p["side"].astype(str).map({o: i for i, o in enumerate(ORIGINS)}).to_numpy(np.int64),
            cls=p["cls"].map(lambda c: CLASSES.index(c) if isinstance(c, str) and c in CLASSES else 0).to_numpy(np.int64),
            place=np.array([places.get(x, 255) for x in pl], dtype=np.int64)))
        log(f"  {path.name}: {len(p):,} samples")
    if not out:
        raise ValueError("no position rows from the round's start in these tables")
    cat = {k: np.concatenate([o[k] for o in out]) for k in out[0]}
    return Runs(cat["lv"], cat["run"], cat["t"], cat["side"], cat["cls"], cat["place"], sorted(places, key=places.get), matches, rounds)


def snap(g: Graph, pts: np.ndarray, reach_down: float = 80.0) -> np.ndarray:
    """The spot under each point (level frame): in its column or a neighbour's, the floor at most a step above and at
    most `reach_down` below (a jumping player is above the floor); -1 where there is none."""
    n = len(pts)
    best = np.full(n, -1, dtype=np.int64)
    score = np.full(n, np.inf)
    i0 = np.floor((pts[:, 0] - g.x0) / g.cell).astype(np.int64)
    j0 = np.floor((pts[:, 2] - g.z0) / g.cell).astype(np.int64)
    counts = np.diff(g.col_start.astype(np.int64))
    step = g.rules.step
    for dj in (0, -1, 1):
        for di in (0, -1, 1):
            i, j = i0 + di, j0 + dj
            ok = (i >= 0) & (i < g.nx) & (j >= 0) & (j < g.nz)
            c = np.where(ok, j * g.nx + i, 0)
            cn = np.where(ok, counts[c], 0)
            ring = (abs(di) + abs(dj)) * g.cell * 0.5
            for layer in range(int(cn.max(initial=0))):
                has = cn > layer
                s = g.col_start[c[has]].astype(np.int64) + layer
                dy = pts[has, 1] - g.y[s]
                sc = np.where((dy >= -step) & (dy <= reach_down), np.abs(dy) + ring, np.inf)
                w = np.nonzero(has)[0]
                better = sc < score[w]
                score[w[better]] = sc[better]
                best[w[better]] = s[better]
    return best


#: An observed move becomes a link where it rises or falls more than a step or crosses ground the graph has no floor
#: for, when at least this many player-rounds made it.
MIN_LINK_RUNS = 3
#: The least time a climb of two jumps takes (two jumps' rise to their top, 0.38 s each).
CLIMB_SECONDS = 0.6


def observed_links(r: Runs, g: Graph) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Links players were seen to take that the mesh alone does not give (ledges one drops off, gaps jumped,
    slopes slid down, ladders): (from, to, kind), each made by at least MIN_LINK_RUNS player-rounds."""
    rl = g.rules
    # Each sample on the ground, to the next one on the ground in the same run: what lies between (a jump, a fall,
    # a slide) is in the air or on ground the mesh has no floor for.
    spot = snap(g, r.lv)
    on = np.nonzero(spot >= 0)[0]
    pair = np.nonzero(r.run[on[1:]] == r.run[on[:-1]])[0]
    ia, ib = on[pair], on[pair + 1]
    dt = r.t[ib] - r.t[ia]
    a_pt, b_pt = r.lv[ia], r.lv[ib]
    flat = np.linalg.norm((b_pt - a_pt)[:, [0, 2]], axis=1)
    ok = (dt > 0) & (dt <= 1.5) & (flat <= 300.0 * dt + rl.cell)
    ia, sa, sb, a_pt, b_pt, dt = ia[ok], spot[ia[ok]], spot[ib[ok]], a_pt[ok], b_pt[ok], dt[ok]
    ok = sa != sb
    same, sa, sb, a_pt, b_pt, dt = ia[ok], sa[ok], sb[ok], a_pt[ok], b_pt[ok], dt[ok]
    dy = g.y[sb].astype(float) - g.y[sa].astype(float)
    # Up to two crouch-jumps (box onto box, a ladder) is a climb, and takes two jumps' time; anything higher, or
    # quicker, is a boost off a team-mate.
    ok = (dy <= rl.crouch_jump + rl.step * 0.5) | ((dy <= 2 * rl.crouch_jump) & (dt >= CLIMB_SECONDS))
    gap = np.zeros(len(sa), dtype=bool)
    for f in (0.25, 0.5, 0.75):
        mid = a_pt + (b_pt - a_pt) * f
        mid[:, 1] = g.y[sa] + dy * f + 1.0
        gap |= snap(g, mid, reach_down=rl.step) < 0
    want = ok & ((np.abs(dy) > rl.step) | gap)
    import pandas as pd

    f = pd.DataFrame({"a": sa[want], "b": sb[want], "run": r.run[same[want]]}).drop_duplicates()
    f = f.groupby(["a", "b"]).size().reset_index(name="n")
    f = f[f["n"] >= MIN_LINK_RUNS]
    a, b = f["a"].to_numpy(np.int64), f["b"].to_numpy(np.int64)
    d = g.y[b].astype(float) - g.y[a].astype(float)
    kind = np.full(len(a), WALK, dtype=np.uint8)
    kind[(d > rl.step) & (d <= rl.jump)] = JUMP
    kind[(d > rl.jump) & (d <= rl.crouch_jump + rl.step * 0.5)] = CJUMP
    kind[d > rl.crouch_jump + rl.step * 0.5] = CLIMB
    kind[(-d > rl.step) & (-d <= rl.safe_drop)] = DROP
    kind[-d > rl.safe_drop] = HURT
    return a, b, kind


#: A ladder's floors: this far (game units) beside its foot or top, and this far below or above it.
LADDER_REACH = 40.0
LADDER_BELOW = 64.0
LADDER_ABOVE = 32.0


def ladder_boxes(tris: np.ndarray) -> np.ndarray:
    """Each ladder's bounds [k, 6] (x0, y0, z0, x1, y1, z1): the ladder triangles split where they share no corner."""
    if not len(tris):
        return np.zeros((0, 6))
    key = np.round(tris.reshape(-1, 3) * 2).astype(np.int64)
    _, corner = np.unique(key, axis=0, return_inverse=True)
    corner = corner.reshape(-1, 3)
    parent = np.arange(corner.max() + 1)

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in corner:
        ra, rb, rc = root(a), root(b), root(c)
        parent[rb] = ra
        parent[root(rc)] = ra
    part = np.array([root(c[0]) for c in corner])
    out = []
    for p in np.unique(part):
        pts = tris[part == p].reshape(-1, 3)
        out.append(np.r_[pts.min(axis=0), pts.max(axis=0)])
    return np.array(out)


def ladder_links(g: Graph, boxes: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Up and down each ladder: the nearest floor beside its foot to the nearest beside its top, where both are
    there and further apart than a jump."""
    pos = g.positions()
    a, b = [], []
    for x0, y0, z0, x1, y1, z1 in boxes:
        flat = np.hypot(np.maximum(0, np.maximum(x0 - pos[:, 0], pos[:, 0] - x1)),
                        np.maximum(0, np.maximum(z0 - pos[:, 2], pos[:, 2] - z1)))
        ends = []
        for y, below, above in ((y0, LADDER_BELOW, LADDER_ABOVE), (y1, LADDER_BELOW * 0.75, LADDER_ABOVE)):
            near = np.nonzero((flat <= LADDER_REACH) & (pos[:, 1] >= y - below) & (pos[:, 1] <= y + above))[0]
            ends.append(int(near[np.lexsort((np.abs(pos[near, 1] - y), flat[near]))[0]]) if len(near) else -1)
        foot, top = ends
        if foot >= 0 and top >= 0 and g.y[top] - g.y[foot] > g.rules.jump:
            a += [foot, top]
            b += [top, foot]
    return np.array(a, dtype=np.int64), np.array(b, dtype=np.int64), np.full(len(a), LADDER, dtype=np.uint8)


def observe(r: Runs, g: Graph, source: str) -> Observed:
    """First arrivals from the round's start per observation spot, side and class, and place-to-place transits."""
    import pandas as pd

    ncx = int(math.ceil(g.nx * g.cell / OBS)) + 1
    same = r.run[1:] == r.run[:-1]
    seg = np.nonzero(same)[0]
    dist = np.linalg.norm((r.lv[seg + 1] - r.lv[seg])[:, [0, 2]], axis=1)
    seg, dist = seg[dist <= JUMP_LIMIT], dist[dist <= JUMP_LIMIT]
    # Segments between a run's consecutive samples, cut into steps of at most a quarter square, plus each run's last.
    steps = np.maximum(1, np.ceil(dist / (OBS / 4))).astype(np.int64)
    owner = np.repeat(seg, steps)
    frac = (np.arange(steps.sum()) - np.repeat(np.cumsum(steps) - steps, steps)) / np.repeat(steps, steps)
    pts = r.lv[owner] + (r.lv[owner + 1] - r.lv[owner]) * frac[:, None]
    pt_t = r.t[owner] + (r.t[owner + 1] - r.t[owner]) * frac
    last = np.nonzero(np.r_[~same, True])[0]
    pts = np.vstack([pts, r.lv[last]])
    pt_t = np.r_[pt_t, r.t[last]]
    src = np.r_[owner, last]
    cx = np.floor((pts[:, 0] - g.x0) / OBS).astype(np.int64)
    cz = np.floor((pts[:, 2] - g.z0) / OBS).astype(np.int64)
    frame = pd.DataFrame({"run": r.run[src], "key": cz * ncx + cx, "band": np.floor(pts[:, 1] / BAND).astype(np.int64),
                          "t": pt_t, "side": r.side[src], "cls": r.cls[src], "place": r.place[src]})
    first = frame.loc[frame.groupby(["run", "key", "band"])["t"].idxmin()]
    keys = first[["key", "band"]].drop_duplicates().sort_values(["key", "band"]).reset_index(drop=True)
    keys["i"] = np.arange(len(keys))
    first = first.merge(keys, on=["key", "band"])
    m = len(keys)
    fastest = np.full((len(ORIGINS), len(CLASSES), m), NONE16, dtype=np.uint16)
    median = np.full_like(fastest, NONE16)
    count = np.zeros_like(fastest)
    for (o, c), grp in _by_origin_class(first):
        s = grp.groupby("i")["t"]
        lo, mid, size = s.min(), s.median(), s.size()
        idx = lo.index.to_numpy()
        fastest[o, c, idx] = np.clip(np.round(lo.to_numpy() * 100), 0, NONE16 - 1)
        median[o, c, idx] = np.clip(np.round(mid.to_numpy() * 100), 0, NONE16 - 1)
        count[o, c, idx] = np.clip(size.to_numpy(), 0, NONE16)
    # The call-out place most samples in each spot named.
    named = frame[frame["place"] != 255].merge(keys, on=["key", "band"])
    place_of = np.full(m, 255, np.uint8)
    if len(named):
        top = named.groupby("i")["place"].agg(lambda v: v.value_counts().index[0])
        place_of[top.index.to_numpy()] = top.to_numpy(np.uint8)
    # Transits by the place of the square each sample is in, not the sample's own name: the game names a player's
    # place only once they move onto another part of the map, so just after the round's start a player stands at
    # the spawn still named where the last round ended - a minority the square's place outvotes.
    sk = np.floor((r.lv[:, 2] - g.z0) / OBS).astype(np.int64) * ncx + np.floor((r.lv[:, 0] - g.x0) / OBS).astype(np.int64)
    sb = np.floor(r.lv[:, 1] / BAND).astype(np.int64)
    packed = keys["key"].to_numpy(np.int64) * 65536 + (keys["band"].to_numpy(np.int64) + 32768)
    want = sk * 65536 + sb + 32768
    at = np.clip(np.searchsorted(packed, want), 0, max(0, m - 1))
    sample_place = np.where((m > 0) & (packed[at] == want), place_of[at].astype(np.int64), 255)
    transits = _transit_table([_transits(r.run, r.t, sample_place, r.cls)])
    return Observed(ncx, keys["key"].to_numpy(np.uint32), keys["band"].to_numpy(np.int16), place_of, fastest, median, count,
                    r.places, transits, source, r.matches, r.rounds, len(r.t))


def _by_origin_class(allf):
    for o in range(len(ORIGINS)):
        side = allf[allf["side"] == o]
        if side.empty:
            continue
        yield (o, 0), side
        for c in range(1, len(CLASSES)):
            sub = side[side["cls"] == c]
            if not sub.empty:
                yield (o, c), sub


def _transits(run: np.ndarray, t: np.ndarray, pid: np.ndarray, cls: np.ndarray) -> np.ndarray:
    """Per run, visits to places, and from each the time to enter each of the next few places (rows: a, b, cls, sec)."""
    out = []
    change = np.r_[True, (run[1:] != run[:-1]) | (pid[1:] != pid[:-1])]
    starts = np.nonzero(change)[0]
    ends = np.r_[starts[1:], len(run)] - 1
    vrun, vpid = run[starts], pid[starts]
    enter, leave, vcls = t[starts], t[ends], cls[starts]
    n = len(starts)
    for h in range(1, TRANSIT_HOPS + 1):
        a = np.arange(n - h)
        b = a + h
        ok = (vrun[a] == vrun[b]) & (vpid[a] != 255) & (vpid[b] != 255) & (vpid[a] != vpid[b])
        dt = enter[b] - leave[a]
        ok &= (dt >= 0) & (dt <= TRANSIT_MAX)
        out.append(np.stack([vpid[a][ok], vpid[b][ok], vcls[b][ok], dt[ok]], axis=1))
    return np.concatenate(out) if out else np.zeros((0, 4))


def _transit_table(rows: list[np.ndarray]) -> np.ndarray:
    import pandas as pd

    if not rows:
        return np.zeros(0, dtype=TRANSIT)
    f = pd.DataFrame(np.concatenate(rows), columns=["a", "b", "cls", "t"])
    # A run may pass a pair more than once: its first (fastest) passing counts once.
    f = f.astype({"a": int, "b": int, "cls": int})
    both = pd.concat([f, f.assign(cls=0)])
    g = both.groupby(["a", "b", "cls"])["t"]
    s = pd.DataFrame({"fastest": g.min(), "median": g.median(), "n": g.size()}).reset_index()
    out = np.zeros(len(s), dtype=TRANSIT)
    out["a"], out["b"], out["cls"] = s["a"], s["b"], s["cls"]
    out["fastest"] = np.clip(np.round(s["fastest"] * 100), 0, NONE16 - 1)
    out["median"] = np.clip(np.round(s["median"] * 100), 0, NONE16 - 1)
    out["n"] = np.clip(s["n"], 0, NONE16)
    return out


# ---------------------------------------------------------------- the file


def write(path: str | Path, g: Graph, meta: dict, obs: Observed | None = None) -> Path:
    """`<map>.movemap.bin`: magic, version, JSON header, then one zlib stream of the arrays (little-endian)."""
    header = dict(meta)
    header.update({
        "format": "3dheat-movemap", "version": VERSION, "frame": "level (x, y up, z)",
        "x0": g.x0, "z0": g.z0, "cell": g.cell, "nx": g.nx, "nz": g.nz, "nodes": g.count,
        "rules": g.rules.as_json(), "kinds": KINDS, "dirs": DIRS, "extra": len(g.ex_from),
        "minMedian": MIN_MEDIAN, "minFastest": MIN_FASTEST,
    })
    body = [g.col_start.astype("<u4").tobytes(), g.y.astype("<f4").tobytes(), g.flags.astype("u1").tobytes(), g.links.astype("u1").tobytes(),
            g.ex_from.astype("<u4").tobytes(), g.ex_to.astype("<u4").tobytes(), g.ex_kind.astype("u1").tobytes()]
    if obs is not None:
        header["observed"] = {"source": obs.source, "matches": obs.matches, "rounds": obs.rounds, "samples": obs.samples,
                              "cell": OBS, "band": BAND, "ncx": obs.ncx, "spots": len(obs.keys), "origins": ORIGINS,
                              "classes": CLASSES, "places": obs.places, "transits": len(obs.transits)}
        body += [obs.keys.astype("<u4").tobytes(), obs.bands.astype("<i2").tobytes(), obs.place.astype("u1").tobytes(),
                 obs.fastest.astype("<u2").tobytes(), obs.median.astype("<u2").tobytes(), obs.count.astype("<u2").tobytes(),
                 obs.transits.tobytes()]
    head = json.dumps(header, separators=(",", ":")).encode("utf-8")
    packed = zlib.compress(b"".join(body), 9)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(MAGIC + struct.pack("<II", VERSION, len(head)) + head + struct.pack("<I", len(packed)) + packed)
    return path


def read(path: str | Path) -> tuple[dict, Graph, Observed | None]:
    raw = Path(path).read_bytes()
    if raw[:8] != MAGIC:
        raise ValueError(f"{path}: not a movement map")
    version, hl = struct.unpack_from("<II", raw, 8)
    if version > VERSION:
        raise ValueError(f"{path}: movement map version {version}, this tool reads up to {VERSION}")
    head = json.loads(raw[16 : 16 + hl])
    (pl,) = struct.unpack_from("<I", raw, 16 + hl)
    body = zlib.decompress(raw[20 + hl : 20 + hl + pl])
    o = 0

    def take(dtype, count):
        nonlocal o
        a = np.frombuffer(body, dtype=dtype, count=count, offset=o)
        o += a.nbytes
        return a

    nx, nz, n = head["nx"], head["nz"], head["nodes"]
    rules = Rules(**head["rules"])
    g = Graph(head["x0"], head["z0"], head["cell"], nx, nz, take("<u4", nx * nz + 1), take("<f4", n), take("u1", n),
              take("u1", n * 8).reshape(n, 8), rules)
    k = head.get("extra", 0)
    g.ex_from, g.ex_to, g.ex_kind = take("<u4", k), take("<u4", k), take("u1", k)
    obs = None
    if "observed" in head:
        h = head["observed"]
        m = h["spots"]
        shape = (len(h["origins"]), len(h["classes"]), m)
        keys, bands, place = take("<u4", m), take("<i2", m), take("u1", m)
        fastest = take("<u2", math.prod(shape)).reshape(shape)
        median = take("<u2", math.prod(shape)).reshape(shape)
        count = take("<u2", math.prod(shape)).reshape(shape)
        transits = np.frombuffer(body, dtype=TRANSIT, count=h["transits"], offset=o)
        obs = Observed(h["ncx"], keys, bands, place, fastest, median, count, h["places"], transits, h["source"],
                       h["matches"], h["rounds"], h["samples"])
    return head, g, obs


# ---------------------------------------------------------------- the verb


PHYSICS_SKIP = re.compile(r"sky|grenadeclip", re.I)


def physics_triangles(tool: Path, vpk: Path, tmp: Path) -> tuple[np.ndarray, int, np.ndarray]:
    """The map's physics in the level's frame, player clips included (sky and grenade-only clips left out): triangles
    [n, 3, 3], how many of them are clips, and the ladders' triangles [k, 3, 3] (also in the first)."""
    import subprocess

    from . import glb, mapexport

    stem = vpk.stem
    run = subprocess.run([str(tool), "-i", str(vpk), "-d", "-f", f"maps/{stem}/world_physics.vmdl_c", "--gltf_export_format", "glb",
                          "-o", str(tmp)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = sorted(Path(tmp).rglob("*.glb"), key=lambda f: f.stat().st_size, reverse=True)
    if run.returncode != 0 or not found:
        raise RuntimeError(f"Source2Viewer did not export {stem}'s physics:\n{run.stdout[-800:]}{run.stderr[-800:]}")
    doc, blob = glb.read(found[0])
    out, clips, ladders = [], 0, []
    for node, extras, gl, tri in glb.meshes(doc, blob, extras=True):
        interact = [str(i).lower() for i in (extras or {}).get("InteractAs") or []]
        name = node.lower()
        if PHYSICS_SKIP.search(name) or any(PHYSICS_SKIP.search(i) for i in interact) or not len(tri):
            continue
        is_clip = "clip" in name or any("clip" in i for i in interact)
        if is_clip and "playerclip" not in name and "playerclip" not in interact:
            continue  # npc-only clips do not stop players
        lv = mapexport.to_viewer(mapexport.to_game(gl))
        out.append(lv[tri])
        clips += len(tri) if is_clip else 0
        if "ladder" in name or "ladder" in interact:
            ladders.append(lv[tri])
    if not out:
        raise RuntimeError(f"{stem}'s physics has no triangles")
    return np.concatenate(out), clips, (np.concatenate(ladders) if ladders else np.zeros((0, 3, 3)))


def level_triangles(level: Path) -> np.ndarray:
    """The collision scene of a level `map` wrote (no player clips: they are left out of it)."""
    from . import glb

    doc, blob = glb.read(level)
    scene = glb.scene_named(doc, "collision")
    out = [p[t] for name, p, t in glb.meshes(doc, blob, scene=scene) if name.split(":")[0] in ("ground", "structure") and len(t)]
    if not out:
        raise ValueError(f"{level}: no collision triangles")
    return np.concatenate(out)


def spawn_points(layouts: Path | None) -> dict[str, list[list[float]]]:
    """The teams' spawn points from `<map>.layouts.json` (the level's frame), by T / CT."""
    out: dict[str, list[list[float]]] = {"T": [], "CT": []}
    if not layouts or not layouts.is_file():
        return out
    doc = json.loads(layouts.read_text(encoding="utf-8"))
    teams = doc.get("teams") or {}
    lay = (doc.get("layouts") or [{}])[0]
    for o in (lay.get("spawns") or []) + (lay.get("objectives") or []):
        if o.get("type") == "spawn" and o.get("position"):
            name = str(teams.get(str(o.get("team")), o.get("team")))
            if name in out:
                out[name].append([float(v) for v in o["position"]])
    return out


def build(map_name: str, out: Path, level: Path | None, tables: list[Path], source: str, game: str | None = None,
          source2viewer: str | None = None, layouts: Path | None = None, log=print) -> dict:
    """Bake one map: the graph (physics with clips where the game is installed, else the level's collision scene),
    trimmed to what the spawns reach, and what the demos show. Returns the facts the report and tests use."""
    from . import mapexport as me

    t0 = time.time()
    geometry = "collision+playerclip"
    try:
        vpk = me.find_vpk(map_name, game)
        tool = me.find_source2viewer(source2viewer)
        with tempfile.TemporaryDirectory() as tmp:
            tris, clips, ladder_tris = physics_triangles(tool, vpk, Path(tmp))
    except (FileNotFoundError, RuntimeError) as e:
        if level is None or not level.is_file():
            raise
        log(f"  {e.__class__.__name__}: {str(e).splitlines()[0]} - using the level's collision scene (no player clips)")
        tris, clips, geometry = level_triangles(level), 0, "collision"
        ladder_tris = np.zeros((0, 3, 3))
    log(f"  {len(tris):,} triangles ({clips:,} player clip) in {time.time() - t0:.1f} s")
    t1 = time.time()
    g = bake(tris)
    log(f"  graph: {g.count:,} spots in {g.nx} x {g.nz} columns, {time.time() - t1:.1f} s")
    boxes = ladder_boxes(ladder_tris)
    a, b, kind = ladder_links(g, boxes)
    g = g.with_links(a, b, kind)
    log(f"  {len(boxes)} ladders, {len(a) // 2} with a floor at both ends")
    runs = load_runs(tables, map_name, log=lambda s: None) if tables else None
    if runs is not None:
        a, b, kind = observed_links(runs, g)
        g = g.with_links(a, b, kind)
        log(f"  {len(a):,} links players were seen to take beyond the mesh's ({MIN_LINK_RUNS}+ player-rounds each)")
    spawns = spawn_points(layouts)
    seeds = [nearest_spot(g, p) for team in spawns.values() for p in team]
    seeds = [s for s in seeds if s >= 0]
    if seeds:
        # What the spawns cannot reach (outside the play space, rooftops) is left out.
        g = keep_only(g, largest_parts(g, np.array(seeds)))
        log(f"  {g.count:,} spots reachable from the spawns")
    obs = None
    if runs is not None:
        t2 = time.time()
        obs = observe(runs, g, source)
        log(f"  observed: {obs.matches} matches, {obs.rounds:,} rounds, {obs.samples:,} samples, {len(obs.keys):,} spots, "
            f"{len(obs.transits):,} place transits, {time.time() - t2:.1f} s")
    from importlib.metadata import PackageNotFoundError, version

    try:
        tool_version = version("heat3d-cs2")
    except PackageNotFoundError:
        tool_version = (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip() if (Path(__file__).resolve().parent.parent / "VERSION").exists() else "?"
    meta = {"game": "cs2", "level": map_name, "units": "game units (inches)", "metresPerUnit": 0.0254,
            "source": {"geometry": geometry, "tool": "heat3d-cs2", "toolVersion": tool_version, "built": time.strftime("%Y-%m-%d")},
            "spawns": spawns}
    path = write(out, g, meta, obs)
    facts = {"path": str(path), "bytes": path.stat().st_size, "spots": g.count, "seconds": round(time.time() - t0, 1),
             "geometry": geometry}
    log(f"  wrote {path} ({facts['bytes'] / 1e6:.2f} MB) in {facts['seconds']} s")
    return facts


# ---------------------------------------------------------------- how close the graph comes to the demos


def spot_obs_index(g: Graph, obs: Observed) -> np.ndarray:
    """Per spot, its observation spot's index (-1 where none was observed)."""
    pos = g.positions()
    key = np.floor((pos[:, 2] - g.z0) / OBS).astype(np.int64) * obs.ncx + np.floor((pos[:, 0] - g.x0) / OBS).astype(np.int64)
    band = np.floor(pos[:, 1] / BAND).astype(np.int64)
    packed = obs.keys.astype(np.int64) * 65536 + (obs.bands.astype(np.int64) + 32768)
    want = key * 65536 + band + 32768
    i = np.searchsorted(packed, want)
    i = np.clip(i, 0, max(0, len(packed) - 1))
    return np.where((len(packed) > 0) & (packed[i] == want), i, -1)


def accuracy(head: dict, g: Graph, obs: Observed, p: Profile | None = None, min_n: int = MIN_FASTEST) -> dict:
    """The graph's times against the demos': from each side's spawns to every observation spot that at least
    `min_n` player-rounds reached, and between call-out places as fast as at least `min_n` made it. A ratio is
    observed fastest over the graph's fastest; under 1 means players were faster than the graph (a way missing)."""
    p = p or Profile()
    idx = spot_obs_index(g, obs)
    has = idx >= 0
    out: dict = {"profile": {"speed": p.speed}, "minN": min_n}

    def summary(r: np.ndarray) -> dict:
        if not len(r):
            return {"n": 0}
        q = np.percentile(r, [10, 50, 90])
        return {"n": int(len(r)), "p10": round(float(q[0]), 3), "p50": round(float(q[1]), 3), "p90": round(float(q[2]), 3),
                "under90": round(float(np.mean(r < 0.9)), 4)}

    for o, team in enumerate(ORIGINS):
        seeds = [s for s in (nearest_spot(g, q) for q in (head.get("spawns") or {}).get(team, [])) if s >= 0]
        if not seeds:
            continue
        t, _ = route(g, seeds, p)
        best = np.full(len(obs.keys), np.inf)
        np.minimum.at(best, idx[has], t[has])
        n = obs.count[o, 0]
        sel = (n >= min_n) & np.isfinite(best) & (best > 3)
        out[f"spawn{team}"] = summary(obs.fastest[o, 0][sel] / 100.0 / best[sel])
        out[f"spawn{team}"]["unreached"] = int(np.sum((n >= min_n) & ~np.isfinite(best)))
    tr = obs.transits[(obs.transits["cls"] == 0) & (obs.transits["n"] >= min_n)]
    ratios = []
    for a in np.unique(tr["a"]):
        src = np.nonzero(has & (obs.place[np.maximum(idx, 0)] == a))[0]
        if not len(src):
            continue
        t, _ = route(g, list(src), p, limit=60.0)
        t = t - start_seconds(p)
        for row in tr[tr["a"] == a]:
            dst = np.nonzero(has & (obs.place[np.maximum(idx, 0)] == row["b"]))[0]
            if len(dst):
                best = float(np.min(t[dst]))
                if np.isfinite(best) and best > 3:
                    ratios.append(row["fastest"] / 100.0 / best)
    out["transits"] = summary(np.array(ratios))
    return out


#: `check` fails a map when players beat the graph by more than 10 % in more than this share of spots or place pairs.
CHECK_UNDER90 = 0.10
