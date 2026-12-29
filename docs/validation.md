# Validation

Run the commands below from the repository root.

Run the portable test suite:

```powershell
python -m unittest discover -s tests -v
```

Run a real extracted level smoke test:

```powershell
python tools\smoke_rfom.py "C:\path\to\level20" --moby 0x03C5
python tools\smoke_r2.py "C:\path\to\level_cached.psarc"
python tools\smoke_r3.py "C:\path\to\level_cached.psarc"
```

`test_collision.py` validates the shared level-collision contract, including
triangle bounds, face metadata lengths, prototype references, affine
transforms, and malformed metadata. `test_level_collision_r23.py` builds
bounded synthetic `0x2900` resources for world terrain, shared Tie
prototypes, triangle surfaces, boxes, spheres, capsules, and cylinders. It
also covers malformed table relationships, AABBs, transforms, face indices,
degenerate/duplicate faces, and all-degenerate no-op prototypes.
`test_level_collision_tod.py` independently builds the raw TOD header,
`0x80`-byte records, marker-1 triangle prototypes, yard-scaled transforms,
surface words, malformed ranges, and no-op prototypes so the older format is
not tested through R2/R3 assumptions.
`test_level_collision_rfom.py` covers RFoM's separate marker-1 AoS vertex
profile, world/Tie/collision-only placed families, packed source/component
indices, header scales, extraction configuration, malformed records, and
no-op handling.

`test_blender_optional_geometry.py` imports two collision instances that
share one prototype, verifies source-group Collections and face-domain
surface/material attributes, then saves and reopens the `.blend` to confirm
mesh sharing and metadata persistence.

Set `R2_LEVEL_SOURCE` or `R3_LEVEL_SOURCE` to run the corresponding
environment-gated retail collision regression:

```powershell
$env:R2_LEVEL_SOURCE = "C:\path\to\r2\level_cached.psarc"
python -m unittest `
  tests.test_real_r2.RealResistance2Tests.test_decodes_level_collision -v

$env:R3_LEVEL_SOURCE = "C:\path\to\r3\level_cached.psarc"
python -m unittest `
  tests.test_real_r3.RealResistance3Tests.test_decodes_level_collision -v

$env:TOD_LEVEL_SOURCE = "C:\path\to\tod\level_cached.psarc"
python -m unittest `
  tests.test_real_tod.RealRatchetTodTests.test_decodes_representative_metropolis_chains -v
```

The current local retail corpus covers 58 regional files from representative
R2 and R3 archives: 704,226 source records, including 663,776 Tie records and
40,450 world-terrain records. It contains 86,393 quantized triangle
prototypes and 1,729 primitive prototypes. After explicitly removing source
no-op geometry, 682,256 instances and 87,331 shared meshes validate through
the game-neutral scene contract.

Run a collision-only Blender import, save, reopen, and revalidate shared mesh
and face-attribute persistence with:

```powershell
& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_level_collision.py -- r2 `
  "C:\path\to\r2\level_cached.psarc" `
  --resource-suffix "/default/collision.dat" `
  --output "E:\Tests\InsomniacAssetIO\collision_review\r2_chicxulub_default_collision.blend"

& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_level_collision.py -- r3 `
  "C:\path\to\r3\level_cached.psarc" `
  --resource-suffix "/a_start/collision.dat" `
  --output "E:\Tests\InsomniacAssetIO\collision_review\r3_mine_a_start_collision.blend"
```

The retained R2 review file contains 2,201 instances using 558 shared meshes
with 107,759 faces: 131 Terrain objects and 2,070 Static Props. The R3 review
contains 7,261 instances using 550 shared meshes with 19,361 faces: 63 Terrain
objects and 7,198 Static Props. Both were reopened in Blender 5.2 with exact
object, shared-mesh, metadata, and face-domain surface-attribute counts.

Run the equivalent TOD collision-only review against the raw non-IGHW
resource with:

```powershell
& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_level_collision.py -- tod `
  "C:\path\to\tod\level_cached.psarc" `
  --output "E:\Tests\InsomniacAssetIO\collision_review\tod_kerchu_city_collision.blend"
