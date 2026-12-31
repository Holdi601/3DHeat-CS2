"""
The demo cut at its full packets, on made-up demos: a frame's packet holds JSON instead of the game's bits, and a
stand-in parser reads it the way the demo parser reads a real one (values stay until written again; between full packets
it starts anew, in one go it does not).
"""

import json

import numpy as np
import pandas as pd
import pytest

from heat3d_cs2 import keep, pieces
from heat3d_cs2.stream import fields

HEALTH, DUCKED, KILLS = "CCSPlayerPawn.m_iHealth", "CCSPlayerPawn.CCSPlayer_MovementServices.m_bDucked", "CCSPlayerController.m_iKills"
PHASE, SCORE = "CCSGameRulesProxy.CCSGameRules.m_gamePhase", "CCSTeam.m_iScore"
BOUNCES, ODD = "Grenade.m_nBounces", "Grenade.m_iKills"


def field(number, data):
    return pieces._field(number, data)


def table(name, entries):
    return field(1, field(1, name) + b"".join(field(2, field(1, k) + field(2, v)) for k, v in entries.items()))


def full(tick, state, tables=b""):
    return pieces.frame(13, tick, field(1, tables) + field(2, json.dumps(state).encode()))


def packet(tick, state):
    return pieces.frame(7, tick, json.dumps(state).encode())


def demo(*frames):
    return pieces.MAGIC + b"\0" * 8 + pieces.frame(1, (1 << 32) - 1, b"head") + b"".join(frames)


