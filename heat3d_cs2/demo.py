"""
What a CS2 demo holds, read with demoparser2: the players sampled through the
match, and every event with a place on the map.

A demo is the server's own recording - SourceTV - so it has every player, every
tick (64 a second). Two things about the demos found in the wild decide how it
is read:

- A match can be split across files. The parts' names do not say their order
  (a "-p2" can be the earlier half), but the server's clock runs on across
  them, so parts are put in order by it, and so is everything in them.
- A recording can start before the match: warmup, a restart, a knife round.
  The match starts at the last "match start" announcement in a part, and
  warmup is left out everywhere.

Nothing here interprets the match; that is `match.py`.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

TICKRATE = 64

#: What is read for every sampled player.
PLAYER_FIELDS = [
    "X",
    "Y",
    "Z",
    "yaw",
    "pitch",
    "health",
    "armor_value",
    "team_num",
    "team_clan_name",
    "active_weapon_name",
    "is_alive",
    "last_place_name",
    "balance",
    "current_equip_value",
]

#: More of each sampled player, demoparser2's name -> the table's column. Counters ending in `_total` are the
#: game's own scoreboard counts for the match so far.
SAMPLE_FIELDS = {
    "flash_duration": "flash",
    "flash_max_alpha": "flashAlpha",
    "has_helmet": "helmet",
    "has_defuser": "defuser",
    "is_scoped": "scoped",
    "zoom_lvl": "zoom",
    "is_walking": "walking",
    "duck_amount": "duck",
    "is_airborne": "airborne",
    "in_buy_zone": "buyZone",
    "in_bomb_zone": "bombZone",
    "is_defusing": "defusing",
    "spotted": "spotted",
    "approximate_spotted_by": "spottedBy",
    "inventory": "inventory",
    "active_weapon_ammo": "ammo",
    "total_ammo_left": "ammoReserve",
    "shots_fired": "shotsFired",
    "aim_punch_angle": "aimPunch",
    "move_type": "moveType",
    "ping": "ping",
    "kills_total": "killsTotal",
    "deaths_total": "deathsTotal",
    "assists_total": "assistsTotal",
    "headshot_kills_total": "headshotKillsTotal",
    "damage_total": "damageTotal",
    "utility_damage_total": "utilityDamageTotal",
    "enemies_flashed_total": "enemiesFlashedTotal",
    "objective_total": "objectiveTotal",
    "ace_rounds_total": "aceRoundsTotal",
    "3k_rounds_total": "threeKillRoundsTotal",
    "alive_time_total": "aliveTimeTotal",
    "money_saved_total": "moneySavedTotal",
    "mvps": "mvps",
    "score": "score",
    "cash_spent_this_round": "cashSpent",
    "total_cash_spent": "cashSpentTotal",
    "round_start_equip_value": "roundStartEquipment",
    # The agent worn: the pawn's model (its file name, `agents.py`) and the loadout's agent item (its definition
    # index; the two defaults, 5036 T and 5037 CT, wear the map's own model).
    "CCSPlayerPawn.CBodyComponentBaseAnimGraph.m_hModel": "agent",
    "CCSPlayerController.m_nPawnCharacterDefIndex": "agentItem",
}

#: Where the game keeps the aim punch since its update of late 2026: the parser's `aim_punch_angle` is not in those demos.
#: The same angle, set at each shot; the flinch from being hit, once part of it, is a value of its own there.
AIM_PUNCH = "aim_punch_angle"
NEW_AIM_PUNCH = "CCSPlayerPawn.CCSPlayer_AimPunchServices.m_predictableBaseAngle"

#: What stays the same for a player through a match: read with the samples, kept once per player.
PROFILE_FIELDS = ["crosshair_code", "music_kit_id", "rank", "comp_wins", "player_color", "is_connected"]

#: The game's state besides the round count: timeouts, the bomb, players alive, losing streaks, its clock.
STATE_FIELDS = [
    "game_phase",
    "round_in_progress",
    "is_terrorist_timeout",
    "is_ct_timeout",
    "num_terrorist_timeouts",
    "num_ct_timeouts",
    "is_technical_timeout",
    "is_waiting_for_resume",
    "is_bomb_planted",
    "is_bomb_dropped",
    "num_player_alive_ct",
    "num_player_alive_t",
    "ct_losing_streak",
    "t_losing_streak",
    "match_start_time",
    "round_start_time",
]

#: The game's count of the overtime being played, 0 in regulation: it has no
#: shorter name in the parser, so it is asked for by the game's own.
OVERTIME = "CCSGameRulesProxy.CCSGameRules.m_nOvertimePlaying"

#: The game's own state, read alongside: the round count, who won it and how,
#: the score, the clock, overtime.
RULES_FIELDS = [
    "game_time",
    "total_rounds_played",
    "round_win_status",
    "round_win_reason",
    "team_rounds_total",
    "is_warmup_period",
    "is_freeze_period",
    OVERTIME,
]

#: For each player in an event: where they were, on which side, and which bomb
#: zone they stood in (0 none, 1 A, 2 B) - what names a plant's site; which way
#: they looked and how far they crouched - where a hit's ray is traced from and
#: to (`impact.py`).
EVENT_PLAYER = ["X", "Y", "Z", "team_num", "last_place_name", "which_bomb_zone", "pitch", "yaw", "duck_amount"]

#: Events the match is built from. Every other event the demo lists is read too (`read_part`).
EVENTS = [
    "player_death",
    "player_hurt",
    "player_blind",
    "weapon_fire",
    "smokegrenade_detonate",
    "flashbang_detonate",
    "hegrenade_detonate",
    "inferno_startburn",
    "decoy_detonate",
    "bomb_planted",
    "bomb_defused",
    "bomb_exploded",
    "round_freeze_end",
    "round_prestart",
    "round_announce_match_start",
]

#: Far past the end of any match: the sampled ticks are a stride up to here,
#: and the parser stops at the demo's end.
LAST_TICK = 4_000_000


@dataclass
class RawPart:
    """One demo file as the parser gives it, untouched."""

    path: str
    map: str
    #: One row per player per sampled tick: PLAYER_FIELDS, RULES_FIELDS,
    #: tick, steamid, name.
    samples: pd.DataFrame
    #: Event name -> its rows, players' fields prefixed `user_`, `attacker_`,
    #: `assister_` as the parser names them.
    events: dict[str, pd.DataFrame] = field(default_factory=dict)
    #: Every thrown grenade in flight, every tick: type, entity, thrower, x, y, z.
    grenades: pd.DataFrame | None = None
    #: The demo's header, its players (coaches and casters too), skins and item drops where it has them.
    header: dict = field(default_factory=dict)
    player_info: pd.DataFrame | None = None
    skins: pd.DataFrame | None = None
    item_drops: pd.DataFrame | None = None
    #: Every entity property's changes, as `keep.read_props` gives them; None reads them from the file when
    #: the sidecars are written (`keep.py`), which is where the rest of the demo is read too.
    props: pd.DataFrame | None = None


def _safe(read):
    """What a parser call returns, or None where this demo has nothing of the kind (the parser raises)."""
    try:
        return read()
    except BaseException as e:  # noqa: BLE001 - one missing table (or a parser panic) does not stop the rest
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        return None


def trim() -> None:
    """Freed memory back to the system: glibc keeps it otherwise, and a container's limit counts it."""
    global _LIBC
    if _LIBC is None:
        _LIBC = False
        if sys.platform.startswith("linux"):
            try:
                import ctypes

                _LIBC = ctypes.CDLL("libc.so.6")
            except OSError:
                pass
    if _LIBC:
        try:
            _LIBC.malloc_trim(0)
        except AttributeError:  # not glibc
            _LIBC = False


