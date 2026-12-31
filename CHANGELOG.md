# Changelog


## 1.16.0

- **Each shot says how wide its spread was, and why.** The inaccuracy the server drew the bullet with is on every shot.
  With CS2 installed, it is split by the weapon's own values into standing or crouched, the scope, being in the air,
  the shots before it in the burst, and the rest (movement). Without an install only the total is written.

### Details

- New columns on `shot` rows: `inaccuracy` and `recoilIndex` (from the shot's own account), and with an install
  `inaccBase`, `inaccScope`, `inaccAir` (the game's files), `inaccFire` (worked out from the files: each shot adds the
  fire value, which falls to a tenth in the recovery time), `inaccRest` (the recorded total less those: movement and
  the rest), `recoilMagnitude`, `recoilAngleVariance` (the game's files). `heat3d_cs2/sizes.py`; docs/aim.md.
- The weapon values are read from the user's install while converting (`scripts/weapons.vdata` through
  Source2Viewer, item numbers from `items_game.txt`); the tool keeps no table of them. `demos` takes `--game` and
  `--source2viewer`. `selfCheck.sizes` names the source, or why there are no parts.
- Movement is not worked out: the game's speed curve is not in its files. Checked against the server's own value on a
  local demo: base, scope and burst within a median of 2 %.

## 1.15.0

- **Matches convert much faster.** A full match needs less than half of the computing time it needed before.
- **Long matches that ran out of memory convert now.** A match of 47 rounds, a 1 GB demo, fits into 4 GB.
- **A match that cannot be read says why.**
- **Recoil and mouse movement are right again in matches from the last weeks.** The game stores both in a new way since
  an update in late 2026. Convert those matches again to get them; older matches stay as they are.
- **A demo from a newer game than the tool knows is refused.** It says so and writes nothing, instead of a match with
  wrong mouse movement.

### Details

- The properties (`<match>.props.parquet`) are read a minute at a time: the demo is cut at its full packets, where the
  game writes everything anew, and each piece is a small demo of its own (`heat3d_cs2/pieces.py`). Before, every parser
  call went through the whole file, 150 to 400 times on a long match.
- The values are now those of a demo read from its start to its end in one go. Until 1.14.0 the parser started
  anew at each full packet for most properties, and about 0.02 % of the rows were wrong: once a minute, the values of
  dead players' pawns were told empty and then told again, and properties that stand for a whole list (a player's
  figures per round, reserve ammunition, what was bought) jumped to another entry of the list.
  Tables, match documents, view rows and the other sidecars are byte for byte the same, but for demos recorded since
  the game's update of late 2026 (next two points).
- The view rows are read three times as many ticks at a time (`TICK_WINDOW`), the game rules' and the teams' properties
  in one call: fewer passes over the demo. The first tick of each of these pieces had no velocity (`vx`, `vy`, `vz`
  empty for every player, once in about five minutes); now it has.
- The aim punch (`punchPitch`, `punchYaw` in the table and the view rows) is read from its new place
  (`CCSPlayer_AimPunchServices.m_predictableBaseAngle`) where a demo no longer has the old one; it was empty there. The
  same spray has the same angles in both. The flinch from being hit, once part of it, is a property of its own there
  (`m_unpredictableBaseAngle`, in the properties).
- demoparser2 0.42.2 is needed: the newest demos store a player's command as the difference to the one before, and
  0.42.0 took a missing value for the last one it had seen. `cmdOff`, `mouseX` and `mouseY` of the view rows and the
  `usercmd_*` properties were wrong in 12 to 21 % of the rows read.
- Before a demo is converted, the players' commands are compared with the views the server gave them. Where they are off
  for more than half of the players, the parser is older than the demo and the demo is refused (`refuse_newer`). One
  player with fake angles does not count as that.
