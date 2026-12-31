"""
Everything a demo holds that the table and the match document do not, kept
whole beside them, and the self-check of where each thing went - the rule all
3DHeat converters follow:
https://github.com/Holdi601/3DHeat/blob/main/docs/converters.md

Four sidecars, `<match>.<what>.parquet`, each with `time` on the table's
clock, the demo `tick` and the `part` (the demo file, in the match's order):

- `events`: every game event the parser reads, every key of it as the parser
  gives it (`decoded`, JSON), warmup and all - the table has them in part.
- `props`: every entity property the parser can read, each time it changed
  (long: one row per change - tick, entity, property, value). The players'
  pawns and controllers, their active weapon, every grenade, the game rules,
  the teams, the players' commands.
- `strings`: every entry of the string tables, as each snapshot holds them.
- `packets`: every other frame and network message of the demo, whole
  (`stream.py`); a few decoded in part.

Nothing is thinned in them. The self-check (`completeness`) counts, for each
kind of thing as the demo has it, how many there were, how many went whole
into the table or document, in part, raw only, and lost.
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import pieces, stream
from .demo import EVENT_PLAYER, TICKRATE
from .demo import trim as _trim
from .events import plain

RULE = "https://github.com/Holdi601/3DHeat/blob/main/docs/converters.md"

#: What the parser adds to an event besides its own keys: the players'
#: state at that tick (kept in the props sidecar) and the round count.
_ADDED = {"total_rounds_played", "is_warmup_period"} | {
    f"{who}_{f}" for who in ("user", "attacker", "assister") for f in EVENT_PLAYER
}

#: An event of the demo -> the table's `event` values its rows carry where they are not its own name.
IN_TABLE = {
    "chat_message": ("chat",),
    "player_death": ("death",),
    "player_hurt": ("hurt",),
    "player_blind": ("blind",),
    "weapon_fire": ("shot", "throw", "slash"),
    "smokegrenade_detonate": ("smoke",),
    "flashbang_detonate": ("flash",),
    "hegrenade_detonate": ("he",),
    "inferno_startburn": ("molotov",),
    "decoy_detonate": ("decoy",),
    "bomb_planted": ("plant",),
    "bomb_defused": ("defuse",),
    "bomb_exploded": ("explode", "bomb_exploded"),
}

#: The players' commands as the parser reads them (their whole messages are svc_UserCmds in the packets sidecar).
USERCMD = [
    "usercmd_viewangle_x",
    "usercmd_viewangle_y",
    "usercmd_viewangle_z",
    "usercmd_buttonstate_1",
    "usercmd_buttonstate_2",
    "usercmd_buttonstate_3",
    "usercmd_consumed_server_angle_changes",
    "usercmd_forward_move",
    "usercmd_left_move",
    "usercmd_impulse",
    "usercmd_mouse_dx",
    "usercmd_mouse_dy",
    "usercmd_left_hand_desired",
    "usercmd_weapon_select",
]

#: What one parser call may hold, in bytes: a number costs CELL bytes a row (the parser's own values and the
#: table it hands over, measured on 2026 pro demos at 16-23), a list or text about OBJECT times that. The
#: players' properties are read in windows of ticks, the grenades' (which the parser gives only whole) in
#: fewer properties at a time the longer the demo. A converter in a 4 GB container stays within it so (3.7 GB
#: with the file cache at 800 MB on a 450 MB pro demo: 600 leaves room for longer ones). With more memory per job,
#: HEAT3D_CS2_BUDGET_MB raises it: the grenades of a long demo (3-4 million rows) fit one number property a call
#: at 600 MB (about 240 passes over the demo, half the time of a match) and about 50 at 3,000 MB (peak ~2.5 GB more).
BUDGET = max(100, int(os.environ.get("HEAT3D_CS2_BUDGET_MB") or 600)) << 20
CELL = 16
#: Ticks per window of the players' properties.
WINDOW = 20_000
#: Weight of a property the parser gives as objects (lists, text) against a number.
OBJECT = 25
#: Columns every call gives besides the properties asked for: tick, player, name, entity (a grenade's position,
#: type and thrower too).
BASE_TICKS = 4
BASE_GRENADES = 8
#: A grenade property's type by the game's own prefix (the per-tick probe does not see grenades): numbers and
#: flags; any other (vectors, angles, colours, names, arrays) counts as an object.
_NUMBER = re.compile(r"\.m_(?:n|i|fl|f|b|h|cell|ub|us|un|u|e|ch)[A-Z0-9_]")

#: Message and frame numbers read in part elsewhere (besides `stream.DECODERS`): the game events and the bullets
#: (the parser's events), the entity stream and the commands (its props), the file header (the document's header).
READ_ELSEWHERE = {("message", 207), ("message", 452), ("message", 55), ("message", 76), ("frame", 1)}


# ---------------------------------------------------------------- the clock


def _clock(source) -> tuple[float, float, float]:
    """A part's (server clock at its first tick, that tick, the match's zero on the server clock)."""
    _, clock0, tick0, offset = source
    return clock0, tick0, offset


def _times(source, ticks) -> np.ndarray:
    clock0, tick0, offset = _clock(source)
    t = np.asarray(ticks, dtype=float)
    out = clock0 + (t - tick0) / TICKRATE - offset
    # Before the first tick (the signon) there is no time.
    return np.where(t < 0, np.nan, out)


# ---------------------------------------------------------------- events


def _event_rows(name: str, df: pd.DataFrame) -> dict:
    own = [c for c in df.columns if c != "tick" and c not in _ADDED]
    records = df[own].to_dict("records") if own else [{}] * len(df)
    decoded = [json.dumps({k: plain(v) for k, v in r.items()}, ensure_ascii=False, separators=(",", ":")) for r in records]

    def text(c):
        return df[c].map(lambda v: "" if v is None or (isinstance(v, float) and math.isnan(v)) else str(plain(v))).tolist() if c in df else [""] * len(df)

    entity = next((c for c in ("entityid", "entindex") if c in df), None)
    return {
        "tick": df["tick"].to_numpy(dtype=np.int64),
        "type": [name] * len(df),
        "name": text("user_name"),
        "player": text("user_steamid"),
        "entity": pd.to_numeric(df[entity], errors="coerce").to_numpy(dtype=float) if entity else np.full(len(df), np.nan),
        "decoded": decoded,
    }


EVENTS_SCHEMA = pa.schema([
    ("time", pa.float64()), ("tick", pa.int32()), ("part", pa.int8()), ("type", pa.string()), ("name", pa.string()),
    ("player", pa.string()), ("entity", pa.int32()), ("decoded", pa.string()),
])


def write_events(match, path: Path) -> tuple[Counter, Counter]:
    """Every game event of every part, whole. Returns (seen, written) per event name."""
    seen: Counter = Counter()
    written: Counter = Counter()
    tables = []
    for k, source in enumerate(match.sources):
        raw = source[0]
        for name, df in sorted(raw.events.items()):
            if df is None or not len(df):
                continue
            seen[name] += len(df)
            rows = _event_rows(name, df)
            tables.append(pa.table({
                "time": pa.array(_times(source, rows["tick"]), pa.float64()),
                "tick": pa.array(rows["tick"], pa.int32()),
                "part": pa.array(np.full(len(df), k), pa.int8()),
                "type": pa.array(rows["type"], pa.string()),
                "name": pa.array(rows["name"], pa.string()),
                "player": pa.array(rows["player"], pa.string()),
                "entity": pa.array(rows["entity"], pa.float64(), from_pandas=True).cast(pa.int32(), safe=False),
                "decoded": pa.array(rows["decoded"], pa.string()),
            }, schema=EVENTS_SCHEMA))
            written[name] += len(df)
    table = pa.concat_tables(tables) if tables else EVENTS_SCHEMA.empty_table()
    pq.write_table(table, path, compression="zstd", use_dictionary=["type", "name", "player"])
    return seen, written


def events_in_document(match) -> Counter:
    """How many rows of the table and entries of the document carry each event of the demo."""
    table = Counter(match.rows["event"].astype(str)) if len(match.rows) else Counter()
    doc = Counter(e["event"] for e in match.events)
    out: Counter = Counter()
    names = {name for source in match.sources for name in source[0].events}
    for name in names:
        out[name] = sum(table[t] for t in IN_TABLE.get(name, (name,))) + doc[name]
    if "fire_bullets" in names and len(match.rows):
        # The bullets are told in the shots' detail.
        shots = match.rows[match.rows["event"].isin(["shot", "throw", "slash"])]
        out["fire_bullets"] = int((shots["detail"].astype(str) != "").sum())
    return out


# ---------------------------------------------------------------- props


PROPS_SCHEMA = pa.schema([
    ("time", pa.float64()), ("tick", pa.int32()), ("part", pa.int8()), ("type", pa.string()), ("name", pa.string()),
    ("player", pa.string()), ("entity", pa.int32()), ("value", pa.float64()), ("vector", pa.list_(pa.float64())),
    ("decoded", pa.string()),
])


def group_of(prop: str) -> str:
    """A property's group for the self-check: its class (`CCSPlayerPawn`, `Weapon`...) or `usercmd`."""
    return "usercmd" if prop.startswith("usercmd_") else prop.split(".", 1)[0]