```

The retained Kerchu City review file reopens with exactly 9,704 collision
instances, 1,054 shared meshes, and 92,103 faces: 688 Terrain objects and
9,016 Static Props. It retains non-rendering solid viewport settings with
wire overlays, metadata, and face-domain surface attributes. The Metropolis
real-data regression validates 15,150 instances, 1,565 meshes, 93,733
vertices, and 129,382 retained faces.

The RFoM smoke test reports resource counts and decodes one Moby, skeleton,
animset, diffuse texture, Tie, zone, shrub and foliage placement counts,
all seven gameplay groups, and the complete level-collision scene without
writing game data to the repository.

The portable `test_foliage.py` fixture separately exercises the R2 and R3
`0xA000` card buffers, their distinct `0xA200` descriptors, and their
distinct `0x7440` placement records. It uses nonzero packed normal and
runtime words, verifies the repeated center/offset/normal arrays, and rejects
a non-unit packed normal. A real R2 source with foliage can be checked by
setting `R2_LEVEL_SOURCE`; Scotia Co-op contains three foliage assets and 200
placements. The portable `test_shrubs.py` fixture exercises
the shared R2/R3 `0xB100` geometry, the half-float height weight, the raw
position-W value, the little-endian `0x3150` remap, invalid reserved values,
a size that does not depend on the fade distance, and `0x7540` placement
records. Scotia Co-op
contains ten Shrub assets with 2,250 vertices, 2,538 triangles, and 8,426
placements.

A direct 54-level ISO scan validates all 77 unique R2 and 70 unique R3 Shrub
payloads through the production readers: 20,075 and 15,126 vertices,
respectively. No duplicate TUID has a conflicting payload. Every trailing
second half and every `0x3150` padding pair is zero. The height scalar is
finite and lies in `0.0`-`1.0`; raw Y is its strongest positional correlate
in every nonconstant payload.

Placement scale is checked against data the reader does not use. After import,
RFoM level20 Ties match their level-collision extents at a median ratio of
`1.000`, TOD Ties match their stored placement spheres, and R2/R3 Shrubs match
their stored bounding boxes and rest on the terrain. Copies of an RFoM Moby that
the level places flush, side by side, are one mesh extent apart. All 155 level20
Mobys, with their rigs and 156 clips, convert by the same single factor.

A separate direct scan of all 54 R2/R3 cached-level archives validates 59 R2
and 28 R3 Foliage references, covering all 26 and 13 unique payloads without
TUID conflicts. The 5,147 R2 and 2,207 R3 center records all decode as
unit-length `R11G11B10` signed-normalized vectors within `0.0011` of unit
length. The scan also proves the restricted raw runtime-word domains without
assigning behavior to them. Production readers successfully decode every
payload with center, corner-offset, normal, and two-word arrays matching the
expanded point count.

The retained
`E:\Tests\InsomniacAssetIO\shrub_metadata_review\r2_r3_shrub_metadata.blend`
review reopens in Blender 5.2.2 LTS with an R2 180-vertex short-grass Shrub
and an R3 84-vertex upright-twigs Shrub. Both meshes retain all three point
attributes and the explicit false runtime-wind marker. Its matching PNG uses
a review-only blue/green/red ramp for the `0.0`-`1.0` height weight, making
the root-to-tip gradient visible without changing the importer's default
material graph. The JSON report in the same directory records exact vertex,
face, attribute, and persisted-mesh counts.

The retained
`E:\Tests\InsomniacAssetIO\foliage_metadata_review\r2_r3_foliage_metadata.blend`
review reopens with R2 TUID `0x6DC5E5FA04DE1406` and R3 TUID
`0xEA857D66E526A2A5`, custom normals, five point attributes, and explicit
false runtime-billboarding markers intact. Its matching PNG shows both
custom-normal lighting and a review-only RGB visualization of the decoded
source vectors. The JSON report records the exact vertex, triangle,
attribute, normal-range, and persistence results.

## Failure handling

These tests use synthetic failures and need no game data:

- `test_iso.py` interrupts an extraction and checks that the partial cache is not
  reused, and that level names such as `C:/lobby` are rejected. It also checks
  that a file that cannot be written is not extracted a second time with
  `tar`, that a `tar` timeout is reported, that Windows uses only its own
  `tar.exe`, and that only abandoned partial files are deleted.
- `test_psarc.py` damages the size fields of an archive and checks that no read
  exceeds the file. It also checks blocks that expand too far or are cut off.
- `test_catalog.py` checks that a damaged local catalog is reported, parsed only
  once, and replaced by the bundled one for browsing.
- `test_blender_asset_cache.py` checks that one unreadable asset is skipped with
  a warning, that a level without readable assets is not cached, and that an
  unexpected error such as a full disk still stops the worker. It stops a
  commit before each of its file moves and checks that the library is restored
  every time, that backups survive when they cannot be put back, and that
  quitting during a commit waits for it briefly.
- `test_blender_materials.py` imports a shader again and checks that nodes and
  user edits are unchanged. After a different mode, an older importer, a missing
  texture, or an import without materials, the result must equal a first import.
- `test_blender_rig.py` imports a Moby whose animation set cannot be read.
- `test_blender_settings.py` runs a level import that fails late and checks that
  the file, World, frame, and selection are unchanged. It also reopens a saved
  file to check its frame range, registers the extension without its cache
  drive, and unregisters it while a cache job is running.
- `test_extension_build.py` checks that hidden files and developer folders are
  left out of the package.
- `test_blender_optional_geometry.py` checks that a saved material with animated
  UVs does not bring a Scene with it, that its Mapping node reads the mesh UVs, and
  that vertex light above 1 is kept.

## Retail name tables and TOD rendering modes

`test_ratchet_tod_debug_names.py` builds synthetic TOD `DEBUG.DAT` files with
the retail prototype, instance, and shader layouts. It checks Moby, Tie,
Shrub, and Foliage prototype names; instance names and little-endian GUIDs;
shader names; numeric fallbacks when a table does not cover every record;
optional malformed files; and the rendering-mode table, including ADDITIVE.
`test_resistance_fom_debug_names.py` covers the RFoM `0x25500` parser, all
seven gameplay families, rejection of duplicate or gapped local indices, and
the single-group rule. `test_blender_materials.py` builds a TOD additive
material, verifies its Transparent plus Emission output and Blended render
method, then saves and reopens it. It also checks that R2 and R3 additive
materials add the lit surface scaled by its alpha, that the color factor applies
to additive materials only, and that Tie variants keep vertex light and alpha.
For overlays (modes 1 and 3) it checks the Blended render method and the material
displacement, and renders small Cycles images in which a clear overlay shares its
triangles with a bright surface. It does the same for TOD modes 2 and 5. It also
checks that additive glows fade by the vertex coverage, that the vertex light of TOD,
RFoM, and R3 scales emitted light, and that lightmapped terrain keeps faded and solid
materials apart. `test_resistance_3.py` checks which games import vertex light and
coverage, that R2 keeps the coverage only, R3's scale for the light, and that the frost
and ice materials leave the light out. It also checks where R3 stores the lightmap
brightness scales. `test_blender_materials.py` checks the level reference, the brightness
of terrain and Ties, and that Ties without a lightmap and other games are unchanged.
`test_ratchet_tod.py` checks that TOD Ties and UFrags import
the vertex light for every material, and the coverage for blended ones only.
`test_resistance_fom.py` checks the same for RFoM Ties and terrain regions, where cutouts
use the coverage too. It also checks RFoM's baked light: the lightmap channels and both
pixel locations, light colors and words, terrain with and without a lightmap, the light
streams of both kinds of Tie placement, and malformed records. `test_light_tiles.py` checks
that the tiles for Ties hold the light of every vertex. The Metropolis test in `test_real_tod.py` checks the black meshes
of the `fade_b` Tie. The level20 test in `test_real_resistance_fom.py` counts the painted
and faded terrain regions and checks a soot overlay. Another level20 test decodes the light
of all placements and checks that terrain regions with different lightmaps only agree at
their seams when the scales are applied.
`test_blender_optional_geometry.py` verifies that instance GUIDs and mesh source
names persist after save and reopen, that R2's unused lightmap indices do not split
terrain materials, that Tie material variants are chosen per mesh, and that R3 lightmap
scales reach the terrain and Ties of a level. For RFoM it imports a small level, renders the
base color in Cycles, and compares the pixels with the game's formula.

The ISO-gated regressions sweep every level:

```powershell
$env:TOD_ISO_PATH = "C:\path\to\tod.dec.iso"
python -m unittest tests.test_real_tod.RealRatchetTodIsoTests -v
$env:RFOM_ISO_PATH = "C:\path\to\rfom.dec.iso"
python -m unittest tests.test_real_resistance_fom.RealResistanceFomDebugNameTests -v
```

The TOD sweep checks all 20 levels. Every `DEBUG.DAT` table count equals its
parallel `main.dat` or `gameplay.dat` count: 3,012 Moby and 2,048 Tie
prototypes and 18,251 gameplay Mobys in total. It then names Kerchu City
end to end. The RFoM sweep checks that all 37 single-group levels match
every family count and that the four multi-group levels are skipped. It also
prepares `level20` through the adapter hook. That test checks names and GUIDs
and confirms that all 93 area debug names equal their authored area names.

The retained
`E:\Tests\InsomniacAssetIO\tod_debug_names_review\metropolis_named_level.blend`
reopens with 6,983 named placements (4,848 Tie, 1,378 Moby, and 757 Foliage),
each carrying `insomniac_source_guid`. It has 314 of 315 level meshes with a
prototype `insomniac_source_name`, and 19 ADDITIVE materials using Blended
rendering. The retained
`E:\Tests\InsomniacAssetIO\rfom_debug_names_review\level20_named_gameplay.blend`
reopens with all 2,346 `level20` gameplay objects renamed and GUID-tagged.

Run the real R3 vegetation regression against `mine_traversal_train`:

```powershell
$env:R3_FOLIAGE_SOURCE = "C:\path\to\mine_traversal_train\level_cached.psarc"
python -m unittest discover -s tests -p "test_real_r3.py" -v
Remove-Item Env:R3_FOLIAGE_SOURCE
```

This decodes all 11 foliage assets, both masked leaf materials and their
albedo textures, and all 1,050 placements, plus all six Shrub assets and 661
Shrub placements. It verifies that every vegetation placement resolves to a
level asset; every Foliage vertex has matching finite center, corner-offset,
normal, and runtime-word arrays; and every Shrub vertex has finite height
metadata plus position-W and runtime-remap arrays of matching length. The
Blender optional-geometry suite writes the Foliage custom normals and five
point attributes plus all three Shrub point attributes, saves a `.blend`,
reopens it, and verifies their persisted values. The same regression checks
the exact grass, conifer, and track
Tie material groups selected by R3 primitive byte `+0x26`, their vertex light
and optional UV2, and 6,730 placed-Tie lightmap IDs. It decodes the target
grass instance's brightness scale and 256x256 BC3 lightmap from zone
`0x58E8829DE249D884`. For all
972 UFrag meshes in zone `0xEF2A7A01E249D922`, it verifies world bounds, the
complete 0-to-1 UV1 range, the four painted light levels, lightmap index 109, its
brightness scale, and the decoded
1024x1024 BC3 lightmap read from the matching `lighting.dat` asset.
Every zone's `0x5400` and `0x5410` descriptor identities must match. The
regression also decodes `TRACK_CHECKPOINT_7`'s nontrivial 128x128 BC1
directional map and terrain map 109's neutral 256x256 directional pair.
It also verifies that `JEEP_REINFORCEMENT_6` resolves to the Warden Jeep
Moby, whose `0x03FFFFFF` class draw mask enables all 35 source meshes and
16,978 raw triangles.

Run a complete material-enabled R3 level import and assert its Blender
terrain-light data:

```powershell
& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --python-exit-code 1 --python tools\blender_smoke_r3.py -- `
  "C:\path\to\mine_traversal_train\level_cached.psarc" --level `
  --level-materials --expect-terrain-lightmaps 34 `
  --expect-tie-lightmaps 6730 `
  --output "C:\path\to\r3_mine_traversal_train.blend"
