# Resistance: Fall of Man formats

This adapter targets the USA `BCUS98107` v01.00 retail disc. It validates
`TITLE_ID` and `VERSION` from `PARAM.SFO` before extracting data.

No game payloads are distributed. The bundled metadata catalog contains
36,321 level-scoped references across 41 levels: 5,556 Mobys, 6,714 Ties,
184 Shrubs, 103 Foliage assets, and 23,764 Materials.

## Archive topology

Most retail assets are entries in `PS3_GAME/USRDIR/GAME.PSARC`, a 6.5 GB
zlib PSARC on the tested disc. The archive contains level resources under:

```text
packed/levels/<level>/
```

The add-on opens `GAME.PSARC` as a bounded seekable view over its ISO9660
extents. It reads the PSARC table of contents and decompresses only these
entries for the selected level:

- `ps3levelmain.dat`
- `ps3levelverts.dat`
- `ps3leveltexs.dat`
- `ps3levelcoll.dat`
- `ps3gameplay.dat`

This avoids copying the complete archive. Catalog generation extracts only
`ps3levelmain.dat`.

`ps3levelmain.dat` and `ps3levelverts.dat` are big-endian IGHW 1.1 files.
`ps3leveltexs.dat` is a raw payload file. `ps3gameplay.dat` is a big-endian
IGHW 0.2 file with buffer-mode sections.

## Level-local identities

| Kind | Reader identity |
|---|---|
| Moby | `u16` class ID at Moby header offset `0x1A` |
| Tie | byte offset of its `0x3400` header |
| Material | index in `ps3levelmain.dat:0x5001` |
| Texture | byte offset of its `0x5300` metadata record |

The values repeat between levels. Catalog identifiers therefore use
`KIND:level:VALUE`.

No prototype name table is known. The reader uses deterministic
`Moby_XXXX`, `Tie_XXXXXXXX`, and `Material_XXXX` asset names.

### Gameplay names (`ps3debug.dat`)

Every level ships `packed/levels/<level>/ps3debug.dat` (IGHW 0.2) in
`GAME.PSARC`. Section `0x25500` holds `{u32 start, u32 count}`. Each `0x10`
record at `start` is `{u32 name, u32 guid string, u32 local index, u32 kind}`.
The kinds map to the `GameplayInstances` descriptors:

| Kind | Descriptor | Family |
|---:|---|---|
| `0` | `+0x40` | gameplay Mobys |
| `1` | `+0x50` | paths |
| `2` | `+0x60` | trigger volumes |
| `3` | `+0x70` | effects |
| `6` | `+0x80` | markers |
| `4` | `+0x90` | Moby groups |
| `5` | `+0xA0` | areas |

Kinds `7` and `8` occur twice each on `level112` and `level110` and have no
decoded family. On all 37 single-group levels, every family's count equals
its descriptor count and the local indices are exactly `0..n-1`. Alignment
was checked three ways. Each area's debug name equals the name stored in its
own record (for example 206 of 206 on `level40`). Name tokens predict the
referenced Moby class: `fast` gives class 1674 in 91% of records and
`health` gives 1761 in 83%, falling to 17% and 23% when the alignment is
shifted by ten records. Paths are named `..._PATH_n`.

The four levels with several gameplay groups (`level200`, `level210`,
`level220`, `level230`) have one table for all groups, so local indices
repeat. The reader decodes only the first group there and keeps numeric
names. Elsewhere it renames gameplay objects and stores
`insomniac_source_guid`; the numeric identity and `insomniac_gameplay_index`
are unchanged.

## Mobys

Section `0xD100` contains `0xC0`-byte Moby V1 headers.

| Header offset | Type | Meaning |
|---:|---|---|
| `0x00` | `vec3 + f32` | bounding sphere |
| `0x14` | `u16` | bone count |
| `0x16` | `u16` | animation count |
| `0x18` | `u16` | bangle count |
| `0x1A` | `u16` | Moby class ID |
| `0x20` | `u32` | skeleton pointer |
| `0x24` | `u32` | inline animation pointer table |
| `0x28` | `u32` | bangle table |
| `0x34` | `u32` | raw index-payload base |
| `0x38` | `u32` | raw vertex-payload base |
| `0x3C` | `f32` | mesh position scale |