def _plain(v: object) -> object:
    """A value as JSON takes it, nested lists and maps too (`events.plain` for the rest)."""
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, np.ndarray)):
        return [_plain(x) for x in v]
    return plain(v)


def _json(v) -> str:
    return json.dumps(_plain(v), ensure_ascii=False, separators=(",", ":"))


def changes(prop: str, tick: np.ndarray, entity: np.ndarray, col: np.ndarray, gaps: bool = False) -> dict | None:
    """
    One property's values, one per entity per tick, ordered by entity then
    tick: the rows where it changed - its first value, every new one, and
    where it went empty (`keep`, a mask over the rows). Numbers (flags as
    0/1) in `value`, lists of numbers in `vector`, anything else - text, and
    whole numbers past what a float holds exactly - as JSON in `decoded`.
    With `gaps`, an entity missing for a tick starts again: an entity number
    used again by a new grenade.
    """
    n = len(tick)
    if not n:
        return None
    first = np.ones(n, bool)
    first[1:] = entity[1:] != entity[:-1]
    if gaps:
        first[1:] |= tick[1:] - tick[:-1] > 1
    notnull = ~pd.isna(col) if col.dtype == object else ~np.isnan(col.astype(float))
    same = np.zeros(n, bool)
    value = vector = decoded = None
    kinds = _kinds(col, notnull) if col.dtype == object else {col.dtype.type}
    if kinds <= {bool, np.bool_}:
        value = np.full(n, np.nan)
        value[notnull] = col[notnull] == True  # noqa: E712 - numpy compares element by element
    elif all(issubclass(k, (int, float, np.integer, np.floating)) for k in kinds) and not _too_big(col, notnull):
        value = np.full(n, np.nan)
        value[notnull] = col[notnull].astype(float)
    elif kinds <= {list, np.ndarray} and (matrix := _matrix(col[notnull])) is not None:
        vector = np.full((n, matrix.shape[1]), np.nan)
        vector[notnull] = matrix
        eq = (vector[1:] == vector[:-1]) | (np.isnan(vector[1:]) & np.isnan(vector[:-1]))
        same[1:] = eq.all(axis=1)
    elif kinds <= {str} or all(issubclass(k, (int, np.integer)) for k in kinds):
        same[1:] = col[1:] == col[:-1]
        decoded = col
    else:
        decoded = np.array([_json(x) if ok else None for x, ok in zip(col, notnull)], dtype=object)
        same[1:] = decoded[1:] == decoded[:-1]
    if value is not None:
        same[1:] = value[1:] == value[:-1]
    # Equal only where both have a value; both empty is no change either.
    same[1:] &= notnull[1:] & notnull[:-1]
    same[1:] |= ~notnull[1:] & ~notnull[:-1]
    keep = (~same | first) & ~(first & ~notnull)
    if not keep.any():
        return None
    out = {"tick": tick[keep], "entity": entity[keep], "type": prop, "keep": keep}
    if value is not None:
        out["value"] = value[keep]
    if vector is not None:
        out["vector"] = [row.tolist() if ok else None for row, ok in zip(vector[keep], notnull[keep])]
    if decoded is not None:
        out["decoded"] = [_json(x) if ok else None for x, ok in zip(decoded[keep], notnull[keep])]
    return out


