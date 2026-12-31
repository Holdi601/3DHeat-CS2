---
title: The heatmap table
nav_order: 8
---

# The heatmap table (`<match>.parquet`)

One Parquet file per match: every live player's position, sampled, and every
event where it happened, one row each - a long table the 3DHeat viewer reads
as a heatmap, and anything else as an ordinary table. Code:
[`heat3d_cs2/output.py`](https://github.com/Holdi601/3DHeat-CS2/blob/main/heat3d_cs2/output.py)
(the file), [`heat3d_cs2/match.py`](https://github.com/Holdi601/3DHeat-CS2/blob/main/heat3d_cs2/match.py)
(the rows; see [Building a match](building-matches.md)).

The file is written with Snappy compression in row groups of 256,000 rows.
Rows are sorted by `time`, then by `event`. Only rows inside a round (from
the end of its freeze time to the next round's start) are in it.

On the synthetic demo of the tests, the event rows of the first round:

![event rows of the table](assets/img/table-rows.svg)

In a `.3dheat` container the table is the member with role `table`
([One file a match](output-container.md)).

## Columns

The columns, always in this order. Text columns are dictionary-encoded strings
(`dictionary<int32, string>`) and are never null: "no value" is an empty
string. Numeric columns are null where a row has no value.

| Column | Type | What |
|---|---|---|
| `match` | string | the match name (`alpha-vs-bravo-m1`, or `...-b` for a second chain) |
| `map` | string | the map, from the demo header (`de_x`) |
| `round` | int16 | the round number, 1-based |
| `roundId` | string | `<match> #NN`, the round number in two digits (`alpha-vs-bravo-m1 #07`): unique across matches, the viewer's session |
| `phase` | string | `freeze` in the round's freeze time (from the previous round's end), `live` until the round is decided, `after` while the winners hunt and the losers save |
| `time` | float64 | seconds since the match started (the live start of its first file), on one clock across its files |
| `roundTime` | float32 | seconds since this round's freeze time ended; negative in freeze time |
| `event` | string | what the row is - see [Events](#events) |
| `player` | string | the player's name (for each event, which player is said below) |
| `steamid` | string | the player's Steam ID (64-bit, as text) |
| `side` | string | `T` or `CT` this round; empty when the player was on no side |
| `team` | string | the player's team name (or `Started T` / `Started CT`); for `explode`, the planting team |
| `x`, `y`, `z` | float32 | position in the game's own coordinates: inches (game units), **Z up**, right-handed |
| `dirX`, `dirY`, `dirZ` | float32 | where the player looks, a unit vector in the same frame; positions only |
| `health` | int16 | 0-100; positions, and on `hurt` what was left after the hit |
| `armor` | int16 | 0-100; positions, and on `hurt` what was left after the hit |
| `money` | int32 | the player's money; positions only |
| `equipment` | int32 | the value of what the player carries; positions only |
| `weapon` | string | the weapon as the game names it (`AK-47`, `M4A1-S`, `Knife` for every knife skin) |
| `place` | string | the map's own place name at the row's position (`BombsiteA`, `CTSpawn`); empty on grenade detonations: the demo names no place for where a grenade went off |
| `throwerPlace` | string | the thrower's place name when the grenade went off; grenade detonations only |
| `other` | string | the other player of a kill, death, hit or flash |
| `damage` | float32 | health lost; `hurt` only |
| `duration` | float32 | seconds blinded; `blind` only |
| `headshot` | int8 | 0/1; `kill` and `death` only |
| `opening` | int8 | 0/1, the round's first kill of an enemy; `kill` and `death` only |
| `traded` | int8 | 0/1. For a `kill`: it was a trade kill. For a `death`: it was avenged within 5 s. `kill` and `death` only. |
| `noscope` | int8 | 0/1, the kill was with a scoped weapon fired unscoped (the event's `noscope`); `kill` and `death` only |
| `attackerBlind` | int8 | 0/1, the killer was flashed when they killed (the event's `attackerblind`); `kill` and `death` only |
| `won` | int8 | 0/1, whether this row's side won the round; null when `side` is empty |
| `matchWon` | int8 | 0/1, whether this row's team won the match; null when `team` is empty or the recording does not show the end (see the match document's `winner`) |
| `roundEndReason` | string | how the row's round ended: `elimination`, `bomb` (the bomb exploded), `defuse`, `time`, `surrender`, `draw`, `other` |
| `buy` | string | this row's side's buy this round: `pistol`, `eco`, `force`, `full` |
| `detail` | string | every field of the event the other columns do not carry, as a JSON object (the game's own names): a shot's bullets (`fire_bullets`: origin, angles, inaccuracy, spread, recoil index, seed...), a death's `dominated`, `revenge`, `attackerinair`, `wipe`..., an item's `defindex`, a footstep's nothing |
| `text` | string | a chat line; `chat` only |
| `entity` | int32 | the grenade's entity: a `throw`'s flight (`grenade` rows), its detonation and the players it blinded share it |
| `hitgroup` | string | where the bullet struck (`head`, `chest`, ...); `hurt`, `kill`, `death` |
| `armorDamage` | int16 | armour lost; `hurt` only |
| `hitLocalX`, `hitLocalY`, `hitLocalZ` | float32 | where on the body the bullet struck, in the victim's frame in metres (x forward, y up from the feet, z right): the shot's ray (`fire_bullets`, else the attacker's eye and view) traced to a body posed as the victim stood and crouched, onto the part `hitgroup` names; `hurt` only |
| `hitDirX`, `hitDirY`, `hitDirZ` | float32 | the shot's direction in the same frame; `hitMiss` how far (m) the ray passed the named part by (0: through it); `hitFrom` `bullet` or `aim` |
| `attackerX`, `attackerY`, `attackerZ`, `attackerSide` | float32, string | where the shooter stood (the game's units) and their side (`T`, `CT`), at the hit; `hurt` only (since 1.2.0). With the row's `dirX`..`dirZ` - which way the victim looked at the hit - they give the shot's distance and its angle against the victim's facing |
| `penetrated` | int16 | walls the killing bullet went through, as the game counts them; `kill` and `death` |
| `wallbang` | int8 | 0/1, the bullet went through something on its way (a wall, a door, a crate, a player), as the game counts it on kills (`penetrated`); `hurt` only (since 1.3.0), every hit, not only kills. Since 1.4.0 told by the damage the hit dealt: a gun's damage is exact - its base damage, its falloff over the distance flown, the part struck, the armour worn, a third from a team-mate - and anything passed costs a bullet damage, so a hit short of the full damage went through something. Besides, a line through a railing (`metalrailing`, which costs a bullet nothing but which the game counts) is a wallbang. Where the damage cannot tell (the weapon not known: no `fire_bullets` and a name two guns share, like `m4a1`), the segment from where the bullet left the shooter (`fire_bullets` with its spread drawn from the shot's seed, else the eye) to the point struck (`hitLocalX`..), traced through the map's collision mesh as `map` exports it, decides: a solid or a railing on the line. Null where neither tells: no place on the body (grenades, fire, falls), no shot origin or no level of the map (`demos --levels`), or a traced line through more than 80 cm of solid or through solid metal (it cannot be the bullet's). On kills it agrees with the game's `penetrated` (see the CHANGELOG for the check) |
| `wallCount`, `wallThickness`, `wallSurfaces`, `wallGrates` | int16, float32, string, int16 | what the trace saw on the line: the walls passed (railings too), their thickness together in metres, their surfaces in order from the shooter (`;`-joined, the names of [the map's parts](map-export.md)), and the fences, grates, railings and foliage crossed. What bullets pass untouched (fences, grates, foliage) is no wall, nor is a wall's edge grazed (under 1 cm along the line). Where the damage says the bullet went through something the map does not have (doors, props, players are not in its mesh), the first three are empty; where it says the bullet passed nothing, the walls are 0 whatever the line crosses. Without the map's level, empty; `hurt` only (since 1.3.0) |
| `throughSmoke` | int8 | 0/1, killed through a smoke; `kill` and `death` |
| `distance` | float32 | the kill's distance as the game counts it (metres); `kill` and `death` |
| `assister` | string | who assisted; `kill` and `death` |
| `flash`, `flashAlpha` | float32 | seconds of flash left, and how white; positions |
| `helmet`, `defuser`, `scoped`, `walking`, `airborne`, `buyZone`, `bombZone`, `defusing`, `spotted` | int8 | 0/1; positions |
| `zoom`, `duck`, `moveType` | | the scope's zoom level, how far crouched (0-1), the game's movement type; positions |
| `spottedBy` | string | the Steam IDs of the enemies who see this player, `\|`-separated; positions |
| `inventory` | string | everything the player carries, `\|`-separated; positions |
| `agent` | string | the agent (player model) worn, by its model's file name as the CS2 model pack files it (`ctm_sas`, `tm_phoenix_varianta`), read from the pawn's model and named where the install or the factions' name patterns know it, else empty (since 1.11.0); positions, and events from the player's last sample |
| `agentItem` | int32 | the loadout's agent item (its definition index; `5036` and `5037` are the T and CT defaults, which wear the map's own agent); positions |
| `ammo`, `ammoReserve`, `shotsFired` | int16 | the held weapon's magazine and reserve; shots in the current burst; positions |
| `punchPitch`, `punchYaw` | float32 | the recoil's aim punch, degrees; positions |
| `ping` | int16 | milliseconds; positions |
| `killsTotal`, `deathsTotal`, `assistsTotal`, `headshotKillsTotal`, `damageTotal`, `utilityDamageTotal`, `enemiesFlashedTotal`, `objectiveTotal`, `aceRoundsTotal`, `threeKillRoundsTotal`, `aliveTimeTotal`, `moneySavedTotal`, `mvps`, `score` | int | the game's own scoreboard counts for the match so far; positions |
| `cashSpent`, `cashSpentTotal`, `roundStartEquipment` | int32 | money spent this round and in the match; equipment value when the round started; positions |
| `state_helmet`, `state_defuser`, `state_kevlar`, `state_scoped`, `state_flashed` | int8 | 0/1, the player's state at the row's time, events included: helmet, defuse kit, any armour, scoped (from the player's last position sample up to the row), flashed (inside a `blind` that hit them); every row naming a player |
| `state_utility` | int16 | grenades carried at the time (from `inventory`); every row naming a player |
| `state_weapon` | string | the weapon in hand at the time (on a `death`, the victim's own, where `weapon` is the killer's); every row naming a player |
| `earn_round_cs2` | int16 | what the round paid: on `round_end` the win reward or the loss bonus (with the planting side's bonus), on `plant` and `defuse` the player's 300 |
| `mapSide` | int8 | which end of the map the row's side plays this round: `1` or `2`, the same end in every round and every match of a map; `0` where the row has neither a side nor a team (since 1.6.0). Found by the [map side rule](https://github.com/Holdi601/3DHeat/blob/main/docs/map-side.md) round by round, from where the CT and the T players first stand in the round (their first `position` row; grenades and other events do not count). Side 1 is the end that lies south (or west, where the two spawns lie east and west) as 3DHeat draws the map. The CT end of a map does not move, so `CT` keeps one `mapSide` over a whole match and a team (`team`) changes it with its side at half time and in overtime. A row of no side but of a team (a grenade in flight) gets the side its team plays that round |
| `mapSideFrom` | string | how `mapSide` was found: `spawn` (from the round's spawns, every row with a side or a team) or `unknown` (`mapSide` 0) |

## Events

Which player a row names, where it stands, and which columns it fills.
`match`, `map`, `round`, `roundId`, `phase`, `time`, `roundTime`, `event`,
`won`, `roundEndReason` and `buy` are filled on every row (`matchWon` where the match's winner is known); `inventory`, `agent`, `money`, `equipment` and
the `state_*` columns on every row naming a player (events take them from the
player's last position sample).

| `event` | `player` / `side` / `team` | `x`, `y`, `z` | Also filled |
|---|---|---|---|
| `position` | the player | the player (feet) | `dirX`-`dirZ`, `health`, `armor`, `money`, `equipment`, `weapon` (held), `place`, and the player's whole state (the columns from `flash` on) - in freeze time too |
| `kill` | the killer | where the killer stood | `other` (victim), `weapon`, `headshot`, `opening`, `traded` (a trade kill), `noscope`, `attackerBlind`, `place` |
| `death` | the victim | where the victim fell | `other` (killer; empty for the world), `weapon`, `headshot`, `opening`, `traded` (avenged), `noscope`, `attackerBlind`, `place` |
| `hurt` | the victim | where the victim was hit | `other` (attacker), `damage`, `health`, `armor`, `armorDamage`, `hitgroup`, `weapon`, `place`, the victim's facing (`dirX`..`dirZ`) and the shooter's place and side (`attackerX`..`attackerZ`, `attackerSide`) - teammates' and the world's hits too |
| `shot` | the shooter | where the shot was fired from | `weapon`, `place`, `detail` (the game's account of the bullets) |
| `slash` | the player | where a knife was swung | `weapon` = `Knife` |
| `salvo` | the aim's point at the target's range | each bullet's aim, target, chance and why it missed | see [Aim and spread](aim.md) |
| `impact` | where the bullet passed its target | the end of a `salvo` | `reason` `hit` for a hit |
| `nearmiss` | where the enemy missed stood | a bullet passed them by up to 2 m without hurting them | see [Near misses](aim.md#near-misses) |
| `grenade` | the thrower | the grenade in flight, at the players' sampling and where it stopped | `weapon` (the grenade), `entity` |
| `throw` | the thrower | where the grenade was thrown from | `weapon` (the grenade), `place` |
| `smoke`, `flash`, `he`, `molotov`, `decoy` | the thrower | where it went off | `weapon`, `throwerPlace` (the thrower's place at that moment); `place` stays empty |
| `blind` | the player flashed | where they stood | `other` (flasher), `duration`, `weapon` = `Flashbang`, `entity`, `place` - teammates flashed too |
| `plant` | the planter | where they planted | `weapon` = `C4 Explosive`, `place`, `earn_round_cs2` (300) |
| `defuse` | the defuser | where they defused | `weapon` = `C4 Explosive`, `place`, `earn_round_cs2` (300) |
| `round_end` | every player who played the round | where the player last stood | `won`, `earn_round_cs2` (what the round paid them: the rise of the side's money to the next freeze time where the rules allow it, else the rules' own), `detail` (`winner`, `reason`, `lossBonus`, `plant`) |
| `explode` | the planter (with their Steam ID), side `T`, the planting team | the plant's position | `weapon` = `C4 Explosive`, `place` (the planter's at the plant: where the bomb lay); its time is when the bomb went off |
| `chat` | the sender | where they were | `text` |
| every other game event about a player, under the game's name: `item_pickup`, `item_equip`, `player_footstep`, `player_jump`, `weapon_reload`, `weapon_zoom`, `player_spawn`, `bomb_beginplant`, `bomb_begindefuse`, `bomb_dropped`, `bomb_pickup`, `bomb_exploded`, `smokegrenade_expired`, `inferno_expire`, `decoy_started`, `player_team`, `player_disconnect`, ... | the player | where they were (a grenade's events: where it was) | `weapon` (an item's), `entity`, `detail` (every field of the event) |

What is in and what is not:

- **position** rows are living players on a side, outside freeze time and
  warmup, every `--every` ticks (eight a second by default).
- **kill** rows are kills by an enemy only - no teamkill, suicide or death to
  the world. **death** rows are every death, those included.
- **explode** rows are every planted bomb that went off, by the demo's
  `bomb_exploded`: in the after phase too, when the Ts had already won by
  elimination. A demo without that event gets one for each round won by the
  bomb, at the round's end.
- **hurt** and **blind** rows are between enemies only.
- **shot** leaves out knives and the C4; grenades are **throw** rows.
- **molotov** covers molotovs and incendiaries (the fire starting).
- Teammates' damage, flashes of teammates and spectators, freeze-time
  events and anything between rounds are not in the table.

A worked example, from the synthetic demo of the tests (a smoke thrown, a
headshot opening kill, trades):

| time | roundTime | event | player | side | x | y | weapon | other | damage | headshot | opening | traded |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 18.75 | 8.75 | throw | ash | T | 120 | 10 | Smoke Grenade | | | | | |
| 19.84 | 9.84 | hurt | bob | CT | -500 | -300 | AK-47 | ace | 60 | | | |
| 20.00 | 10.00 | death | bob | CT | -500 | -300 | AK-47 | ace | | 1 | 1 | 1 |
| 20.00 | 10.00 | hurt | bob | CT | -500 | -300 | AK-47 | ace | 40 | | | |
| 20.00 | 10.00 | kill | ace | T | 100 | 0 | AK-47 | bob | | 1 | 1 | 0 |
| 20.16 | 10.16 | smoke | ash | T | 50 | 60 | Smoke Grenade | | | | | |
| 21.88 | 11.88 | death | ace | T | 100 | 0 | AK-47 | ben | | 0 | 0 | 1 |
| 21.88 | 11.88 | kill | ben | CT | -520 | -320 | AK-47 | ace | | 0 | 0 | 1 |

bob's death is avenged by ben's kill of ace 1.9 s later (bob's `death` row:
traded 1; ben's `kill` row: a trade kill, traded 1); the second hit on bob was
137 damage on 40 health, so it counts 40.

## The `heat3d` footer hints

The file's Parquet footer (schema key/value metadata) carries reading
instructions under the key **`heat3d`**, a JSON object:

```json
{
  "version": 1,
  "kind": "cs2-demo",
  "axes": {"up": "z", "flipX": false, "flipY": true, "flipZ": false, "scale": 1},
  "entity": {"size": 32},
  "columns": {
    "x": "x", "y": "y", "z": "z",
    "time": "time", "timeUnit": "seconds",
    "personId": "player",
    "teamId": "side",
    "sessionId": "roundId",
    "lookMode": "vector", "dirX": "dirX", "dirY": "dirY", "dirZ": "dirZ",
    "extra": ["event", "match", "round", "roundTime", "phase", "weapon", "place", "won", "matchWon", "roundEndReason", "buy", "opening", "team", ...]
  }
}
```

| Entry | Says |
|---|---|
| `version`, `kind` | the hints' version (1) and what wrote them (`cs2-demo`) |
| `axes.up` | the file's Z is up |
| `axes.flipY` | negate the file's Y (see below) |
| `axes.scale` | 1: positions are used as they are, in game units |
| `entity.size` | a player is **32 units** across - the CS2 player's width - the size a box replay draws one |
| `columns.x` / `y` / `z` | the position columns |
| `columns.time`, `timeUnit` | `time`, in seconds |
| `columns.personId` | the player is the person |
| `columns.teamId` | the side is the group (so T and CT, not the team names, colour the groups); `mapSide` (in `extra`) says which end of the map each group plays |
| `columns.sessionId` | each round (`roundId`) is a session |
| `columns.lookMode` and `dirX`-`dirZ` | the look direction is a vector in those columns |
| `columns.extra` | the columns to keep as filters, in order of usefulness |

A viewer that knows the key opens the file with nothing to set. Anything else
ignores it. To read it yourself:

```python
import json
import pyarrow.parquet as pq

table = pq.read_table("out/de_x/alpha-vs-bravo-m1.parquet")
hints = json.loads(table.schema.metadata[b"heat3d"])
rows = table.to_pandas()
kills = rows[rows["event"] == "kill"]
```

## The view sidecar

`<match>.view.parquet` (role `view`, since 1.5.0): one row per living player per tick (64 a second) from the end of
freeze time until four seconds after the round was decided. What the viewer's "Suspicious play" check reads.

| Column | Type | Holds |
|---|---|---|
| `time`, `tick`, `part`, `round` | float64, int32, int8, int16 | the table's clock, the demo's tick, which file of the match, the round |
| `slot`, `steamid` | int8, string | the player; `slot` is their place in the footer's `players` list and their bit in the masks |
| `x`, `y`, `z` | float32 | position (feet), game units |
| `pitch`, `yaw` | float32 | the view (eye angles), degrees; pitch positive looking down, as the game has it |
| `cmdOff` | float32 | degrees between the view the player's command asked for and the view the server gave (0 in normal play) |
| `mouseX`, `mouseY` | int16 | the mouse movement (counts) the player's command carried |
| `duck`, `vx`, `vy`, `vz` | float32 | crouch 0..1; velocity, units a second |
| `flash` | float32 | the last flash's length, seconds |
| `punchPitch`, `punchYaw` | float32 | the recoil's aim punch, degrees, as set by the last shot (bullets go where the view is plus twice this). The flinch from being hit is part of it only in demos from before the game's update of late 2026 |
| `zoom`, `airborne` | int8 | scoped in; in the air |
| `weapon` | string | the gun in hand |
| `sees` | int32 | bitmask of the enemies (by `slot`) with a clear line of sight from the player's eye to any of five points on them (head, chest, chest a little to either side, knee), through the map's level and clear of smoke; whatever the player looked at. Empty without the map's level |
| `smoked` | int32 | the enemies whose line was clear of walls but not of smoke |

The line of sight is checked sixteen times a second and at every tick where it changes. The level is a grid of
30 cm cubes, a line that reaches a solid one tested against its triangles; glass, chain-link, railings, grates,
foliage and what bullets pass are seen through; doors and other moving parts are not in the level. A smoke is an
ellipsoid around where it went off, from a second after it popped until it fades. On 2,197 kills of 16 demos, of
those the game says went through no wall and no smoke, the line was clear within a quarter second before the kill
on 96 %. The footer key `heat3d` (`kind: cs2-view`) lists the players with their slots, the sight rules and the
smokes.

## Axes and units

The coordinates are the game's own: **inches** (one game unit; a player is 72
units tall standing and 32 across), **Z up**, and right-handed.

A viewer whose world is Y-up must draw the game's (x, y, z) as
**(x, z, -y)** - Z becomes the height and Y is negated. That is a rotation,
not a mirror. Drawn the way a left-handed Z-up world is, as (x, z, y), every
map comes out mirrored, A site on the wrong side; `flipY: true` is what the
hints say to prevent it. The [map export](map-export.md) writes its geometry
already in the (x, z, -y) frame, in the same units, so it lies under the
table without any adjustment.

Distances in the viewer are labelled in metres; with a scale of 1 they are
game units. Multiply by 0.0254 for metres.

## Size

Positions dominate: about ten players x 8 samples a second of live play at
the default `--every 8`, less for dead players and freeze time. Halving
`--every` doubles them; events are unaffected.
