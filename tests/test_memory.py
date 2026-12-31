"""
Long pro demos within a 4 GB container (synthetic stand-ins, no demo files).

A converter in a 4 GB container was ended by the system (out of memory) on 2026
pro demos: the grenades' properties were read twenty at a time over every
grenade's every tick (2.6 million rows, over 5 GB in one call), the previous
call's table was still held while the next was read, and the view rows read
every player's every tick in one call. A dead worker then broke the whole
process pool.
"""

import os
import weakref
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from heat3d_cs2 import cli, keep, view
from heat3d_cs2.demo import NEW_AIM_PUNCH

# Names as 2026 demos list them (types by the game's own prefixes).
GRENADE = [
    "Grenade.CBodyComponentBaseAnimGraph.m_angRotation",
    "Grenade.CBodyComponentBaseAnimGraph.m_cellX",
    "Grenade.CBodyComponentBaseAnimGraph.m_flPlaybackRate",
    "Grenade.CBodyComponentBaseAnimGraph.m_hGraphDefinitionAG2",
    "Grenade.CBodyComponentBaseAnimGraph.m_MeshGroupMask",
    "Grenade.m_bIsLive",
    "Grenade.m_nBounces",
    "Grenade.m_vecVelocity",
    "Grenade.m_VoxelFrameData",
    "Grenade.m_iTeamNum",
    "Grenade.m_szCustomName",
    "Grenade.m_fFlags",
    "Grenade.m_clrRender",
] + [f"Grenade.m_flValue{k}" for k in range(60)]


def test_grenade_properties_are_typed_by_their_prefix():
    numbers = {p for p in GRENADE if keep._grenade_weight(p, 2) == 2}
    objects = set(GRENADE) - numbers
    assert {"Grenade.m_vecVelocity", "Grenade.CBodyComponentBaseAnimGraph.m_angRotation", "Grenade.m_VoxelFrameData",
            "Grenade.m_szCustomName", "Grenade.m_clrRender", "Grenade.CBodyComponentBaseAnimGraph.m_MeshGroupMask"} == objects
    # What the per-tick probe saw wins over the guess.
    assert keep._grenade_weight("Grenade.m_vecVelocity", 1) == 1
    assert keep._grenade_weight("Grenade.m_nBounces", keep.OBJECT) == keep.OBJECT


def test_a_grenade_call_on_a_long_match_stays_within_the_budget():
    rows = 2_583_963  # every grenade's every tick of a 2026 pro match on Dust II
    weight = {p: keep._grenade_weight(p, 2) for p in GRENADE}
    batches = keep._batches(GRENADE, weight, rows, keep.BASE_GRENADES)
    assert sorted(p for b in batches for p in b) == sorted(GRENADE)
    for b in batches:
        held = (keep.BASE_GRENADES + sum(weight[p] for p in b)) * keep.CELL * rows
        assert len(b) == 1 or held <= keep.BUDGET
        if any(weight[p] == keep.OBJECT for p in b):
            assert len(b) == 1  # a list or text column alone: it costs the most
    # Before: twenty at a time, whatever their type.
    assert max(len(b) for b in batches) < 20


class Parser:
    """Stands in for demoparser2.DemoParser: a table per call, and no call while an earlier table is still held."""

    players = 10
    grenades = 6

    def __init__(self, path, last=45_000):
        self.last = last
        self.held: list[weakref.ref] = []
        self.calls = 0
        #: Calls made while an earlier call's table was still held (a raise would read as a parser failure).
        self.overlaps = 0

    def _new(self, df):
        self.overlaps += any(r() is not None for r in self.held)
        self.held = [weakref.ref(df)]
        self.calls += 1
        return df

    def list_updated_fields(self):
        return ["m_iHealth", "m_vecOrigin", "CCSTeam.m_iScore", "CCSGameRulesProxy.CCSGameRules.m_bFreezePeriod",
                "Grenade.m_nBounces", "Grenade.m_vecVelocity"]

    def parse_ticks(self, props, ticks=None):
        ticks = np.arange(self.last + 1) if ticks is None else np.asarray(ticks)
        if len(ticks) <= 2:  # the weight probe: not a table the reader holds on to
            return pd.DataFrame({"tick": ticks, **{p: 1.0 for p in props if not p.startswith("Grenade.")}})
        n = len(ticks) * self.players
        df = pd.DataFrame({"tick": np.repeat(ticks, self.players), "steamid": np.tile(np.arange(self.players) + 7656, len(ticks)),
                           "name": "p", "entity_id": np.tile(np.arange(self.players) + 1, len(ticks))})
        for p in props:
            if p in ("entity_id", "team_num"):
                df[p] = df["entity_id"] if p == "entity_id" else 2
            elif not p.startswith("Grenade."):
                df[p] = np.arange(n) // 640 % 7 if "vec" not in p else [[1.0, 2.0, 3.0]] * n
        return self._new(df)

    def parse_grenades(self, extra=None):
        n = self.grenades * 1000
        df = pd.DataFrame({"tick": np.arange(n) % 1000, "grenade_entity_id": np.arange(n) // 1000 + 100,
                           "grenade_type": "HeGrenade", "steamid": 7656, "X": 0.0, "Y": 0.0, "Z": 0.0})
        for p in extra or []:
            df[p] = np.arange(n) // 50 % 3 if "vec" not in p else [[0.0, 0.0, 1.0]] * n
        return self._new(df) if extra else df


