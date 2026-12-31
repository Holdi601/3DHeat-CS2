---
title: Reference
nav_order: 16
---

# Command and column reference

Generated from the code by `tools/gen_docs_reference.py`. The other pages explain each
command step by step; this one lists everything exactly as the program has it.

## `python -m heat3d_cs2`

```text
usage: heat3d_cs2 [-h] {demos,view,map,layouts,movemap,catalog,models,scoreboard} ...

CS2 demos and maps for the 3DHeat viewer

positional arguments:
  {demos,view,map,layouts,movemap,catalog,models,scoreboard}
    demos               demos -> one heatmap table and one match document per match
    view                demos -> only the `view` sidecar (every tick's view and line
                        of sight), beside matches already written
    map                 a map as the game draws it, in its textures (its collision
                        mesh beside, for the wallbang trace) -> .glb in the demos'
                        frame
    layouts             a map's bomb sites, buy zones, hostage spots and spawns ->
                        <map>.layouts.json
    movemap             how fast players get anywhere on a map: its walkable graph
                        (the map's collision and player clips) and the times your demo
                        tables show -> <map>.movemap.bin
    catalog             every weapon, item and agent of your CS2 install ->
                        catalog.json
    models              the agents' and weapons' models of your CS2 install -> a local
                        model pack
    scoreboard          print a match's scoreboard

options:
  -h, --help            show this help message and exit
```

## `demos`

```text
usage: heat3d_cs2 demos [-h] -o OUT [--every EVERY] [--jobs JOBS] [--map MAP]
                        [--force] [--no-bulk] [--container] [--loose]
                        [--levels LEVELS] [--game GAME]
                        [--source2viewer SOURCE2VIEWER]
                        paths [paths ...]

positional arguments:
  paths                 demo files or folders

options:
  -h, --help            show this help message and exit
  -o, --out OUT         folder to write into
  --every EVERY         sample players every N ticks (64 a second; default 8: 8 a
                        second)
  --jobs JOBS           matches converted at once (default: half the cores)
  --map MAP             only matches whose file name contains this text
  --force               rewrite matches already written
  --no-bulk             leave the entity stream, the players' commands and the
                        animation (over half a demo's size) out of the packets
                        sidecar; the self-check counts them lost
  --container           pack each match into one .3dheat file (the default)
  --loose               keep each match as separate files (table, match.json,
                        sidecars), not one .3dheat container
  --levels LEVELS       the levels folder with the maps' .glb (`map`), for tracing
                        what the hits went through (default HEAT3D_LEVELS, else the
                        3DHeat levels folder; without a map's .glb its hits are not
                        traced, and whether one went through something is told by its
                        damage alone)
  --game GAME           the CS2 install folder, when Steam does not know it (each
                        shot's inaccuracy is split by its weapon files; without an
                        install only the recorded total is written)
  --source2viewer SOURCE2VIEWER
                        Source2Viewer-CLI executable, when it is not on PATH
```

## `view`

```text
usage: heat3d_cs2 view [-h] -o OUT [--jobs JOBS] [--map MAP] [--force]
                       [--levels LEVELS]
                       paths [paths ...]

positional arguments:
  paths            demo files or folders

options:
  -h, --help       show this help message and exit
  -o, --out OUT    the folder the matches were written into (by `demos`)
  --jobs JOBS      matches read at once (default: a quarter of the cores)
  --map MAP        only matches whose file name contains this text
  --force          rewrite view sidecars already written
  --levels LEVELS  the levels folder with the maps' .glb (as for `demos`); without a
                   match's map, the line-of-sight columns stay empty
```

## `map`

```text
usage: heat3d_cs2 map [-h] -o OUT [--game GAME] [--source2viewer SOURCE2VIEWER]
                      [--collision-only] [--no-lod-steps]
                      name

positional arguments:
  name                  the map's name (like de_x) or the path to its .vpk

options:
  -h, --help            show this help message and exit
  -o, --out OUT         .glb to write
  --game GAME           the CS2 install folder, when Steam does not know it
  --source2viewer SOURCE2VIEWER
                        Source2Viewer-CLI executable, when it is not on PATH
  --collision-only      only the collision mesh, untextured (the level as tools before
                        1.8.0 wrote it; small and quick)
  --no-lod-steps        keep the drawn map as one mesh (default: its structures in
                        cells with simplified shapes for the distance, so 3DHeat's
                        Level detail has steps; Full stays the map as written)
```