def test_pieces_cover_the_demo_and_share_the_tick_after_a_full_packet():
    b = demo(packet(1, {}), full(1, {}), *[packet(t, {}) for t in range(2, 11)], full(10, {}),
             *[packet(t, {}) for t in range(11, 21)], full(20, {}), *[packet(t, {}) for t in range(21, 25)])
    head, found = pieces.cut(b)
    assert b[:head].endswith(packet(1, {}))
    assert [(p.first, p.last) for p in found] == [(2, 11), (11, 21), (21, 24)]
    ticks = []
    for p in found:
        text = b"".join(b[a:z] for a, z in p.spans)
        assert full(10, {}) not in text and full(20, {}) not in text
        ticks.append(len(text) // len(packet(2, {})))
    assert ticks == [10, 11, 4]


@pytest.mark.parametrize("b", [
    b"", b"not a demo at all",
    demo(packet(1, {}), packet(2, {})),
    demo(full(1, {}), packet(2, {}), packet(3, {})),
])
def test_what_has_no_two_full_packets_is_not_cut(b, tmp_path):
    assert pieces.cut(b) == (0, [])
    (tmp_path / "x.dem").write_bytes(b)
    with pieces.files(tmp_path / "x.dem") as (found, _):
        assert found == []


def test_a_demo_cut_off_in_a_frame_ends_with_its_last_whole_one():
    b = demo(full(1, {}), *[packet(t, {}) for t in range(2, 10)], full(9, {}), *[packet(t, {}) for t in range(10, 15)])
    _, found = pieces.cut(b[:-3])
    assert [(p.first, p.last) for p in found] == [(2, 10), (10, 13)]


def entries(message):
    return {n.decode(): {k.decode(): next(bytes(v) for a, _, v in fields(e) if a == 2) for k, e in pieces._entries(t).items()}
            for n, t in pieces._tables(message).items()}


def test_every_piece_has_every_string_table():
    """The game writes a table into a full packet only when it changed. Without the classes' first values a weapon that
    was in a pocket at the cut had no values at all when it was drawn (0.5 % of all rows)."""
    out = pieces.string_tables([
        table(b"instancebaseline", {b"1": b"a"}) + table(b"userinfo", {b"0": b"x"}),
        b"",
        table(b"instancebaseline", {b"1": b"A", b"2": b"b"}),
    ])
    assert [entries(m) for m in out] == [
        # A class the demo names later is there from the start: the parser does not take one within a piece.
        {"instancebaseline": {"1": b"a", "2": b"b"}, "userinfo": {"0": b"x"}},
        {"instancebaseline": {"1": b"a", "2": b"b"}, "userinfo": {"0": b"x"}},
        {"instancebaseline": {"1": b"A", "2": b"b"}, "userinfo": {"0": b"x"}},
    ]


class Parser:
    """Reads the made-up demos. Everything is `{entity: {property: value}}`; a list stands for a property that is told
    as its last entry; an entity's None ends it."""

    calls: list = []

    def __init__(self, path):
        with open(path, "rb") as f:
            self.b = f.read()
        self.path = str(path)

    def frames(self):
        i = 16
        while i < len(self.b):
            kind, i = pieces._varint(self.b, i)
            tick, i = pieces._varint(self.b, i)
            n, i = pieces._varint(self.b, i)
            if i + n >= len(self.b):
                return  # as the parser does: a frame that ends where the file does is passed over
            yield kind, tick, self.b[i : i + n]
            i += n

    def states(self, one_go):
        now = {}
        for kind, tick, data in self.frames():
            if kind == 13:
                data = next((bytes(v) for n, _, v in fields(data) if n == 2), b"")
                if data and not one_go:
                    now = {}
                if one_go or not data:
                    continue
            elif kind != 7:
                continue
            for e, props in json.loads(data).items():
                if props is None:
                    now.pop(e, None)
                    continue
                now.setdefault(e, {}).update({p: (v[-1] if isinstance(v, list) and v and isinstance(v[0], int) else v) for p, v in props.items()})
            if kind == 7:
                yield tick, now

    def list_updated_fields(self):
        return [HEALTH, DUCKED, KILLS, PHASE, SCORE, BOUNCES, ODD]

    def parse_ticks(self, props, ticks=None):
        Parser.calls.append((self.path, tuple(props)))
        rows = {}
        for tick, now in self.states(DUCKED in props):
            for e, have in now.items():
                if e.startswith("p") and (ticks is None or tick in set(ticks)):
                    rows[tick, e] = {"tick": tick, "steamid": 7000 + int(e[1:]), "name": e, "entity_id": int(e[1:]), "team_num": 2,
                                     **{p: now.get("rules", {}).get(p) if p == PHASE else now.get("team", {}).get(p) if p == SCORE
                                        else have.get(p) for p in props if p not in ("entity_id", "team_num") and not p.startswith(("Grenade", "usercmd"))}}
        df = pd.DataFrame(list(rows.values()))
        for c in df:
            if c != "name" and len(df):
                df[c] = pd.to_numeric(df[c])
        return df

    def parse_grenades(self, extra=None):
        rows = {}
        for tick, now in self.states(True if "3dheat-cs2" not in self.path and "heat3d-cs2" not in self.path else False):
            for e, have in now.items():
                if e.startswith("g"):
                    rows[tick, e] = {"tick": tick, "grenade_entity_id": int(e[1:]), "grenade_type": "HE", "steamid": 7001,
                                     **{p: have.get(p) for p in extra or []}}
        if not rows:
            return pd.DataFrame()  # as the parser gives it: no columns either
        out = pd.DataFrame(list(rows.values()), columns=["tick", "grenade_entity_id", "grenade_type", "steamid", *(extra or [])])
        return out.astype({p: float for p in extra or []})


def made_up():
    """Three pieces: a dead player's pawn left out of a full packet, a list a full packet tells whole, a grenade in
    flight over a cut, another one with the same number later, a change at the very tick after a full packet."""
    f = {t: {} for t in range(1, 31)}
    f[1] = {"p1": {HEALTH: 100, KILLS: 0, DUCKED: 0}, "p2": {HEALTH: 100, KILLS: 0, DUCKED: 0}, "rules": {PHASE: 1}, "team": {SCORE: 0}}
    f[5] = {"p2": {HEALTH: 0}, "p1": {KILLS: 1}}
    f[8] = {"g50": {BOUNCES: 0, ODD: 0}}
    f[9] = {"g50": {BOUNCES: 1, ODD: 4}}
    f[11] = {"p1": {HEALTH: 80}, "team": {SCORE: 1}}
    f[13] = {"g50": None}
    f[14] = {"p2": {HEALTH: 0}, "p1": {KILLS: 3}}  # written again as it was; the kills of the whole match told by the list
    f[16] = {"g50": {BOUNCES: 1, ODD: 0}}
    f[18] = {"g50": None, "p2": {HEALTH: 100}}
    f[25] = {"p2": {HEALTH: 40}, "rules": {PHASE: 2}}
    cuts = {
        1: {"p1": {HEALTH: 100, KILLS: 0, DUCKED: 0}, "p2": {HEALTH: 100, KILLS: 0, DUCKED: 0}, "rules": {PHASE: 1}, "team": {SCORE: 0}},
        10: {"p1": {HEALTH: 100, KILLS: [1, 0, 3], DUCKED: 0}, "p2": {KILLS: [0, 0]}, "rules": {PHASE: 1}, "team": {SCORE: 0},
             "g50": {BOUNCES: 1, ODD: [4, 9]}},
        20: {"p1": {HEALTH: 80, KILLS: [3, 0], DUCKED: 0}, "p2": {HEALTH: 100, KILLS: [0, 0], DUCKED: 0}, "rules": {PHASE: 1}, "team": {SCORE: 1}},
    }
    frames = []
    for t in range(1, 31):
        frames.append(packet(t, f[t]))
        if t in cuts:
            frames.append(full(t, cuts[t]))
    return demo(*frames, pieces.frame(0, 30, b""))


def rows(tables):
    out = []
    for t in tables:
        out += [(r["type"], r["entity"], r["tick"], r["value"], r["name"], r["player"]) for r in t.to_pylist()]
    return sorted(out, key=str)


def test_read_in_pieces_is_what_one_go_gives(monkeypatch, tmp_path):
    import demoparser2

    monkeypatch.setattr(demoparser2, "DemoParser", Parser)
    path = tmp_path / "x.dem"
    path.write_bytes(made_up())
    Parser.calls = []
    got = rows(keep.read_props(path, []))
    assert any("heat3d-cs2-" in c[0] for c in Parser.calls), "it was not read in pieces"
    # The property a full packet tells otherwise is read from the demo itself, in one go.
    assert {p for c in Parser.calls if str(path) == c[0] for p in c[1]} >= {KILLS, DUCKED}

    monkeypatch.setattr(pieces, "cut", lambda b: (0, []))

    class OneGo(Parser):
        def states(self, one_go):
            return Parser.states(self, True)

    monkeypatch.setattr(demoparser2, "DemoParser", OneGo)
    assert got == rows(keep.read_props(path, []))
    health = [(e, t, v) for p, e, t, v, *_ in got if p == HEALTH]
    # No row at the cut for the dead player, and none where the same 0 is written again.
    assert health == [(1, 1, 100.0), (1, 11, 80.0), (2, 1, 100.0), (2, 18, 100.0), (2, 25, 40.0), (2, 5, 0.0)]
    # The second grenade 50 starts anew though its bounces are the first one's last.
    assert [(t, v) for p, e, t, v, *_ in got if p == BOUNCES] == [(16, 1.0), (8, 0.0), (9, 1.0)]


def test_a_piece_the_parser_does_not_read_means_the_whole_demo_as_before(monkeypatch, tmp_path):
    import demoparser2

    class Whole(Parser):
        def parse_ticks(self, props, ticks=None):
            if "heat3d-cs2-" in self.path:
                raise ValueError("a piece")
            return Parser.parse_ticks(self, props, ticks)

    monkeypatch.setattr(demoparser2, "DemoParser", Whole)
    path = tmp_path / "x.dem"
    path.write_bytes(made_up())
    Parser.calls = []
    got = rows(keep.read_props(path, []))
    assert (HEALTH, 1, 11, 80.0, "p1", "7001") in got
    assert len(Parser.calls) < 10, "what failed on the piece made the whole demo's properties go one by one"


def change(ticks, entities, values):
    return keep.changes("a", np.array(ticks), np.array(entities), np.array(values, dtype=float))


def test_a_value_told_again_after_a_cut_is_no_change():
    running = keep._Running()
    assert running.follow(change([1, 2], [1, 1], [5, 6]))["value"].tolist() == [5, 6]
    again = keep._from(change([2, 3, 4], [1, 1, 1], [np.nan, 6, 7]), 3)
    assert running.follow(again)["value"].tolist() == [7]
    assert running.follow(keep._from(change([4, 5], [1, 1], [np.nan, 7]), 5)) is None
    assert running.follow(keep._from(change([5, 6], [1, 1], [7, 8]), 6))["value"].tolist() == [8]