Bangles contain a primitive-table pointer and `u32` primitive count. RFoM
primitive records have stride `0x20`:

| Primitive offset | Type | Meaning |
|---:|---|---|
| `0x00` | `u16` | material index |
| `0x02` | `u16` | vertex count |
| `0x04` | `u16` | index count |
| `0x06` | `u8` | bone-palette count |
| `0x07` | `u8` | vertex format |
| `0x08` | `u32` | index offset in `u16` units |
| `0x0C` | `u32` | vertex byte offset |
| `0x10` | `u32` | bone-palette pointer |

Moby geometry addresses raw `ps3leveltexs.dat`. Static vertices have stride
`0x14`; skinned vertices have stride `0x1C`. The shared semantic mesh decoder
handles signed scaled positions, half-float UVs, palettes, and weights.

Positions are `raw * scale * 0.9144`: Mobys are authored in yards, like their
placements. The bounding sphere, skeleton bind translations, and animated
translations use the same unit and conversion. Two measurements show this.
Copies of `Moby_072C` placed flush on `level60` sit 0.9995, 1.0009, and 1.0015
mesh extents apart on the three axes, in the placement's own unit. Props stored
both as a Moby and as a Tie, matched by their UVs, have the same raw size in 66
of 74 cases on four levels, and Ties are in yards. TOD differs: its Mobys are in
meters.

## Inline animations

Each Moby header points to an array of absolute
`ps3levelmain.dat` animation pointers. The control headers, skeleton records,
quantized tracks, and additive subset bone-count behavior use the shared old
PS3 animation structures.

RFoM has a dedicated playback profile. It does not apply the Tools of
Destruction 8-bit `<< 2` transform or pair-frame reduction, and it does not
treat flag `0x0200` as the later Resistance delta-position/scale convention.

## Ties

Section `0x3400` contains `0x40`-byte Tie V1 headers:

| Header offset | Type | Meaning |
|---:|---|---|
| `0x00` | `u32` | primitive table |
| `0x08` | `u16` | primitive count |
| `0x10` | `u32` | vertex-buffer byte offset |
| `0x14` | `u32` | lightmap UV stream offset |
| `0x18` | `u16` | authored Tie ID |
| `0x20` | `vec3` | per-axis position scale, in yards |

Positions are `raw * scale * 0.9144`. Placements are converted by the same
factor, so both must be: each placement's stored bounding sphere is filled by
the unconverted mesh at a scale of exactly `1.000`.

