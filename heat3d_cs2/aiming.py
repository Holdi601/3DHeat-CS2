"""
Where each bullet was aimed, where the weapon's spread sent it, and whether a miss was the aim or the spread (the
3DHeat viewer's aim and shells view, its docs/aim-and-shells.md).

A demo holds every shot's own account (`fire_bullets`, on the `shot` rows' `detail`): the eye it left from, the
angles it was aimed along, and the weapon's inaccuracy, spread and the shot's seed. The game draws the bullet's
deviation from that seed with Valve's random stream, and the same draw is made here (`impact.spread`), so each
bullet's own line is known, not only the aim.

Each shot gets a `salvo` row: its target is the enemy it hurt with that shot, else the enemy whose body the aim
passed nearest (within NEAR_DEGREES). Both lines are traced against the target's body (the capsules of
`impact.BODY`, posed for a crouch and facing as the target did, moved back by REWIND seconds for the server's lag
compensation) at the target's range, square to the line of fire:

- `aimSide`, `aimUp`: where the aim passed, right of and over the chest's middle (game units);
- the bullet's own place in the spread on the shot's `shot` row (`volley`, `aimH`, `aimV`: its offset from the aim
  in units of the spread's radius at that range, `dispH` metres);
- `hitsExpected`: the chance this shot hits, from the share of the weapon's spread for it (DRAWS fixed draws of the
  same distribution) that meets the body (`CEILING`); `hitsBest`: the same aimed at the chest's middle;
- `reason` for a miss: `cover` (the target stood behind more of the map than a bullet passes: no aim could have
  hit), `wall` (the bullet's line met the body, but through more than a bullet passes), `luck` (the aim was on the
  body, the spread took the bullet off it), `aim` (the aim was off and so was the bullet), `blocked` (the bullet's
  line met the body, nothing in the map stopped it, yet no hit came: another player, a door or prop, the lag
  compensation); for a hit, `lucky` where only the spread put it on.

Walls: with the map's level (`wallbang.Level`), the line from the eye to the target's chest is traced through the
map's collision mesh. What stops a bullet: more solid than `wallbang.MAX_SOLID` along the line, wood counted for a
third (WOOD_SHARE: the level's wooden boxes are often hollow); thin metal sheets do not (bullets were seen passing
them on real hits). What a bullet passes is never cover: walls thinner than that (a wallbang), fences,
grates, railings, foliage, and what breaks or opens: glass and vents (`BREAKS`). Doors and movable props are not in
the level at all. `cover` is 1 where the target was behind such cover, `coverAt` how far from the eye it began
(game units), `coverThickness` the metres of solid on the line. A target behind cover has no hit chance
(`hitsExpected` 0). Shotguns are left out (which pellet struck is not known), and so are knives and grenades (they
are not `shot` rows).
"""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from . import impact, wallbang

#: Metres per game unit.
METRES = impact.METRES
#: A miss's target: the enemy whose body the aim passed nearest, within this angle (degrees) and range (units).
NEAR_DEGREES = 5.0
NEAR_RANGE = 4000.0
#: A second enemy within this many times the nearest's miss angle makes the target ambiguous.
AMBIGUOUS = 1.5
#: Positions are sampled every few ticks: a target's place is taken between its samples, if they are this close
#: (seconds).
NEAR_SAMPLE = 0.3
#: The victim's place this long before the shot (seconds): the server's lag compensation. Fitted on the hits of 12
#: local demos (2,794 hits): the bullet's own line met the victim's body on 81 % of them taken 0.04 s back, 82 % at
#: 0.06 and 0.08 s, 71 % with no rewind.
REWIND = 0.06
#: A shot's hit chance from the share of its spread that meets the body, p: p (1 - CEILING p). Even a bullet whose
#: line meets the body misses now and then (another player, a door, the body's shape against these capsules).
#: Fitted on 42 local demos with walls checked (71,094 shots with a target, sides by round): fitted on one half, it
#: predicted the other's hits within 6 % (10,282 against 9,893; 8,985 against 8,539), Brier skill 0.45.
CEILING = 0.146
#: Surfaces that break or open, so never cover: a shot through them tells nothing about the wall behind.
BREAKS = frozenset({"glass", "glass_breakable", "glassbottle", "metalvent", "metal_vent", "vent"})
#: Near misses (the 3DHeat near-miss rows): a bullet whose line passed an enemy's body by up to FAR_MISS metres
#: (and did not hurt them) gives a `nearmiss` row for that enemy; NEAR_MISS metres is what the viewer calls near by
#: default. Positions are known to about POSITION_ERROR metres (samples every 8 ticks, the lag rewind).
NEAR_MISS, FAR_MISS = 0.5, 2.0
POSITION_ERROR = 0.1
#: One shooter's shots at one person with gaps under this many seconds are one burst (one situation).
BURST_GAP = 1.0
#: The columns the `nearmiss` rows add.
MISS_COLUMNS = ["missKind", "missRole", "missDistance", "missRight", "missUp", "missFwd", "missPassUp", "impactX",
                "impactY", "impactZ", "closeX", "closeY", "closeZ", "missCalc", "burst", "missNear"]