- Compared on five full matches (17 to 49 rounds, 7 to 29 million rows each) with a reading in one go: at least 99.96 %
  of the rows are the same. The others are ids that are now exact where a float had rounded them, a grenade's reserve
  ammunition and simulation time at the minute marks, and what is told about the bodies of people who left before the
  match: those rows are not written any more.
- A match is built in half the memory: the wide table exists once instead of up to four times, each text is held
  once, and the parser's largest table (every grenade in every hand, every tick) is cut to the thrown ones at once.
- A demo without full packets, or with one the parser does not read by itself, is read whole as before.
- `HEAT3D_CS2_BUDGET_MB` is still what one parser call may hold; raising it no longer makes a long match much faster.
- A failure whose exception cannot be handed from one process to another (the demo parser's own) was told as
  "Can't pickle ..."; now its own reason is shown.


## 1.14.0

- **See why a shot missed.** For every bullet: where it was aimed, where the spread sent it, and whether the aim,
  the spread or a wall was the reason. Convert older matches again to get it.
- **See the shots that narrowly missed you.** How far they passed, on which side, and who fired them.
- **Maps stay smooth from far away and exact close up.** Extract a map again to get this; maps you have keep
  working.
- **Every conversion tells you whether it is complete.** It looks for missing players, impossible positions, missing
  kills and a missing end, and says what is not right.
- **Converted matches show up in the Library by themselves.** A folder you chose yourself stays as it is, and
  matches converted before stay where they are.
- **Coming from 1.13.0 or older:** updating inside the old program does not work on Windows. Close it, click the
  file that ends in `windows-x64.zip` under **Assets** on this page, unpack it into a new folder and start it from
  there. Your settings stay. You do this only once: after that, updates install themselves. If you use the 3DHeat
  app, it updates its tools for you.

### Details

- Every conversion checks itself: are all people of the replay there, inside the map, moving at a plausible speed,
  for the whole length, with their kills and the winner? The answer, `good` or `incomplete` with the reason, is in the
  table's footer (`heat3d_check`), in the match document (`selfCheck.check`) and on one `HEAT3D_CHECK` line per file
  (https://github.com/Holdi601/3DHeat/blob/main/docs/converters.md#the-verdict).
- A match won in overtime names its winner also where the demo ends without the match win panel.
- Detail steps for maps: after a map is written its drawn structures are cut into cells, each a placed kind whose
  finest shape is the map exactly as before and whose coarser shapes (about 1/4, 1/16, 1/64 of the triangles) are
  drawn with distance (3DHeat-GameFiles 1.7.0 `lod-steps`, now a dependency). 3DHeat's Level detail has real
  steps: Full is the map as before, triangle for triangle. `map --no-lod-steps` keeps one mesh. The collision
  scene (wallbang, movement map) is unchanged. Maps written before keep working (not
  outdated); `python -m heat3d_gamefiles lod-steps <map.glb>` gives them steps.

- Aim and spread: every bullet gets a `salvo` row with where it was aimed, where the weapon's spread really sent
  it (the shot's own seed), its target, its chance to hit with that aim and spread, and whether a miss was the aim
  or the spread (`reason`); each `shot` row gets the bullet's place in the spread (`volley`, `aimH`, `aimV`).
  Lag compensation and the hit chance are fitted on 12 demos and checked on halves the fit had not seen
  (docs/aim.md). The viewer's Aim & shells window shows them.
- Walls in Aim and spread: with the map's level, a miss at a target behind more of the map than a bullet passes is
  `cover` (no aim could hit; hit chance 0), and a bullet whose line met the body through such a wall is `wall`.
  Glass, vents, fences and grates are never cover; doors are not in the level (`cover`, `coverAt`,
  `coverThickness`).
- Near misses: a `nearmiss` row for each enemy a bullet's own line passed by up to 2 m without hurting them: where
  they stood, how far it passed and on which side in their own frame (`missRight`, `missUp`, `missFwd`), beside /
  over / under / stopped by cover, target or bystander, the shooter and gun, and bursts (docs/aim.md#near-misses).
- A shot's target and its near misses go by the sides of the round played, before and after half-time and in
  overtime.
- An extract that writes an empty or broken .glb (or any other empty file) is no longer recorded as
  installed: the map fails with "<file>: empty or broken glTF, not installed", and the status shows such a
  file already in the levels folder as `changed`, so the program offers to extract it again.
- A check for new maps reads a game's item lists and hashes its big archives again only when the game or the tool changed,
  and no longer holds the PC up while it runs.
- Converted matches go to the 3DHeat library's own folder for the game by default, so they show up in the Library by
  themselves. Matches converted before stay where they are.

## 1.13.0

- Every match is named by what it is: `<Map>/<Map>_<Mode>_<Type>[_<Event>-<Year>][_<TeamA>-vs-<TeamB>]_[<date>-]<id>`, for example
  `Mirage/Mirage_Competitive_Premier_match730-0037.3dheat`. Sorted by name, the matches that belong together
  stand together, so a group is picked and loaded in one go. `_` stands only between the fields; what a file does not say is
  `unknown-mode` or `unknown-type`, never a guess; event and teams are there only when the file names them. A match
  converted before keeps its old name and is still known, so it is not converted twice; `--force` writes it again under
  the new name.
- `convert` says so when it skips a demo and the file already there has other teams, so no match is left out unseen.

## 1.12.0

- `models`: each agent gets a `rig` in `model-pack.json`: the joint centres (pelvis, spine, neck, head, hips, knees,
  ankles, shoulders, elbows, wrists) of its skeleton, in the pack's figure frame and stood on the feet like the mesh,
  with the game's bone each comes from. The agents are written in their bind pose (arms held out), and the rig says
  so (`pose`: `apose` or `tpose`, by the arms), so the viewer can lower the arms and bend the figure at its own
  joints. Every agent is written again (the units' source changes).

## 1.11.0

- `demos`: every player's agent (player model) as the `agent` column: the pawn's model id (the game's hash of the
  model's name) turned back into the model's file name (`ctm_sas`, `tm_phoenix_varianta`), the key the CS2 model
  pack files the agent under, so 3DHeat draws each player as the agent they wore. Names come from the install's
  agent models where it is found, else from the factions' name patterns; an unknown model stays empty. Events
  take the agent of the player's last sample. `agentItem` is the loadout's agent item (5036/5037: the defaults,
  which wear the map's own agent).

## 1.10.4

- `demos`: 2026 pro demos convert in well under half the time again. The parser panics on a few properties of the
  2026 game builds; when it did so on the first quick look at the demo, 1.10.3 counted every property as heavy and
  read six at a time, about 1,150 full passes over a long demo (two hours and more on 1.5 CPUs). The quick look is
  now split until the failing properties are alone, the others keep their real weight, and the failing ones are
  read in a batch of their own in every window, so they no longer make big batches fail and split. The table and
  sidecars are the same as before.
- `demos`: `HEAT3D_CS2_BUDGET_MB` sets what one parser call may hold (default 600, as before). The grenades of a
  long match need one pass over the demo per property at 600 MB (~240 passes, half a match's time); with more
  memory per job (3000: ~5.5 GB at the peak) about ten.

## 1.10.3

- `demos`: long 2026 pro demos convert within 4 GB of memory again (they needed almost 8 GB, and a converter in a
  4 GB container was ended by the system). The grenades' properties (every grenade's every tick, millions of rows)
  are read as few at a time as their type needs (lists and text alone), each parser call's table is let go before
  the next one is read, and the view rows are read a window of ticks at a time. The parser's panics on some
  properties stay contained as in 1.10.1.
- `demos` and `view`: a match whose worker process dies (out of memory) is reported as failed and the other
  matches go on; before, it broke the pool and took every match still queued with it.
- `map` and `models`: a noisy normal or metal/roughness map no longer fails the whole map ("Suspension not allowed
  here", OSError "broken data stream when writing image file" on Ancient, Cache, Debris, Overpass, Poseidon, Train).

## 1.10.2

- `movemap`: ladders, from the map's ladder collision (link kind 8: the floor at a ladder's foot to the floor at its
  top and back, at 200 units a second plus 0.3 s on and off). Multi-floor maps were missing every ladder way.
- `movemap`: place-to-place times count each sample in the place of its square. The game names a player's place only
  once they move onto another part of the map, so just after the round's start a player at the spawn was still named
  where the last round ended, and every place "reached" the spawn in a tenth of a second.

## 1.10.1

- `demos`: a panic inside the demo parser on newer demos (some properties of the 2026 game builds) no longer ends
  the whole match. The properties it cannot read are listed as unread and the rest of the match is written, as for
  any other property the parser does not know. The `view` sidecar is written without them too (aim punch read as 0
  when the parser could not read it).

## 1.10.0

- `movemap`: how fast players get anywhere on a map, as `<map>.movemap.bin` beside its level, for 3DHeat's
  tactics board (Fastest way). The walkable graph from the map's physics with its player clips (steps, crouching,
  jumps, crouch-jumps, drops by CS2's movement numbers), plus the moves players were seen to make that the mesh does
  not show (gaps jumped, climbs; boosts never), trimmed to what the spawns reach; and from the demo tables
  (`--demos`, `--source pro|public`) the fastest and median first arrival per square, side and class of gun with n,
  and per pair of call-out places. `--check` compares the map's times with the demos'. See docs/movement-maps.md.

## 1.9.0

- `map` and `models`: surface maps, so walls, floors, agents and weapons catch the light as in the game. Where a
  material has them, its normal map (glTF `normalTexture`, tangent space, green up - Source2Viewer's decoding,
  checked on the game's maps, needs no flip) and a metal/roughness map (`metallicRoughnessTexture`: green the
  roughness - kept by the game in the normal map's alpha, on weapons in the red of `g_tMetalness` - blue the metal
  from the green of `g_tMetalness`, red the ambient occlusion `g_tAmbientOcclusion`, then also `occlusionTexture`).
  What is the same over the whole surface is written as `roughnessFactor` / `metallicFactor` instead of an image
  (also the material's own `g_flMetalness`); flat normal maps are left out. Maps: up to 256 px per image (cs_office
  +2 MB, about +3 %). Models: up to 512 px on the finest level only; the coarser levels carry the constants.
  JPEG quality 90 without chroma subsampling (which would mix the channels and bend the slopes).
- `map`: a second painted layer's normal/roughness map and tint masks, which Source2Viewer's glTF export leaves
  out, are read straight from the game's packages. The level format (`extras.heat3dLevelFormat`) is 3; maps and
  models written by an older version show as outdated in the app (`output_version` 1.9.0).
- `models` (and the app's model pack extract) writes units of an older version again: the release executables
  recorded every unit's source as `heat3d-cs2 ?` (no VERSION file beside them), so all units stayed "unchanged"
  without `--force`. The version is now the package's own.

## 1.8.0

- `map`: the map as the game draws it, in its textures - the world's render meshes (walls, floors, props, foliage),
  each material's base colour texture (its `g_tColor`, times its tint `g_vColorTint`, through its tint mask),
  shrunk to 512 px, JPEG (PNG where alpha is cut out) and stored once however many materials use it. Fences,
  grates and foliage are alpha-tested (glTF `MASK` at the material's cut-off), glass `BLEND`; decals lie a little
  off their surface; two painted layers (a street under drifted sand) put each triangle in the layer that wins it.
  Every primitive carries the material's colour as `COLOR_0` (sRGB). Tool brushes, the sky and effects are left
  out. A map with more than 5 million triangles has its biggest props thinned (foliage by whole cards). The
  collision mesh is kept as before in a second glTF scene named `collision`, which the wallbang trace reads; the
  viewer draws the first. `--collision-only` writes the collision mesh alone, as before.
- The levels are bigger: de_dust2 about 220 MB (before 35 MB), cs_office about 60 MB. Maps written by an older
  version show as outdated in the app (`output_version` 1.8.0).
- `models`: every agent and weapon in its materials: one primitive per material with its base colour texture (up
  to 1024 px), the same image on all three levels of detail, and the material's colour as `COLOR_0`; a simplified
  level takes each triangle's material and texture position from the nearest triangle of the full one.
- Source2Viewer is run with `--gltf_export_materials` (and `--game`, for the shared materials); Pillow is a new
  dependency.

## 1.7.0

- `models`: the agents and weapons as the game draws them. The full level of detail is the model's finest level
  whole - no longer simplified to 8,000 (agents) or 3,000 (weapons) triangles: an agent now has its 16,000 to
  30,000 triangles, a rifle about 26,000.
- What is drawn is read from the model's default mesh groups (`m_nDefaultMeshGroupMask`, through Source2Viewer's
  `-b DATA,CTRL`): an agent's third-person body and gloves (not the first-person arms, nor the defuse kit it shows
  only while carrying one), a gun's `body_hd` - before, the guns were drawn from their older `body_legacy` build.
- The coarse and far levels are the model's own coarser levels (`m_refLODGroupMasks`) where it has them; the agents
  and weapons have none, so they are simplified from the full level, gently first (an agent to about 4,000 and
  1,000 triangles, a weapon to about 4,000 and 2,000; the far level not under 600 triangles where the level before
  has more, never more than the level before).
- A part over 65,000 vertices is split into `hull`, `hull.2`, ... instead of simplified until it fits; each level's
  node carries `sourceLod` and `simplified`, the index `lodSources` and `simplified`.
- The pack is bigger: about 0.45 to 0.6 MB per agent and up to 0.5 MB per weapon (before 0.3 and 0.06 MB). Run
  `models` again to rewrite a pack made by an older version (it does so by itself: the version is part of each
  unit's source).

## 1.6.0

- Every row says which side of the map its team plays (`mapSide` 1 / 2, `mapSideFrom`), per round as the teams
  change ends: the same team assignment in Excel, Python or 3DHeat.
- `mapSide` is found round by round by the shared [map side rule](https://github.com/Holdi601/3DHeat/blob/main/docs/map-side.md)
  from where the CT and the T players first stand (their first `position` row; grenades and other events do not
  count). The CT end of a map does not move, so `CT` keeps one `mapSide` over a whole match, and over every match
  of a map, while a team (`team`) changes it with its side at half time and in overtime. Grenades in flight, which
  carry no side, get the side their team plays that round. The `side` and `team` columns are unchanged.
- The match document's `selfCheck.mapSide`: the rows per side and, per round, which side and team play side 1.
- Checked on 165 matches (3,565 rounds, regulation and overtime): every round has one side on each end and, but
  for one player who stood on the other side through a long pause, one team on each; CT kept one `mapSide` in every round of every match, and the same one in every match of a map.
- Matches converted by 1.5 stay current (`currentFrom` in `plugin.json`): 3DHeat works their map sides out
  itself; converting them again adds the columns.

## 1.5.1

- The source of the release matches its programs: 1.5.0's tag was made before `plugin.json` and the
  shared app's sync went in, though its archives carry both. Nothing else changed.
- Matches converted by 1.5.0 stay current (`currentFrom` in `plugin.json`): 3DHeat does not convert them
  again.

## 1.5.0

- A new sidecar, `<match>.view.parquet` (role `view`), for the viewer's "Suspicious play" check: every tick (64 a
  second) of every living player in a round - position, the view, how far the view the player's own command asked
  for was from the one the server gave (`cmdOff`), the mouse movement the command carried, the recoil's aim punch,
  crouch, speed, flash, zoom, the gun in hand - and which enemies were in clear line of sight (`sees`; `smoked` for
  those behind a smoke only), checked through the map's level with five points on each enemy, sixteen times a
  second and at every tick where it changes. Without the map's level the line-of-sight columns stay empty.
- `view <demos> -o <folder>`: writes only that sidecar beside matches written by an earlier version (no new
  table, no new container), so older conversions need not be redone whole.
- New content is noticed, not only new maps: the catalogue and the model pack are content entries of the
  install (`status --json` lists them with their state), and the weapons (guns, knives, grenades, kit, the
  Zeus) and agents the install holds are compared with the catalogue's, so a game update that brings one says
  so. The check reads `items_game.txt` straight from the package, without Source2Viewer.
- The maps are the game's own: every map in a mode's map group (`gamemodes.txt`), with its English name in the
  note, so a mode's map without a known prefix (Rush's `rush_001`, "Complex") is found; the lobby's map vote,
  the training course, the vanity and preview scenes stay out.
- The catalogue lists every `weapon_*` and `item_*` of `items_game.txt` once (the arms race's golden knife
  `weapon_knifegg` was missing), and no longer the `default` template of `weapons.vdata`.
- `catalog --out <folder>` links the models of the pack beside it (`<folder>/../model-packs/cs2`), as the
  default folder did.
- `check-new [--json] [--auto-extract]`: the unattended check (skipped while the game runs or updates, at low
  priority, no window) writes `<levels>/.heat3d-status/<tool>.json`; `--auto-extract` takes only what is new
  and replaces nothing. `extract --content` and `extract content:<id>` extract the catalogue or the model pack.
- The Source2Viewer check names the version found and says when it is older than 21.1, which the maps the
  game rebuilt since November 2026 (`de_cbble`) need.
- Maps extracted before the extract record (`.heat3d-extract.json`) existed are no longer all called
  outdated: when every output is newer than the game files it was made from it counts as current
  (`"untracked": true` in `status --json`, not recorded), otherwise outdated. A game file rewritten
  within the same second as its record is compared by its content.
- `plugin.json`: the manifest 3DHeat's Games page reads to know what this tool does, which games it is
  for and how to call it. The release archive carries it and the tool's icon (`icon-64.png`) beside the
  program.

## 1.4.0

- Wallbangs are now told by the damage the hit dealt: a gun's damage is exact (its base damage, its falloff over the
  distance flown, the part struck, the armour worn, a third from a team-mate), and anything a bullet passes on its way
  costs it damage, so a hit that dealt less than the full damage went through something - a wall, a door, a crate or a
  player, seen in the map or not. Checked against the game's own count on 25,649 kills of 176 demos on 8 maps: 97.3 %
  of the game's wallbangs found (902 of 927; was 60 %) and 96.8 % of the ones found right (was 57 %); per map 100 %
  both on five, 97 % / 100 % and 97 % / 98 % on two, 89 % / 84 % on one (a balcony railing the game counts on about
  one shot in five, with no damage lost, that the map's railing geometry does not tell apart).
- The shot's line is the bullet's own: the game draws each bullet's spread from the shot's seed (`fire_bullets`), and
  the same draw is now made here, so the point struck (`hitLocalX`..) and the trace follow where the bullet went, not
  only where it was aimed.
- Railings are the one thing bullets pass at no cost that the game still counts as passed: a shot whose line crosses
  one (surface `metalrailing`) is a wallbang with the railing as its wall. The map's surfaces that Source2Viewer names
  only by a hash (`vrf_unknown_key_...`) get their game names back, in `map` and when an older level is read.
- `wallCount`, `wallThickness` and `wallSurfaces` say what the trace saw on the line; where the damage shows the
  bullet went through something the map does not have (a door, a prop, a player), they stay empty.

## 1.3.0

- Wallbangs on every hit, not only kills: each `hurt` row says whether the shot went through a wall (`wallbang`),
  how many (`wallCount`), how thick in all (`wallThickness`, m), which surfaces (`wallSurfaces`) and the fences and
  grates it crossed (`wallGrates`), traced through the map's level from `map`.
- The trace: the shot's own line (the game's `fire_bullets`: where it left and its direction) as far as the point
  struck, through the map's collision mesh in a 2 m grid. Fences, grates and foliage that bullets pass are no wall,
  nor is a wall's edge grazed (under 1 cm); a line through more than 80 cm of solid, or solid metal, cannot be the
  bullet's and stays empty. Doors, other moving parts and players are not in the mesh, so a shot through one is
  not seen.
- Checked against the game's own count on 25,372 kills of 176 demos on 8 maps: they agree on 97.0 % (both yes 530,
  both no 24,086; traced only 399, game only 357; 1.1 % of the kills left empty as above). On hits that did not
  kill, 80 % of the traced wallbangs dealt clearly less damage than the weapon deals at that range (a wall's
  damage drop), against 6 % of the clear shots.
- `demos --levels <folder>`: where the maps' `.glb` are (default `HEAT3D_LEVELS`, else the 3DHeat levels folder).
  Without the match's map there, the new columns stay empty and nothing else changes.
- `map`: what bullets pass (the map's `passbullets` groups) is kept as its own parts, `ground|structure:passbullets:<surface>`,
  and surfaces are named from the group's own surface property. Export your maps again for the trace to tell
  fences from walls (the window lists maps from before 1.3.0 as exported by an older version); a level from an
  older version is still traced, with its fences as walls.

## 1.2.0

- `hurt` rows say which way the victim looked at the hit (`dirX`, `dirY`, `dirZ`, from the event's own view angles) and
  where the shooter stood and on which side (`attackerX`, `attackerY`, `attackerZ`, `attackerSide`), so a hit's
  distance and its angle against the victim's facing are exact at the hit, not read from the 8-a-second samples.
  Tables converted before keep working; convert again for the new columns.
- Its own icon: the 3DHeat cube with a text badge for its game (letters in 3DHeat's colours), as the
  program, window, taskbar and docs icon.
- A new window: the 3DHeat look in dark and light (follows the system, switchable), the logo and
  icon, sharp at any display scaling. Four steps: find the game (each requirement with its fix),
  choose (maps ticked when there is something to do, filters, search; jobs with their fields
  inline), work (progress, time left, cancel), done (open in 3DHeat, open the output folder, and
  for a failure what went wrong and what to do, copy details, report a problem).
- No console window on Windows: the program is a window program. From a terminal it still prints
  as before; `heat3d-cs2-cli.cmd` beside it waits for it in a terminal and passes its exit code.
- The update offer in the same look: Update now / Later / Skip this version, and "Update
  automatically" from the dialog.
- CI draws every page and dialog of the window (on Linux under a virtual display) and checks the
  Windows build is a window program.
- `heat3d-cs2 convert <replay>... -o <out> [--progress-json]` and `heat3d-cs2 info <replay> --json` (what the
  replay says about its match, read from its header without converting it), the same verbs in every
  3DHeat replay reader; the old command lines work as before.

## 1.1.0

- A standalone program for Windows and Linux (no Python needed), built by CI with a `SHA256SUMS` file. Without
  arguments it opens a window: what is found and what is missing (install, Source2Viewer-CLI, disk space), the
  levels folder, the install's maps as new / changed by a game update / exported by an older version / up to date,
  export of the picked ones one at a time (`cs2/<map>.glb` and its layouts), demo conversion, the catalogue, the
  model pack, and updates.
- Each exported map is recorded in `<levels>/cs2/.heat3d-extract.json` (extractor version, game build, size and
  SHA-256 of its `.vpk`), so maps a game update adds are found and only those exported: `status --json`,
  `extract --new` / `--changed` / `--outdated` / `<map>...`, `--progress-json`.
- Updates ask first (update now / later / skip this version) unless automatic updates were chosen
  (`--auto-update`, the window's checkbox, or `HEAT3D_AUTO_UPDATE=1`).
- The install is also found in Steam libraries on Linux (native, flatpak, Steam Deck) and through the registry on
  Windows. A `pyproject.toml` makes `pip install .` possible.

## 1.0.7

- `models`: the knives, grenades and health shot lie like the guns, long side along x and the business end (blade
  tip, the grenade's top, the needle) forward; a knife's edge faces down. Their world models are drawn in the frame
  of the hand that holds them, and they are held through the fist, so they came out standing up. The armour and the
  defuser kit face forward instead of sideways.

## 1.0.6

- `catalog` and `models` read the installed game's `weapons.vdata` through Source2Viewer 21.1; `--vdata` stays as an
  override for older builds.
- `models`: the AUG, C4 and R8 Revolver, and the knives, grenades and kit (armour, defuser, health shot), whose
  world models only `weapons.vdata` names: 211 models in all. A weapon's world model is read from one of its two
  bodies, not both on top of each other.

## 1.0.5

- `catalog`: every weapon, item and agent of the installed game as `catalog.json` (class, side, numbers; the
  agents' units), for the viewer's names and order.
- `models`: the agents' and weapons' models of the installed game as a local model pack (`model-pack.json` and a
  `.glb` per unit, three levels of detail; the agents' hit groups), drawn by the viewer in place of its figures.

## 1.0.4

- `layouts <map>|all -o <folder>`: a map's bomb sites and buy zones (their outlines and heights), hostage spots
  and rescue zones, and the T and CT spawns, from the map's own entities, as `<map>.layouts.json` beside its
  `.glb`; `competitive`, and `wingman` where the map has its own spawns for it. The viewer draws them on the map.

## 1.0.3

- The table says the outcome on every row, as the viewer's outcome contract has it: `matchWon` (0/1, the row's
  team won the match, where the recording shows the end) and `roundEndReason` (`elimination`, `bomb`, `defuse`,
  `time`, `surrender`, `draw`); the match document names the match's `winner` and how it is known.
- `scoreboard` reads the match document straight from a `.3dheat` container, as well as from a loose
  `.match.json`.
- Documentation: a "Before you start" page for newcomers, a generated command and column reference
  (`tools/gen_docs_reference.py`), the release checklist (`docs/maintaining.md`), and made-up names in
  every example.
- README: a quick start for new users.

## Docs

Where each feature is documented (<https://holdi601.github.io/3DHeat-CS2/>):

| Feature | Page |
|---|---|
| Installing, first run | [Before you start](docs/before-you-start.md), [Installing](docs/installing.md) |
| `demos`: demos into one file a match | [Commands](docs/commands.md#demos---demos-into-tables-and-match-documents) |
| Parts of a match, chains, the clock, rounds | [Building a match](docs/building-matches.md) |
| What is read from a demo | [Reading a demo](docs/reading-demos.md) |
| ADR, KAST, trades, clutches, economy | [Statistics](docs/statistics.md) |
| The table's columns, the player's state, round pay | [The heatmap table](docs/output-table.md) |
| The match document | [The match document](docs/output-match-json.md) |
| `.3dheat` containers, `--loose`, sidecars, completeness | [One file a match](docs/output-container.md) |
| `map`: a map's collision mesh | [Map export](docs/map-export.md), [Commands](docs/commands.md#map---a-maps-geometry-as-glb) |
| `scoreboard` | [Commands](docs/commands.md#scoreboard---a-match-as-text) |
| Loading it in the viewer | [Using it with 3DHeat](docs/using-with-3dheat.md) |
| Every option and column, generated | [Reference](docs/cli-reference.md) |
| Release checks | [Updates](docs/updates.md), [Maintaining](docs/maintaining.md) |