Tie primitives have stride `0x20`. The material index is at `0x00`, index
offset/count at `0x04`/`0x08`, vertex count at `0x0A`, and the local
`0x14`-byte vertex index at `0x0C`. Geometry comes from
`ps3levelverts.dat:0x9000` and `0x9100`. The `u16` at `0x0E` and bit 0 of `0x10` are for
the [baked light](#baked-light).

### Vertex light and coverage

Tie and terrain region vertices store a painted light and a coverage in the `i16` at
`+0x06`, with the same calculation as
[Tools of Destruction](ratchet_tod.md#vertex-light-and-coverage). Light runs from 0 to
2 in steps of `1/128`, and coverage from 0 to `127/128`. ReLunacy reads both values
from RFoM Ties and regions too. We had no decrypted executable to check that against.
The numbers below are from all 41 levels.

**Light.** 20,290 of 38,204 Tie meshes and 35,146 of 98,948 regions have a light other
than `1.0`:

- On opaque Ties, 35% of the vertices are darker than `1.0` and 9% are brighter.
- It agrees on both sides of 89% of the seams between painted Tie meshes and 92% of
  those between painted regions.
- No RFoM texture has a gamma bit set (bits 20 to 23 of the texture record's address
  word at `0x08`: 0 of 23,764 albedo maps and 0 of 53,534 lightmaps). The PC
  recompilation's 2,299 recorded render states do not write sRGB either. This means
  the game multiplies the values as stored, unless its shaders convert them, which we
  could not check. The importer therefore gives the painted light the sRGB curve, as
  for TOD.
- The importer multiplies the base color and the emission by it. That emission is
  included follows ReLunacy's account of the engine. It was not checked on RFoM.

**Coverage.** This is the alpha of blended surfaces:

| Mode | Tie meshes that fade | Regions that fade |
|---:|---:|---:|
| `1` | 323 of 737 | 3,239 of 5,395 |
| `2` | 0 of 24 | none exist |
| `3` | 146 of 157 | 66 of 68 |
| `4` | 14 of 865 | 0 of 930 |
| `5` | 16 of 595 | 6 of 2,131 |
| `6` | 89 of 564 | 52 of 137 |

Soot and grime overlays lie flat on the wall beneath them and fade this way. The
level20 overlay `0x16C` (mode 3, an opaque near-black BC1 map) has a coverage of `0` on
its edges. Without it, the overlay draws as a hard black band.

Opaque materials ignore the coverage. Cutouts (mode `4`) use it, unlike TOD's. All 14
that fade are the same prop in 14 levels. A small part of it (46 of 398 vertices) has a
coverage of `0` and is hidden.

## Materials and textures

Section `0x5001` contains `0x80`-byte Material V1 records:

| Offset | Type | Meaning |
|---:|---|---|
| `0x00` | `vec4` | color factor |
| `0x1C` | `u8` | specular, gloss, normal, and detail flags |
| `0x1D` | `u8` | blend mode |
| `0x20` | `u32[4]` | albedo, normal, packed, and detail texture pointers |
| `0x30` | `vec4[5]` | raw material parameters |
| `0x50` | `f32[3]` | parallax scale, parallax bias, and detail-map UV tiling |

Texture references are byte offsets of `0x5300` records. The reader retains
the complete four-byte material control word and all five parameter vectors.

The vector at `0x00` matches R2's vector 0. On all 633 level20 materials its
fourth value is `1`, 99% have all values within `[0,1]`, and 76% are white. The
shell that R2 calls `craftmatic_ball_alpha` has the same texture and the same
`0.039` gray in both games. The importer applies it to additive materials only.

The values at `0x50` match TOD's. Tiling is `4` on 97% of the materials without a
detail map and varies on the others.

| Blend mode | Blender alpha mode |
|---:|---|
| `0` | opaque |
| `2` | additive |
| `4` | masked |
| other | blended |

Mode `2` covers scope and headlamp lenses, lantern panes, and the clear shells
over character eyes. Many of these have a black albedo or a black color factor
with full alpha, which adds nothing to the image except highlights. Blending
would draw them as solid shapes.

Mode `5` corresponds to TOD's soft-edged mode. RFoM uses it for motion-blur discs
and glass whose alpha is a gradient, so it is blended, as in the other games. Modes `1` and `3` are drawn as overlays on the opaque surface,
as described in the [Resistance 2 format notes](resistance_2.md). None of these
modes has been compared with the running game.

Section `0x5300` contains `0x20`-byte Texture V1 records. Pixel offset, mip
count, full format byte, width, and height are at `0x00`, `0x04`, `0x06`,
`0x18`, and `0x1A`. Pixel payloads are in `ps3leveltexs.dat`. The tested
level uses `0x81`, `0x85`, `0x86`, `0x87`, `0x88`, and `0x8B`, all handled
by the shared R8, A8R8G8B8, DXT1/3/5, and RG8 decoders.

## Terrain and placements

Section `0x6200` contains `0x80`-byte region meshes. Region position and
primary material index are at `0x40` and `0x4C`. Index offset, vertex offset,
index count, and vertex count are at `0x54`, `0x58`, `0x5C`, and `0x5E`.

Region vertices have stride `0x1A`. Because the shared `TerrainMesh` output
does not carry a separate region transform, positions are baked as:

```text
(signed_position + region_position) * 0.9144 / 256
```

The fourth value of the position, at `+0x06`, is the painted
[vertex light and coverage](#vertex-light-and-coverage). The material UV is at `+0x08`,
and the [baked light](#baked-light) at `+0x0C` and `+0x18`. The packed normal at `+0x10`
and tangent at `+0x14` are not imported.

Section `0x9300` contains `0xC0`-byte Tie placements. A row-major 4x4 matrix
begins at `0x00`; the Tie header pointer is at `0x8C`. Translation is
converted from yards to meters.

## Baked light

A surface has a light vector and a light color. The game multiplies the texture by:

```text
color * scale * max(dot(normal, vector), 0)
```

Surfaces with a lightmap take the vector from it, and the others from their vertices. The
color is always stored per vertex. ReLunacy published most of these fields. The numbers
below are from all 41 levels of our disc.

### Lightmaps

Section `0x5500` contains `0x20`-byte records with the layout of the Texture V1 records:

- The low two bits of `0x07` select the pixels. `1` is `ps3leveltexs.dat`, and `2` is
  section `0x9950` of `ps3levelmain.dat`, with offsets from the start of the section.
  1,369 of the 53,534 records use the second one.
- The formats are `0x84` (4,227 records), `0x85` (16,155), and `0x86` (33,152).
- The low half of the word at `0x10` is `0xAAB4` on every record. It tells the GPU to
  swap green and blue. The importer skips records with another value.
- The address word at `0x08` is `0x30303` on every record: UVs outside the map repeat its
  edge.

After the swap, the channels are a tangent-space vector:

| Channel | Meaning |
|---|---|
| red | `X = 2 * red - 1` |
| green | `Y = 1 - 2 * green`, inverted as in the normal maps |
| blue | `Z`, from `0` to `1`: the light on a surface without a normal map |

### Light colors

Two bytes hold the parts of the luma that come from red and green:

```text
color = (b0 / 0.299, b1 / 0.587, (1 - b0 - b1) / 0.114)     with b0 and b1 divided by 255
```

The luma is therefore always `1`. The importer raises a negative blue to `0`.

### Terrain

| Location | Meaning |
|---|---|
| Region `u16 +0x62` | lightmap index, `0xFFFF` for none |
| Region `f32 +0x74` | light scale |
| Vertex half x 2 `+0x0C` | lightmap UV |
| Vertex `u8` x 2 `+0x18` | light color |

10,953 of 98,948 regions have no lightmap. Their vertices have the light vector in the
three bytes at `+0x0C` instead. The third byte divided by 255 is `Z`.

### Ties

| Location | Meaning |
|---|---|
| Header `u32 +0x14` | start of the lightmap UVs in `0x9000`, one half x 2 per lightmapped vertex |
| Primitive `u16 +0x0E` | number of lightmapped vertices before this primitive |
| Primitive `u8 +0x10`, bit 0 | the primitive can use a lightmap |
| Placement `u16 +0x80` | lightmap index, `0xFFFF` for none |
| Placement `u32 +0x84` | light colors, 2 bytes per lightmapped vertex |
| Placement `u32 +0x88` | light words, 4 bytes per other vertex |
| Placement `f32 +0x98` | light scale of the primitives that can use a lightmap |
| Placement `f32 +0x9C` | light scale of the others |

Both streams are in `ps3leveltexs.dat`. A primitive with a lightmap reads the light colors
from its `+0x0E` value on. The others read light words from their first vertex on, less
the `+0x0E` value if the placement has a lightmap. A placement without one has light words
for all its vertices. 72,043 placements have a lightmap and 50,834 do not.

The first two bytes of a light word are the vector as 5, 5, and 6 bits, and the last two
are the light color. `Z` is the low 6 bits of the second byte divided by 64.

Many placements share a flat gray lightmap (1,354 on level20). It mostly appears on Ties
where no primitive uses a lightmap. Where one does, the result is a light of 1.00 to 1.02,
the game's neutral value.

### Evidence

We compared the light on both sides of 113,966 seams between surfaces with clearly
different scales:

- **Scale.** The brightness differs by a factor of 1.24 (median) with the scale, 1.64
  without it, and 2.04 with shuffled scales. On most levels the best exponent is 0.95 to
  1.05, so the scale is linear. Seven levels disagree or are unclear (21, 22, 40, 41,
  52, 80, and 290). The scale applies to the length of the vector only. Our audit had
  rejected `+0x74` because it scaled the raw red and green values too.
- **Direction.** Where the surfaces have different tangents, the light directions are 17
  degrees apart. Without inverting green it is 28 degrees, and 64 with shuffled pairs.
- **Color.** The median difference is `0.000`, against `0.069` for shuffled pairs.
- **Vertex light.** It agrees with lightmaps nearby: a factor of 1.32 on terrain, and 1.5
  between Tie parts with and without a lightmap. Shuffled, it is 1.9 and 2.9.

### Import

- Terrain has the color and scale in the point attribute `InsomniacBakedLight`.
- Ties share their meshes, so their vertex light is in an image, with a tile for each
  placement. The UV map `LightTileUV` and two properties of the object select the tile.
- The multiplication uses the stored values, as in the game. The material converts the
  color for it and back.
- We do not know the game's exposure. As for
  [Resistance 3](resistance_3.md#lightmap-brightness), light is shown relative to the
  level's bright areas, and the result is limited to `1`. The level root stores the
  reference in `insomniac_lightmap_reference`.
- The direction of vertex light is not used. It is applied as on a surface without a
  normal map.

None of this has been compared with the running game.

## Shrubs and foliage

Section `0xC700` contains `0x30`-byte shrub mesh records. Vertex-buffer byte
offset, index-buffer `u16` offset, index count, and material index are at
`0x00`, `0x04`, `0x08`, and `0x20`. Shrub vertices have stride `0x10`:
four half-float position components, four color bytes, and two half-float UV
components. Position XYZ is converted from yards to meters.

Section `0xC650` contains one open-ended shrub placement container. Its
instance count/offset and cluster count/offset are at `0x00`/`0x04` and
`0x08`/`0x0C`. Each `0x50`-byte cluster contains four local ranges at
`0x40`, an instance base at `0x48`, and a 16-bit shrub mask at `0x4C`.
Set mask bit `i` selects shrub record `15 - i`. The referenced `0x40`-byte
instance records contain world-space position, uniform scale, and two basis
rows; the third row is reconstructed with a cross product.

Section `0xC200` contains `0x120`-byte foliage descriptors. Direct
`0x5300` texture-table ordinal, shared index-buffer offset, branch vertex
offset, and sprite vertex offset are at `0x08`, `0x10`, `0x18`, and `0x40`.
Foliage does not route this value through the ordinary `0x5001` material
table. The importer builds a dedicated double-sided, alpha-masked material
from the selected texture. Four branch LOD ranges begin at `0x20`; the
importer uses the first non-empty range. Branch vertices have stride `0x14`
with half-float position and UV fields.

Foliage sprite LOD metadata begins at `0x44`, the absolute sprite-center
pointer is at `0xB8`, and up to eight sprite ranges begin at `0xC0`.
`0x0C`-byte sprite vertices store half-float corner sizes and UVs. The first
sprite LOD is expanded into ordinary triangle vertices around each authored
center. These are static XY-plane cards: runtime wind and camera-facing
billboard rotation are not reproduced.

Section `0x9700` contains `0xE0`-byte foliage placements. Its matrix starts at
`0x00`, and the pointer to the matching `0xC200` descriptor is at `0xC4`.
Translations and all shrub/foliage vertex positions use the same
`0.9144` yard-to-meter conversion as the other RFoM level geometry.

The `0x25000` gameplay structure points to `GameplayInstances` at `0x20`.
After its 64-byte region name, `GameplayInstances` contains seven
16-byte descriptors. Every descriptor stores a table pointer, record count,
and two zero/reserved words:

| Descriptor offset | Group | Record stride |
|---:|---|---:|
| `0x40` | primary Moby placements | `0x40` |
| `0x50` | paths | `0x10` |
| `0x60` | trigger volumes | `0x90` |
| `0x70` | matrix-backed effects | `0xA0` |
| `0x80` | typed transform markers | `0x30` |
| `0x90` | Moby groups | `0x10` |
| `0xA0` | named areas | `0x60` |

Primary Moby position, ZYX Euler rotation, and class ID are at record offsets
`0x10`, `0x1C`, and `0x3C`. (This "class ID" is the render Moby prototype.)
The first word points to an embedded IGHW 0.2 block whose `0x25200` payload
starts with the `u32` gameplay class number; zero means no block (1,290 of
16,422 primary-group retail records). Gameplay class numbers index the
`kVTGenEnums` row of the game-wide `packed/game/ps3debug.dat` in
`GAME.PSARC`. Its section `0x25500` is `{u32 rows, u32 row count}`, and
each `0x10`-byte row is `{u32 string-offset array, u32 count, u32 count,
u32 flags}`. `kVTGenEnums` has 1,310 entries (38 null), and every classed
retail record resolves to a name (95 distinct classes). Marker payloads use
the same class numbers. Positions are converted from yards to meters and
the records remain the only gameplay family routed through the renderable
Moby importer.

A path record contains a point-table pointer and count at `0x00`/`0x04`.
Points are `vec4` records with stride `0x10`; the retail corpus stores `-1.0`
in every W component. XYZ values are converted from yards to meters and
imported as non-rendering poly curves.

A trigger record contains a row-vector transform at `0x00`, inverse linear
data at `0x40`, Euler rotation at `0x70`, shape kind at `0x80`, and its exact
record ordinal at `0x84`. Kinds `0`, `1`, `2`, and `3` are cuboid, sphere,
cylinder, and pill shapes. Transform translation and linear dimensions are
converted from yards to meters before the trigger is represented by an
in-front, non-rendering empty.

The `0xA0`-byte effect records store an optional embedded-IGHW pointer at
`0x00`, mutually inverse transforms at `0x04` and `0x44`, Euler rotation at
`0x84`, flags at `0x94`, a small class selector at `0x98`, and embedded size
at `0x9C`. When present, the embedded payload must contain section `0x25200`.
The importer preserves the selector, flags, payload size, and converted
transform without interpreting the opaque payload body.

The `0x30`-byte marker records store a required embedded-IGHW pointer at
`0x00`, position/ZYX rotation/scale at `0x04`/`0x10`/`0x1C`, and payload size
at `0x28`. Their class identity is the first `u32` in embedded section
`0x25200`; it is not assumed to live at a fixed byte offset within the
embedded file. These IDs share occasional numeric values with local Moby
classes but do not form a renderable Moby identity namespace, so markers are
imported only as contextual empties.

A Moby-group record points to packed pairs of big-endian `u16` values. Each
pair is a one-record half-open range `(end, start)` where `end == start + 1`;
`start` is the primary-Moby index. Named-area records contain path and trigger
member-table pointers at `0x00`/`0x04`, a 64-byte name at `0x08`, member
counts at `0x48`/`0x4C`, and flags at `0x50`. All memberships are validated
against their owning source group and retained as custom metadata.

Across all 41 USA retail levels, the decoder validates 16,422 primary Mobys,
642 paths with 12,017 points, 6,514 triggers, 4,202 effects, 21,543 markers,
1,869 Moby groups with 13,965 memberships, and 2,340 named areas. The areas
contain 429 path and 3,552 trigger references.

## Level collision

`ps3levelcoll.dat` is a raw big-endian resource rather than an IGHW
container. The selected-level extraction path includes it alongside the
render and gameplay resources. Its geometry header is:

| Offset | Type | Meaning |
|---:|---|---|
| `0x00` | `u32` | record-table offset, always `0x80` |
| `0x04` | `u32` | exact record count |
| `0x08` | `u32` | prototype-blob offset |
| `0x0C` | `u32` | prototype-blob length |
| `0x20` | `f32` | positive broad-phase quantization value |
| `0x24` | `f32` | reciprocal broad-phase quantization value |
| `0x30` | `u32` | exact prototype-blob end |
| `0x38` | `u32` | format marker `0x75` |
| `0x3C` | `u32` | later runtime spatial-structure offset |

The 41 USA retail levels use broad-phase values from `8.0` through `24.0`;
their paired value is always the reciprocal. Geometry does not require the
post-prototype spatial structures.

Records have stride `0x80`:

| Offset | Type | Meaning |
|---:|---|---|
| `0x00`, `0x10`, `0x20` | padded `vec3` | stored linear-transform rows |
| `0x30` | `vec4` | translation, with W equal to `1.0` |
| `0x40` | `vec4` | bounding-sphere center and radius |
| `0x50` | `vec3` | AABB minimum |
| `0x60` | `vec3` | AABB maximum |
| `0x70` | packed `u32` | family, source index, and component index |
| `0x74` | `u32` | prototype-relative offset |
| `0x78` | `u16` | collision-group value |
| `0x7A` | `u16` | exact aligned prototype extent |
| `0x7C` | `u32` | zero/reserved |

The packed word uses its top four bits for the family, the next 16 bits for
a source index, and the low 12 bits for a component index:

- family `0`: world collision. The packed word and transform are identity;
- family `2`: Tie/static-prop collision. In level20, every non-sentinel
  source index selects the exact `0x9300` Tie placement whose transformed
  basis and translation appear in the collision record;
- family `3`: collision-only placed geometry. Its transform and geometry are
  complete, but no external render or gameplay owner is proven.

Some retail family-2 and family-3 records use source index `0xFFFF`; the
decoder retains that sentinel rather than inventing an owner. Stored `3x3`
bases are transposed into placement matrices. Prototype positions and record
translations are converted from yards with `0.9144`.

All 90,766 referenced retail prototypes use one marker-1 triangle layout:

| Offset | Type | Meaning |
|---:|---|---|
| `0x00` | `u16` | vertex count, at most 512 |
| `0x02` | `u16` | signed-base offset, always `0x50` |
| `0x04` | `u16` | quantization marker, always `1` |
| `0x06` | `u16` | source face count |
| `0x08` | `u16` | aligned face-data offset |
| `0x0A` | `u16` | sentinel `0xFFFF` |
| `0x0C` | `u16` | aligned geometry-data length |
| `0x50` | `i32[3]` | signed base position |
| `0x60` | repeated `u16[3]` | array-of-structures XYZ deltas |

Each coordinate is `(base + delta) * 0.9144 / 1024`. Face words use:

- A: `(word >> 18) & 0x1FF`
- B: `(word >> 9) & 0x1FF`
- C: `word & 0x1FF`
- surface: `word >> 27`

The larger prototype extent includes trailing runtime acceleration data.
Repeated-index, exactly zero-area, and duplicate triangles are removed before
face-domain metadata reaches Blender.

Across all 41 retail files, the decoder validates 446,785 records: 47,191
world, 398,805 Tie, and 789 collision-only placed instances. They reference
90,766 shared meshes with 8,783,640 vertices and 12,837,454 source faces.
After removing 1,695 degenerate and 73,452 duplicate faces, 12,762,307 faces
remain. Observed surface IDs are `0`, `1`, `2`, `4`, `5`, `6`, `7`, `16`,
`17`, and `20`.

Level20 contains 13,291 instances and 2,491 meshes: 995 world meshes, 1,491
Tie meshes, and five collision-only placed meshes. The retained geometry has
252,515 vertices and 363,870 faces.

## Global lighting

`ps3levelmain.dat` section `0x8A00` is one record: `{u32 light-volume
offset (0x80), u32 light-volume count, u32 version (1)}`, ambient colour at
`0x10`, two directional light colours at `0x20`/`0x30`, and unit directions
towards the lights at `0x40`/`0x50`. Its length is `0x80` plus `0x80` per
light volume. The importer creates the two Sun lamps and an ambient World,
as for Tools of Destruction. RFoM has no `0x7100` fog record, and the light
volumes are not decoded. ReLunacy published this layout.

### Environment cubemaps

Section `0x5920` holds `0x20` texture descriptors with the cube bit set.
Payloads are in MAIN memory, relative to section ``0x9950``: six faces in
`+X, -X, +Y, -Y, +Z, -Z` order, each with its full mip chain padded to 128
bytes. RFoM cubes are 64x64 R5G6B5 six-mip cubes (`0x2B00` per face). Face orientation follows the OpenGL cube-map convention:
texels on either side of every cube edge match exactly under it, and differ
under flipped alternatives. The importer decodes mip 0 and adds each cube to
the level World as an unlinked Environment Texture node, resampled to an
equirectangular image in Blender's axes. The cubes are HDR: RGB is a tint
and alpha a shared exponent whose scale and bias are unknown, so alpha is
kept as a channel-packed data channel. ReLunacy published this layout.

## Current limitations

- The family-3 `ps3levelcoll.dat` source table has not been correlated with a
  proven gameplay owner.
- Mobys, Shrubs, and foliage have no baked light in Blender, so they can look too bright
  in dark places.
- The direction of the baked light on vertices is not used.
- The sky is not imported: RFoM's `0x8160`/`0x8170` shell records are
  `0x10` bytes, not Tools of Destruction's `0x20`, and are not decoded.
- Light volumes, renderable VFX, audio payloads, and the opaque
  bodies of embedded gameplay effect/marker payloads are not decoded.
- Shrub vertex colors, vegetation wind, foliage custom normals, and
  camera-facing billboard behavior are not reproduced.
- Prototype assets keep deterministic numeric names; only gameplay records
  carry retail names.

The layouts were checked against the USA v01.00 disc and independently
corroborated with the GPL-3.0 InsomniaToolset and ReChimera implementations.
