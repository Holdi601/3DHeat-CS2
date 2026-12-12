"""
Writes the movement-map parity fixture: the made-up level of
tests/movemap_level.py baked, with made-up demo times, as
tests/data/movemap-parity.movemap.bin, and what the tool computes on it as
tests/data/movemap-parity.json. The viewer keeps a copy of both
(src/tactics/movemap/fixtures/) and its tests must compute the same numbers.

    python tools/movemap_parity.py
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from heat3d_cs2 import movemap as mm  # noqa: E402
from tests import movemap_level as L  # noqa: E402


def main() -> int:
    out = ROOT / "tests" / "data"
    g = L.graph()
    obs = L.synthetic_observed(g)
    mm.write(out / "movemap-parity.movemap.bin", g, {"game": "test", "level": "made-up", "units": "game units", "metresPerUnit": 0.0254,
                                                     "spawns": {"T": [list(L.SOURCE)], "CT": []}}, obs)
    src = mm.nearest_spot(g, L.SOURCE)
    t, prev = mm.route(g, [src], L.PROFILE)
    targets = {}
    for name, p in L.TARGETS.items():
        s = mm.nearest_spot(g, p)
        path, k = [], s
        while k >= 0:
            path.append(int(k))
            k = int(prev[k])
        targets[name] = {"point": list(p), "spot": int(s), "seconds": float(t[s]) if math.isfinite(t[s]) else None,
                         "path": path[::-1] if math.isfinite(t[s]) else []}
    edges = [{"length": a, "dy": b, "kind": k, "seconds": mm.edge_seconds(a, b, k, L.PROFILE)}
             for a, b, k in ((12.0, 0.0, mm.WALK), (16.97, 0.0, mm.CROUCH), (24.0, 40.0, mm.JUMP), (24.0, 60.0, mm.CJUMP),
                             (12.0, -100.0, mm.DROP), (24.0, -250.0, mm.HURT), (30.0, 100.0, mm.CLIMB),
                             (30.0, 200.0, mm.LADDER), (30.0, -200.0, mm.LADDER))]
    reached = int(sum(1 for v in t if math.isfinite(v)))
    doc = {"profile": {"speed": L.PROFILE.speed}, "source": {"point": list(L.SOURCE), "spot": int(src)}, "targets": targets,
           "edges": edges, "reached": reached, "spots": g.count, "extra": int(len(g.ex_from)),
           "observed": {"spots": int(len(obs.keys)), "transits": int(len(obs.transits)), "places": obs.places,
                        "keys": obs.keys.tolist(), "fastestAllT": obs.fastest[0, 0].tolist(), "countAllT": obs.count[0, 0].tolist()}}
    (out / "movemap-parity.json").write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print(f"{out}: {g.count} spots, {len(g.ex_from)} extra links, {reached} reached, {len(obs.keys)} observed spots")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