def _too_big(col: np.ndarray, notnull: np.ndarray) -> bool:
    """Whole numbers a float64 does not hold exactly (steamids, item ids): kept as text."""
    if col.dtype.kind == "f" or not notnull.any():
        return False
    values = col[notnull]
    if col.dtype == object:
        return any(isinstance(v, (int, np.integer)) and abs(int(v)) >= 2**53 for v in values)
    return bool((np.abs(values.astype(np.float64)) >= 2**53).any())


def _kinds(col: np.ndarray, notnull: np.ndarray) -> set:
    return {type(x) for x in col[notnull][:1000]}


def _matrix(values: np.ndarray) -> np.ndarray | None:
    """Lists of numbers, all as long, as a matrix; None otherwise."""
    try:
        lists = pa.array(values, type=pa.list_(pa.float64()))
    except (pa.ArrowInvalid, pa.ArrowTypeError, TypeError, ValueError):
        return None
    lengths = pc.list_value_length(lists).to_numpy(zero_copy_only=False)
    if not len(lengths) or lengths[0] < 1 or (lengths != lengths[0]).any():
        return None
    return lists.flatten().to_numpy(zero_copy_only=False).reshape(len(lengths), int(lengths[0]))


def _props_table(found: list[dict], names: np.ndarray, players: np.ndarray) -> pa.Table:
    """
    Change rows of several properties as one table (no time yet). `names`
    and `players` are per row of the properties' common order, as the masks
    in `found` select them.
    """
    if not found:
        return PROPS_SCHEMA.empty_table().drop_columns(["time", "part"])
    n = [len(f["tick"]) for f in found]
    vector: list = []
    decoded: list = []
    for f, k in zip(found, n):
        vector.extend(f.get("vector", [None] * k))
        decoded.extend(f.get("decoded", [None] * k))
    entity = np.concatenate([np.asarray(f["entity"], dtype=float) for f in found])
    return pa.table({
        "tick": pa.array(np.concatenate([f["tick"] for f in found]).astype(np.int64), pa.int32()),
        "type": pa.array(np.repeat(np.array([f["type"] for f in found], dtype=object), n), pa.string()),
        "name": pa.array(np.concatenate([names[f["keep"]] for f in found]), pa.string()),
        "player": pa.array(np.concatenate([players[f["keep"]] for f in found]), pa.string()),
        "entity": pa.array(entity, pa.float64(), from_pandas=True).cast(pa.int32(), safe=False),
        "value": pa.array(np.concatenate([f.get("value", np.full(k, np.nan)) for f, k in zip(found, n)]), pa.float64(),
                          from_pandas=True),
        "vector": pa.array(vector, pa.list_(pa.float64())),
        "decoded": pa.array(decoded, pa.string()),
    })


def _labels(values: pd.Series) -> np.ndarray:
    """A column as text in an object array, cheaply: each distinct value converted once."""
    codes, uniques = pd.factorize(values, use_na_sentinel=True)
    labels = np.array([("" if pd.isna(u) else str(u)) for u in uniques] + [""], dtype=object)
    return labels[codes]