## `layouts`

```text
usage: heat3d_cs2 layouts [-h] -o OUT [--game GAME] [--source2viewer SOURCE2VIEWER]
                          names [names ...]

positional arguments:
  names                 maps by name (like de_x) or .vpk path; `all` for every map
                        with a .glb in the output folder

options:
  -h, --help            show this help message and exit
  -o, --out OUT         the folder to write into (beside the maps' .glb), or a .json
                        for one map
  --game GAME           the CS2 install folder, when Steam does not know it
  --source2viewer SOURCE2VIEWER
                        Source2Viewer-CLI executable, when it is not on PATH
```

## `movemap`

```text
usage: heat3d_cs2 movemap [-h] [--levels LEVELS] [--demos DEMOS]
                          [--source {pro,public}] [-o OUT] [--game GAME]
                          [--source2viewer SOURCE2VIEWER] [--check]
                          names [names ...]

positional arguments:
  names                 maps by name (like de_x); `all` for every map with a .glb in
                        the levels folder

options:
  -h, --help            show this help message and exit
  --levels LEVELS       the folder with the maps' .glb and .layouts.json (default
                        <HEAT3D_LEVELS>/cs2)
  --demos DEMOS         a folder of demo tables (`demos` output; a map's tables are
                        found by name) for the times players took; without it, the
                        graph alone
  --source {pro,public}
                        what the demos are, shown beside every time: pro matches or
                        public games (default public)
  -o, --out OUT         the folder to write into (default: the levels folder)
  --game GAME           the CS2 install folder, when Steam does not know it (for the
                        player clips)
  --source2viewer SOURCE2VIEWER
                        Source2Viewer-CLI executable, when it is not on PATH
  --check               print how close the graph comes to the demos' fastest times
                        for maps already written; exit 1 when players beat it by more
                        than 10 % in more than 10 % of spots or place pairs
```

## `catalog`

```text
usage: heat3d_cs2 catalog [-h] [-o OUT] [--game GAME] [--source2viewer SOURCE2VIEWER]
                          [--vdata VDATA]

options:
  -h, --help            show this help message and exit
  -o, --out OUT         the folder to write into (default <HEAT3D_LEVELS>/cs2)
  --game GAME           the CS2 install folder, when Steam does not know it
  --source2viewer SOURCE2VIEWER
                        Source2Viewer-CLI executable, when it is not on PATH
  --vdata VDATA         a decompiled scripts/weapons.vdata, when Source2Viewer cannot
                        read this game build's
```

## `models`

```text
usage: heat3d_cs2 models [-h] [-o OUT] [--game GAME] [--source2viewer SOURCE2VIEWER]
                         [--only ONLY [ONLY ...]] [--force]

options:
  -h, --help            show this help message and exit
  -o, --out OUT         the pack folder (default <HEAT3D_LEVELS>/model-packs/cs2)
  --game GAME           the CS2 install folder, when Steam does not know it
  --source2viewer SOURCE2VIEWER
                        Source2Viewer-CLI executable, when it is not on PATH
  --only ONLY [ONLY ...]
                        only the units whose id contains one of these words
  --force               rewrite units already written for this game build
```

## `scoreboard`

```text
usage: heat3d_cs2 scoreboard [-h] match

positional arguments:
  match       <match>.3dheat, or <match>.match.json from --loose

options:
  -h, --help  show this help message and exit
```

## Columns of the files `demos` writes

Read from a conversion of the tests' synthetic demo. What each column means:
[The heatmap table](output-table.md) and [One file a match](output-container.md).

### `<match>.parquet` (role `table`)