```

This checks point-domain vertex-light attributes, `LightmapUV`, packed sRGB
zone-lightmap images, Non-Color directional images, paired 4096x2116 Tie
atlases, all per-object atlas transforms and lightmap brightness values, and the
radiosity-normal-map basis and brightness graphs for both terrain and Ties. The tool saves and reopens the file, then
revalidates packed images and node graphs.

For visual comparison, retain a pre-composition scene and the validated
result as `mine_traversal_train_before.blend` and
`mine_traversal_train_after.blend` under a disposable `E:\Tests` review
directory.

Run the Capelli R3 Game Head material and facial-animation regression against
an extracted owner level:

```powershell
$env:R3_CAPELLI_SOURCE = "C:\path\to\haven_town_center\level_cached.psarc"
python -m unittest discover -s tests -p "test_real_r3.py" -v
Remove-Item Env:R3_CAPELLI_SOURCE
```

This decodes the embedded 256x256 BC3 albedo for shader
`0xC89EC8F70464D875` and verifies that `exp_dead_intro_upper` is baked over
`head_idle` without double-applying the absolute eyebrow-bone reference
positions or applying source-head reference rotations to Capelli's untracked
root/head bones. It also verifies that the trackless, blend-masked
`eyes_left` reference pose remains active after retargeting.

Run the environment-gated Resistance: Fall of Man level 20 regression:

```powershell
$env:RFOM_LEVEL_SOURCE = "E:\tests\InsomniacAssetIO\resistance_fom\cache\resistance_fom\level20\PS3_GAME\USRDIR\packed\levels\level20"
$env:RFOM_ISO_PATH = "E:\path\to\Resistance-Fall-of-Man-v01.00.dec.iso"
python -m unittest discover -s tests -p "test_real_resistance_fom.py" -v
Remove-Item Env:RFOM_LEVEL_SOURCE
Remove-Item Env:RFOM_ISO_PATH
```

This checks the exact `BCUS98107`/`01.00` identity, the 41-level inventory,
an animated 76-bone Moby, material and texture decoding, a Tie, region
terrain, 4,247 Tie placements, 533 primary gameplay Moby placements, and the
level20 secondary gameplay counts of 9 paths, 480 triggers, 43 effects, 1,123
markers, 65 Moby groups, and 93 named areas, plus the
13,291-instance/2,491-mesh collision scene. Each source-specific test is
skipped when its environment variable is absent.

Validate RFoM imports with Blender 5.2. The level import also checks that every Tie
placement has its baked light:

```powershell
& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_rfom.py -- `
  --source "E:\tests\InsomniacAssetIO\resistance_fom\level20" `
  --output "E:\tests\InsomniacAssetIO\resistance_fom\moby.blend" `
  --kind moby --tuid 0x03C5 --materials --animations

& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_rfom.py -- `
  --source "E:\tests\InsomniacAssetIO\resistance_fom\level20" `
  --output "E:\tests\InsomniacAssetIO\resistance_fom\level.blend" `
  --kind level --materials

& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_level_collision.py -- rfom `
  "E:\tests\InsomniacAssetIO\resistance_fom\level20" `
  --output "E:\Tests\InsomniacAssetIO\collision_review\rfom_level20_collision.blend"
```

For level imports, the Blender smoke test compares every decoded shrub,
foliage, and gameplay placement with the corresponding imported Blender
object count. The saved and reopened level20 gameplay review contains the six
named contextual Collections and exact counts of 9 path curves, 480 trigger
empties, 43 effect empties, 1,123 typed marker empties, 65 Moby-group empties,
and 93 named-area empties. All 1,813 secondary objects remain in-front,
non-rendering context, and none are routed to a Moby mesh. The collision-only
review saves, reopens, and revalidates all 13,291 wire objects, 2,491 shared
meshes, 363,870 faces, instance metadata, and face-domain surface attributes.
Its Collections contain 995 Terrain objects, 12,235 Static Props, and 61
Placed Collision objects.

Separate Blender 5.2.2 review renders confirm that the RFoM terrain forms a
continuous level surface and the static-prop collision forms coherent
building and prop hulls. The 61 placed gameplay-collision instances use five
shared prototypes with instance counts of 47, 6, 6, 1, and 1. Prototype
close-ups show bounded rounded, rectangular, and paired planar collision
patches rather than exploded or corrupt geometry. The overview and close-up
renders are retained under
`E:\Tests\InsomniacAssetIO\collision_review\verification`.

The full USA collision corpus contains 41 `ps3levelcoll.dat` files with
446,785 records, 90,766 shared prototypes, 8,783,640 vertices, and
12,762,307 retained faces. Every file validates through the game-neutral
scene contract without warnings.

The full USA gameplay corpus contains 41 `ps3gameplay.dat` files with 16,422
primary Mobys, 642 paths containing 12,017 points, 6,514 triggers, 4,202
effects, 21,543 typed markers, 1,869 Moby groups containing 13,965
memberships, and 2,340 named areas. The areas contain 429 path and 3,552
trigger references. Every descriptor, nested table, embedded IGHW payload,
transform, ordinal, membership range, and cross-group index validates.

Run the environment-gated Tools of Destruction regressions against an
extracted Metropolis archive trio and the decrypted ISO:

```powershell
$env:TOD_LEVEL_SOURCE = "E:\tests\InsomniacAssetIO\ratchet_tod\cache\ratchet_tod\metropolis\PS3_GAME\USRDIR\packed\levels\metropolis"
$env:TOD_ISO_PATH = "E:\path\to\Ratchet-and-Clank-Future-Tools-of-Destruction-v02.00.dec.iso"
python -m unittest discover -s tests -p "test_real_tod.py" -v
Remove-Item Env:TOD_LEVEL_SOURCE
Remove-Item Env:TOD_ISO_PATH
```

This checks the representative compressed and pair-frame animations, a shader
texture, a Tie, UFrag terrain, Tie placements, both Metropolis foliage assets,
all 757 foliage placements, gameplay Moby placements, raw level collision,
the exact
`BCUS98127`/`02.00` disc identity, and the 20-level disc inventory. The
ISO-gated Kerchu City regression additionally checks all 15 Shrub meshes,
4,387 vertices, 5,998 triangles, masked/opaque/blended material routing, and
all 11,857 finite clustered placements with exact per-class counts, plus
9,704 retained collision instances using 1,054 shared prototypes. Each
source-specific test is skipped when its corresponding environment variable
is not set.

Validate Tools of Destruction imports with Blender 5.2. All generated
`.blend` files must use a disposable output directory outside the repository,
for example `E:\tests\InsomniacAssetIO\ratchet_tod`:

```powershell
& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_tod.py -- `
  --source "E:\tests\InsomniacAssetIO\ratchet_tod\cache\...\level_cached.psarc" `
  --output "E:\tests\InsomniacAssetIO\ratchet_tod\imports\moby.blend" `
  --kind moby --tuid 22 --materials --animations

& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_tod.py -- `
  --source "E:\tests\InsomniacAssetIO\ratchet_tod\cache\...\level_cached.psarc" `
  --output "E:\tests\InsomniacAssetIO\ratchet_tod\imports\shrub.blend" `
  --kind shrub --tuid 0x017EB070 --materials

