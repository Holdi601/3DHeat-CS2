---
title: Map export
nav_order: 11
---

# Map export (`map`)

`python -m heat3d_cs2 map <map> -o <file.glb>` writes a CS2 map as a level
in the frame and units the [heatmap tables](output-table.md) are drawn in:
since 1.8.0 the world **as the game draws it, in its textures** (the glTF's
first scene, which the viewer draws), and the world's **collision mesh** in a
second scene named `collision` (what the wallbang trace reads).
`--collision-only` writes the collision mesh alone, as before 1.8.0.

## The textured world (since 1.8.0)

Source2Viewer exports `maps/<map>/world.vwrld_c` with `--gltf_export_materials`
and `--game <CS2>\game\csgo\gameinfo.gi` (the shared materials are in the
game's `pak01`): the render meshes, every texture as a PNG, and each material's
own parameters in the glTF material's `extras.vmat`. From those
([`heat3d_cs2/s2tex.py`](https://github.com/Holdi601/3DHeat-CS2/blob/main/heat3d_cs2/s2tex.py)):

- **Base colour**: the material's colour texture (`g_tColor`, else `g_tColor1`,
  `g_tColorA`, `g_tLayer1Color`) times its tint `g_vColorTint` (through
  `g_tTintMask` where the material has `F_TINT_MASK`), shrunk to at most
  512 px, JPEG quality 85 - PNG where alpha is cut out - and stored once.
- **Alpha**: `F_ALPHA_TEST` with alpha in the texture is glTF `MASK` at
  `g_flAlphaTestReference`; translucent materials with alpha `MASK` at one
  half; glass `BLEND` (`extras.kind: "glass"`). Decals (`F_OVERLAY`,
  static overlays) are `MASK`, lifted 1/2 unit off their surface; decals
  the map tints per placement are left out.
- **Painted layers** (`F_LAYERS`, a second colour `g_tLayer2Color` blended by
  vertex paint): each triangle in the layer that wins at its corners, each
  layer its own texture; the blend itself in the vertex colour.
- **Left out**: tool brushes (`materials/tools/`), the sky, effects
  (`csgo_effects`), the black void.
- Every primitive carries `COLOR_0` (sRGB, unsigned bytes): the material's
  average colour, times the colour painted per vertex - what a far or
  untextured draw shows.
- Parts are `ground:<material>` / `structure:<material>` by the triangle's
  normal, as for the collision mesh; water `water:<material>`; cut-out
  materials are always structure.
- Over 5 million triangles, the biggest props (more than 20,000 triangles,
  not painted terrain) lose the same share: foliage whole cards at a time,
  solid props by quadric simplification with their texture positions taken
  from the nearest original triangle.
- **Surface maps** (since 1.9.0): the normal map (`g_tNormal`,
  `g_tLayer1NormalRoughness`, the second layer's `g_tLayer2NormalRoughness`)
  as glTF `normalTexture` (tangent space; Source2Viewer decodes it with green
  pointing to the image's top, glTF's convention, so it is kept as it is),
  and a `metallicRoughnessTexture` with the roughness in green (CS2 keeps it in
  the normal map's alpha; weapons in the red of `g_tMetalness`), the metal in
  blue (the green of `g_tMetalness`) and the ambient occlusion in red
  (`g_tAmbientOcclusion`; then `occlusionTexture` is the same image). Both at
  most 256 px, JPEG quality 90 without chroma subsampling. A flat normal map
  is left out; what does not vary is written as `roughnessFactor` /
  `metallicFactor` (also `g_flMetalness`) instead of an image. Only textured
  parts get the images. Textures the glTF export leaves out (the second
  layer's maps, tint masks) are read straight from the packages.
- The asset's `extras.heat3dLevelFormat` is 3 (2 in 1.8.0, without surface
  maps).

## The collision mesh Code:
[`heat3d_cs2/mapexport.py`](https://github.com/Holdi601/3DHeat-CS2/blob/main/heat3d_cs2/mapexport.py),
[`heat3d_cs2/glb.py`](https://github.com/Holdi601/3DHeat-CS2/blob/main/heat3d_cs2/glb.py).
Options and messages: [Commands](commands.md#map---a-maps-geometry-as-glb).

![map export](assets/img/map-export.svg)

## Why the collision mesh

The collision mesh is what players stand on and hide behind - floors, walls,
stairs, boxes - without the decoration: no props that only look like
something, no textures, far fewer triangles than the render meshes. That is
what a heatmap needs under it: something to read positions against, not a
rendering of the map.

## How it is obtained

1. **Find the map.** A path ending in `.vpk` that exists is used as given.
   Otherwise `<name>.vpk` is looked for in
   `<CS2 folder>\game\csgo\maps\`, where the CS2 folder is `--game`, or
   `steamapps\common\Counter-Strike Global Offensive` in every Steam library
   found (see [Installing](installing.md#where-cs2-is-looked-for)).
2. **Find Source2Viewer's CLI**: `--source2viewer`, then
   `HEAT3D_SOURCE2VIEWER`, then `Source2Viewer-CLI` / `Source2Viewer-CLI.exe`
   on `PATH`.
3. **Export the world's physics.** Source2Viewer is run as

   ```text
   Source2Viewer-CLI -i <map>.vpk -d -f maps/<map>/world_physics.vmdl_c --gltf_export_format glb -o <temporary folder>
   ```

   It decodes Source 2's compiled physics from the map's own archive and
   writes the model (empty: the world has no render mesh of its own) and its
   physics beside it. The largest `.glb` written is the physics. If
   Source2Viewer fails or writes no `.glb`, the command stops and shows the
   last 800 characters of its output and of its errors.
4. **Read it.** Every node of the scene is walked with its transform
   (matrix, or translation-rotation-scale), and every triangle primitive is
   taken, with or without an index buffer, in world positions.
5. **Leave out what is not a wall or a floor.** A node whose name contains
   `clip` - player clips, NPC clips, grenade clips: the invisible walls that
   stop players and grenades - or `sky`, in any case, is dropped.
6. **Name the surface.** The surface is the group's own surface property, as
   Source2Viewer writes it on the node (`SurfaceProperty`); where it has none
   (or `default`), the name in lower case with a leading `physics` or
   `physics_group` (and the underscore after it) removed: `physics_group_concrete`
   is `concrete`, a bare `physics_group` is `world`. A surface Source2Viewer
   gives only as a hash (`vrf_unknown_key_<number>`) gets the game's name
   back (since 1.4.0): the number is the MurmurHash2 of the name, matched
   against the game's surface names (`vrf_unknown_key_2838185980` is
   `metalrailing`). A group bullets pass
   through untouched (its `InteractAs` or its name says `passbullets`:
   chain-link fences, grates, some ladders) is kept, as `passbullets:<surface>`
   (`passbullets:chainlink`), apart from the solid surfaces of the same
   material - drawn like the rest, but no wall to a shot (see
   [The heatmap table](output-table.md), `wallbang`).
7. **Back to the game's frame.** Source2Viewer writes glTF in metres with Y
   up: the game's (Y, Z, X) multiplied by 0.0254. That is undone - each point
   becomes the game's (X, Y, Z) in inches.
8. **Split ground from structure**, triangle by triangle: a face whose normal
   points up by at least 0.7 (its Z component, normalised) - slopes up to
   about 45 degrees, roughly the steepest a CS2 player walks - is **ground**;
   everything else, walls and ceilings included, is **structure**.
9. **Into the viewer's frame.** Every point is written as (X, Z, -Y): Y up,
   the game's Y negated - the frame the viewer draws the tables in, when it
   follows their `heat3d` hints. A rotation, not a mirror.
10. **Write the `.glb`.** If nothing is left (only clip brushes), the command
    stops with an error. Otherwise it prints the file, the map, the triangle
    count, how many are ground and how many bullets pass, and the number of parts.

Nothing here reads anything but the map's own `.vpk`, and nothing of
Source2Viewer is bundled or copied.

## The file

A glTF 2.0 binary (`.glb`), one buffer, written by `heat3d_cs2` (the
`asset.generator`):

| Aspect | What |
|---|---|
| Nodes | one per part, all at the root, no transforms, each with its own mesh of the same name |
| Node names | `ground:<surface>` or `structure:<surface>` (`ground:concrete`, `structure:metal`, `structure:world`), and `ground:passbullets:<surface>`, `structure:passbullets:<surface>` for what bullets pass (since 1.3.0; before, merged into the solid surface), sorted by name |
| Primitives | one per mesh, triangles, `POSITION` (float32, with min/max) and `NORMAL` (float32), `uint32` indices |
| Shading | flat: one vertex per triangle corner, each carrying its triangle's normal |
| Materials, textures, UVs, colours | none |
| Units | game units (**inches**), not metres - unlike what glTF assumes |
| Frame | (X, Z, -Y) of the game: glTF's Y is the game's height, glTF's Z is the game's -Y |

The `ground:` / `structure:` prefix is the convention of all 3DHeat level
exporters: the viewer takes a part named that way at its word instead of
guessing from the geometry, so the floors get the ground shading and the
walls the structure drawing without any classification step.

Because the units are inches, another glTF viewer shows the map about 39
times too large (it reads them as metres); scale by 0.0254 there if it
matters. In 3DHeat it lies exactly under the table, which is in the same
units with scale 1.

## The check that the frame is right

The test `test_players_stand_on_the_exported_floor` (run only when a demo and
Source2Viewer are given, see [Development](development.md#tests)) exports the
map a demo was played on, takes 300 random position samples of the match, and
for each looks straight down for the highest ground triangle at most 4 units
above the player's feet. It requires that at least 98 % of the samples find
ground, and that the median height above it is under 5 units. A mirrored map
fails it: on a map mirrored by the wrong axis, a large share of the players
stand over nothing. The README reports the figures of this check over the
maps of the current competitive pool.

## What it does not do

- No render geometry, textures or decoration - see *why* above.
- Only what is in the map's `world_physics` model is exported. Whether
  moving parts (doors) or breakables are in it has not been checked.
- No simplification: the 3DHeat viewer simplifies on import with its
  **Simplification target** setting.
- Maps not in the installed game (workshop maps elsewhere on disk) work when
  their `.vpk` is passed as a path and holds `maps/<name>/world_physics.vmdl_c`;
  not verified.