| Column | Type |
|---|---|
| `match` | dictionary<values=string, indices=int32, ordered=0> |
| `map` | dictionary<values=string, indices=int32, ordered=0> |
| `round` | int16 |
| `roundId` | dictionary<values=string, indices=int32, ordered=0> |
| `phase` | dictionary<values=string, indices=int32, ordered=0> |
| `time` | double |
| `roundTime` | float |
| `event` | dictionary<values=string, indices=int32, ordered=0> |
| `player` | dictionary<values=string, indices=int32, ordered=0> |
| `steamid` | dictionary<values=string, indices=int32, ordered=0> |
| `side` | dictionary<values=string, indices=int32, ordered=0> |
| `team` | dictionary<values=string, indices=int32, ordered=0> |
| `x` | float |
| `y` | float |
| `z` | float |
| `dirX` | float |
| `dirY` | float |
| `dirZ` | float |
| `health` | int16 |
| `armor` | int16 |
| `money` | int32 |
| `equipment` | int32 |
| `weapon` | dictionary<values=string, indices=int32, ordered=0> |
| `place` | dictionary<values=string, indices=int32, ordered=0> |
| `throwerPlace` | dictionary<values=string, indices=int32, ordered=0> |
| `other` | dictionary<values=string, indices=int32, ordered=0> |
| `damage` | float |
| `duration` | float |
| `headshot` | int8 |
| `opening` | int8 |
| `traded` | int8 |
| `noscope` | int8 |
| `attackerBlind` | int8 |
| `won` | int8 |
| `matchWon` | int8 |
| `roundEndReason` | dictionary<values=string, indices=int32, ordered=0> |
| `buy` | dictionary<values=string, indices=int32, ordered=0> |
| `detail` | dictionary<values=string, indices=int32, ordered=0> |
| `hitgroup` | dictionary<values=string, indices=int32, ordered=0> |
| `assister` | dictionary<values=string, indices=int32, ordered=0> |
| `text` | dictionary<values=string, indices=int32, ordered=0> |
| `hitFrom` | dictionary<values=string, indices=int32, ordered=0> |
| `attackerSide` | dictionary<values=string, indices=int32, ordered=0> |
| `wallSurfaces` | dictionary<values=string, indices=int32, ordered=0> |
| `entity` | int32 |
| `armorDamage` | int16 |
| `penetrated` | int16 |
| `throughSmoke` | int8 |
| `distance` | float |
| `punchPitch` | float |
| `punchYaw` | float |
| `hitLocalX` | float |
| `hitLocalY` | float |
| `hitLocalZ` | float |
| `hitDirX` | float |
| `hitDirY` | float |
| `hitDirZ` | float |
| `hitMiss` | float |
| `attackerX` | float |
| `attackerY` | float |
| `attackerZ` | float |
| `wallbang` | int8 |
| `wallCount` | int16 |
| `wallThickness` | float |
| `wallGrates` | int16 |
| `flash` | float |
| `flashAlpha` | float |
| `helmet` | int8 |
| `defuser` | int8 |
| `scoped` | int8 |
| `zoom` | int16 |
| `walking` | int8 |
| `duck` | float |
| `airborne` | int8 |
| `buyZone` | int8 |
| `bombZone` | int8 |
| `defusing` | int8 |
| `spotted` | int8 |
| `spottedBy` | dictionary<values=string, indices=int32, ordered=0> |
| `inventory` | dictionary<values=string, indices=int32, ordered=0> |
| `ammo` | int16 |
| `ammoReserve` | int16 |
| `shotsFired` | int16 |
| `moveType` | int16 |
| `ping` | int16 |
| `killsTotal` | int16 |
| `deathsTotal` | int16 |
| `assistsTotal` | int16 |
| `headshotKillsTotal` | int16 |
| `damageTotal` | int32 |
| `utilityDamageTotal` | int32 |
| `enemiesFlashedTotal` | int16 |
| `objectiveTotal` | int16 |
| `aceRoundsTotal` | int16 |
| `threeKillRoundsTotal` | int16 |
| `aliveTimeTotal` | int32 |
| `moneySavedTotal` | int32 |
| `mvps` | int16 |
| `score` | int16 |
| `cashSpent` | int32 |
| `cashSpentTotal` | int32 |
| `roundStartEquipment` | int32 |
| `agent` | dictionary<values=string, indices=int32, ordered=0> |
| `agentItem` | int32 |
| `state_helmet` | int8 |
| `state_defuser` | int8 |
| `state_kevlar` | int8 |
| `state_scoped` | int8 |
| `state_flashed` | int8 |
| `state_utility` | int16 |
| `state_weapon` | dictionary<values=string, indices=int32, ordered=0> |
| `earn_round_cs2` | int16 |
| `volley` | float |
| `aimH` | float |
| `aimV` | float |
| `shells` | float |
| `aimDistance` | float |
| `dispH` | float |
| `dispV` | float |
| `unitMetres` | float |
| `ellipseSide` | float |
| `ellipseAlong` | float |
| `targetHow` | dictionary<values=string, indices=int32, ordered=0> |
| `alsoNear` | dictionary<values=string, indices=int32, ordered=0> |
| `targetYaw` | float |
| `targetLength` | float |
| `targetBeam` | float |
| `targetHeight` | float |
| `aimSide` | float |
| `aimUp` | float |
| `leadX` | float |
| `leadY` | float |
| `leadSide` | float |
| `turnSide` | float |
| `targetTurned` | float |
| `targetSideSpeed` | float |
| `hits` | float |
| `hitsExpected` | float |
| `hitsBest` | float |
| `luckJudged` | float |
| `endsSeen` | float |
| `salvoHit` | float |
| `seconds` | float |
| `toX` | float |
| `toY` | float |
| `toZ` | float |
| `fromX` | float |
| `fromY` | float |
| `fromZ` | float |
| `reason` | dictionary<values=string, indices=int32, ordered=0> |
| `upLift` | float |
| `upOff` | float |
| `aimOnBody` | float |
| `bulletOnBody` | float |
| `cover` | float |
| `coverAt` | float |
| `coverThickness` | float |
| `missKind` | dictionary<values=string, indices=int32, ordered=0> |
| `missRole` | dictionary<values=string, indices=int32, ordered=0> |
| `missDistance` | float |
| `missRight` | float |
| `missUp` | float |
| `missFwd` | float |
| `missPassUp` | float |
| `impactX` | float |
| `impactY` | float |
| `impactZ` | float |
| `closeX` | float |
| `closeY` | float |
| `closeZ` | float |
| `missCalc` | float |
| `burst` | float |
| `missNear` | float |
| `inaccuracy` | float |
| `recoilIndex` | float |
| `inaccBase` | float |
| `inaccScope` | float |
| `inaccAir` | float |
| `inaccFire` | float |
| `inaccRest` | float |
| `recoilMagnitude` | float |
| `recoilAngleVariance` | float |
| `mapSide` | int8 |
| `mapSideFrom` | dictionary<values=string, indices=int32, ordered=0> |