_LIBC = None


def shared(df: pd.DataFrame | None) -> pd.DataFrame | None:
    """
    The table with each text and list held once. The parser makes a new one for every row - a player's name half a
    million times in a long match - which takes more memory than all the numbers.
    """
    if df is None:
        return None
    for column in df.columns[df.dtypes == object]:
        seen: dict = {}
        df[column] = pd.Series(
            [seen.setdefault(str(v) if isinstance(v, list) else v, v) for v in df[column]], index=df.index, dtype=object
        )
    return df


def one_punch(df: pd.DataFrame, name: str = AIM_PUNCH) -> pd.DataFrame:
    """The table with its aim punch in one column (`name`), whichever place the demo has it in."""
    if NEW_AIM_PUNCH not in df:
        return df
    return df.drop(columns=NEW_AIM_PUNCH) if name in df else df.rename(columns={NEW_AIM_PUNCH: name})


class NewerDemo(ValueError):
    """The demo stores something in a way the installed demo parser does not know: it would be read wrong."""


#: Ticks between two looks at the players' commands; degrees a command may be off the view the server gave the player;
#: the share of a player's looks that may be; players needed to tell the parser's fault from one player's.
COMMAND_EVERY, COMMAND_OFF, COMMAND_SHARE, COMMAND_PLAYERS = 16, 1.0, 0.005, 3