#: The share of a wooden wall's depth that counts against a bullet (see `cover`).
WOOD_SHARE = 1.0 / 3.0
#: Body points traced besides the chest before a target counts as behind cover (forward, up, right; game units,
#: standing, as `impact.posed` takes them): the head, the hips, both shoulders. A target showing any of them can
#: be hit.
BODY_POINTS = ((0.0, 64.0, 0.0), (0.0, 36.0, 0.0), (0.0, 56.0, -13.0), (0.0, 56.0, 13.0))
#: Fixed draws of the weapon's spread for a shot's hit chance.
DRAWS = 256
#: The body's size for the viewer's picture (game units): shoulder width, depth, standing height.
BODY_WIDTH, BODY_DEPTH, BODY_HEIGHT = 32.0, 16.0, 72.0
#: Where the chest's middle is (units over the feet, standing).
CHEST = 51.0
#: Spread the viewer calls high or low (units over or under the chest's middle).
UP_OFF = 18.0

#: The columns the `salvo` rows add (and `volley`, `aimH`, `aimV` on `shot` rows).
COLUMNS = ["volley", "aimH", "aimV", "shells", "aimDistance", "dispH", "dispV", "unitMetres", "ellipseSide",
           "ellipseAlong", "targetHow", "alsoNear", "targetYaw", "targetLength", "targetBeam", "targetHeight",
           "aimSide", "aimUp", "leadX", "leadY", "leadSide", "turnSide", "targetTurned", "targetSideSpeed", "hits",
           "hitsExpected", "hitsBest", "luckJudged", "endsSeen", "salvoHit", "seconds", "toX", "toY", "toZ",
           "fromX", "fromY", "fromZ", "reason", "upLift", "upOff", "aimOnBody", "bulletOnBody", "cover", "coverAt",
           "coverThickness"] + MISS_COLUMNS
TEXT = {"targetHow", "alsoNear", "reason", "missKind", "missRole"}

_rng = np.random.default_rng(20261230)
#: (r0, a0, r1, a1) per draw, as Valve's stream draws them: radius shares and angles.
_DRAW = np.stack([_rng.random(DRAWS), _rng.random(DRAWS) * 2 * np.pi, _rng.random(DRAWS), _rng.random(DRAWS) * 2 * np.pi], 1)


def capsules(duck: float) -> list[tuple[np.ndarray, np.ndarray, float]]:
    """Every part of the body, posed for a crouch of `duck`, in the body's own frame (x forward, y up, z right)."""
    return [(impact.posed(a, duck), impact.posed(b, duck), r) for part in impact.BODY.values() for a, b, r in part]


def line_gap(o: np.ndarray, d: np.ndarray, caps: list[tuple[np.ndarray, np.ndarray, float]]) -> np.ndarray:
    """
    For lines from `o` along unit directions `d` (n x 3): how far each passes outside the nearest capsule (units,
    <= 0 through it), counting only the stretch ahead of `o`.
    """
    d = np.atleast_2d(d)
    best = np.full(len(d), np.inf)
    for a, b, r in caps:
        e = b - a
        w0 = o - a
        B = d @ e
        C = float(e @ e) or 1e-9
        D = d @ w0
        E = float(e @ w0)
        den = C - B * B
        t = np.where(den > 1e-9, (E - B * D) / np.where(den > 1e-9, den, 1.0), 0.0)
        t = np.clip(t, 0.0, 1.0)
        s = np.maximum(B * t - D, 0.0)
        # Once more from the ray's clamped place (parallel lines, or the nearest point behind the eye).
        t = np.clip((E + B * s) / C, 0.0, 1.0)
        s = np.maximum(B * t - D, 0.0)
        p = o + s[:, None] * d - (a + t[:, None] * e)
        best = np.minimum(best, np.linalg.norm(p, axis=1) - r)
    return best