### `<match>.events.parquet` (role `events`)

| Column | Type |
|---|---|
| `time` | double |
| `tick` | int32 |
| `part` | int8 |
| `type` | string |
| `name` | string |
| `player` | string |
| `entity` | int32 |
| `decoded` | string |

### `<match>.packets.parquet` (role `packets`)

| Column | Type |
|---|---|
| `time` | double |
| `tick` | int32 |
| `part` | int8 |
| `seq` | int64 |
| `type` | string |
| `name` | string |
| `id` | int32 |
| `decoded` | string |
| `payload` | binary |

### `<match>.props.parquet` (role `props`)

| Column | Type |
|---|---|
| `time` | double |
| `tick` | int32 |
| `part` | int8 |
| `type` | string |
| `name` | string |
| `player` | string |
| `entity` | int32 |
| `value` | double |
| `vector` | list<element: double> |
| `decoded` | string |

### `<match>.strings.parquet` (role `strings`)

| Column | Type |
|---|---|
| `time` | double |
| `tick` | int32 |
| `part` | int8 |
| `snapshot` | int64 |
| `type` | string |
| `name` | string |
| `entity` | int32 |
| `clientside` | bool |
| `flags` | int32 |
| `decoded` | string |
| `payload` | binary |

### `<match>.match.json` (role `match`)

Top-level keys: `format`, `version`, `match`, `map`, `demos`, `teams`, `score`, `winner`, `winnerSource`, `rounds`, `incomplete`, `missing`, `halfLength`, `pistolRounds`, `players`, `header`, `profiles`, `playerInfo`, `skins`, `itemDrops`, `chat`, `events`, `state`, `conventions`, `selfCheck`. Field by field: [The match document](output-match-json.md).