def commands_misread(df: pd.DataFrame) -> bool:
    """
    Whether the parser reads this demo's player commands wrong. A command's
    view is the view the server then gives the player: in 60 pro matches read
    right, no player's was off in more than 0.1 % of the ticks. A parser older
    than the way the demo stores the commands repeats old ones, for nearly
    every player and in 0.5 to 12 % of them. One player alone (fake angles)
    is that player's doing and no reason to refuse the match.
    """
    if not {"usercmd_viewangle_x", "usercmd_viewangle_y", "pitch", "yaw", "steamid"}.issubset(df.columns):
        return False
    pitch = pd.to_numeric(df["usercmd_viewangle_x"], errors="coerce") - pd.to_numeric(df["pitch"], errors="coerce")
    yaw = pd.to_numeric(df["usercmd_viewangle_y"], errors="coerce") - pd.to_numeric(df["yaw"], errors="coerce")
    off = np.hypot(pitch, (yaw + 180.0) % 360.0 - 180.0)
    known = off.notna() & df["is_alive"].eq(True) & df["team_num"].isin([2, 3]) & ~df["steamid"].astype(str).isin(["0", ""])
    share = (off[known] > COMMAND_OFF).groupby(df["steamid"][known]).mean()
    return len(share) >= COMMAND_PLAYERS and 2 * int((share > COMMAND_SHARE).sum()) > len(share)


def refuse_newer(parser, path: str | Path) -> None:
    """Raise `NewerDemo` for a demo whose player commands the installed parser would read wrong."""
    fields = ["pitch", "yaw", "is_alive", "team_num", "usercmd_viewangle_x", "usercmd_viewangle_y"]
    df = _safe(lambda: parser.parse_ticks(fields, ticks=list(range(0, LAST_TICK, COMMAND_EVERY))))
    if df is not None and len(df) and commands_misread(df):
        from importlib.metadata import PackageNotFoundError, version

        try:
            have = f" (demoparser2 {version('demoparser2')})"
        except PackageNotFoundError:
            have = ""
        raise NewerDemo(f"{Path(path).name} was recorded by a newer Counter-Strike 2 than this tool's demo reader{have} "
                        "knows, and the players' mouse and view would come out wrong. Nothing was written. "
                        "Update the tool, then convert the demo again.")


def read_part(path: str | Path, every: int = 8) -> RawPart:
    """Read one demo file: players every `every` ticks, every event, every grenade's flight."""
    from demoparser2 import DemoParser

    from .events import in_flight

    parser = DemoParser(str(path))
    header = parser.parse_header()
    refuse_newer(parser, path)
    # The largest table comes first and is cut to the thrown ones at once, so that it is gone before the next is read.
    grenades = in_flight(_safe(parser.parse_grenades))
    grenades = shared(None if grenades is None else grenades.copy())
    trim()
    available = sorted(set(parser.list_game_events()))
    fields = PLAYER_FIELDS + list(SAMPLE_FIELDS) + [NEW_AIM_PUNCH] + PROFILE_FIELDS + RULES_FIELDS + STATE_FIELDS
    samples = shared(one_punch(parser.parse_ticks(fields, ticks=list(range(0, LAST_TICK, every)))))
    trim()
    events: dict[str, pd.DataFrame] = {}
    # Every event in one pass over the file.
    for name, df in parser.parse_events(available, player=EVENT_PLAYER, other=["total_rounds_played", "is_warmup_period"]):
        events[name] = df
    return RawPart(
        str(path),
        header.get("map_name", ""),
        samples,
        events,
        grenades=grenades,
        header=dict(header),
        player_info=_safe(parser.parse_player_info),
        skins=_safe(parser.parse_skins),
        item_drops=_safe(parser.parse_item_drops),
    )
