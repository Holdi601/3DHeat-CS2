---
title: Movement maps
nav_order: 12.5
---

# Movement maps (`movemap`)

`python -m heat3d_cs2 movemap <map> --demos <folder> --source pro` writes
`<map>.movemap.bin` beside the map's level: how fast players get from any
spot of the map to any other. 3DHeat's tactics board reads it for **Fastest
way** (click a spot: the fastest and median times players took, with how many
and whether pro or public, and the least time the map allows). Everything is
made on your computer from your CS2 install and your own demo tables; nothing
is downloaded.

## The walkable graph

From the map's physics (`maps/<map>/world_physics`, exported by Source2Viewer
as for [`map`](map-export.md)), **with the player clips** (the invisible walls
that stop players; grenade-only clips and the sky left out). Without the game
installed, the level's own `collision` scene is used, which has no clips.

1. The triangles are cut into boxes 12 units across and 6 high; a box is solid
   where a triangle passes through it.
2. A **spot** is a box with an upward face (at most 45.6 degrees steep, the
   game's 0.7), room above it for a crouching player (54 units), and nothing
   solid within a player's half width beside it. Spots with less than 72 units
   of room are crouch-only.
3. Neighbouring spots (eight directions) are **linked** by how a player gets
   across: walk (a step up to 18 units), crouch (low room), jump (up to 56),
   crouch-jump (up to 64), drop (down to 210 without harm, 320 with). Jumps
   onto and drops off an edge two columns away are linked too (the floor right
   beside a box is too close to its side to stand on). The numbers are CS2's
   movement: step size 18, jump impulse 301.99 at gravity 800 (57 units
   high), hull 32 x 72 (54 crouched), fall damage from 580 units a second.
4. **Moves players were seen to make** that the mesh alone does not give
   become links: from one sample on the ground to the next on the ground of
   the same player-round, where the rise or fall is more than a step or the
   ground between has no floor, made by at least 3 player-rounds. Up to two
   crouch-jumps high it is a climb (two boxes, a ledge) when it took at least
   0.6 s; anything higher or quicker is a boost off a team-mate and never a
   link.
5. **Ladders** come from the map's ladder collision (the physics group whose
   surface is `ladder`): each ladder (its triangles that share corners) links
   the nearest floor within 40 units beside its foot to the nearest beside its
   top, both ways, where they are more than a jump apart.
6. Only what the spawns (`<map>.layouts.json`) reach is kept.

## What players did

From the demo tables of that map (`demos` output), position rows of the live
round from the round's start (the freeze time's end), alive:

- per square of 48 units and height band of 96, per side (T, CT) and class of
  gun last held (any, rifle, sniper rifle, SMG, pistol, shotgun, machine gun):
  the **fastest** and **median** first arrival, and **n** player-rounds;
- per pair of call-out places (the `place` column), the fastest and median
  time from leaving one to entering one of the next six places visited (within
  40 s), and n - a sample counts in the place of its square (the game names
  a player's place only once they move onto another part of the map, so just
  after the round's start the name is still last round's);
- the call-out place of each square (the one most samples there name).

A jump of more than 200 units between two samples (a respawn) starts a new
run. Which demos they are (`--source pro` or `public`) is written into the
file and shown with every time. The viewer shows a fastest time as measured
from 20 player-rounds on, a median from 10; with fewer it shows the map's
estimate and says how many there were.

## Times along the graph

At a run speed v (250 units a second with the knife out, the weapon's own
otherwise): a walk link takes its length / v; crouching its length /
(0.34 v); a jump adds 0.25 s, a crouch-jump 0.35 s, a climb 0.7 s; a ladder adds its
height at 200 units a second (at most v) plus 0.3 s to get on and off; a drop
takes the longer of the run and the fall (sqrt(2 h / 800)) plus 0.1 s (0.3 s
for a hurting one); getting up to speed from standing adds v / (2 x 5.5 v).

## `--check`

For maps already written, prints per map a JSON line: from each side's spawn
to every square at least 20 player-rounds reached, and between places, the
ratio of the demos' fastest to the map's time at the knife speed (p10, median,
p90, and the share under 0.9: players more than 10 % faster than the map,
which means a way is missing). Exit 1 when that share is over 10 % anywhere.

## The file

`<map>.movemap.bin`, version 1: `H3DMOVE\0`, u32 version, u32 header length,
the JSON header (game, level, grid, movement rules, spawns, what the demos
were), u32 length and one zlib stream, little-endian:

| Section | Type | Count |
|---|---|---|
| first spot of each column (columns row by row over x, then z) | u32 | nx x nz + 1 |
| floor height (the level's y) | f32 | spots |
| flags (1: crouch only) | u8 | spots |
| links to the 8 neighbours (+x, +x+z, +z, -x+z, -x, -x-z, -z, +x-z): low 4 bits the floor's place in its column, high 4 bits the kind (1 walk, 2 crouch, 3 jump, 4 crouch-jump, 5 drop, 6 hurting drop) | u8 | spots x 8 |
| links beyond the neighbours: from, to, kind (also 7 climb, 8 ladder) | u32, u32, u8 | `extra` |
| observed squares: square index, height band, place | u32, i16, u8 | `observed.spots` |
| fastest, median (hundredths of a second, 65535 none), n | u16 each | sides x classes x squares, three times |
| place transits: from, to, class, pad, fastest, median, n | u8 x 4, u16 x 3 | `observed.transits` |

A file of a newer version than a reader knows is refused. The made-up level
in `tests/movemap_level.py` is baked into `tests/data/movemap-parity.*` by
`tools/movemap_parity.py`; 3DHeat's viewer keeps a copy and its tests must
compute the same numbers.