def test_props_hold_one_parser_table_at_a_time(monkeypatch):
    import demoparser2

    made = []

    def make(path):
        made.append(Parser(path))
        return made[-1]

    monkeypatch.setattr(demoparser2, "DemoParser", make)
    unread: list[str] = []
    tables = list(keep.read_props("x.dem", unread))
    assert made[0].calls > 3 and tables and not unread
    assert made[0].overlaps == 0, "an earlier parser call's table was still held while the next one was read"
    names = {r for t in tables for r in t.column("type").to_pylist()}
    assert {"m_iHealth", "Grenade.m_nBounces", "Grenade.m_vecVelocity"} <= names


def test_a_property_that_panics_in_one_window_is_read_alone_in_the_next(monkeypatch):
    """Without this a panicking property broke a big batch in every window: each split is another pass over the demo."""
    import demoparser2

    class Panic(BaseException):
        pass

    class Odd(Parser):
        def list_updated_fields(self):
            return Parser.list_updated_fields(self) + ["m_flOdd"] + [f"m_flN{k}" for k in range(40)]

        def parse_ticks(self, props, ticks=None):
            if ticks is not None and len(ticks) > 2 and "m_flOdd" in props:
                self.calls += 1
                raise Panic("index out of bounds")
            return Parser.parse_ticks(self, props, ticks)

    made = []
    monkeypatch.setattr(demoparser2, "DemoParser", lambda path: made.append(Odd(path, last=5 * keep.WINDOW + 99)) or made[-1])
    unread: list[str] = []
    list(keep.read_props("x.dem", unread))
    p = made[0]
    # Window 1: one big batch fails and splits (a few calls); windows 2-6: the odd one alone, one call each.
    assert "m_flOdd" in unread and "m_flN3" not in unread
    assert p.calls <= 40, p.calls  # 1.10.3: 92 (the odd one in a big batch, split again in every window)


def test_view_reads_its_ticks_in_windows_and_keeps_a_window_the_parser_panics_on(monkeypatch):
    import demoparser2

    class Panic(BaseException):
        """Stands in for pyo3_runtime.PanicException."""

    class ViewParser(Parser):
        def parse_ticks(self, props, ticks=None):
            if ticks is not None and len(ticks) and view.TICK_WINDOW - 1 <= ticks[0] <= view.TICK_WINDOW and "aim_punch_angle" in props:
                raise Panic("index out of bounds")  # the second window: aim punch cannot be read there
            df = Parser.parse_ticks(self, [p for p in props if p not in ("is_alive", "team_num", NEW_AIM_PUNCH)], ticks)
            if "is_alive" in props:
                df["is_alive"] = True
            if "team_num" in props:
                df["team_num"] = 2 + (df["steamid"] % 2)
            for p in props:
                if p in ("aim_punch_angle",):
                    df[p] = [[1.0, -1.0, 0.0]] * len(df)
            return df

    calls = []

    def make(path):
        calls.append(ViewParser(path, last=2 * view.TICK_WINDOW + 99))
        return calls[-1]

    monkeypatch.setattr(demoparser2, "DemoParser", make)
    keep_ids = {str(7656 + k) for k in range(4)}
    df = view._read_ticks("x.dem", keep_ids, 2 * view.TICK_WINDOW + 99)
    assert set(df["steamid"]) == keep_ids
    assert len(df) == (2 * view.TICK_WINDOW + 100) * 4  # every tick of every window, the panicking one too
    second = df["tick"].between(view.TICK_WINDOW, 2 * view.TICK_WINDOW - 1)
    assert df.loc[second, "punch"].isna().all() and df.loc[~second, "punch"].notna().all()
    assert df.loc[second, "x"].notna().all()


