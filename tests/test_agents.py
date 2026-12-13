"""
The agent a player wears, from the pawn's model handle: the game's id of the model's name turned back into the
model's file name, on the hand-built demo with handles of made-up and known names.
"""

from __future__ import annotations

import numpy as np

from heat3d_cs2 import agents
from heat3d_cs2.match import build_match
from heat3d_cs2.output import table

from .fixtures import two_rounds


def test_the_games_hash_of_a_model_name():
    # The id a demo gives the default CT agent's pawn.
    assert agents.model_id("characters/models/ctm_sas/ctm_sas.vmdl") == 10254416614829638596
    # Case, backslashes and the compiled file's `_c` do not change it.
    assert agents.model_id("Characters\\Models\\CTM_SAS\\ctm_sas.vmdl_c") == 10254416614829638596
    # Every tail length (0-7 bytes past the 8-byte blocks) hashes without error and differently.
    ids = {agents.murmur64b(b"x" * n) for n in range(17)}
    assert len(ids) == 17


def test_known_patterns_name_an_agent_without_the_game(monkeypatch):
    monkeypatch.setenv("HEAT3D_CS2_NO_GAME", "1")
    agents.table.cache_clear()
    agents._by_float.cache_clear()
    try:
        ct = agents.model_id("characters/models/ctm_sas/ctm_sas.vmdl")
        t = agents.model_id("agents/models/tm_leet/tm_leet_variantb.vmdl")
        assert agents.agent_of(np.uint64(ct)) == "ctm_sas"
        assert agents.agent_of(t) == "tm_leet_variantb"
        # A column with gaps comes as floats.
        assert agents.agent_of(float(t)) == "tm_leet_variantb"
        assert agents.agent_of(12345) == "" and agents.agent_of(float("nan")) == "" and agents.agent_of(None) == ""
    finally:
        agents.table.cache_clear()
        agents._by_float.cache_clear()


def test_each_sample_names_the_agent(monkeypatch):
    monkeypatch.setenv("HEAT3D_CS2_NO_GAME", "1")
    agents.table.cache_clear()
    agents._by_float.cache_clear()
    raw = two_rounds()
    s = raw.samples
    ct = agents.model_id("characters/models/ctm_fbi/ctm_fbi_variantb.vmdl")
    t = agents.model_id("characters/models/tm_phoenix/tm_phoenix.vmdl")
    s[agents.FIELD] = np.where(s["team_num"] == 3, np.uint64(ct), np.uint64(t)).astype(np.uint64)
    s["CCSPlayerController.m_nPawnCharacterDefIndex"] = np.where(s["team_num"] == 3, 5037, 5036)
    try:
        match = build_match([raw], "alpha-vs-bravo-m1-test")
    finally:
        agents.table.cache_clear()
        agents._by_float.cache_clear()
    pos = match.rows[match.rows["event"] == "position"]
    by_side = pos.groupby("side")["agent"].agg(set).to_dict()
    assert by_side == {"CT": {"ctm_fbi_variantb"}, "T": {"tm_phoenix"}}
    assert set(pos.loc[pos["side"] == "CT", "agentItem"]) == {5037.0}
    # A player's events carry the agent of their last sample: the figure keeps its model through shots and hits.
    named = match.rows[(match.rows["event"] != "position") & (match.rows["steamid"] != "") & (match.rows["state_weapon"] != "")]
    assert len(named) and set(named["agent"]) <= {"ctm_fbi_variantb", "tm_phoenix"} and "" not in set(named["agent"])
    assert {"agent", "agentItem"} <= set(table(match).column_names)