& "D:\Blender Foundation\Blender 5.2\blender.exe" --background `
  --factory-startup --python-exit-code 1 `
  --python tools\blender_smoke_tod.py -- `
  --source "E:\tests\InsomniacAssetIO\ratchet_tod\cache\...\level_cached.psarc" `
  --output "E:\tests\InsomniacAssetIO\ratchet_tod\imports\level.blend" `
  --kind level --materials
```

The TOD smoke tool also accepts `--kind tie`, `--kind shrub`, and
`--kind foliage` with the corresponding level-local `--tuid`. Level imports
compare both Shrub and Foliage placement totals with the imported Blender
objects. The tool fails if a requested import produces no mesh, no requested
material, or no requested Action.

Diffuse lookup first uses the level texture tables, then the global archive's
per-TUID texture bundles, then already-extracted sibling level pairs under the
same `packed/levels` tree. A missing/stale texture ID can also resolve through
another available ID with the identical authored lookup path. Selected-level
and global candidates take precedence over sibling-only aliases; candidates
within the first available domain must decode to the same image. Ambiguous
matches remain errors. References that remain unavailable are reported and
receive a deterministic placeholder material.

The regenerated USA R2 catalog contains 42,658 level-owner records for 7,440
unique texture IDs and 7,506 normalized authored paths. Each compact owner
record includes descriptor metadata and the SHA-256 of the compressed
mip-zero payload; it contains no texel payload. A metadata-only scan of all 27
retail levels planned 401 exact cross-level dependencies without an ambiguous
or conflicting payload.

Clean-cache ISO preparation was also exercised with no sibling archives
present initially:

- `chicxulub_multiplayer` selected six non-alias exact dependencies across
  two owner levels. Exact `0x1585EA44` and `0x6782D663` resolved from sibling
  archives rather than their available path aliases, and no texture reference
  remained unresolved; all 870 shader texture references decoded.
- `scotia_coop` selected 24 non-alias exact dependencies across seven owner
  levels. Its resulting provenance listed 18 resources: two global archives,
  the selected pair, and seven sibling pairs. All remaining stale IDs had
  available authored-path aliases, so all 2,047 shader texture references
  decoded and no avoidable placeholder remained.

Portable regressions cover compact-index parsing, disc identity, conflicting
descriptor and payload fingerprints, path fallback through sibling shader
metadata, provenance filtering, selective extraction, and verified NTFS
hard-link reuse.

R2 also contains an authored `defaults/default_pink_shader` material. Its
magenta texture is real source data, not Blender's missing-image indicator.
The importer preserves it and marks the Blender material with
`insomniac_source_placeholder = true` and placeholder kind `DEFAULT_PINK`.

The third shader texture is packed material data, not a full-color emissive
image. Its blue channel masks the corresponding diffuse color into emission
only when that channel contains nonzero texels, preserving authored colors
such as the Chimeran Shuttle's orange and cyan glows. Its red channel is
inverted into roughness when the shader enables gloss in either game. Packed
green connects to Principled specular only when the corresponding shader flag
is present; that flag is absent from both current whole-disc R2 and R3
corpora. Additional material-vector emission tint and authored emission
strength remain under research.

Detail-map validation covers the full 27-level corpora. R2 has 903
flag-enabled signed samplers and 33 unsigned slot-only records; R3 has 1,277
flag-enabled signed samplers and four unsigned foliage shadow-map bindings.
Synthetic Blender tests require vector-4-Z UV tiling, the exact biased signed
remap, packed-alpha weighting, R/G tangent-normal perturbation, B diffuse
modulation, and A gloss modulation. They also prove that disabled flags,
unsigned samplers, and custom R3 material programs remain data-only.

Run the exact retail fixtures with:

```powershell
$env:R2_DETAIL_SOURCE = "C:\path\to\chicxulub_multiplayer\level_cached.psarc"
$env:R3_DETAIL_SOURCE = "C:\path\to\mine_traversal_train\level_cached.psarc"
python -m unittest `
  tests.test_real_r2.RealResistance2DetailTests `
  tests.test_real_r3.RealResistance3DetailTests -v
Remove-Item Env:R2_DETAIL_SOURCE, Env:R3_DETAIL_SOURCE
```

The R2 shotgun fixture validates scale `7.944`, sampler `0x00031101`, a
spatial 0-255 packed-alpha mask, and exact `brushed1_d` channel extrema. The
R3 plaster fixture validates scale `4.0`, the same sampler state, a spatial
0-255 packed-alpha mask, and exact `concretedetail` extrema. Four isolated
Blender 5.2.2 review files under
`E:\Tests\InsomniacAssetIO\detail_material_review` were saved, reopened, and
rendered. The R2 before/after pair changed 80,535 pixels with maximum
8-bit-channel delta 15; the R3 pair changed 140,395 pixels with maximum delta
133 and visibly restored concrete relief. The vertex-stage distance fade is
not serialized, so Blender documents and tests a unit fade rather than an
invented camera-distance function.

The R3 frozen family is validated independently of generic effect slots.
Portable reader regressions require the exact frozen material-program identity,
control byte, active fifth-slot path, and embedded program sections, and reject
the molten program that shares the texture. A real-data regression over
`new_york_terraformer` identifies exactly 38 frozen shaders, validates the
512x512 effect texture, and confirms the molten Hulk and fire-hair exclusions.
The Blender material regression checks normal-projected sampling, grazing
coverage, fixed ice tint, screen composition, roughness response, and preserved
family metadata. A Capelli review reassigned 16,481 polygons across ten frozen
materials, then saved, rendered, reopened, and rechecked the graphs in Blender
5.2.2 LTS.

