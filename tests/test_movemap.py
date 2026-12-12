"""The movement map on a made-up level: what links the mesh gives, the times along them, the file, the demo times."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from heat3d_cs2 import movemap as mm

from . import movemap_level as L

PARITY = Path(__file__).parent / "data"


@pytest.fixture(scope="module")
def g() -> mm.Graph:
    return L.graph()


def spot(g, p):
    s = mm.nearest_spot(g, p)
    assert s >= 0, p
    return s


def kinds_between(g, a, b):
    src, dst, kind = g.targets()
    return set(kind[(src == a) & (dst == b)].tolist())


def test_flat_floor_is_walked_at_run_speed(g):
    a, b = spot(g, (30, 0, 30)), spot(g, (30, 0, 270))
    t, _ = mm.route(g, [a], L.PROFILE)
    pa, pb = g.positions()[a], g.positions()[b]
    straight = abs(pb[2] - pa[2]) / L.PROFILE.speed + mm.start_seconds(L.PROFILE)
    assert t[b] == pytest.approx(straight, abs=1e-9)


def test_boxes_are_climbed_as_the_game_allows(g):
    t, prev = mm.route(g, [spot(g, L.SOURCE)], L.PROFILE)
    on40, on60, on100 = spot(g, (108, 40, 108)), spot(g, (288, 60, 108)), spot(g, (108, 100, 348))
    assert math.isfinite(t[on40]) and math.isfinite(t[on60])
    assert not math.isfinite(t[on100]), "100 units is more than a crouch-jump"
    _, _, kinds = g.targets()
    assert mm.JUMP in kinds and mm.CJUMP in kinds and mm.DROP in kinds

    def kinds_on_path(s):
        out = set()
        while prev[s] >= 0:
            out |= kinds_between(g, prev[s], s)
            s = prev[s]
        return out

    assert mm.JUMP in kinds_on_path(on40)
    assert mm.CJUMP in kinds_on_path(on60)


def test_the_high_box_is_left_by_dropping(g):
    top = spot(g, (108, 100, 348))
    t, _ = mm.route(g, [top], L.PROFILE)
    assert math.isfinite(t[spot(g, (30, 0, 30))])


def test_the_wall_is_passed_only_through_the_door(g):
    t, prev = mm.route(g, [spot(g, (380, 0, 60))], L.PROFILE)
    past = spot(g, (444, 0, 60))
    s, xs = past, []
    while s >= 0:
        xs.append(g.positions()[s])
        s = prev[s]
    crossing = [p for p in xs if 400 <= p[0] <= 412]
    assert crossing and all(216 <= p[2] <= 288 for p in crossing)


def test_the_low_tunnel_is_crouched_through(g):
    s = spot(g, (444, 0, 132))
    assert g.flags[s] & mm.F_CROUCH
    assert not g.flags[spot(g, (444, 0, 252))] & mm.F_CROUCH
    _, _, kinds = g.targets()
    assert mm.CROUCH in kinds


def test_the_tower_is_climbed_by_its_ladder():
    bare = L.graph(ladders=False)
    top = mm.nearest_spot(bare, (288.0, 200.0, 348.0))
    t, _ = mm.route(bare, [mm.nearest_spot(bare, L.SOURCE)], L.PROFILE)
    assert top >= 0 and not math.isfinite(t[top])  # no way up without the ladder
    boxes = mm.ladder_boxes(L.LADDER)
    assert boxes.shape == (1, 6) and boxes[0].tolist() == [276, 0, 296, 300, 200, 300]
    g = L.graph()
    kinds = g.ex_kind[g.ex_kind == mm.LADDER]
    assert len(kinds) == 2  # up and down
    src = mm.nearest_spot(g, L.SOURCE)
    t, prev = mm.route(g, [src], L.PROFILE)
    top = mm.nearest_spot(g, (288.0, 200.0, 348.0))
    foot = mm.nearest_spot(g, (288.0, 0.0, 280.0))
    # Up the ladder at 200 a second plus getting on and off, after walking to its foot.
    climb = t[top] - t[foot]
    assert 1.0 + L.PROFILE.ladder_cost < climb < 1.0 + L.PROFILE.ladder_cost + 0.5
    # Two ladders that share no corner are two ladders.
    two = mm.ladder_boxes(np.concatenate([L.LADDER, L.box(0, 0, 0, 10, 50, 4)]))
    assert len(two) == 2


def test_edge_seconds():
    p = mm.Profile(speed=200.0)
    assert mm.edge_seconds(100, 0, mm.WALK, p) == pytest.approx(0.5)
    assert mm.edge_seconds(100, 0, mm.CROUCH, p) == pytest.approx(100 / (200 * 0.34))
    assert mm.edge_seconds(100, 40, mm.JUMP, p) == pytest.approx(0.5 + p.jump_cost)
    # A long fall takes its fall time when that is longer than the run.
    assert mm.edge_seconds(12, -200, mm.DROP, p) == pytest.approx(math.sqrt(400 / 800) + p.drop_cost)
    assert mm.edge_seconds(30, 200, mm.LADDER, p) == pytest.approx(30 / p.speed + 1.0 + p.ladder_cost)
    slow = mm.Profile(speed=150.0)
    assert mm.edge_seconds(0, -150, mm.LADDER, slow) == pytest.approx(1.0 + slow.ladder_cost)
    assert mm.start_seconds(p) == pytest.approx(200 / (2 * p.accel))


def test_file_round_trip(tmp_path, g):
    obs = L.synthetic_observed(g)
    f = mm.write(tmp_path / "x.movemap.bin", g, {"game": "test", "level": "made-up", "spawns": {"T": [list(L.SOURCE)], "CT": []}}, obs)
    head, g2, o2 = mm.read(f)
    assert head["format"] == "3dheat-movemap" and head["version"] == mm.VERSION
    for k in ("col_start", "y", "flags", "links", "ex_from", "ex_to", "ex_kind"):
        assert np.array_equal(getattr(g, k), getattr(g2, k)), k
    assert np.array_equal(obs.fastest, o2.fastest) and np.array_equal(obs.count, o2.count)
    assert o2.places == obs.places and len(o2.transits) == len(obs.transits)


def test_newer_version_refused(tmp_path, g):
    f = mm.write(tmp_path / "x.movemap.bin", g, {"game": "test", "level": "made-up"})
    raw = bytearray(f.read_bytes())
    raw[8] = mm.VERSION + 1
    f.write_bytes(bytes(raw))
    with pytest.raises(ValueError):
        mm.read(f)


def test_first_arrivals_fastest_median_and_count(g):
    obs = L.synthetic_observed(g)
    pos = np.array([[260.0, 0.0, 30.0]])
    key = int(np.floor((pos[0, 2] - g.z0) / mm.OBS)) * obs.ncx + int(np.floor((pos[0, 0] - g.x0) / mm.OBS))
    i = int(np.nonzero((obs.keys == key) & (obs.bands == 0))[0][0])
    o, rifle = mm.ORIGINS.index("T"), mm.CLASSES.index("rifle")
    assert obs.count[o, 0, i] == 3 and obs.count[o, rifle, i] == 3
    first = (mm.OBS * math.floor((260 - g.x0) / mm.OBS) + g.x0 - 30) / 240
    assert obs.fastest[o, 0, i] == round(first * 100)
    assert obs.median[o, 0, i] == round(first * 100)
    assert obs.count[mm.ORIGINS.index("CT"), 0, i] == 0
    assert obs.places[obs.place[i]] == "Bravo"
    # Alpha -> Bravo: leaving Alpha at x 135, entering at 150, one step of 1/16 s for every run.
    tr = obs.transits[(obs.transits["cls"] == 0)]
    assert len(tr) == 1 and tr["n"][0] == 3 and tr["fastest"][0] == round(15 / 240 * 100)


def test_a_stale_place_name_at_the_start_is_outvoted(g):
    # Regression: the game names a player's place only once they move onto another part of the map, so a player put
    # back at the spawn is still named where the last round ended for a moment; that made "anywhere -> spawn" in a
    # tenth of a second. A fourth run stands in Bravo named Alpha for two samples, then Bravo.
    rows = []
    for run, delay in ((0, 0.0), (1, 0.0), (2, 1.0)):
        for k in range(17):
            x = 30 + 15 * k
            rows.append((run, delay + k * 15 / 240, x, 0, 30, 0, 1, 0 if x < 150 else 1))
    rows += [(3, k * 15 / 240, 255 - 3 * k, 0, 30, 0, 1, 0 if k < 2 else 1) for k in range(6)]
    obs = mm.observe(L.runs_of(rows), g, "pro")
    tr = obs.transits[obs.transits["cls"] == 0]
    assert len(tr) == 1 and tr["n"][0] == 3


def test_observed_links_add_what_players_did(g):
    # From the floor players get 100 up in one sample (a boost): never a link. Across the wall where there is no door,
    # three players move in one sample: ground the mesh has no floor for between, so a link.
    rows = []
    for run in range(3):
        rows += [(10 + run, 0.0, 170, 0, 348, 0, 0, 255), (10 + run, 0.125, 150, 100, 348, 0, 0, 255)]
        rows += [(20 + run, 0.0, 390, 0, 150, 0, 0, 255), (20 + run, 0.125, 420, 0, 150, 0, 0, 255)]
        # A long pause between two samples (a gap of 3 s) is no move at all: left out, and the rest still read.
        rows += [(40 + run, 0.0, 30, 0, 30, 0, 0, 255), (40 + run, 3.0, 30, 0, 300, 0, 0, 255)]
    a, b, kind = mm.observed_links(L.runs_of(rows), g)
    ends = {(round(float(g.positions()[x][0])), round(float(g.positions()[y][0]))) for x, y in zip(a, b)}
    assert any(xa < 400 and xb > 412 for xa, xb in ends)
    assert not any(float(g.y[y]) - float(g.y[x]) > 90 for x, y in zip(a, b)), "a 100 rise in an eighth of a second is a boost"
    # The same rise over two jumps' time is a climb.
    rows = [(30 + r, t, 170, y, 348, 0, 0, 255) for r in range(3) for t, y in ((0.0, 0), (0.7, 100))]
    a, b, kind = mm.observed_links(L.runs_of(rows), g)
    assert mm.CLIMB in kind.tolist()


def test_parity_fixture_matches_the_level():
    """The fixture the viewer's tests read is this level baked now, and the times in its JSON are route()'s."""
    head, g2, _ = mm.read(PARITY / "movemap-parity.movemap.bin")
    g = L.graph()
    for k in ("col_start", "y", "flags", "links", "ex_from", "ex_to", "ex_kind"):
        assert np.array_equal(getattr(g, k), getattr(g2, k)), k
    want = json.loads((PARITY / "movemap-parity.json").read_text(encoding="utf-8"))
    t, _ = mm.route(g2, [want["source"]["spot"]], mm.Profile(**want["profile"]))
    for name, case in want["targets"].items():
        assert mm.nearest_spot(g2, case["point"]) == case["spot"], name
        got = t[case["spot"]]
        assert (got if math.isfinite(got) else None) == pytest.approx(case["seconds"], abs=1e-9) if case["seconds"] is not None else not math.isfinite(got)
