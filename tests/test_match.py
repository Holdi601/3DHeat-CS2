"""
The match from its demo parts: rounds and how they were won, kills with
openings and trades, damage as health lost, clutches, the scoreboard, and the
table the heatmap reads - on a demo built by hand, so every answer is known.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

from heat3d_cs2.match import Round, _match_winner, _plant_sites, build_match, chains
from heat3d_cs2.output import HINTS, write
from heat3d_cs2.stats import player_stats, round_summaries, scoreboard_text, summary

from .fixtures import POSITIONS, death, halves, samples, two_rounds


@pytest.fixture(scope="module")
def match():
    return build_match([two_rounds()], "alpha-vs-bravo-m1-test")


def by_name(stats):
    return {p["name"]: p for p in stats}


class TestRounds:
    def test_each_round_its_winner_reason_and_score(self, match):
        assert [r.number for r in match.rounds] == [1, 2]
        assert [(r.winner, r.reason) for r in match.rounds] == [("T", "elimination"), ("T", "bomb")]
        assert match.rounds[0].score == {"Alpha": 1, "Bravo": 0}
        assert match.rounds[1].score == {"Alpha": 2, "Bravo": 0}
        assert match.rounds[0].sides == {"Alpha": "T", "Bravo": "CT"}
        assert match.teams == ["Alpha", "Bravo"]

    def test_the_clock_starts_at_the_match(self, match):
        r = match.rounds[0]
        # Freeze time ends at tick 640: 10 s in, decided at tick 1664.
        assert r.start == pytest.approx(10.0)
        assert r.end == pytest.approx(1664 / 64)

    def test_economy_and_the_plant(self, match):
        assert match.rounds[0].buy == {"T": "pistol", "CT": "pistol"}
        assert match.rounds[1].buy == {"T": "full", "CT": "full"}
        plant = match.rounds[1].plant
        assert plant["site"] == "A" and plant["player"] == "ash" and plant["steamid"] == "2"
        # Planted at tick 4000 of a round whose freeze time ended at 2560:
        # seconds into the round, as a kill's time is.
        assert plant["time"] == pytest.approx((4000 - 2560) / 64)
        assert plant["place"] == "BombsiteA"
        assert match.rounds[1].exploded == pytest.approx(4790 / 64)

    def test_a_plant_site_is_a_letter_never_an_entity(self):
        plants = pd.DataFrame(
            {
                # The game's bomb zone; else the place name; else another plant on the same zone entity.
                "user_which_bomb_zone": [2, np.nan, 0, 0, np.nan],
                "user_last_place_name": ["Middle", "BombsiteA", "Middle", "Middle", None],
                "site": [326, 325, 325, 999, 326],
            }
        )
        assert _plant_sites(plants) == ["B", "A", "A", "", "B"]
        no_zone = plants.drop(columns=["user_which_bomb_zone"])
        assert _plant_sites(no_zone) == ["", "A", "A", "", ""]

    def test_a_draw_is_decided_with_no_winner(self):
        raw = two_rounds()
        rounds = [
            {"freeze": 640, "end": 1664, "winner": 2, "reason": 9, "deaths": {"3": 1280, "1": 1400, "4": 1600}},
            {"freeze": 2560, "end": 4800, "winner": 1, "reason": 10, "deaths": {}},
        ]
        raw.samples = samples(rounds)
        m = build_match([raw], "x")
        assert [(r.number, r.winner, r.reason) for r in m.rounds] == [(1, "T", "elimination"), (2, "", "draw")]
        assert m.incomplete == []
        assert m.rounds[1].score == {"Alpha": 1, "Bravo": 0}
        r2 = summary(m)["rounds"][1]
        assert (r2["winner"], r2["winnerTeam"]) == ("", "")
        assert set(m.rows.loc[m.rows["round"] == 2, "won"].dropna()) == {0.0}

    def test_every_row_says_the_round_end_reason_and_the_match_outcome(self, match):
        pos = match.rows[match.rows["event"] == "position"]
        assert dict(pos.groupby("round")["roundEndReason"].first()) == {1: "elimination", 2: "bomb"}
        # No win panel and no regulation win in two rounds: the match's outcome is not known.
        assert match.winner == "" and pos["matchWon"].isna().all()
        doc = summary(match)
        assert (doc["winner"], doc["winnerSource"]) == (None, None)

    def test_the_match_win_panel_names_the_winner_on_every_row(self):
        raw = two_rounds()
        raw.events["cs_win_panel_match"] = pd.DataFrame({"tick": [4900]})
        m = build_match([raw], "x")
        assert (m.winner, m.winner_source) == ("Alpha", "winPanel")
        rows = m.rows[m.rows["team"] != ""]
        assert set(rows.loc[rows["team"] == "Alpha", "matchWon"]) == {1.0}
        assert set(rows.loc[rows["team"] == "Bravo", "matchWon"]) == {0.0}
        # The round's outcome stays the round's: Bravo's rows lost both rounds, Alpha's won both.
        assert set(rows.loc[rows["team"] == "Bravo", "won"].dropna()) == {0.0}
        assert summary(m)["winner"] == "Alpha"

    def test_the_match_winner_from_a_regulation_win_a_surrender_or_not_at_all(self):
        def rounds(a, b, reason="elimination"):
            return [Round(number=a + b, start=0, end=1, until=2, winner="T", reason=reason, score={"A": a, "B": b}, sides={})]

        assert _match_winner(rounds(13, 9), 12, False) == ("A", "regulation")
        # Level after regulation: overtime, which only the win panel closes.
        assert _match_winner(rounds(13, 12), 12, False) == ("", None)
        assert _match_winner(rounds(16, 13), 12, True) == ("A", "winPanel")
        # Overtime won without the panel (a demo cut right after the last round), and overtimes still running.
        assert _match_winner(rounds(16, 14), 12, False) == ("A", "overtime")
        assert _match_winner(rounds(19, 15), 12, False) == ("A", "overtime")
        assert _match_winner(rounds(15, 13), 12, False) == ("", None)
        assert _match_winner(rounds(16, 15), 12, False) == ("", None)
        assert _match_winner(rounds(18, 16), 12, False) == ("", None)
        assert _match_winner(rounds(7, 3, "surrender"), 12, False) == ("A", "surrender")
        # A recording that stops halfway, a tie, no half known.
        assert _match_winner(rounds(9, 5), 12, False) == ("", None)
        assert _match_winner(rounds(6, 6), 12, True) == ("", None)
        assert _match_winner(rounds(13, 2), None, False) == ("", None)

    def test_pistol_rounds_from_where_the_sides_swap(self):
        # Halves of three, then an overtime whose own halves swap too.
        plan = [(False, 0)] * 3 + [(True, 0)] * 3 + [(True, 1), (False, 1)]
        for overtime in (True, False):
            m = build_match([halves(plan, overtime=overtime)], "x")
            assert [r.sides["Alpha"] for r in m.rounds] == ["T"] * 3 + ["CT"] * 4 + ["T"]
            assert (m.half, m.pistol) == (3, [1, 4])
            assert [r.buy["T"] for r in m.rounds] == ["pistol", "full", "full", "pistol", "full", "full", "full", "full"]
        doc = summary(m)
        assert (doc["halfLength"], doc["pistolRounds"]) == (3, [1, 4])

    def test_without_a_swap_only_round_one_is_a_pistol_round(self, match):
        assert (match.half, match.pistol) == (None, [1])
        m = build_match([halves([(False, 0)] * 4)], "x")
        assert m.pistol == [1] and [r.buy["T"] for r in m.rounds] == ["pistol", "full", "full", "full"]

    def test_teams_without_clan_names_are_named_by_their_first_side(self):
        m = build_match([two_rounds(clans=False)], "x")
        assert sorted(m.teams) == ["Started CT", "Started T"]
        assert m.rounds[0].score == {"Started T": 1, "Started CT": 0}


class TestKills:
    def test_opening_trades_and_flags(self, match):
        k = match.kills
        assert list(k["victim"]) == ["bob", "ace", "ben"]
        assert list(k["opening"]) == [True, False, False]
        # bob's death is avenged by ben 1.9 s later, ace's by ash 3.1 s later.
        assert list(k["traded"]) == [True, True, False]
        assert list(k["trade"]) == [False, True, True]
        assert bool(k["headshot"].iloc[0]) and k["weapon"].iloc[0] == "AK-47"

    def test_a_suicide_is_no_teamkill_and_the_opening_is_an_enemys_kill(self):
        raw = two_rounds()
        # ash kills his teammate ace, bob dies to his own grenade, then ash kills ben.
        raw.events["player_death"] = pd.DataFrame(
            [death(1200, "2", "1"), death(1250, "3", "3", weapon="hegrenade"), death(1600, "2", "4")]
        )
        m = build_match([raw], "x")
        k = m.kills
        assert list(k["victim"]) == ["ace", "bob", "ben"]
        assert list(k["teamkill"]) == [True, False, False]
        assert list(k["suicide"]) == [False, True, False]
        assert list(k["opening"]) == [False, False, True]
        p = by_name(player_stats(m))
        assert (p["ash"]["teamkills"], p["bob"]["teamkills"]) == (1, 0)
        assert (p["ash"]["kills"], p["ash"]["openingKills"], p["ben"]["openingDeaths"]) == (1, 1, 1)
        assert (p["bob"]["deaths"], p["bob"]["kills"]) == (1, 0)
        counts = m.rows["event"].value_counts().to_dict()
        assert (counts["kill"], counts["death"]) == (1, 3)
        flags = [(x["teamkill"], x["suicide"], x["opening"]) for x in round_summaries(m)[0]["kills"]]
        assert flags == [(True, False, False), (False, True, False), (False, False, True)]

    def test_noscope_and_a_blind_attacker_are_written(self, tmp_path):
        raw = two_rounds()
        raw.events["player_death"].loc[0, "noscope"] = True
        raw.events["player_death"].loc[1, "attackerblind"] = True
        m = build_match([raw], "x")
        rows = m.rows
        kill = rows[rows["event"] == "kill"].set_index("other")
        died = rows[rows["event"] == "death"].set_index("player")
        assert (kill.loc["bob", "noscope"], kill.loc["bob", "attackerBlind"]) == (1, 0)
        assert (kill.loc["ace", "noscope"], kill.loc["ace", "attackerBlind"]) == (0, 1)
        assert died.loc["bob", "noscope"] == 1 and died.loc["ace", "attackerBlind"] == 1
        assert rows.loc[rows["event"] == "position", "noscope"].isna().all()
        flags = [(x["noscope"], x["attackerBlind"]) for x in round_summaries(m)[0]["kills"]]
        assert flags == [(True, False), (False, True), (False, False)]
        data, _ = write(m, tmp_path)
        table = pq.read_table(data)
        assert str(table.schema.field("noscope").type) == "int8"
        assert str(table.schema.field("attackerBlind").type) == "int8"

    def test_damage_is_health_lost(self, match):
        # 60 then a 137 on 40 health; 100 on ace; 120 on ben.
        assert list(match.damage["damage"]) == [60, 40, 100, 100]


class TestScoreboard:
    def test_the_numbers(self, match):
        p = by_name(player_stats(match))
        assert (p["ace"]["kills"], p["ace"]["deaths"], p["ace"]["headshotPct"]) == (1, 1, 100.0)
        assert p["ace"]["adr"] == pytest.approx(50.0)
        assert p["ash"]["adr"] == pytest.approx(50.0)
        assert p["bob"]["adr"] == 0
        # Everyone killed, survived or was traded in both rounds.
        assert {n: s["kast"] for n, s in p.items()} == {"ace": 100.0, "ash": 100.0, "bob": 100.0, "ben": 100.0}
        assert (p["ace"]["openingKills"], p["bob"]["openingDeaths"]) == (1, 1)
        assert (p["ben"]["tradeKills"], p["ash"]["tradeKills"]) == (1, 1)
        assert p["ash"]["plants"] == 1

    def test_clutches(self, match):
        r1 = round_summaries(match)[0]
        clutches = {c["player"]: (c["against"], c["won"]) for c in r1["clutches"]}
        # ben was alone against two after bob fell; ash alone against ben after ace.
        assert clutches == {"ben": (2, False), "ash": (1, True)}
        p = by_name(player_stats(match))
        assert (p["ash"]["clutches"], p["ash"]["clutchesWon"]) == (1, 1)

    def test_the_text_scoreboard(self, match):
        text = scoreboard_text(summary(match))
        assert "Alpha 2" in text and "rounds  1:TK 2:TB" in text


class TestTheTable:
    def test_a_hit_says_where_the_shooter_stood_and_where_the_victim_looked(self, match):
        hurt = match.rows[match.rows["event"] == "hurt"].iloc[0]
        # ace (T) hits bob: ace's place and side on bob's row, bob looking along +y (yaw 90).
        assert (hurt["attackerX"], hurt["attackerY"], hurt["attackerZ"]) == (POSITIONS["1"][0], POSITIONS["1"][1], -160.0)
        assert hurt["attackerSide"] == "T" and hurt["side"] == "CT"
        assert (hurt["dirX"], hurt["dirY"], hurt["dirZ"]) == pytest.approx((0.0, 1.0, 0.0), abs=1e-9)
        assert set(match.rows.loc[match.rows["event"] != "hurt", "attackerSide"]) == {""}

    def test_events_where_they_happened(self, match):
        rows = match.rows
        counts = rows["event"].value_counts().to_dict()
        assert counts["kill"] == 3 and counts["death"] == 3 and counts["hurt"] == 4
        assert counts["shot"] == 1 and counts["throw"] == 1  # the knife is not a shot
        assert counts["smoke"] == 1 and counts["plant"] == 1 and counts["explode"] == 1
        smoke = rows[rows["event"] == "smoke"].iloc[0]
        assert (smoke["x"], smoke["y"], smoke["player"]) == (50.0, 60.0, "ash")
        # Where it went off has no place name of its own; where the thrower stood is said as that.
        assert (smoke["place"], smoke["throwerPlace"]) == ("", "BombsiteA")
        assert set(rows.loc[rows["event"] != "smoke", "throwerPlace"]) == {""}
        explode = rows[rows["event"] == "explode"].iloc[0]
        # The planting team's, when the demo says the bomb went off.
        assert (explode["player"], explode["steamid"], explode["side"], explode["team"]) == ("ash", "2", "T", "Alpha")
        assert explode["place"] == "BombsiteA"
        assert explode["time"] == pytest.approx(4790 / 64)
        kill = rows[rows["event"] == "kill"].iloc[0]
        assert (kill["player"], kill["other"], kill["opening"], kill["round"]) == ("ace", "bob", 1, 1)

    def test_positions_are_live_and_labelled(self, match):
        pos = match.rows[match.rows["event"] == "position"]
        # Freeze time is kept, before the round's start, as its own phase.
        frozen = pos["phase"] == "freeze"
        assert frozen.any() and (pos.loc[frozen, "roundTime"] < 0).all()
        assert len(pos) and (pos.loc[~frozen, "roundTime"] >= 0).all()
        assert set(pos["side"]) == {"T", "CT"}
        assert set(pos["team"]) == {"Alpha", "Bravo"}
        assert set(pos.loc[pos["player"] == "ace", "weapon"]) == {"Knife"}
        # Looking along the yaw, pitched down: unit vectors.
        n = np.sqrt(pos["dirX"] ** 2 + pos["dirY"] ** 2 + pos["dirZ"] ** 2)
        assert np.allclose(n, 1.0, atol=1e-6)
        assert (pos["dirZ"] < 0).all()
        won = pos[pos["round"] == 1]
        assert set(won.loc[won["side"] == "T", "won"]) == {1.0}

    def test_written_with_its_reading_instructions(self, match, tmp_path):
        data, doc = write(match, tmp_path)
        table = pq.read_table(data)
        hints = json.loads(table.schema.metadata[b"heat3d"])
        assert hints == HINTS
        assert hints["axes"]["flipY"] is True
        assert table.num_rows == len(match.rows)
        summary_doc = json.loads(doc.read_text(encoding="utf-8"))
        assert summary_doc["format"] == "heat3d-cs2-match"
        assert summary_doc["version"] == 3
        assert summary_doc["rounds"][1]["plant"]["time"] == 22.5
        assert summary_doc["score"] == {"Alpha": 2, "Bravo": 0}
        assert summary_doc["missing"] == []


class TestParts:
    def test_parts_in_order_whatever_their_names(self):
        whole = two_rounds()
        first = two_rounds()
        # A second file carrying on from the first: same rounds two and on,
        # its clock after the first's.
        later = two_rounds(clock0=1000.0 + 6000 / 64)
        later.samples["total_rounds_played"] += 2
        later.events["round_freeze_end"]["total_rounds_played"] += 2
        found = chains([later, first])
        assert len(found) == 1 and found[0][0] is first
        assert len(chains([whole, two_rounds()])) == 2

    def test_a_restarted_server_clock_still_follows_on(self):
        first = two_rounds(clock0=3000.0)
        later = two_rounds(clock0=100.0)
        later.samples["total_rounds_played"] += 2
        later.events["round_freeze_end"]["total_rounds_played"] += 2
        (chain,) = chains([later, first])
        m = build_match(chain, "x")
        assert [r.number for r in m.rounds] == [1, 2, 3, 4]
        starts = [r.start for r in m.rounds]
        assert starts == sorted(starts)


class TestRestoredRounds:
    def test_one_row_per_player_per_tick_the_one_that_leads_on(self):
        from heat3d_cs2.match import _one_per_tick

        raw = two_rounds()
        s = raw.samples
        # A restore: for two sampled ticks ace also shows up where the voided
        # round left him, far from where he goes on from.
        stale = s[(s["steamid"] == "1") & s["tick"].isin([800, 808])].copy()
        stale["X"] = 9000.0
        doubled = pd.concat([s, stale], ignore_index=True)
        once = _one_per_tick(doubled)
        assert not once.duplicated(["steamid", "tick"]).any()
        assert len(once) == len(s)
        assert (once.loc[once["steamid"] == "1", "X"] < 9000).all()


def test_the_verdict_is_in_the_file(match, tmp_path):
    data, doc = write(match, tmp_path)
    verdict = json.loads(pq.read_metadata(data).metadata[b"heat3d_check"])
    assert verdict["game"] == "cs2" and {c["id"]: c["ok"] for c in verdict["checks"]}["undecoded"] is True
    assert json.loads(doc.read_text(encoding="utf-8"))["selfCheck"]["check"] == verdict
