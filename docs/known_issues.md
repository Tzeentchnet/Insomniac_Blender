# Known issues

## Resistance: Fall of Man

Support is restricted to the USA `BCUS98107` v01.00 disc. Other builds fail
disc validation instead of reusing unverified V1 offsets.

Moby class IDs, Tie header offsets, Material indices, and Texture record
offsets are level-local. Catalog identifiers and Blender material/image names
include the level scope so equal numeric values from unrelated levels do not
alias. Gameplay Mobys, paths, trigger volumes, effects, markers, Moby groups,
and areas take retail names and GUIDs from the level's `ps3debug.dat` on the
37 single-group levels. The four multiplayer levels with several gameplay
groups (`level200`, `level210`, `level220`, `level230`) share one ambiguous
table across groups and keep numeric names. No prototype name table is known,
so Moby, Tie, and Material assets keep deterministic numeric names.
Gameplay Mobys and markers on every level carry their gameplay class number
and, from the game-wide `packed/game/ps3debug.dat`, its class name
(`insomniac_class_id`, `insomniac_class_name`). A gameplay class is not a
render prototype, so assets are not renamed from it. Only the primary
gameplay group's Mobys are decoded.

The primary gameplay Moby group is imported as linked static geometry. The
six following groups are imported as non-rendering paths, trigger volumes,
effects, typed markers, Moby groups, and named areas. Embedded effect and
marker payload bodies remain opaque beyond their validated section and class
identity; accidental numeric matches with local Moby class IDs are not treated
as renderable assets.
The default-off level-collision option imports `ps3levelcoll.dat` world, Tie,
and collision-only placed triangle geometry. The rare placed family does not
correlate with the proven render placement tables, so its packed source index
is preserved without assigning an unverified gameplay asset identity.
The global ambient and two directional lights are imported as Sun lamps and
a World, and environment cubemaps as World images. Light volumes, VFX, audio
payloads, and renderable effect payloads are not decoded.