The R3 gradient-dissolve investigation scanned all 27 USA-disc level archives:
33,860 shader references and 4,579 unique payloads with no conflicting
duplicates. Exact program, control-byte, active-slot, texture-path, suffix, and
embedded-program gates identify 3,475 references to 247 unique shaders across
26 levels. Regressions cover the normal suffix, the retail `_dissovle` typo,
invalid descriptors, the exact 44-family count in `new_york_terraformer`, the
shared 512x512 opaque grayscale texture, and Blender metadata-only handling.
The material test verifies that this runtime-driven family does not load or
connect the effect texture and leaves source base color unchanged.

The R3 on-fire investigation applies the same whole-disc gates. Exact program,
control-byte, suffix, active-path, descriptor, program-length, and selector
requirements identify 3,322 references to 239 unique shaders across 26
levels. Synthetic regressions cover both program layouts, both authored
effect paths, malformed descriptors, and an unverified-path exclusion. The
`new_york_terraformer` regression requires exactly 39 family shaders, validates
the 256x256 primary map, and excludes name-only, unbound, and frozen-program
lookalikes. The Blender regression proves that family metadata persists while
the runtime-phased map remains unloaded and base color remains unchanged.

The R3 flash-overlay investigation classifies all 755 `flash_002` references,
representing 52 unique shaders in 26 levels. Synthetic regressions cover both
program lengths, both selector lengths, sheen and non-sheen specializations,
invalid descriptors, and an unverified texture path. The
`new_york_terraformer` regression requires exactly 37 family shaders,
validates the seven-mip 256x256 DXT5 sweep texture, and confirms that the
non-sheen sketchbook materials share the family. Blender validation preserves
the family/program metadata without loading the runtime-phased effect map or
changing the direct base-color connection.

The R3 weapon-upgrade investigation scanned all 27 level archives and
classified 1,118 references to 43 unique shaders in 26 levels. Exact program,
control-byte, authored-suffix, active-path, program-length, descriptor, and
selector gates have no name-only or path-only retail outliers. Synthetic
regressions cover both program layouts, both suffixes, malformed descriptors,
an unverified path and suffix, and an invalid selector. The
`new_york_terraformer` regression requires all 43 shaders, both level-local
texture IDs, and the shared nine-mip 256x256 A8R8G8B8 source map. Blender
validation preserves family/program metadata while leaving the draw-time
upgrade map unloaded and the source base-color connection unchanged.

## Burning Skies skin-weight validation

The decrypted European `build.psa` regression scans all 821 SMFs through the
production decoder. It requires exactly 240 skinned models, 1,219 skinned
packets, and 955,468 skinned vertices. Every decoded influence array must be
paired with model-wide `uint16` bone indices, contain four normalized
`float32` slots per vertex, remain non-negative, and sum to one within
`1e-7` after duplicate model-bone influences are coalesced. An exact
`CH_BASE_ADrone` vertex fixture verifies both palette ownership and a
three-influence normalized result.

The independent corpus scan also checks the source representation before
normalization: every active local byte fits the mesh-entry palette, every
palette byte fits the root's total bone-record count, all half-floats are
finite and non-negative, and every source row is within `0.001` of one.
Portable malformed fixtures reject missing palettes, out-of-range local and
model indices, non-finite or negative weights, zero-sum rows, and rows outside
the verified tolerance. A separate skeleton fixture proves that root
`+0x10`, rather than the sometimes-smaller primary count at `+0x0C`, owns the
complete record array.

The production armature regression additionally requires all 821 SMFs to
decode a skeleton, totaling 10,202 bone records. All 798 renderable models
must expose normalized ownership for 3,549 packets and 2,142,432 vertices.
The 2,330 rigid packets use exactly one valid palette bone; an
`AP_BASE_AEscort` fixture verifies that this palette, rather than the
independent lower word at mesh-entry `+0x44`, owns the vertices.

The Blender 5.2 regression imports a synthetic repeated-palette skin, verifies
its parent, modifier, groups, unchanged bind-pose coordinates, and weighted
pose deformation, then saves and reopens the `.blend` and checks the
relationships and weights again. The retail `CH_BASE_ADrone` review produced
a 37-bone, 37-group armature for 5,957 vertices. Reopening
`E:\Tests\InsomniacAssetIO\burning_skies_skin_review\burning_skies_adrone_skin.blend`
measured a maximum bind-pose displacement of `2.07e-7`, a maximum weight-sum
error of `5.85e-8`, and the expected `0.17499352` X displacement when bone 30
moved by `0.25`. The accompanying PNG confirms a coherent undeformed retail
model.

## Burning Skies animation-container validation

Run the portable bounded-container, metadata, descriptor, raw-track, and
malformed-input regressions:

```powershell
python -m unittest tests.test_burning_skies
```

Run the exact mapping fixture and complete decrypted European archive scan:

```powershell
$env:BURNING_SKIES_ARCHIVE = "C:\path\to\decrypted\build.psa"
python -m unittest `
  tests.test_real_burning_skies.RealBurningSkiesTests.test_maps_ellie_animation_metadata_to_stream_payload `
  tests.test_real_burning_skies.RealBurningSkiesTests.test_validates_complete_animation_container_corpus
```

The corpus regression requires 18 RIPs with 24,237 packed NSIRSRC resources,
59 SPKs with 75,746 entries, and a unique stream match for all 6,458
animation metadata resources. It parses 6,433 timed 48 Hz clips and 25
zero-rate placeholders, totaling 384,720 tracks and 11,423,760 keys. The raw
kind counts must remain 361,733 for kind 0, 22,888 for kind 1, and 99 for
kind 2, with a maximum bone index of 120.

