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
second enemy almost as near is named in `alsoNear`. Walls are not checked: an enemy behind one is named like any
other.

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
| `reason` | for a miss: `luck` (the aim was on the body, the spread took the bullet off), `aim` (aim and bullet off), `blocked` (the bullet's line met the body but no hit came); for a hit, `lucky` where only the spread put it on |
| `volley`, `aimH`, `aimV` | on the `shot` row: its number, and the bullet's offset from the aim in units of the spread's radius |
| `fromX`, `fromY`, `fromZ` | the eye the shot left from |

An `impact` row marks where the bullet passed the target (`reason` `hit` for a hit). Shotguns are left out: which
pellet struck is not known.

## How exact it is

Measured on 12 local demos (12,028 shots with a target, 2,794 hits):

- The bullet's own line met the victim's body on 82 % of the hits (71 % without the 0.06 s rewind). The rest pass
  within a few centimetres: the capsules are not the game's hitboxes, and positions between samples are blended.
- The chance of a hit is the share of the weapon's spread (256 fixed draws of the game's own distribution) that
  meets the body, p, taken as p (1 - 0.169 p): a bullet whose line meets the body still misses now and then (a
  wall, another player, the shape). Fitted on one half of the demos, it predicted the other half's hits within
  5 % (1,566 against 1,497; 1,228 against 1,275), Brier skill 0.47 and 0.44 over the base rate.
- Of the misses, 7,637 were the aim, 734 the spread (aim on the body), and 863 had the bullet's line on the body
  with no hit: walls are not checked, so these include shots at enemies behind cover.