def _batches(props: list[str], weight: dict[str, int], rows: int, base: int = 0) -> list[list[str]]:
    """Properties in batches that keep a parser call of `rows` rows (and `base` columns it always gives) within
    the budget."""
    rows = max(1, rows)
    most = max(1, (BUDGET - base * CELL * rows) // (CELL * rows))
    out: list[list[str]] = []
    batch: list[str] = []
    total = 0
    for prop in sorted(props, key=lambda x: (weight.get(x, OBJECT), x)):
        w = weight.get(prop, OBJECT)
        if batch and total + w > most:
            out.append(batch)
            batch, total = [], 0
        batch.append(prop)
        total += w
    return out + ([batch] if batch else [])


def _passes(read, batches: list[list[str]], unread: list[str], panicked: list[str] | None = None):
    """
    `read(batch)` for each batch: the batch and the properties the parser
    gave. One it does not give is unread; a batch it fails on is split until
    the failing ones are alone (those also go to `panicked`). The caller lets
    go of a table before taking the next: only one parser call's table is held
    at a time.
    """
    stack = [b for b in reversed(batches) if b]
    while stack:
        batch = stack.pop()
        _trim()
        try:
            df = read(batch)
        except BaseException as e:  # noqa: BLE001 - the parser fails on some properties: the rest are read
            # A panic in the parser (pyo3's PanicException) is a BaseException, not an Exception.
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            if len(batch) == 1:
                unread.append(batch[0])
                if panicked is not None:
                    panicked.append(batch[0])
            else:
                stack += [batch[len(batch) // 2 :], batch[: len(batch) // 2]]
            continue
        unread.extend(c for c in batch if c not in df)
        got = [c for c in batch if c in df]
        yield got, df
        del df


def _weights(parser, props: list[str], ticks: list[int], panicked: list[str] | None = None) -> dict[str, int]:
    """
    Each property's weight, from what the parser gives for it at a few ticks:
    objects are heavy. A probe the parser panics on is split until the
    failing properties are alone (they go to `panicked`, typed by the game's
    prefix like the grenades'): one panicking property must not make every
    property count as heavy. (1.10.3 did that on 2026 pro demos: 6 properties
    a call instead of ~50, about 1,150 full passes over the demo instead of
    ~150, most of an hour a map in a 1.5-CPU container.)
    """
    out: dict[str, int] = {}
    stack = [list(props)]
    while stack:
        batch = stack.pop()
        try:
            df = parser.parse_ticks(batch, ticks=ticks)
        except BaseException as e:  # noqa: BLE001 - the parser panics on some properties at some ticks
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            if len(batch) == 1:
                out[batch[0]] = 2 if _NUMBER.search(batch[0]) else OBJECT
                if panicked is not None:
                    panicked.append(batch[0])
            else:
                stack += [batch[len(batch) // 2 :], batch[: len(batch) // 2]]
            continue
        # One it gives nothing for here is mostly one it gives nothing for at all (or only for grenades): light.
        out.update({c: (OBJECT if df[c].dtype == object else 1) if c in df else 2 for c in batch})
        del df
    return out


def _grenade_weight(prop: str, seen: int | None) -> int:
    """A grenade property's weight: as the probe saw it, else by the game's type prefix."""
    if seen in (1, OBJECT):
        return seen
    return 2 if _NUMBER.search(prop) else OBJECT


class _Running:
    """
    What each property last was, over the pieces of a demo. A piece starts from a full packet, which leaves out what
    nobody can see (a dead player's pawn): such a value is empty there until it is written again. Written again as it
    was, it did not change, and is no row.
    """

    def __init__(self):
        self.last: dict[str, dict[int, object]] = {}

    def follow(self, found: dict | None, ends: dict[int, int] | None = None, gone: set[int] | None = None) -> dict | None:
        """One property's changes in a piece without those that only say again what was there. `ends`: only entities in
        it can have been there before (grenades), up to that tick; `gone`: entities that are not there any more."""
        if found is None:
            return None
        last = self.last.setdefault(found["type"], {})
        entity = found["entity"]
        values = found.get("value")
        kind = "value"
        if values is None:
            kind = "vector" if "vector" in found else "decoded"
            values = [tuple(v) if isinstance(v, list) else v for v in found[kind]]
        first = np.flatnonzero(np.r_[True, entity[1:] != entity[:-1]]) if len(entity) else []
        again = []
        for i in first:
            e = int(entity[i])
            if (ends is None or found["tick"][i] <= ends.get(e, -1)) and e in last and _same(last[e], (kind, values[i])):
                again.append(i)
        for i in np.r_[first[1:], len(entity)] - 1 if len(entity) else []:
            last[int(entity[i])] = (kind, values[i])
        for e in gone or ():
            last.pop(e, None)
        if not again:
            return found
        stay = np.ones(len(entity), bool)
        stay[again] = False
        return _only(found, stay)


def _same(a: tuple, b: tuple) -> bool:
    if a == b:
        return True
    if a[0] == b[0] == "value":
        return a[1] != a[1] and b[1] != b[1]
    if {a[0], b[0]} == {"value", "decoded"}:
        # A whole number past what a float holds: exact in one minute, a float where the parser had gaps in the next.
        value, text = (a[1], b[1]) if a[0] == "value" else (b[1], a[1])
        return isinstance(text, str) and text.strip('"').lstrip("-").isdigit() and float(text.strip('"')) == value
    return False


def _only(found: dict, stay: np.ndarray) -> dict | None:
    """Some of a property's changes."""
    if not stay.any():
        return None
    keep = found["keep"].copy()
    keep[np.flatnonzero(keep)[~stay]] = False
    out = {"tick": found["tick"][stay], "entity": found["entity"][stay], "type": found["type"], "keep": keep}
    for k in ("value", "vector", "decoded"):
        if k in found:
            v = found[k]
            out[k] = v[stay] if isinstance(v, np.ndarray) else [x for x, ok in zip(v, stay) if ok]
    return out


def _player_table(batch: list[str], df: pd.DataFrame, start: int, ticks: int, running: _Running | None = None):
    """A window of `ticks` ticks: its players' properties as change rows (None: nothing in it), and the players a
    tick it held."""
    if not len(df) or "entity_id" not in df:
        return None, 0
    if df["entity_id"].isna().any():
        df = df[df["entity_id"].notna()]
    order = np.lexsort((df["tick"].to_numpy(), df["entity_id"].to_numpy()))
    tick = df["tick"].to_numpy()[order]
    entity = df["entity_id"].to_numpy(dtype=np.int64)[order]
    found = [_followed(_from(changes(c, tick, entity, df[c].to_numpy()[order]), start), running) for c in batch]
    table = _props_table([f for f in found if f], _labels(df["name"])[order], _labels(df["steamid"])[order])
    return table, int(np.ceil(len(df) / max(1, ticks)))


def _group_table(batch: list[str], df: pd.DataFrame, start: int, rules: bool, running: _Running | None = None):
    """A window's game rules' (one row a tick) or teams' (one a team a tick) properties as change rows."""
    if not batch or not len(df):
        return None
    if rules:
        df = df.groupby("tick", sort=True)[batch].first().reset_index()
        entity = np.full(len(df), -1, dtype=np.int64)
        names = np.full(len(df), "CCSGameRulesProxy", dtype=object)
    else:
        df = df[df["team_num"].notna()].groupby(["team_num", "tick"], sort=True)[batch].first().reset_index()
        entity = df["team_num"].to_numpy(dtype=np.int64)
        names = np.full(len(df), "CCSTeam", dtype=object)
    tick = df["tick"].to_numpy()
    found = [_followed(_from(changes(c, tick, entity, df[c].to_numpy()), start), running) for c in batch]
    return _props_table([f for f in found if f], names, np.full(len(df), "", dtype=object))


def _followed(found: dict | None, running: _Running | None, *where) -> dict | None:
    return running.follow(found, *where) if running else found


def _grenade_table(batch: list[str], df: pd.DataFrame, start: int = 0, end: int = 1 << 31, running: _Running | None = None):
    """The grenades' properties as change rows from tick `start` to `end` (the tick before `start` only tells what was
    there already): each grenade by its own entity, its thrower as the player."""
    if not len(df):  # no grenade in this minute: a table without columns
        return None
    if start or end < 1 << 31:
        df = df[(df["tick"] >= start - 1) & (df["tick"] <= end)]
        if not len(df):
            return None
    df = df.sort_values(["grenade_entity_id", "tick"], kind="stable")
    tick = df["tick"].to_numpy()
    entity = df["grenade_entity_id"].to_numpy(dtype=np.int64)
    where = ()
    if running:
        # Flights: from where to where each grenade is there without a gap (an entity's number is used again).
        cut = np.flatnonzero(np.r_[True, (entity[1:] != entity[:-1]) | (tick[1:] - tick[:-1] > 1)])
        ends = np.r_[cut[1:], len(tick)] - 1
        before = {int(entity[a]): int(tick[z]) for a, z in zip(cut, ends) if tick[a] < start}
        stays = {int(entity[a]) for a, z in zip(cut, ends) if tick[z] == end}
        where = (before, set(entity.tolist()) - stays)
    found = [_followed(_from(changes(c, tick, entity, df[c].to_numpy(), gaps=True), start), running, *where) for c in batch]
    return _props_table([f for f in found if f], _labels(df["grenade_type"]), _labels(df["steamid"]))


def read_props(path: str | Path, unread: list[str], last_tick: int | None = None):
    """
    Every property the parser can read of a demo, as tables of change rows,
    one per parser call. Each player's (pawn, controller, active weapon,
    commands) is keyed by the controller's entity; the game rules' by tick
    alone (entity -1); a team's by its number; a grenade's by its own entity,
    the thrower as its player and its class as its name. Properties the
    parser lists but cannot read go into `unread`.

    The players' properties are read a window of ticks at a time, each
    window starting a tick early so that a change at its first tick is seen;
    `last_tick` is where the demo ends (read from it where not given). Each
    parser call's table is let go before the next call (`_passes`), so the
    most held at once is one call's budget.
    """
    from demoparser2 import DemoParser

    parser = DemoParser(str(path))
    listed = sorted(f for f in parser.list_updated_fields() if not f.endswith("."))
    grenade = [f for f in listed if f.startswith("Grenade.")]
    rules = [f for f in listed if f.startswith("CCSGameRulesProxy.")]
    teams = [f for f in listed if f.startswith("CCSTeam.")]
    is_rules = set(rules)
    player = [f for f in listed if f not in set(grenade + rules + teams)] + USERCMD
    if last_tick is None:
        last_tick = int(parser.parse_ticks(["team_num"])["tick"].max())
    # Properties the parser panics on (at the probe's ticks, or alone in a window): read in a call
    # of their own in every window, so they never make a big batch fail and split (each split is another call).
    suspect: list[str] = []
    gsuspect: list[str] = []
    # A property missing from one window can be there in the next: unread is what no call gave.
    missed: list[str] = []
    got: set[str] = set()
    weight: dict[str, int] = {}
    players_per_tick = 12
    running = _Running()

    def groups(demo, start: int, ticks: list[int], props: set[str] | None = None, follow: _Running | None = None):
        """The players', the rules' and the teams' properties (of `props`, where given) of a window of ticks."""
        nonlocal players_per_tick
        rows = players_per_tick * len(ticks)
        odd = set(suspect)

        def split(group):
            group = [x for x in group if props is None or x in props]
            return _batches([x for x in group if x not in odd], weight, rows, BASE_TICKS) + [[x] for x in group if x in odd]

        for batch, df in _passes(lambda b: demo.parse_ticks(b + ["entity_id"], ticks=ticks), split(player), missed, suspect):
            got.update(batch)
            table, per_tick = _player_table(batch, df, start, len(ticks), follow)
            del df
            players_per_tick = max(players_per_tick, per_tick)
            if table is not None:
                yield table
        # The rules' and the teams' are few: in one call where they fit, each still a table of its own.
        both = split(rules + teams)
        for calls in [both] if len(both) == 1 else [split(rules), split(teams)]:
            for batch, df in _passes(lambda b: demo.parse_ticks(b + ["team_num"], ticks=ticks), calls, missed, suspect):
                got.update(batch)
                for of_rules in (True, False):
                    table = _group_table([x for x in batch if (x in is_rules) == of_rules], df, start, of_rules, follow)
                    if table is not None:
                        yield table
                del df

    def grenades(demo, props: list[str], start: int = 0, end: int = 1 << 31, follow: _Running | None = None):
        """The grenades' properties: the parser gives them whole, so as many at a time as the budget holds for their
        rows (every grenade's every tick: millions of rows on a long match)."""
        if not props:
            return
        rows = len(demo.parse_grenades())
        gweight = {g: _grenade_weight(g, weight.get(g)) for g in props}
        odd = set(gsuspect)
        batches = _batches([g for g in props if g not in odd], gweight, rows, BASE_GRENADES) + [[g] for g in props if g in odd]
        for batch, df in _passes(lambda b: demo.parse_grenades(extra=b), batches, missed, gsuspect):
            got.update(batch)
            table = _grenade_table(batch, df, start, end, follow)
            del df
            if table is not None:
                yield table

    def whole(props: set[str] | None):
        """Properties read over the whole demo, a window of ticks at a time: `props` in one go, or (None) all of them.
        The grenades' are never read again in one go: the parser starts anew at each full packet for them whatever is
        asked, so their pieces, which know what was there before, are nearer to it than the whole demo."""
        heavy = sum(weight.get(x, OBJECT) for x in props) if props else 0
        window = max(WINDOW, BUDGET // (CELL * players_per_tick * (heavy + BASE_TICKS))) if props else WINDOW
        for start in range(0, last_tick + 1, window):
            yield from groups(in_one_go if props else parser, start,
                              list(range(max(0, start - 1), min(start + window, last_tick + 1))), props)
        if props is None:
            yield from grenades(parser, grenade)

    in_one_go = _InOneGo(parser, listed)
    with pieces.files(path) as (parts, write):
        # Each piece is a demo of a minute: all its properties in a few calls of a tenth of a second.
        demos, odd_starts, weight, suspect = _starts(parts, write, last_tick, player + rules + teams)
        if demos:
            fine = {x for x in player + rules + teams if x not in odd_starts}
            for k, part in enumerate(demos):
                demo = DemoParser(write(part))
                # The first tick is the piece's before too (its last): it only tells what was there already.
                start = part.first + 1 if k else 0
                end = min(part.last, last_tick)
                yield from groups(demo, start, list(range(part.first if k else 0, end + 1)), fine, running)
                yield from grenades(demo, grenade, start, part.last, running)
                del demo
            if odd_starts:
                yield from whole(odd_starts)
        else:  # no full packets to cut at: the whole demo for every call
            weight.update(_weights(parser, listed + USERCMD, [last_tick // 2, last_tick // 2 + 1], suspect))
            yield from whole(None)
    _trim()
    unread.extend(sorted(set(missed) - got))


#: Properties the parser reads a demo in one go for (it reads the parts between full packets side by side otherwise).
_ONE_GO = (
    "CCSPlayerPawn.CCSPlayer_MovementServices.m_bDucked",
    "CCSPlayerPawn.CCSPlayer_MovementServices.m_bDucking",
    "CCSPlayerPawn.CCSPlayer_MovementServices.m_flLastDuckTime",
    "CCSPlayerPawn.CCSPlayer_WeaponServices.m_flNextAttack",
)


#: Told by a weapon's first packet and by no full packet after it, so a piece does not know it.
_LEFT_OUT = {"Weapon.m_flSimulationTime"}


class _InOneGo:
    """The parser made to read a demo from its start to its end, without starting anew at each full packet."""

    def __init__(self, parser, listed: list[str]):
        self.parser = parser
        self.extra = [x for x in _ONE_GO if x in listed][:1]

    def parse_ticks(self, props: list[str], ticks: list[int]):
        return self.parser.parse_ticks(props + [x for x in self.extra if x not in props], ticks=ticks)


def _starts(parts: list, write, last_tick: int, props: list[str]):
    """
    The pieces up to `last_tick` (none where the parser does not read one of them by itself), and the properties that
    do not start in every piece as the one before left them: a property that stands for a whole list (a player's
    figures per round, a weapon's reserve ammunition) is told as the entry written last, and a full packet writes them
    all. Those have to be read in one go. Then the properties' weights, and those the parser panics on.
    """
    from demoparser2 import DemoParser

    parts = [p for p in parts if p.first < last_tick]
    odd: set[str] = set()
    weight: dict[str, int] = {}
    suspect: list[str] = []
    before: dict[str, dict] = {}
    try:
        for k, p in enumerate(parts):
            demo = DemoParser(write(p))
            if not len(demo.parse_ticks(["team_num"], ticks=[p.first, p.last])):
                return [], set(), {}, []
            if not k:
                weight.update(_weights(demo, props, [(p.first + p.last) // 2, (p.first + p.last) // 2 + 1], suspect))
            ask = [x for x in props if x not in suspect]
            now: dict[str, dict] = {}
            for batch, df in _passes(lambda b: demo.parse_ticks(b + ["entity_id", "team_num"], ticks=[p.first, p.last]), [ask], [], suspect):
                df = df[df["entity_id"].notna()].sort_values(["tick", "entity_id"], kind="stable")
                tick = df["tick"].to_numpy()
                entity = df["entity_id"].to_numpy(dtype=np.int64)
                a, z = tick == p.first, tick == p.last
                if before and before["entity"].tolist() != entity[a].tolist():
                    same = None
                else:
                    same = True
                for x in batch:
                    col = df[x].to_numpy()
                    if before and x in before:
                        if same is None:
                            was = dict(zip(before["entity"].tolist(), before[x]))
                            old = np.array([was.get(e) for e in entity[a].tolist()] + [None], dtype=object)[:-1]
                        else:
                            old = before[x]
                        new = col[a]
                        if x not in odd and any(not _none(n) and not _alike(o, n) for o, n in zip(old, new)):
                            odd.add(x)
                    now[x] = col[z]
                now["entity"] = entity[z]
            if not now:
                return [], set(), {}, []
            before = now
            del demo
    except BaseException as e:  # noqa: BLE001 - the parser's own exceptions and panics
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        return [], set(), {}, []
    return parts, odd | set(suspect) | (_LEFT_OUT & set(props)), weight, suspect


def _none(v) -> bool:
    return v is None or isinstance(v, (float, np.floating)) and v != v


def _alike(a, b) -> bool:
    if isinstance(a, (list, np.ndarray)) or isinstance(b, (list, np.ndarray)):
        return _json(a) == _json(b)
    return a == b


def _from(found: dict | None, start: int) -> dict | None:
    """A window's changes from its own first tick on: the tick before it only told what was there already."""
    if found is None or not start:
        return found
    early = found["tick"] < start
    if not early.any():
        return found
    return _only(found, ~early)


def write_props(match, path: Path) -> tuple[Counter, Counter, list[str]]:
    """The props sidecar of every part, written as it is read. Returns (seen, written) per group and the unread."""
    seen: Counter = Counter()
    written: Counter = Counter()
    unread: list[str] = []
    writer = pq.ParquetWriter(
        path,
        PROPS_SCHEMA,
        compression="zstd",
        compression_level=9,
        use_dictionary=["type", "name", "player", "decoded"],
        column_encoding={"time": "BYTE_STREAM_SPLIT", "tick": "DELTA_BINARY_PACKED", "value": "BYTE_STREAM_SPLIT"},
    )
    try:
        for k, source in enumerate(match.sources):
            raw = source[0]
            if getattr(raw, "props", None) is not None:
                batches = [pa.Table.from_pandas(raw.props, preserve_index=False)]
            elif Path(raw.path).is_file():
                last = int(raw.samples["tick"].max()) + TICKRATE if len(raw.samples) else None
                batches = read_props(raw.path, unread, last)
            else:
                continue
            for t in batches:
                if not len(t):
                    continue
                seen.update(_groups(t))
                t = _with_clock(t, source, k).select(PROPS_SCHEMA.names).cast(PROPS_SCHEMA)
                writer.write_table(t)
                written.update(_groups(t))
    finally:
        writer.close()
    return seen, written, sorted(set(unread))


def _groups(t: pa.Table) -> Counter:
    """Rows per property group."""
    out: Counter = Counter()
    for row in pc.value_counts(t.column("type")).to_pylist():
        out[group_of(row["values"])] += row["counts"]
    return out


def _with_clock(t: pa.Table, source, k: int) -> pa.Table:
    ticks = t.column("tick").to_numpy(zero_copy_only=False)
    t = t.append_column("time", pa.array(_times(source, ticks), pa.float64()))
    return t.append_column("part", pa.array(np.full(len(t), k), pa.int8()))


# ---------------------------------------------------------------- packets and string tables


PACKETS_SCHEMA = pa.schema([
    ("time", pa.float64()), ("tick", pa.int32()), ("part", pa.int8()), ("seq", pa.int64()), ("type", pa.string()),
    ("name", pa.string()), ("id", pa.int32()), ("decoded", pa.string()), ("payload", pa.binary()),
])
STRINGS_SCHEMA = pa.schema([
    ("time", pa.float64()), ("tick", pa.int32()), ("part", pa.int8()), ("snapshot", pa.int64()), ("type", pa.string()),
    ("name", pa.string()), ("entity", pa.int32()), ("clientside", pa.bool_()), ("flags", pa.int32()),
    ("decoded", pa.string()), ("payload", pa.binary()),
])
#: Rows and bytes of packets held before they are written.
_FLUSH_ROWS, _FLUSH_BYTES = 200_000, 64 << 20


def type_of(item: stream.Item) -> str:
    """An item's name for the self-check: Valve's where known, else `message <n>` / `frame <n>`."""
    return item.name or item.type


def write_packets(match, packets_path: Path, strings_path: Path, bulk: bool = True) -> dict[str, Counter]:
    """
    The packets and strings sidecars of every part, from the demo files.
    Returns per type its counts (seen, partial, raw) for packets and strings.
    """
    counts: dict[str, Counter] = {}
    pw = pq.ParquetWriter(packets_path, PACKETS_SCHEMA, compression="zstd", use_dictionary=["type", "name", "decoded"],
                          column_encoding={"seq": "DELTA_BINARY_PACKED", "tick": "DELTA_BINARY_PACKED"})
    sw = pq.ParquetWriter(strings_path, STRINGS_SCHEMA, compression="zstd", use_dictionary=["type", "name", "decoded", "payload"])
    try:
        for k, source in enumerate(match.sources):
            raw = source[0]
            if not Path(raw.path).is_file():
                continue
            rows: dict[str, list] = {c: [] for c in PACKETS_SCHEMA.names if c not in ("time", "part")}
            size = 0
            for item in stream.items(raw.path):
                if item.source == "strings":
                    _strings(sw, source, k, item, counts)
                    continue
                key = type_of(item)
                c = counts.setdefault(key, Counter())
                c["seen"] += 1
                if not bulk and (item.source, item.id) in stream.BULK:
                    continue
                decoded = ""
                decoder = stream.DECODERS.get(item.id) if item.source == "message" else None
                if decoder is not None:
                    try:
                        decoded = json.dumps(decoder(item.payload), ensure_ascii=False, separators=(",", ":"))
                    except (stream.FormatError, ValueError, struct.error):
                        decoded = ""
                c["partial" if decoded or (item.source, item.id) in READ_ELSEWHERE else "raw"] += 1
                rows["tick"].append(item.tick)
                rows["seq"].append(item.seq)
                rows["type"].append(item.type)
                rows["name"].append(item.name)
                rows["id"].append(item.id)
                rows["decoded"].append(decoded)
                rows["payload"].append(bytes(item.payload))
                size += len(item.payload)
                if len(rows["seq"]) >= _FLUSH_ROWS or size >= _FLUSH_BYTES:
                    _flush(pw, rows, source, k)
                    size = 0
            _flush(pw, rows, source, k)
    finally:
        pw.close()
        sw.close()
    return counts


def _flush(writer, rows: dict, source, k: int) -> None:
    if not rows["seq"]:
        return
    t = pa.table({
        "time": pa.array(_times(source, rows["tick"]), pa.float64()),
        "tick": pa.array(rows["tick"], pa.int32()),
        "part": pa.array(np.full(len(rows["seq"]), k), pa.int8()),
        "seq": pa.array(rows["seq"], pa.int64()),
        "type": pa.array(rows["type"], pa.string()),
        "name": pa.array(rows["name"], pa.string()),
        "id": pa.array(rows["id"], pa.int32()),
        "decoded": pa.array(rows["decoded"], pa.string()),
        "payload": pa.array(rows["payload"], pa.binary()),
    }, schema=PACKETS_SCHEMA)
    writer.write_table(t)
    for v in rows.values():
        v.clear()


def _strings(writer, source, k: int, item: stream.Item, counts: dict) -> None:
    cols: dict[str, list] = {c: [] for c in ("tick", "type", "name", "entity", "clientside", "flags", "decoded", "payload")}
    for e in stream.string_tables(item.payload):
        key = f"stringtable {e['table']}"
        c = counts.setdefault(key, Counter())
        c["seen"] += 1
        decoded = ""
        if e["table"] == "userinfo" and e["index"] >= 0 and e["data"]:
            try:
                decoded = json.dumps(stream.player_info(e["data"]), ensure_ascii=False, separators=(",", ":"))
            except (stream.FormatError, ValueError):
                decoded = ""
        c["partial" if decoded else "raw"] += 1
        cols["tick"].append(item.tick)
        cols["type"].append(e["table"])
        cols["name"].append(e["key"])
        cols["entity"].append(e["index"])
        cols["clientside"].append(e["clientside"])
        cols["flags"].append(e["flags"])
        cols["decoded"].append(decoded)
        cols["payload"].append(e["data"])
    if not cols["tick"]:
        return
    n = len(cols["tick"])
    writer.write_table(pa.table({
        "time": pa.array(_times(source, cols["tick"]), pa.float64()),
        "tick": pa.array(cols["tick"], pa.int32()),
        "part": pa.array(np.full(n, k), pa.int8()),
        "snapshot": pa.array(np.full(n, item.seq), pa.int64()),
        "type": pa.array(cols["type"], pa.string()),
        "name": pa.array(cols["name"], pa.string()),
        "entity": pa.array(cols["entity"], pa.int32()),
        "clientside": pa.array(cols["clientside"], pa.bool_()),
        "flags": pa.array(cols["flags"], pa.int32()),
        "decoded": pa.array(cols["decoded"], pa.string()),
        "payload": pa.array(cols["payload"], pa.binary()),
    }, schema=STRINGS_SCHEMA))


# ---------------------------------------------------------------- the self-check


def _entry(seen: int, decoded: int = 0, partial: int = 0, raw: int = 0) -> dict:
    return {"seen": seen, "decoded": decoded, "partial": partial, "raw": raw, "lost": seen - decoded - partial - raw}


def write_sidecars(match, folder: str | Path, bulk: bool = True, levels: str | Path | None = None) -> dict:
    """Write the sidecars beside the match's table (and the `view` one, `view.py`); the `completeness` block of its
    self-check."""
    folder = Path(folder)
    names = {what: folder / f"{match.name}.{what}.parquet" for what in ("events", "props", "strings", "packets")}
    types: dict[str, dict] = {}

    seen, written = write_events(match, names["events"])
    used = events_in_document(match)
    for name in sorted(seen):
        partial = min(used[name], written[name])
        types[name] = _entry(seen[name], partial=partial, raw=written[name] - partial)

    seen, written, unread = write_props(match, names["props"])
    for group in sorted(seen):
        types[group] = _entry(seen[group], raw=written[group])

    for key, c in sorted(write_packets(match, names["packets"], names["strings"], bulk=bulk).items()):
        types[key] = _entry(c["seen"], partial=c["partial"], raw=c["raw"])

    # The parser's tables, whole in the document.
    for key, n in (("header", 1 if match.header else 0), ("playerInfo", len(match.player_info)), ("skins", len(match.skins)),
                   ("itemDrops", len(match.item_drops))):
        if n:
            types[key] = _entry(n, decoded=n)

    from .view import write_view

    view_path = folder / f"{match.name}.view.parquet"
    if write_view(match, view_path, levels):
        names["view"] = view_path
    else:
        view_path.unlink(missing_ok=True)

    out = {
        "rule": RULE,
        "sidecars": [p.name for p in names.values()],
        "types": types,
        "lost": sum(t["lost"] for t in types.values()),
    }
    if unread:
        # Listed by the parser but not readable through it; they are in the entity stream (svc_PacketEntities).
        out["unreadProps"] = unread
    if not bulk:
        out["leftOut"] = sorted(f"{s} {i}" for s, i in stream.BULK)
    return out