The exact `Ellie_CampAlert` fixture requires a unique stream, 48 Hz timing,
duration 51, 66 tracks, 690 keys, raw-kind counts of 65 and one, and a
maximum bone index of 120 against the 121-bone `CH_BASE_Ellie` skeleton. This
validates container and timing structure only; it intentionally does not
assert decoded transforms, general model ownership, or Blender Actions.

## Burning Skies native-collision validation

The portable Burning Skies suite builds a complete one-section Havok
compressed-mesh fixture. It verifies packed and shared vertex reconstruction,
quad triangulation, user-data and collision-filter propagation, and explicit
rejection of malformed magic, transforms, indices, and data runs:

```powershell
python -m unittest tests.test_burning_skies
```

Run the exact Bayonne fixture and all-file retail regression against a
decrypted European archive:

```powershell
$env:BURNING_SKIES_ARCHIVE = "C:\path\to\decrypted\build.psa"
python -m unittest `
  tests.test_real_burning_skies.RealBurningSkiesTests.test_decodes_bayonne_native_collision `
  tests.test_real_burning_skies.RealBurningSkiesTests.test_validates_complete_native_collision_corpus
```

The corpus regression requires all 12 COL files, 3,831 compressed sections,
450,191 decoded section-local vertices, 287,211 source primitives, 263,485
quads, and 550,696 output triangles. It also checks every finite coordinate
and index range, all 15 observed user-data values, all five 32-bit collision
filter words, and 39 per-file palette entries.

The Bayonne fixture independently requires 461 sections, 53,173 vertices,
34,079 primitives, 31,271 quads, and 65,350 triangles. Exact packed and
shared coordinates, initial primitive indices, source bounds, and its five
filter words guard both quantization paths and byte order.

Analyze one extracted cached archive, or every cached level archive in an ISO:

```powershell
python tools\analyze_r2_shaders.py "C:\path\to\level_cached.psarc"
python tools\analyze_r2_shaders.py "C:\path\to\game.iso" `
  --work-directory "C:\path\to\scan-cache"
```

Search an ISO for the level lookups that own one or more texture IDs:

```powershell
python tools\find_r2_textures.py "C:\path\to\game.iso" 0x1585EA44 0x6782D663
```

Run the installed extension inside Blender:

```powershell
& "C:\path\to\blender.exe" --background --python-exit-code 1 `
  --python tools\blender_smoke.py -- --help
```

`tools\blender_smoke.py` can prepare an ISO fixture, import and save a Moby or
level, and reopen a saved file to verify that Blender data survives
serialization. It validates UVs, materials, packed images, armatures, weights,
Blender 5.2 Action slots, keyframes and playback ranges, terrain, placement
counts, axis conversion, and shared mesh datablocks. It can also assert
reconstructed normals, conversion from gloss to roughness, source color
tints, blend modes, blue-channel emission, all-zero non-emissive packed maps,
and compile a representative material in a small Cycles render without
changing the imported scene's engine.

Run the synthetic Blender rig regression test without game data:

```powershell
& "C:\path\to\blender.exe" --background --factory-startup `
  --python-exit-code 1 --python tests\test_blender_rig.py
```

Run the optional-geometry and source-default-parts regression:

```powershell
& "C:\path\to\blender.exe" --background --factory-startup `
  --python-exit-code 1 --python tests\test_blender_optional_geometry.py
```

This additionally verifies that level gameplay placement combines only
mask-enabled source-default customization segments into a shared Moby mesh,
while excluding disabled segments and damage permutations.

Run the standalone Material/Action catalog metadata regression:

```powershell
& "C:\path\to\blender.exe" --background --factory-startup `
  --python-exit-code 1 --python tests\test_blender_asset_cache.py
```

Validate every generated Asset Browser entry, catalog assignment, preview,
object dependency, and packed game image:

```powershell
& "C:\path\to\blender.exe" --background --factory-startup `
  --python-exit-code 1 --python tools\validate_asset_cache.py -- `
  "C:\path\to\InsomniacAssetIOCache\asset_library" `
  --expected-mobys 3 --expected-ties 3 --expected-shrubs 3 `
  --expected-foliage 3 --expected-materials 3 `
  --expected-animations 1
```

Add `--skip-previews` when validating a cache generated with previews
The report distinguishes manifest `asset_references` from unique `assets`.
Repeated schema-2 references must share one logical ID, canonical `.blend`,
name, and catalog assignment; `deduplicated_references` reports how many
cross-level references were collapsed. The validator also checks that catalog
paths map to their deterministic UUIDs.

The current implementation was validated in Blender 5.2.2 LTS with:

- Resistance: Fall of Man USA v01.00 level 20: all 155 Mobys (961 meshes),
  222 Ties (1,664 meshes), 633 Materials, 1,384 textures, 1,675 region
  meshes, 4,247 Tie placements, 533 primary gameplay Moby placements, and
  all 1,813 secondary gameplay records;
- all 1,717 inline clips across 37 animated RFoM Mobys, including 155
  skeletons and a 186-bone asset, decoded without errors;
- representative RFoM texture decoding for every observed format
  (`0x81`, `0x85`, `0x86`, `0x87`, `0x88`, and `0x8B`);
- selective RFoM level extraction directly from the ISO-backed 6.5 GB
  `GAME.PSARC`, plus a 41-level, 36,321-reference metadata catalog including
  Shrubs and Foliage;
- a saved and reopened animated RFoM Moby with three Materials, ten decoded
  game images, a 76-bone rig, and one Action;
- a saved and reopened RFoM gameplay review with 13,994 objects, 325 mesh
  datablocks, exact counts for all seven gameplay groups, preserved
  contextual metadata, and no import warnings;