def test_the_views_windows_leave_no_gap_in_the_velocity(monkeypatch):
    """The parser takes the velocity from the tick before in the same call: the first tick of each window had none."""
    import demoparser2

    class Moving(Parser):
        def parse_ticks(self, props, ticks=None):
            given = [p for p in props if p not in ("is_alive", "team_num", NEW_AIM_PUNCH) and not p.startswith("velocity")]
            df = Parser.parse_ticks(self, given, ticks)
            df["is_alive"], df["team_num"] = True, 2
            for p in props:
                if p.startswith("velocity"):
                    df[p] = np.where(df["tick"] == df["tick"].min(), np.nan, 1.5)
            return df

    last = 2 * view.TICK_WINDOW + 99
    monkeypatch.setattr(demoparser2, "DemoParser", lambda path: Moving(path, last=last))
    df = view._read_ticks("x.dem", {"7656"}, last)
    assert len(df) == last + 1 and not df.duplicated(["tick", "steamid"]).any()
    assert set(df.loc[df["vx"].isna(), "tick"]) == {0}  # only the demo's very first


def _work(name, files, tag):
    if name == "dies":
        os._exit(9)  # what the system's out-of-memory kill looks like to the pool
    return f"{name}: ok {tag}"


@pytest.mark.parametrize("jobs", [1, 2])
def test_a_match_whose_process_dies_does_not_take_the_others_down(capsys, jobs):
    failed = cli.each(_work, {"a": [], "dies": [], "b": []}, jobs, "t")
    out = capsys.readouterr().out
    assert failed == 1
    assert "a: ok t" in out and "b: ok t" in out
    assert f"dies: failed - {cli.DIED}" in out
    assert cli.each(_work, {"dies": []}, 1, "t") == 1


def _refuses(name, files, tag):
    class Exception_(Exception):  # like demoparser2's: its class cannot be found by name, so it cannot be pickled
        pass

    raise Exception_("EntityNotFound")


def test_a_failure_that_cannot_travel_between_processes_keeps_its_reason(capsys):
    assert cli.each(_refuses, {"a": []}, 1, "t") == 1
    out = capsys.readouterr().out
    assert "a: failed - EntityNotFound" in out and "pickle" not in out


def test_more_memory_per_job_reads_the_grenades_in_fewer_calls():
    import subprocess
    import sys

    code = "import heat3d_cs2.keep as k; print(k.BUDGET >> 20, len(k._batches([f'Grenade.m_nA{i}' for i in range(237)], dict.fromkeys([f'Grenade.m_nA{i}' for i in range(237)], 2), 3_442_069, k.BASE_GRENADES)))"
    root = str(Path(__file__).resolve().parents[1])
    run = lambda env: subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True, check=True).stdout.split()  # noqa: E731
    base = {k: v for k, v in os.environ.items() if k != "HEAT3D_CS2_BUDGET_MB"}
    assert run(base) == ["600", "237"]  # a 4 GB container: one number property a call on a long 2026 pro demo
    big, n = run(dict(base, HEAT3D_CS2_BUDGET_MB="3000"))
    assert big == "3000" and int(n) <= 10


def test_a_table_is_made_once_and_holds_each_text_once():
    """A long match: half a million rows of 170 columns, copied four times over, went past 4 GB."""
    import numpy as np

    from heat3d_cs2.demo import shared
    from heat3d_cs2.events import in_flight
    from heat3d_cs2.match import NUMERIC, ROW_COLUMNS, _frame

    row = _frame({"time": np.array([1.0, 2.0]), "event": "position", "player": ["a", "b"]})
    assert list(row.columns) == ROW_COLUMNS and row["event"].tolist() == ["position"] * 2
    assert row["side"].tolist() == ["", ""] and row["x"].isna().all() and row["x"].dtype == float
    empty = _frame({})
    assert list(empty.columns) == ROW_COLUMNS and not len(empty)
    assert all((empty[c].dtype == float) == (c in NUMERIC) for c in ROW_COLUMNS)

    said = shared(pd.DataFrame({"name": ["".join(["pl", "ayer"]) for _ in range(3)] + [None],
                                 "punch": [[0.0, 1.0], [0.0, 1.0], [-0.0, 1.0], [0, 1]], "n": range(4)}))
    assert said["name"].tolist() == ["player"] * 3 + [None] and said["name"][0] is said["name"][2]
    assert said["punch"][0] is said["punch"][1]
    assert [str(v) for v in said["punch"]] == ["[0.0, 1.0]", "[0.0, 1.0]", "[-0.0, 1.0]", "[0, 1]"]
    assert shared(None) is None

    held = pd.DataFrame({"grenade_type": ["CSmokeGrenade", "CSmokeGrenadeProjectile"], "x": [float("nan"), 1.0]})
    assert in_flight(held)["grenade_type"].tolist() == ["CSmokeGrenadeProjectile"] and in_flight(None) is None


def test_an_exact_number_and_its_rounded_self_are_no_change():
    from heat3d_cs2.keep import _same

    assert _same(("value", 13735004462736315425.0), ("decoded", '"13735004462736315425"'))
    assert _same(("decoded", "1"), ("value", 1.0)) and not _same(("decoded", "2"), ("value", 1.0))
    assert not _same(("decoded", '"glove"'), ("value", 1.0)) and not _same(("vector", (1.0,)), ("value", 1.0))