Terrain and Ties have the game's baked light, from lightmaps with a light direction or
from their vertices (see [Baked light](formats/resistance_fom.md#baked-light)). Its
brightness is shown relative to the level's bright areas, because the game's exposure is
not known. Very bright spots are limited to the full texture color. Mobys, Shrubs, and
foliage have no baked light, so they can look too bright in dark places. Imports of a
single Tie have none either, since the light belongs to a placement in a level. The result
has not been compared with the running game.

Tie and terrain vertices carry a painted light and a coverage. The importer
multiplies the base color and emission by the light, and the material alpha by the
coverage. Soot, grime, and terrain overlays (for example level20 material `0x16C`)
then fade into the surface beneath them instead of ending in hard edges. Opaque
materials ignore the coverage. The result has not been compared with the running
game. Reflections are not darkened by the light.

Additive materials (blend mode 2), such as lenses and the clear shells over
character eyes, add their albedo to the image and fade by the vertex coverage.
Their reflections are not
reproduced, so a lens with a black albedo is invisible in Blender. Soft-edged
materials (mode 5) are drawn as ordinary blends.

Shrub meshes and clustered placements are imported. Foliage branch geometry
and sprite cards are imported from the first authored LOD. Runtime vegetation
wind, shrub vertex colors, foliage custom normals, and camera-facing
billboarding are not reproduced.

## Ratchet & Clank Future: Tools of Destruction

Support is intentionally restricted to the USA `BCUS98127` v02.00 disc.
Other regions or revisions fail disc validation rather than being parsed with
unverified offsets.

Each level's loose `BUILT/LEVELS/<LEVEL>/DEBUG.DAT` supplies retail names for
Moby, Tie, Shrub, and Foliage prototypes, their placements, gameplay Mobys,
and shaders. Level extraction copies it beside `level_cached.psarc`. Existing
caches gain it on the next import with a configured ISO. Without it, or when
a table does not cover every decoded record, the stable level-local fallbacks
remain (`Moby_XXXX`, `Tie_XXXXXXXX`, `Shrub_XXXXXXXX`). The bundled asset
catalog lists the retail prototype and shader names. Numeric
identities can collide between levels; catalog identifiers include the owner
level to keep those assets distinct. Some retail instance names are bare
numbers such as `1` or `10`; they are imported as authored.

Gameplay Mobys carry their gameplay class number and name
(`insomniac_class_id`, `insomniac_class_name`) from the game-wide
`BUILT/GAME/DEBUG.DAT`, which level extraction copies beside the level as
`game_debug.dat`. 453 of the 18,251 retail gameplay Mobys have no class
block and carry neither property. Volumes, paths, Clues, controllers, pods,
areas, and scents are imported as named, non-rendering context objects.
Clue payloads are not decoded, and the axis of the 323 cylinder and capsule
volumes is unverified, so they are drawn approximately.

Inline animations are decoded in both observed forms. Complex clips apply
the runtime's signed 8-bit delta scaling, while simple clips discard paired
filler frames and use the effective half frame rate. Gameplay instances in a
level remain static linked meshes, as with R2/R3; import an individual Moby
to edit its skeleton and Actions.

Old Moby secondary-bangle semantics, damage permutations, authored lower
LODs, and Moby collision are not yet independently verified. The default-off
level-collision option imports the separate non-IGHW `collision.dat` for
verified world and Tie triangle collision. Its packed low-24-bit value
identifies a collision component, not a unique render-asset owner, so the
importer preserves that value without guessing an asset identity for
colocated Tie placements. The face word's top five bits are kept as
`insomniac_surface_id`; bit 0 of that value is also exposed as the boolean
`insomniac_no_wall_jump` face attribute. The other four flag bits remain
unnamed. Per-face collision material IDs are kept as `insomniac_material_id`
and named from the game-wide `kMaterialID` table: each ID gets one viewport
material named after its `COLL_MATERIAL_*` entry. Without `game_debug.dat`
the materials carry only their numeric IDs. No primitive prototype family
has been observed in the tested TOD files. Foliage branch meshes, sprite cards, and placements are
imported from the first authored LOD with masked, double-sided materials.
Shrub meshes and clustered placements are imported from the embedded
old-engine layout. Runtime vegetation wind, packed Shrub vertex metadata,
Foliage custom normals, and camera-facing billboarding are not reproduced.
Sky shells are imported as unlit, camera-only meshes around the level; the
clouds, spin, and dome gradient are not reproduced.
Animated UVs (`0x5C00`) scroll and rotate through driven Mapping nodes on
material variants. Their 60 Hz rotation rate and rotation sign have not been
compared with gameplay footage.
Tie and terrain vertices store the same light and coverage as on R2, R3, and RFoM.
The light scales the base color and emission, so holes and vents are dark and glows
fade out. It does not dim reflections, so black surfaces can still show a sheen.
The coverage fades blended, additive, soft-edged, and overlay materials. Cutouts
ignore it, because on two Kerchu City platforms it would remove the railings.
Neither has been compared with the running game.
Soft-edged materials (mode 5) are drawn as one blend. The game probably draws them
twice, so overlapping layers, such as Ratchet's fur, can look noisier in Blender.
Baked light-colour lightmaps are applied to lit Tie placements and UFrags
(albedo × lightmap). The per-placement light scales, the light-direction
pool, and the 11 Metropolis Tie meshes whose lightmap UVs are out of range
are not used, and Blender lamps add to the baked light.
Level fog, bloom, ambient colour, and the two directional lights are imported
as Sun lamps and a World (the "Lighting and fog" level option, on by
default); the fog is an authored range, not a visual match. Environment
cubemaps are added to the World as unlinked equirectangular images; their
HDR exponent (alpha) has an unknown scale. Light volumes, VFX, and audio
remain outside the current level importer.

## Resistance: Burning Skies (experimental)

Burning Skies render packets import with their full bind skeleton, armature
modifier, and model-bone vertex groups. Rigid packets bind entirely to their
single palette bone; skinned packets preserve normalized, coalesced
influences. All 23 resources without render packets expose valid bind
matrices and import as armature-only assets.

RIP metadata and SPK payload containers are bounded, and all 6,458 retail
animation metadata resources resolve uniquely to their raw streams by name,
stream class, and both payload sizes. Timing, bone indices, key times, and the
three raw track kinds are inspected, but packed transform semantics are not
decoded. Quaternion order and scaling, translation reference space, the
fourth packed value, coordinate conversion, looping, additive behavior, and
general model ownership remain unproven. The reader therefore exposes no
Burning Skies animation clips or Blender Actions.

Vita PVRTC-II 4bpp textures are decoded, including hard-transition palettes
and punch-through alpha. Burning Skies normal maps are direct tangent-space
RGB data rather than the reconstructed R2/R3 encoding. Dedicated gloss maps
drive inverted Principled roughness, and authored emissive maps use the BMX
color and strength parameters. Separate alpha maps are preserved but remain
disconnected unless the BMX also identifies a supported translucent or
masked render state.

The serialized `0x00020500` external-reference table now provides an exact
mesh-entry-to-BMX dependency map for every one of the 798 GBuffer SMFs in
the tested archive. This includes repeated material slots in destructible
physics models and non-leading slots such as the first-person axe.
Five debug, marker, or environment models reference seven BMX identifiers
that are not present in the archive; they report the missing dependencies and
remain geometry-only.

The authored multi-LOD table is decoded with its full-detail group as LOD 0.
Lower groups are disabled by default and require the **Lower LODs** import
option. The tested archive also contains 154 shadow-only packets and two
`WorldCollision` packets; these are excluded from the visible base mesh and
require **Collision geometry**.

All 12 native level `.col` resources decode through their NSIRSRC-wrapped
Havok 2011 compressed meshes. The decoder preserves 550,696 triangles plus
raw per-face user data and collision-filter words. Burning Skies level support
is still disabled, however, so these independent level meshes are not
presented as one selectable level, placed into Blender Collections, or mixed
into standalone model imports. The user-data and collision-filter gameplay
meanings also remain uninterpreted.

## Resistance 3

### Additional shader slots

Resistance 3 shaders contain six texture references. The first four use the
verified diffuse, normal, packed, and detail roles shared by the material
bridge. The six signed map indices determine which references are active;
unused slots can retain stale nonzero IDs. The raw references, paths, indices,
and active-binding state are preserved as material custom properties.

A whole-disc scan found the fifth slot bound by 967 of 4,579 unique shaders.
Its common paths identify runtime effects such as gradient dissolve, fire,
frozen overlays, pickup sheen, and weapon upgrades rather than one universal
surface channel. The sixth slot is bound by only four shaders. Neither slot is
connected globally.

The independently verified frozen exception requires all of the following:
the material-program TUID `0x5C8677F5D69FF338`, a shader basename ending in
`frozen`, control byte `0x13`, a bound fifth slot whose path is exactly
`artdepartment/environment/decals/effects/ig_frozen_customa`, and embedded
program sections `0x33001` through `0x33003`. Blender samples that map from the
camera-space shading normal, applies the decompiled fixed blue tint and
grazing response, and uses the same coverage to add gloss. Two molten Hulk
materials share the texture but use program `0x2B4B1424D6F60B51` and remain
untouched. The frozen-named Capelli hair material binds `fire_customa` and is
also excluded.

Gradient-dissolve shaders are now strictly identified as
`R3_GRADIENT_DISSOLVE` metadata. Their gate requires program
`0x13C601140542FB72`, control byte `0x13`, the exact bound
`ssharit/gradientdissolve` fifth-slot path, four valid embedded-program
descriptors, and either the authored `_dissolve` suffix or the retail
`_dissovle` typo. A 27-level scan found 3,475 references to 247 unique family
members. The shader uses a 512x512 grayscale map, a fixed blue color, and a
vertex-stage/runtime transition value that is not stored in the material.
Blender therefore preserves the family identity without connecting a
speculative static dissolve graph.

On-fire shaders are strictly identified as `R3_ON_FIRE` metadata from program
`0xB2DAFFA9D7AF976A`, the `_onfire` suffix, control byte `0x13`, one of two
verified active fifth-slot paths, and three valid embedded-program
descriptors. A 27-level scan found 3,322 references to 239 unique family
members. Decompiled fragments use two normal-projected samples, fixed warm
colors, and a runtime phase that is not stored in material section `0x5000`.
Blender therefore does not load the effect map or invent a frozen animation
frame.

The `R3_FLASH_OVERLAY` metadata family covers the exact `flash_002` program
used by pickup sheen plus journal, sketchbook, pickup-body, and shield
specializations. Its 755 retail references resolve to 52 unique shaders.
Decompiled variants use a fractional runtime phase to move two samples across
the DXT5 sweep map; that phase is absent from material section `0x5000`.
Blender therefore leaves this fifth slot unloaded.

The `R3_WEAPON_UPGRADE` family is strictly gated by program
`0x747A316CD67FBD5D`, an authored `_upgrading` or `_weaponupgrading` suffix,
control byte `0x13`, the active exact `weaponupgrade_c` path, and its verified
embedded-program layout. Its 1,118 retail references represent 43 unique
shaders. Decompiled variants use two map samples whose coordinates and effect
response depend on zero-valued inline constant placeholders that are supplied
at draw time rather than material section `0x5000`. Blender preserves the
family and program metadata without loading this runtime-driven map. Other
effect families remain metadata until separately verified.

### Materials

The 27-level R3 corpus contains 3,916 bound normal slots, and all 3,916 match
control bit `0x08`; 3,892 use BC3 and 23 use RG8. Standard R3 imports therefore
reconstruct and connect these tangent normals. One source shader,
`dark_cable/dark_cable`, binds a BC1 diffuse `*_c` texture as its normal; that
unsupported outlier is reported and left disconnected rather than producing
an invalid tangent vector.

All 3,232 shaders with control bit `0x04` bind a packed third map. Standard R3
materials invert its red gloss channel into Principled roughness. The legacy
specular bit `0x02` does not occur in any of the 4,579 unique shaders, so
packed green remains disconnected. Packed alpha masks all four channels in
the strictly gated standard detail-map graph; meanings outside that graph
remain unproven. R3 uses a legacy specular/gloss workflow; no source or corpus
evidence identifies a metalness channel, so Metallic remains zero.

Packed blue is a scalar emission mask. Low material-control-byte bit `0x08`
disables it, as verified by exact on/off shader pairs sharing the same packed
texture. Enabled R3 emission uses authored albedo and the valid base-color
factor for its color. No separate source strength scalar has been identified;
the normalized blue mask drives intensity at Principled strength `1.0`.

Standard R3 detail maps are composed only when the detail flag, active slot,
biased signed-remap sampler bit, finite vector-4-Z scale, packed-alpha mask,
and absence of a custom material program all agree. R/G perturb the tangent
normal, B modulates diffuse, and A modulates gloss. Custom-program, unsigned,
flag-disabled, and incomplete records remain unconnected Non-Color data. The
original vertex program also supplies a distance fade that is absent from the
serialized material; Blender uses unit fade rather than guessing a
camera-distance curve.

R3 Tie primitives select their shader group with byte `+0x26`. With that
game-specific selector, the source-authored
`defaults/default_pink_shader/default_pink_shader` material is limited to the
faces that actually reference it. R3's instance of that placeholder contains
an opaque gray-grid texture, unlike R2's magenta texture; it is retained on
those remaining source faces rather than globally replaced.

Blend mode 1 is used by several deferred decal and surface-overlay families,
but its exact source framebuffer equation is not named by the available
public tools. The Goliath wet-leg shader `0x5966249FD0D6149B` uses an opaque
BC1 overlay map, so ordinary alpha blending incorrectly replaces the base
feet. It has a narrowly scoped luminance-coverage approximation that
preserves the underlying leg plus the overlay's verified normal and gloss.
Other mode-1 shaders retain their existing source-alpha behavior until their
families can be validated independently.

### Character body/head assembly

R3 entity files inspected for the Ravager and Capelli do not contain direct
references to a separate companion Moby. The Ravager head is internal and can
be revealed with **Show source-default character parts**. Capelli body and
head assets are separate, have no embedded pairing, and use incompatible bone
indices and bind skeletons. They are not automatically combined until a
validated attachment profile can identify both the intended companion and its
animation relationship.

Placed gameplay Mobys use their class default draw mask, restoring intact
source-default parts such as Warden Jeep wheels and body panels. Per-instance
scripted draw-mask changes and multiplayer outfitter selections are not
decoded, so placements that change parts at runtime retain the class default.

### R3-specific animation playback

Resistance 3 uses the shared V2 animset structures with a separate playback
profile. The reader applies logical-frame remapping, rebases non-delta
positions to the target skeleton, preserves direct animated overlay
rotations, honors blend masks, and applies `0x0200` bind-relative position and
scale deltas.

Runtime partial/additive clips do not contain a complete standalone pose.
When the animset provides an unambiguous compatible base, the reader samples
that base by source time and bakes the overlay onto it. This covers the
Ravager's aiming, hit, attack, roar, and weapon overlays using
`ravager_r3_idle_sighted`, as well as known weapon-idle and head-idle naming
patterns. The resulting Action records its base in
`insomniac_overlay_base`.

The reader deliberately does not choose an arbitrary idle when multiple
bases are plausible. An unmatched additive Action therefore still represents
only the available layer and can require a manually selected locomotion or
idle base for an exact in-game result.

### Level rendering limitations

Resistance 3's game-specific foliage sprite cards and placements are
imported with their authored packed normals driving Blender custom-normal
shading. Card centers, signed corner offsets, and both opaque runtime words
are preserved as point attributes, but runtime wind and camera-facing
billboarding are not reproduced. UFrag terrain imports its painted vertex light,
secondary UV, and paired `0x5400` baked/`0x5410` directional zone lightmaps
from the matching `lighting.dat` asset. R3 Ties likewise import their painted vertex
light, optional UV2, and per-instance paired lighting. The game's
exposure is unknown, so lightmaps are shown
[relative to the level's open areas](formats/resistance_3.md#lightmap-brightness).
Surfaces close to strong lamps can lose texture detail, because their color is limited
to white. On the nine levels we measured, up to 10% of the lit area is that bright. Ties
without a lightmap do not get their baked light per vertex. Terrain with two blended materials
shows only the first. Tie maps use two
equal-layout level-wide atlases downsampled by four in each dimension to
preserve mesh sharing and avoid thousands of Blender images and materials.
The directional atlas is composed with the verified radiosity-normal-map
basis; it is not treated as RGB color. Dynamic scene lighting remains a
separate unsupported feature. Shrub meshes and placements use the shared R2
layout and preserve their verified position-W, height-weight, and
runtime-remap values as point attributes. Their exact runtime deformation use
is not reproduced, and the stream contains no authored normal or tangent.
R2/R3 regional `collision.dat` section `0x2900` is decoded for terrain and
Tie collision, including triangle meshes and primitive groups. The associated
`0x8200` and `0x8300` sections remain unclassified and are not imported;
current evidence indicates that the recoverable geometry does not depend on
them. Dynamic gameplay Moby collision is still represented by each Moby's
separate optional collision helpers rather than duplicated into the level
collision Collection. VFX and cubemaps are also not imported. Terrain, Tie
placement, and gameplay Moby placement are supported.

## Resistance 2

### Shrubs and foliage

Foliage `0xA000` sprite buffers, `0xA200` descriptors, and
`0x7400`/`0x7440` placements are imported with shared mesh datablocks and
masked materials. The first authored LOD is expanded into static cards.
Shrub `0xB300`/`0xB400` meshes and `0x7500`/`0x7540` placements are likewise
imported with shared mesh datablocks and their source masked materials.
Their verified position-W, height-weight, and runtime-remap fields are
preserved as point attributes. Foliage preserves its card centers, corner
offsets, authored normals, and opaque runtime words as point attributes, and
the authored vectors drive Blender custom-normal shading. Runtime wind and
camera-facing foliage billboarding are not reproduced.

### Gameplay Mobys are static in level imports

An entire level can contain many copies of dynamic assets. Level import shares
mesh datablocks and applies placement transforms, but does not duplicate an
armature and Action library per gameplay instance. Import the individual Moby
to edit its rig and animation set.

### Animation overlays

Ordinary R2 clips, packed clips, quantization shifts, and additive composition
are decoded. Additive subset controls use the full skeleton layout, and blend
masks keep bones outside an overlay at their underlying pose. Some weapon/fire
and hit clips were authored for runtime layering over a locomotion or idle
Action. They are composed over the bind pose for standalone Blender playback,
so their upper-body pose may not match the final in-game layered result until
base-clip associations are documented.

### Root motion and animation metadata

The animation header's root-motion pointer is not decoded. It is zero in the
2,585 clips sampled from four available level caches, so no exercising R2
asset is available for an independent implementation. Linear-speed metadata
is present in many headers but is not applied or exposed on Blender Actions.

### Bone names

This R2 chain does not expose a reliable bone-name table. Blender bones use
stable `bone_NNN` names and retain the original index/flags as properties.

### Materials

The default material mode supports diffuse textures, reconstructs BC3 and RG8
tangent-space normals, and uses verified channels from R2's packed third map:
red gloss becomes roughness and nonzero blue masks the corresponding diffuse
color into emission. The default-off **Enhanced source materials** preference
additionally applies safe source color factors. Additive materials (blend mode
2), such as shields, lenses, and glows, always apply theirs. An additive glow
without a packed map is lit by the scene, so it is dark in an unlit scene. Cycles
draws black patches where a view ray crosses more transparent layers than the
scene's transparent bounce limit. Where two overlays (blend modes 1 and 3) share
their triangles, Cycles draws only one of them; EEVEE draws both. This is most
common on R3 terrain. Clear additive shells can show glossy rims. Source alpha
modes are handled in both paths. The preference affects future imports only and
does not change the scene render engine.

BC3 albedo alpha is sampled as an independent packed channel. This preserves
RGB under zero-alpha texels for opaque materials while still exposing the
same alpha channel to authored mask and blend modes.

Tie and terrain vertices store light and coverage together. The coverage fades
overlays into the surface below. The light is left out because it turns some props
black on one side, and R2 lightmaps are not imported.

Packed green remains disconnected because the public `useSpecular` bit is
absent from every shader in the whole-disc corpus. Standard R2 detail maps
compose only when flag `0x10`, an active signed-remap sampler, finite
vector-4-Z scale, and a packed-alpha mask are all present. Slot-only and
incomplete records remain unconnected Non-Color data. Foliage uses a distinct
material-vector family. Its shader textures remain available, but the unsafe
family-specific vectors are not interpreted as ordinary surface color
controls.

The source of any additional emission tint and intensity within the six
`0x5000` material vectors is not yet proven. Emissive color therefore uses the
verified diffuse hue and packed-blue mask at strength `1.0`; the raw material
control word and vectors are preserved as Blender custom properties for later
refinement.

Shader `0x19ECCFD6FFE54E65` is R2's source-authored default pink placeholder.
Its magenta texture is present and correctly decoded, but the game data does
not identify the materials the affected asset faces were intended to use.
The importer preserves and labels it rather than applying a speculative
global replacement.

Some shaders contain stale texture IDs even though another shader references
the intended payload through the same authored lookup path. The importer
prefers selected-level/global path aliases over sibling-only aliases and
accepts a domain only when all of its available candidates decode identically;
conflicting candidates are reported as ambiguous instead of being guessed.

### Cross-level texture dependency scope

The global per-TUID texture layout is supported when the global archives are
available beside an extracted `packed/levels` tree. Some multiplayer/co-op
level shaders reference exact texture IDs stored in different level archives.
With a configured ISO, the R2 ownership index now prepares only the verified
sibling pairs needed by that selected level and records them in cache
provenance.

A manually selected extracted source has no ISO from which to prepare a
missing owner. It can still use provenance-approved or manually co-located
sibling pairs and byte-identical authored-path aliases. References absent from
all of those domains remain reported and receive a deterministic placeholder.
Non-USA or modified discs must regenerate their local import catalog before
automatic owner preparation; an index whose disc identity or payload
fingerprints conflict is rejected rather than guessed.

### Asset Browser cache scope

Asset Browser generation caches the Mobys, Ties, supported Shrub and Foliage
assets, and verified Materials referenced by one selected level and game at a
time.
Rebuild additional levels to add their assets. R2/R3 global TUIDs resolve to
one canonical game-wide entry even when multiple generated levels reference
them; RFoM/TOD identities remain level-scoped because their numeric IDs
repeat.
Level terrain and placed-instance scenes remain direct imports rather than
Asset Browser entries. Moby Actions can be included as standalone assets
under per-Moby catalogs, but are disabled by default because they
substantially increase generation time and cache size. An Action remains
skeleton-specific; use it with the source Moby rig identified in its metadata,
or use **Import One Animation...** to create the compatible rig automatically.

Cache generation remains selected-level only; there is no full-disc batch
queue. The modal worker reports progress and supports cancellation before its
atomic commit. Older schema-1 R2/R3 caches are migrated one level at a time
when those levels are regenerated.

Cached assets record a fingerprint of the importer that built them.
Regenerating a level after updating the extension rebuilds its assets instead
of reusing them. Existing caches keep their old contents until then.

Generated models, packed textures, and previews are local derivatives of the
user's game data. They are intentionally excluded from extension packages and
must not be redistributed.

### Importing a shader again

Assets that share a shader share one material, also across separate imports.
Changes you make to that material are kept until you import the shader with
another **Enhanced source materials** setting or with an updated extension.
Then the material is rebuilt and your changes to it are lost. To keep an
edited material, give it a different name.

If a commit is cut off by a power loss, or if Blender and its worker are both
ended by force, nothing puts the older cached assets back automatically. They
remain in `.asset-cache-staging-*/_backup` in the cache directory, where
`journal.json` lists the original location of each numbered entry.

### Import catalog labels

R2 stores a source entity path in Moby section `0xD200`, Tie section `0x3410`,
and Shrub section `0xB700`. The bundled USA catalog includes 4,207 named
Mobys, Ties, and Shrubs on the tested disc, plus 26 deterministically named
Foliage assets and 3,355 Materials. Selector labels turn the final path
component into a readable display name, while the full source path, kind,
TUID, and owner levels remain in the tooltip.

These are internal source names, so abbreviations, duplicate basenames, and
development-era labels remain. Existing schema-1 local catalogs without the
optional `names`, `shrubs`, `foliage`, or `materials` fields remain valid and
use deterministic TUID labels for unnamed assets until regenerated from an
ISO.

The sidebar asset search popup lists every asset that passes the kind, level,
and path filters, sorted by name. Blender's search popup matches the typed
text against labels only; use the sidebar path filter to search source paths
or TUIDs. Duplicate-name suppression defaults on and compares readable basenames after filtering; the
USA catalog has three such collisions but no duplicate complete self-paths.
Disable the preference to expose every TUID. TUID and owner-level label
suffixes are also optional and default off.

### Blender platform coverage

Package installation, registration, meshes, UVs, standard and enhanced
materials, packed images, armatures, weights, Action slots, vegetation point
attributes and custom normals, terrain, placements, collision Collections,
save, and reopen were validated with Blender 5.2.2 LTS on Windows.
Resistance 3 validation includes a textured animated Moby, 18 Actions, a full
campaign level, and the global texture bundle. A representative Resistance 2
advanced material also compiled in an isolated Cycles render without changing
the imported scene's engine. Burning Skies validation covers skinned and
armature-only model imports plus the evidence-only animation and native
collision corpora. Linux, macOS, and later Blender releases have not yet been
exercised.