def directions(pitch: float, yaw: float, right: np.ndarray, up: np.ndarray) -> np.ndarray:
    """`impact.bullet` for many spreads at once: the aim's direction moved by tangents right and up (n x 3)."""
    p, y = np.radians(pitch), np.radians(yaw)
    d = impact.direction(pitch, yaw)
    r = np.array([np.sin(y), -np.cos(y), 0.0])
    u = np.array([np.sin(p) * np.cos(y), np.sin(p) * np.sin(y), np.cos(p)])
    v = d[None, :] + right[:, None] * r[None, :] + up[:, None] * u[None, :]
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def spread_draws(inaccuracy: float, spread: float) -> tuple[np.ndarray, np.ndarray]:
    """The fixed draws of a shot's spread (tangents right, up), as `impact.spread` draws one."""
    r0 = _DRAW[:, 0] * inaccuracy
    r1 = _DRAW[:, 2] * (spread if np.isfinite(spread) else 0.0)
    return np.cos(_DRAW[:, 1]) * r0 + np.cos(_DRAW[:, 3]) * r1, np.sin(_DRAW[:, 1]) * r0 + np.sin(_DRAW[:, 3]) * r1


class _Tracks:
    """Each player's position rows, for a place, facing, crouch and side between samples (the sides swap at half-time)."""

    def __init__(self, rows: pd.DataFrame) -> None:
        self.by: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        cols = ["time", "x", "y", "z", "dirX", "dirY"] + (["duck"] if "duck" in rows else [])
        p = rows.loc[rows["event"] == "position", cols + ["player", "side"]].sort_values("time", kind="stable")
        for pid, g in p.groupby(p["player"].astype(str), sort=False):
            a = g[cols].to_numpy(dtype=float)
            if a.shape[1] == 6:
                a = np.column_stack([a, np.zeros(len(a))])
            self.by[pid] = (a, a[:, 0], g["side"].fillna("").astype(str).to_numpy(dtype=object))

    def at(self, pid: str, t: float) -> np.ndarray | None:
        """(x, y, z, yaw degrees, duck, vx, vy) at `t`, or None away from its samples."""
        got = self.by.get(pid)
        if got is None:
            return None
        a, ts, _ = got
        i = int(np.searchsorted(ts, t, side="right")) - 1
        if i < 0 or i + 1 >= len(ts):
            if 0 <= i < len(ts) and t - ts[i] <= NEAR_SAMPLE / 2:
                r = a[i]
                return np.array([r[1], r[2], r[3], math.degrees(math.atan2(r[5], r[4])), r[6], 0.0, 0.0])
            return None
        r0, r1 = a[i], a[i + 1]
        dt = ts[i + 1] - ts[i]
        if dt <= 0 or dt > NEAR_SAMPLE:
            return None
        f = (t - ts[i]) / dt
        x, y, z = (r0[1:4] + (r1[1:4] - r0[1:4]) * f)
        yaw = math.degrees(math.atan2(r0[5] + (r1[5] - r0[5]) * f, r0[4] + (r1[4] - r0[4]) * f))
        duck = r0[6] + (r1[6] - r0[6]) * f
        return np.array([x, y, z, yaw, duck, (r1[1] - r0[1]) / dt, (r1[2] - r0[2]) / dt])

    def side(self, pid: str, t: float) -> str:
        """The side a player is on at `t`: their last sample's by then, else their first's."""
        got = self.by.get(pid)
        return got[2][max(int(np.searchsorted(got[1], t, side="right")) - 1, 0)] if got else ""


def line_near(o: np.ndarray, d: np.ndarray, caps: list[tuple[np.ndarray, np.ndarray, float]]) -> tuple[float, float]:
    """For one line from `o` along unit `d`: how far it passes outside the nearest capsule (units, <= 0 through it)
    and how far along the line (units ahead of `o`) it comes closest to that capsule."""
    best, at = np.inf, 0.0
    for a, b, r in caps:
        e = b - a
        w0 = o - a
        B = float(d @ e)
        C = float(e @ e) or 1e-9
        D = float(d @ w0)
        E = float(e @ w0)
        den = C - B * B
        t = min(max((E - B * D) / den if den > 1e-9 else 0.0, 0.0), 1.0)
        sv = max(B * t - D, 0.0)
        t = min(max((E + B * sv) / C, 0.0), 1.0)
        sv = max(B * t - D, 0.0)
        g = float(np.linalg.norm(o + sv * d - (a + t * e))) - r
        if g < best:
            best, at = g, sv
    return best, at


