---
title: Aim and spread
nav_order: 12.6
---

# Aim and spread

For each bullet a demo records, the converter writes a `salvo` row: where it was aimed, where the weapon's spread
really sent it, the enemy it was fired at, and whether a miss was the aim or the spread. The 3DHeat viewer's
**Aim & shells** window reads it ([Aim and shells](https://holdi601.github.io/3DHeat/aim-and-shells.html)).

## What the demo holds

Every shot's own account (`fire_bullets`, kept on the `shot` rows' `detail`): the eye it left from, the angles it
was aimed along, the weapon's inaccuracy and spread at that moment, and the shot's seed. The game moves the bullet
off the aim by a random draw from that seed; the same draw is made here, so each bullet's own line is known
exactly, not guessed.

## The target

The enemy the shot hurt, else the enemy whose body the aim passed nearest (within 5 degrees and 4,000 units). A
second enemy almost as near is named in `alsoNear`.

Both lines are traced against the target's body: capsules for the head, neck, chest, stomach, arms and legs,
posed for how far the target crouched and the way it faced, where it was 0.06 s before the shot (the server's lag
compensation puts the target where the shooter saw it).

## The columns

| Column | Meaning |
|---|---|
| `aimSide`, `aimUp` | where the aim passed, units right of and over the target's chest |
| `aimDistance` | the target's range, units (`unitMetres` 0.0254 m a unit) |
| `aimOnBody`, `bulletOnBody` | 1 where the aim's line, and the bullet's own line, met the body |
| `hits`, `hitsExpected`, `hitsBest` | 1 where this shot hurt the target; its chance with this aim and spread; with the aim on the chest |
| `dispH`, `dispV` | the spread's radius at that range (inaccuracy plus spread, metres) |
| `reason` | for a miss: `cover` (the target stood behind more of the map than a bullet passes: no aim could hit), `wall` (the bullet's line met the body, through more than a bullet passes), `luck` (the aim was on the body, the spread took the bullet off), `aim` (aim and bullet off), `blocked` (the bullet's line met the body, nothing in the map stopped it, yet no hit came: another player, a door, the lag compensation); for a hit, `lucky` where only the spread put it on |
| `cover`, `coverAt`, `coverThickness` | 1 where the target was behind cover; how far from the eye it began (units); metres of solid between eye and chest |
| `volley`, `aimH`, `aimV` | on the `shot` row: its number, and the bullet's offset from the aim in units of the spread's radius |
| `fromX`, `fromY`, `fromZ` | the eye the shot left from |

An `impact` row marks where the bullet passed the target (`reason` `hit` for a hit). Shotguns are left out: which
pellet struck is not known.

## How wide the spread was, and why

Each `shot` row carries the inaccuracy the server drew the bullet with (`inaccuracy`, from the shot's own account:
exact, it puts the bullet's line on the impact the demo records) and its place in the burst (`recoilIndex`). With
CS2 installed, the converter reads the weapon files of that install while it converts (`scripts/weapons.vdata`,
through Source2Viewer; `--game` and `--source2viewer` where Steam or PATH do not know them) and splits the total:

| Column | Meaning | Where from |
|---|---|---|
| `inaccBase` | standing or crouched (by how far the player crouched; in the air the standing value) | the game's files |
| `inaccScope` | what the scope, or the weapon's second mode, changes against that | the game's files |
| `inaccAir` | in the air: the weapon's jump value | the game's files |
| `inaccFire` | what the shots before it in the burst still add: each adds the weapon's fire value, which falls to a tenth in its recovery time | worked out from the files |
| `inaccRest` | movement and the rest: `inaccuracy` less the four above | the recorded total less the known parts |
| `recoilMagnitude`, `recoilAngleVariance` | the weapon's recoil kick and how far its direction varies | the game's files |

The measured kick is the aim punch (`punchPitch`, `punchYaw`, every tick in the view rows); no recoil sum is worked
out. Movement is not worked out either: the game's speed curve is not in its files, and the published curve of the
older game was about a third off on running shots. The game's values are read from the user's own install each time
and stay in their converted files; this tool keeps no table of them. Without an install only `inaccuracy` and
`recoilIndex` are written, and `selfCheck.sizes.source` in the match document says why (`parts` false).

Checked on one local demo (2,828 shots) against the server's own value, the states taken from the view rows: first
shots standing still and crouched still matched to a median of 0 % (p90 12 % and 1 %), scoped shots 0.9 % (p90 23 %),
shots in a burst 1.8 % (p90 21 %). In the air (15 shots) the jump value covers about half; the rest of it depends on
how fast the player climbed or fell and stays in `inaccRest`. The states on the table are sampled 8 times a second,
so a crouch begun just before a shot can land in `inaccRest` (on that demo 5 % of the shots had a rest below zero).

## Walls

With the map's level (the one `map` writes), the line from the eye to the target's chest is traced through the
map's collision mesh. A bullet passes walls up to about 0.8 m of solid; what is thicker stops it. Wood counts for a
third (the level's wooden boxes and panels are often hollow, measured as if solid). Never cover: what a bullet
passes (fences, grates, railings, foliage) and what breaks or opens (glass, vents). Doors and movable props are not
in the level. A target counts as behind cover only when its head, hips and shoulders are hidden too, not only the
chest; such a shot has no hit chance (`hitsExpected` 0).

## Near misses

Each bullet whose own line passed an enemy's body by up to 2 m, without hurting them, gives a `nearmiss` row for
that enemy (3DHeat's near-miss rows; the viewer calls up to 0.5 m near by default). One bullet can pass several
enemies: its target (`missRole` `target`) and bystanders (`bystander`). Team-mates' bullets and hits never count.

| Column | Meaning |
|---|---|
| `player`, `x`, `y`, `z` | the enemy missed, where they stood (0.06 s before the shot, as the server saw them) |
| `other`, `fromX`, `fromY`, `fromZ`, `weapon` | the shooter, the eye the shot left from, the gun |
| `missKind` | `beside`, `over` (above the head), `under` (below the feet), `cover` (the map stopped the bullet first; `impact*` where the first wall began) |
| `missDistance` | metres between the bullet's line and the body's surface |
| `missRight`, `missUp`, `missFwd` | where it came closest, metres from the chest's middle in the enemy's own frame |
| `closeX`, `closeY`, `closeZ` | that point on the bullet's line |
| `burst` | one shooter's bullets at one enemy with gaps under 1 s: one situation |
| `missNear` | `missDistance` / 0.5 m |
| `missCalc` | 0: the bullet's line is the game's own (the shot's seed) |

Positions come every 8 ticks and are blended between, with the lag rewind: distances under about 0.1 m cannot be
told (`selfCheck.aim.nearAccuracy`).

## How exact it is

First measured on 12 local demos (12,028 shots with a target, 2,794 hits), before walls were checked:

- The bullet's own line met the victim's body on 82 % of the hits (71 % without the 0.06 s rewind). The rest pass
  within a few centimetres: the capsules are not the game's hitboxes, and positions between samples are blended.
- The chance of a hit is the share of the weapon's spread (256 fixed draws of the game's own distribution) that
  meets the body, p, taken as p (1 - c p) (then c = 0.169; now 0.146, below): a bullet whose line meets the body still misses now and then (a
  wall, another player, the shape). Fitted on one half of the demos, it predicted the other half's hits within
  5 % (1,566 against 1,497; 1,228 against 1,275), Brier skill 0.47 and 0.44 over the base rate.
- Of the misses, 7,637 were the aim, 734 the spread (aim on the body), and 863 had the bullet's line on the body
  with no hit (before walls were checked).
- With walls checked, on 42 local demos (71,094 shots with a target, 19,267 hits), each player on the side of the
  round played: the hit chance's ceiling refitted to p (1 - 0.146 p); fitted on one half, it predicted the
  other's hits within 6 % (10,282 against 9,893; 8,985 against 8,539), Brier skill 0.45. 9,421 shots were at
  targets behind cover, and only 62 of them hit (0.3 % of all hits: a door open, a wall thinner than the level
  shows). Misses: aim 32,880, cover 9,104, the bullet on the body with no hit 5,006, spread 4,582, stopped by a
  wall 255.