- the baked light of RFoM levels 20, 40, and 60: 12,485 Tie placements, 8,633 of them
  with a lightmap, without import warnings. The levels, imports of the version before it,
  and comparison renders are in `E:\Tests\Insomniac_Blender_20261229_rfom_lightmaps`;
- Tools of Destruction USA v02.00 Metropolis: 201 Mobys, 193 Ties,
  631 shaders, 1,297 textures, 1,987 UFrags, 4,848 Tie placements, and
  1,378 gameplay Moby placements;
- a regenerated 20-level TOD catalog with 15,629 references, including all
  34 Shrub descriptors from the 11 levels that contain them;
- all 34 TOD Shrub meshes with 12,466 vertices and 15,085 triangles, plus
  10,997 clusters that resolve all 103,300 placements exactly once;
- a compressed TOD Moby Action using 8-bit tracks, with 151 finite decoded
  frames across a 38-bone skeleton;
- TOD `animate_spin`, reduced from 8,001 paired disk records to 4,000 Action
  frames at 15 fps;
- bounded Asset Browser caches for all four supported PS3 games, including
  all four games' Shrub Collections and supported Foliage Collections,
  canonical cross-level R3 reuse, standalone Materials, packed images, and
  generated previews, all reopened with their catalog assignments and
  metadata intact;
- a capped real Kerchu City Asset Browser cache containing one TOD Moby, Tie,
  Shrub, Foliage, and Material, reopened with five catalog assignments, nine
  object dependencies, and 20 packed image dependencies;
- direct catalog dispatch of isolated Shrub and Foliage assets for all four
  games, preserving the selected vegetation kind through Blender mesh
  creation;
- a selected `crumbling` import containing only its 38-bone compatible rig
  and one Action, plus a separately saved/reopened standalone TOD Material;
- a saved TOD Metropolis level containing 6,228 objects and 313 mesh
  datablocks, plus separate saved Moby and Tie material imports;
- a saved/reopened isolated Kerchu City Shrub `0x017EB070` with two objects,
  one shared mesh, one game Material, one packed game image, corrected
  `+0x08` UV decoding, and controlled Eevee material previews;
- a saved/reopened Kerchu City level with 23,683 objects, 349 mesh
  datablocks, 620 game Materials, and 1,321 game images, including exactly
  11,857 finite Shrub placements sharing 15 mesh datablocks;
- a 16,150-vertex Moby containing 44 bones and 21 Actions;
- a 4,129-vertex Moby containing 62 bones, 2 Actions, and an RG8 tangent
  normal, including Cycles render compilation before and after reopening;
- lobby placement containing 11 Tie and 7 gameplay Moby instances;
- `chicxulub_multiplayer`, containing a combined 34,879-vertex UFrag terrain
  mesh, 585 Tie instances, 69 gameplay Moby instances, and 32 detected
  emissive materials among the 83 shaders used by the imported scene;
- an enhanced `chicxulub_multiplayer` import containing 656 objects, 62
  mesh datablocks, 83 materials, and 189 images, saved and reopened
  without warnings;
- all 27 cached level archives on the tested disc: 17,497 shader references,
  3,355 unique shader payloads, and no mismatched duplicate payloads;
- all 27 R3 cached level archives: 33,860 shader references, 4,579 unique
  shader payloads, exact normal-flag/binding agreement, and no mismatched
  duplicate payloads;
- `new_york_terraformer`: exactly 38 strictly classified frozen shaders, with
  the shared-texture molten program and the frozen-named fire-hair material
  excluded;
- a saved, rendered, and reopened Capelli frozen-material review containing
  ten frozen graphs and 16,481 reassigned polygons, with visibly pale-blue,
  glossy frozen surfaces beside the unchanged source materials;
- all 27 R3 cached level archives: 3,475 strictly classified
  gradient-dissolve references representing 247 unique shaders in 26 levels,
  including the authored `_dissovle` typo and excluding 67 name-only records;
- all 27 R3 cached level archives: 3,322 strictly classified on-fire
  references representing 239 unique shaders and 755 flash-overlay references
  representing 52 unique shaders, both across 26 levels;
- all 27 R3 cached level archives: 1,118 strictly classified weapon-upgrade
  references representing 43 unique shaders in 26 levels, with no name-only
  or path-only outliers;
- a full Ravager import with 9 objects, 7 meshes, 19 materials, 23 images,
  105 Actions, and all six source-default head/attachment Collections shown;
- sampled parity for all 105 Ravager Actions across 245,700 dense-reference
  values, with maximum absolute error below `1e-6`;
- sampled parity for all 39 Capelli game-head Actions across 63,180
  dense-reference values, including eye direction, blink, expressions, and
  visemes, with maximum absolute error below `1e-6`;
- cached Ravager import time reduced from 4.53 seconds to 3.03-3.51 seconds,
  and its saved file reduced from 21,668,857 to 16,229,606 bytes;
- real `mine_town_approach` preparation reduced from 29.88 to 9.37 seconds
  when the 1.68 GB global archives were already present in a verified sibling
  level cache;
- whole-disc R2/R3 detail-map validation, exact retail fixtures, and four
  saved, rendered, and reopened Blender material reviews;
- complete R2/R3 Shrub metadata and Foliage authored-normal corpora, including
  saved/reopened point attributes and custom split normals;
- saved and reopened representative R2, R3, TOD, and RFoM collision scenes
  with exact object, shared-mesh, face, Collection, metadata, and surface
  attribute counts;
- all 798 renderable Burning Skies SMFs and 23 skeleton-only SMFs, including
  normalized palette-mapped skinning and working bind armatures;
- the complete Burning Skies RIP/SPK corpus with 6,458 uniquely matched
  animation streams and bounded inspection of 384,720 tracks; and
- all 12 Burning Skies native COL resources, producing 550,696 bounded Havok
  compressed-mesh triangles with preserved raw filter and user data.