def _local(o: np.ndarray, d: np.ndarray, at: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """A line from `o` along `d` (n x 3) in the frame of a body at `at` (x, y, z, yaw)."""
    f, u, r = impact.frame(at[3])
    rel = o - at[:3]
    lo = np.array([rel @ f, rel @ u, rel @ r])
    ld = np.stack([d @ f, d @ u, d @ r], 1)
    return lo, ld


def _plane(o: np.ndarray, d: np.ndarray, centre: np.ndarray) -> tuple[float, float, float]:
    """Where the line from `o` along unit `d` passes the upright plane through `centre` square to its level
    direction: (right, up) of `centre` in units, and the distance flown to it."""
    hx, hy = d[0], d[1]
    hl = math.hypot(hx, hy) or 1e-9
    fx, fy = hx / hl, hy / hl
    rng = (centre[0] - o[0]) * fx + (centre[1] - o[1]) * fy
    s = rng / hl
    p = o + d * s
    side = (p[0] - centre[0]) * fy - (p[1] - centre[1]) * fx
    return side, p[2] - centre[2], s


def cover(level: "wallbang.Level | None", a: np.ndarray, b: np.ndarray) -> tuple[int, float, float]:
    """
    The map between a and b (game units): (1 where it stops a bullet, else 0; how far from a the stopping walls
    begin, game units, NaN where none; metres of solid passed). Without a level: (0, NaN, NaN).
    """
    if level is None:
        return 0, float("nan"), float("nan")
    walls, _ = level.passed(a, b)
    walls = [w for w in walls if w[0] not in BREAKS]
    if not walls:
        return 0, float("nan"), 0.0
    thick = sum(w[1] for w in walls) * METRES
    # Wood counts for a third: the level's wooden boxes and panels are often hollow, measured as if solid.
    stops = sum(w[1] * (WOOD_SHARE if w[0].startswith("wood") else 1.0) for w in walls) * METRES > wallbang.MAX_SOLID
    if not stops:
        return 0, float("nan"), round(thick, 3)
    seg = b - a
    length = float(np.linalg.norm(seg)) or 1.0
    # Where the first wall began: the first crossing of the line (`passed` keeps only thickness), found again.
    start = _first_wall(level, a, b, length)
    return 1, start, round(thick, 3)


def _first_wall(level: "wallbang.Level", a: np.ndarray, b: np.ndarray, length: float) -> float:
    """The distance from a (game units) of the first solid face the segment a-b crosses (not a breaking one)."""
    lo, hi = 0.0, 1.0
    # Halve the segment until the first part holding a wall is under 8 units long.
    for _ in range(12):
        mid = (lo + hi) / 2
        walls, _ = level.passed(a, a + (b - a) * (mid + wallbang.FAR / length))
        if [w for w in walls if w[0] not in BREAKS]:
            hi = mid
        else:
            lo = mid
        if (hi - lo) * length < 8:
            break
    return round(hi * length, 1)


def near_rows(out: list[dict], tracks: "_Tracks", level: "wallbang.Level | None", t: float, shooter: str, side: str,
              o: np.ndarray, bullet: np.ndarray, hurt: list[str], target: str, weapon, sid_of: dict[str, str],
              bursts: dict[tuple[str, str], list[float]], check: dict) -> None:
    """
    The `nearmiss` rows of one bullet (see the near-miss columns): each enemy it did not hurt whose body its own
    line passed by up to FAR_MISS metres, ahead of the eye and in range. The place it came closest is in the
    enemy's own frame (right, up, forward of the chest's middle, metres); `cover` where the map stopped the bullet
    on the way there (its end then where the first wall began).
    """
    for pid in tracks.by:
        if pid == shooter or pid in hurt or tracks.side(pid, t) in ("", side):
            continue
        at = tracks.at(pid, t - REWIND)
        if at is None:
            continue
        rng = float(np.linalg.norm(at[:3] - o))
        if rng < 16 or rng > NEAR_RANGE + 200:
            continue
        lo, ld = _local(o, bullet[None, :], at)
        gap, s_at = line_near(lo, ld[0], capsules(at[4]))
        gap_m = gap * METRES
        if not 0 < gap_m <= FAR_MISS or s_at <= 0:
            continue
        duck = at[4]
        local = lo + ld[0] * s_at
        chest = impact.posed((0.0, CHEST, 0.0), duck)[1]
        top = BODY_HEIGHT - impact.CROUCH_DROP * duck
        kind = "over" if local[1] > top else "under" if local[1] < 0 else "beside"
        close = o + bullet * s_at
        impact_at = (float("nan"),) * 3
        if level is not None:
            stopped, start, _ = cover(level, o, close)
            if stopped:
                kind = "cover"
                impact_at = tuple(o + bullet * start)
        key = (shooter, pid)
        b = bursts.get(key)
        if b is None or t - b[0] > BURST_GAP:
            check["bursts"] = check.get("bursts", 0) + 1
            b = [t, check["bursts"]]
            bursts[key] = b
        b[0] = t
        out.append({"time": t, "event": "nearmiss", "player": pid, "steamid": sid_of.get(pid, ""),
                    "side": tracks.side(pid, t), "x": at[0], "y": at[1], "z": at[2], "other": shooter,
                    "fromX": o[0], "fromY": o[1], "fromZ": o[2], "weapon": weapon, "missKind": kind,
                    "missRole": "target" if pid == target else "bystander", "missDistance": round(gap_m, 3),
                    "missRight": local[2] * METRES, "missUp": (local[1] - chest) * METRES, "missFwd": local[0] * METRES,
                    "missPassUp": float("nan"), "impactX": impact_at[0], "impactY": impact_at[1],
                    "impactZ": impact_at[2], "closeX": close[0], "closeY": close[1], "closeZ": close[2],
                    "missCalc": 0, "burst": b[1], "missNear": round(gap_m / NEAR_MISS, 3), "unitMetres": METRES})
        check["nearMisses"] += 1
        check["nearKinds"][kind] = check["nearKinds"].get(kind, 0) + 1


def salvo_rows(rows: pd.DataFrame, level: "wallbang.Level | None" = None) -> tuple[pd.DataFrame, dict[int, tuple[float, float, float]], dict]:
    """
    The `salvo` rows of a match's long table (one per aimed bullet with a target or none), the `volley`, `aimH`,
    `aimV` of each `shot` row (by its index), and a check: shots, judged, hits, expected, reasons. With the map's
    `level`, misses behind cover are told apart (see the module's note).
    """
    check: dict = {"shots": 0, "judged": 0, "hits": 0, "expected": 0.0, "reasons": {}, "targets": {}, "pellets": 0,
                   "noDetail": 0, "aimOnHits": 0, "bulletOnHits": 0, "coverOnHits": 0, "covered": 0,
                   "walls": level is not None, "nearMisses": 0, "nearKinds": {}, "nearAccuracy": POSITION_ERROR,
                   "nearLimit": FAR_MISS}
    if rows is None or not len(rows) or "detail" not in rows:
        return pd.DataFrame(columns=["time", "event"] + COLUMNS), {}, check
    tracks = _Tracks(rows)
    shots = rows[rows["event"] == "shot"]
    hurts = rows[rows["event"] == "hurt"].reindex(columns=list(rows.columns) + [
        c for c in ("other", "hitgroup", "duck", "dirX", "dirY") if c not in rows.columns])
    hurt_by: dict[tuple[float, str], list[tuple[str, str]]] = {}
    # Where each victim stood when hit (the hurt row's own place, exact at the tick), for a victim between samples.
    hurt_at: dict[tuple[float, str], np.ndarray] = {}
    groups = hurts["hitgroup"].fillna("").astype(str) if "hitgroup" in hurts else pd.Series("", index=hurts.index)
    duck = hurts["duck"].to_numpy(dtype=float) if "duck" in hurts else np.zeros(len(hurts))
    for t, victim, attacker, group, x, y, z, dx, dy, dk in zip(
            hurts["time"].to_numpy(dtype=float), hurts["player"].astype(str), hurts["other"].astype(str), groups,
            hurts["x"].to_numpy(dtype=float), hurts["y"].to_numpy(dtype=float), hurts["z"].to_numpy(dtype=float),
            hurts["dirX"].to_numpy(dtype=float), hurts["dirY"].to_numpy(dtype=float), duck):
        hurt_by.setdefault((round(t, 4), attacker), []).append((victim, group))
        if np.isfinite(x) and np.isfinite(dx):
            hurt_at[(round(t, 4), victim)] = np.array([x, y, z, math.degrees(math.atan2(dy, dx)),
                                                     dk if np.isfinite(dk) else 0.0, 0.0, 0.0])
    out: list[dict] = []
    marks: dict[int, tuple[float, float, float]] = {}
    sid_of: dict[str, str] = {}
    if "steamid" in rows:
        known = rows[["player", "steamid"]].dropna().astype(str)
        sid_of = dict(zip(known["player"], known["steamid"]))
    bursts: dict[tuple[str, str], list[float]] = {}
    count: dict[str, int] = {}
    sids = shots["steamid"].fillna("").astype(str) if "steamid" in shots else pd.Series("", index=shots.index)
    for idx, t, shooter, side, text, sid in zip(shots.index, shots["time"].to_numpy(dtype=float), shots["player"].astype(str),
                                               shots["side"].astype(str), shots["detail"].fillna("").astype(str), sids):
        try:
            b = json.loads(text) if text else None
        except ValueError:
            b = None
        if not b or b.get("origin_x") is None or b.get("angles_x") is None:
            check["noDetail"] += 1
            continue
        item = b.get("item_def_index")
        if item is not None and int(item) in impact.PELLETS:
            check["pellets"] += 1
            continue
        check["shots"] += 1
        o = np.array([b["origin_x"], b["origin_y"], b["origin_z"]], dtype=float)
        pitch, yaw = float(b["angles_x"]), float(b["angles_y"])
        inacc = float(b.get("inaccuracy") or 0.0)
        spr = float(b["spread"]) if b.get("spread") is not None else float("nan")
        seed = float(b["seed"]) if b.get("seed") is not None else float("nan")
        aim = impact.direction(pitch, yaw)
        br, bu = impact.spread(seed, inacc, spr, float(item) if item is not None else float("nan"))
        bullet = impact.bullet(pitch, yaw, br, bu)
        hurt = [v for v, g in hurt_by.get((round(t, 4), shooter), []) if g.lower() not in impact.NOT_A_PLACE]
        # Candidates: enemies alive now, by how far the aim passed their body (as an angle).
        found: list[tuple[float, str, np.ndarray, float]] = []
        for pid in tracks.by:
            if pid == shooter or tracks.side(pid, t) in ("", side):
                continue
            at = tracks.at(pid, t - REWIND)
            if at is None and pid in hurt:
                at = tracks.at(pid, t)
                if at is None:
                    at = hurt_at.get((round(t, 4), pid))
            if at is None:
                continue
            rng = float(np.linalg.norm(at[:3] - o))
            if rng < 16 or rng > NEAR_RANGE:
                continue
            lo, ld = _local(o, aim[None, :], at)
            gap = float(line_gap(lo, ld, capsules(at[4]))[0])
            ang = math.degrees(math.atan2(max(gap, 0.0), rng))
            if pid in hurt or ang <= NEAR_DEGREES:
                found.append((ang if pid not in hurt else -1.0, pid, at, rng))
        found.sort(key=lambda f: f[0])
        how = "hit" if found and found[0][0] < 0 else "nearest" if found else "none"
        also = ""
        if how == "nearest" and len(found) > 1 and found[1][0] <= AMBIGUOUS * max(found[0][0], 0.2):
            how += "+ambiguous"
            also = found[1][1]
        count[shooter] = count.get(shooter, 0) + 1
        row = {"time": t, "event": "salvo", "player": shooter, "steamid": sid, "side": side, "volley": count[shooter], "shells": 1,
               "unitMetres": METRES, "ellipseSide": 0.0, "ellipseAlong": 0.0, "luckJudged": 0, "targetHow": how,
               "alsoNear": also, "fromX": o[0], "fromY": o[1], "fromZ": o[2], "upLift": 0.0, "upOff": UP_OFF,
               "weapon": shots.at[idx, "weapon"] if "weapon" in shots else ""}
        h = math.hypot(aim[0], aim[1]) or 1e-9
        row.update(dirX=aim[0] / h, dirY=aim[1] / h, dirZ=0.0)
        near_rows(out, tracks, level, t, shooter, side, o, bullet, hurt, found[0][1] if how != "none" else "",
                  shots.at[idx, "weapon"] if "weapon" in shots else "", sid_of, bursts, check)
        if how == "none":
            p = o + aim * 400.0
            row.update(x=p[0], y=p[1], z=p[2], aimDistance=400.0, hits=float("nan"), other="", reason="")
            out.append(row)
            check["targets"]["none"] = check["targets"].get("none", 0) + 1
            continue
        _, target, at, rng = found[0]
        duck = at[4]
        caps = capsules(duck)
        f, u, r = impact.frame(at[3])
        centre = at[:3] + u * impact.posed((0.0, CHEST, 0.0), duck)[1]
        aside, aup, s = _plane(o, aim, centre)
        bside, bup, _ = _plane(o, bullet, centre)
        lo, ld = _local(o, np.stack([aim, bullet]), at)
        gaps = line_gap(lo, ld, caps)
        aim_on, bullet_on = bool(gaps[0] <= 0), bool(gaps[1] <= 0)
        # The spread's chance with this aim, and aimed at the chest's middle.
        dr, du = spread_draws(inacc, spr)
        _, lds = _local(o, directions(pitch, yaw, dr, du), at)
        share = float(np.mean(line_gap(lo, lds, caps) <= 0))
        p_hit = share * (1 - CEILING * share)
        to = centre - o
        bp = math.degrees(-math.atan2(to[2], math.hypot(to[0], to[1])))
        by = math.degrees(math.atan2(to[1], to[0]))
        _, ldb = _local(o, directions(bp, by, dr, du), at)
        best = float(np.mean(line_gap(lo, ldb, caps) <= 0))
        p_best = best * (1 - CEILING * best)
        hit = 1 if target in hurt else 0
        covered, cover_at, thick = cover(level, o, centre)
        if covered:
            # Behind cover only where no part shows: the head, the hips and the shoulders traced too.
            for local in BODY_POINTS:
                q = impact.posed(local, duck)
                if not cover(level, o, at[:3] + f * q[0] + u * q[1] + r * q[2])[0]:
                    covered, cover_at = 0, float("nan")
                    break
        if covered:
            p_hit = p_best = 0.0
        radius = math.tan(inacc + (spr if np.isfinite(spr) else 0.0)) * s
        reason = ("lucky" if not aim_on and bullet_on else "") if hit else (
            ("wall" if bullet_on else "cover") if covered else "blocked" if bullet_on else "luck" if aim_on else "aim")
        place = o + aim * s
        fx, fy = aim[0] / h, aim[1] / h
        vel = at[5:7]
        row.update(x=place[0], y=place[1], z=place[2], aimDistance=s, other=target, toX=centre[0], toY=centre[1],
                   toZ=centre[2], targetYaw=math.atan2(f[0], f[1]), targetLength=BODY_WIDTH, targetBeam=BODY_DEPTH,
                   targetHeight=BODY_HEIGHT - impact.CROUCH_DROP * duck, aimSide=aside, aimUp=aup,
                   leadX=at[0], leadY=at[1], leadSide=aside, turnSide=0.0, targetTurned=0,
                   targetSideSpeed=float(vel[0] * fy - vel[1] * fx), hits=hit, hitsExpected=p_hit, hitsBest=p_best,
                   endsSeen=1, seconds=0.0, dispH=radius * METRES, dispV=radius * METRES, reason=reason,
                   aimOnBody=1 if aim_on else 0, bulletOnBody=1 if bullet_on else 0, cover=covered,
                   coverAt=cover_at, coverThickness=thick)
        out.append(row)
        if radius > 0:
            marks[idx] = (float(count[shooter]), (bside - aside) / radius, (bup - aup) / radius)
        else:
            marks[idx] = (float(count[shooter]), 0.0, 0.0)
        # Where the bullet passed the target (its end for the view).
        end = o + bullet * s
        out.append({"time": t, "event": "impact", "player": shooter, "steamid": sid, "side": side, "volley": count[shooter],
                    "x": end[0], "y": end[1], "z": end[2], "reason": "hit" if hit else "", "salvoHit": hit,
                    "other": target if hit else ""})
        check["judged"] += 1
        check["hits"] += hit
        check["expected"] += p_hit
        check["aimOnHits"] += int(hit and aim_on)
        check["bulletOnHits"] += int(hit and bullet_on)
        check["coverOnHits"] += int(hit and covered)
        check["covered"] += covered
        key = reason or "hit"
        check["reasons"][key] = check["reasons"].get(key, 0) + 1
        k = how.split("+")[0]
        check["targets"][k] = check["targets"].get(k, 0) + 1
    check["expected"] = round(check["expected"], 1)
    return pd.DataFrame(out), marks, check
