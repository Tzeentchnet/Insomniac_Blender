# Feature Roadmap TODO

Created from the feature-gap review of [README.md](README.md) and
[known issues](docs/known_issues.md). Sections 9 to 11 come from the
[2026-12-28 audit](docs/audit_2026-12-28.md).

Sections 1 to 7 and 9 are complete. Section 10 lists the lighting and terrain
work that can start now, and section 11 lists smaller follow-ups. The unchecked
entries in section 8 and in the last section are separate research projects or
lack evidence.

## Working principles

- Validate format work against real game data from more than one asset or
  level when practical.
- Keep binary reads bounded and reject unsupported layouts explicitly.
- Add synthetic regressions, real-data regressions, and Blender save/reopen
  coverage for new import paths.
- Produce isolated and contextual files under `E:\Tests` for visual changes.
- Do not connect unverified material channels or silently guess ownership.
- Keep Asset Browser generation selected-level only unless that product
  decision is explicitly revisited.

## 1. Expose vegetation in the direct asset catalog

- [x] Extend the catalog schema with backward-compatible `shrubs` and
  `foliage` lists.
- [x] Include Shrub and Foliage pointers during catalog regeneration.
- [x] Preserve R2/R3 game-global identities and RFoM/TOD level-scoped
  identities.
- [x] Use source names where available and deterministic fallback names
  elsewhere.
- [x] Add Shrub and Foliage filters, icons, tooltips, and import dispatch to
  the asset picker.
- [x] Regenerate all four PS3 bundled metadata catalogs and document the
  resulting counts.
- [x] Test isolated direct imports for every supported game and vegetation
  kind.
- [x] Correct the direct-import README workflow to include RFoM.

## 2. Add Tools of Destruction Shrubs

### Format investigation

- [x] Inventory TOD levels containing `0x9540` Shrub placement containers.
- [x] Identify the Shrub lookup table and geometry owner.
- [x] Determine whether geometry is embedded in `main.dat`, stored in another
  level resource, or uses a V1/V2 hybrid layout.
- [x] Verify vertex, index, material, and transform layouts across multiple
  levels.
- [x] Record exact counts and format findings in the TOD format documentation.

### Implementation

- [x] Expose `AssetKind.SHRUB` pointers and deterministic identities.
- [x] Implement Shrub source naming or a deterministic fallback.
- [x] Implement bounded Shrub geometry and material decoding.
- [x] Decode `0x9540` placements and remove the unsupported-instance warning.
- [x] Reuse meshes across placements.
- [x] Integrate TOD Shrubs with standalone import, level import, and the Asset
  Browser cache.

### Validation

- [x] Add synthetic geometry, material, transform, and invalid-input tests.
- [x] Add real-data count and finite-transform regressions.
- [x] Run the portable and Blender test suites.
- [x] Save and reopen isolated and contextual Blender review files.
- [x] Confirm masked leaves, orientation, scale, terrain placement, and exact
  persisted object/mesh counts.

## 3. Compose R3 directional and shadow maps

- [x] Correlate `0x5410` resources with their `0x5400` baked-lightmap owners.
- [x] Determine channel semantics and UV relationships.
- [x] Establish whether the map modifies baked light, vertex light, direct
  light, or a separate term.
- [x] Compare candidate compositions against known in-game terrain and Tie
  references.
- [x] Implement only the verified composition, without speculative fallback.
- [x] Cover terrain and compact-atlas Tie paths independently.
- [x] Add material-node and Blender persistence regressions.
- [x] Produce before/after visual-review scenes.
- [x] Treat dynamic scene lights as a separate follow-up feature.

## 4. Resolve R2 cross-level texture dependencies automatically

- [x] Build a metadata-only texture TUID/path-to-owner index during catalog
  generation.
- [x] Persist the ownership index with disc identity and cache provenance.
- [x] Detect and report ambiguous owners or conflicting payloads.
- [x] Prepare only the required sibling archive when a selected level lacks a
  referenced texture.
- [x] Reuse verified extraction caches and existing NTFS hard-link behavior.
- [x] Avoid turning the feature into full-disc Asset Browser generation.
- [x] Test from a clean cache containing only the selected level.
- [x] Verify representative co-op and multiplayer shaders no longer use
  avoidable placeholder textures.

## 5. Add a shared level-collision foundation

### Shared representation

- [x] Define a game-neutral collision mesh and metadata model.
- [x] Add deterministic, non-rendering Blender collision Collections.
- [x] Preserve source groups, material or surface IDs, and instance metadata.
- [x] Reuse mesh datablocks for repeated collision geometry.

### Game backends

- [x] Investigate and implement the R2/R3 level-collision layout first.
- [x] Decode TOD's separate non-IGHW `collision.dat` format.
- [x] Decode RFoM's `ps3levelcoll.dat` format.

### Validation

- [x] Add bounds, index, transform, and malformed-record tests.
- [x] Verify representative terrain, static-prop, and gameplay collision.
- [x] Validate saved-file persistence and export-oriented mesh integrity.

## 6. Decode RFoM secondary gameplay groups

- [x] Inventory the six skipped gameplay groups across representative levels.
- [x] Identify each group's count, stride, identity lookup, and transform
  layout.
- [x] Classify records as renderable Mobys, markers, triggers, or effects.
- [x] Route only proven renderable Moby records through the shared static
  placement importer.
- [x] Preserve source group names and instance metadata.
- [x] Add exact-count and placement regressions.
- [x] Produce a contextual level review showing newly recovered objects.

## 7. Implement material refinements as verified families

- [x] Select one evidence-backed family at a time.
- [x] Investigate R3 frozen overlays.
- [x] Investigate R3 dissolve and gradient effects.
- [x] Investigate fire, pickup-sheen, and related effect-slot families.
  - [x] Classify the runtime-driven R3 on-fire family.
  - [x] Classify the runtime-driven R3 flash/pickup-sheen family.
  - [x] Classify the runtime-driven R3 weapon-upgrade family.
- [x] Verify R2/R3 detail-map scale and composition.
- [x] Investigate Shrub packed vertex metadata.
- [x] Investigate authored Foliage normals and billboarding.
- [x] Require a shader/TUID fixture, an in-game reference, and a visual review
  before enabling any new family by default.

## 8. Advance experimental Burning Skies support

- [x] Decode skin-weight ownership and influence normalization.
- [x] Import skinned SMFs as working armatures rather than static bind-pose
  geometry.
- [x] Investigate animation containers only after skinning is validated.
- [x] Expand collision-family coverage.
- [ ] Keep level, cutscene, and effect support as separate research projects.

## 9. Fix the 2026-12-28 audit findings

- [x] High-severity findings H1 to H8.
- [x] Medium-severity findings M1 to M12.
- [x] Low-severity findings L1 to L14.
- [x] Draw additive materials (mode 2) as additive in all four PS3 games, and
  keep soft-edged materials (mode 5) blended.
- [x] Draw overlays (modes 1 and 3) after the opaque surfaces they share
  triangles with.
- [x] Import the vertex coverage of Ties and terrain in TOD, RFoM, R2, and R3.
- [x] Import the vertex light of Ties and terrain in TOD, RFoM, and R3, each at
  its own scale.

## 10. Complete level lighting and terrain

The data for these is located. They are in the suggested order.

- [ ] R3 lightmap brightness scale (Tie placement `+0x64`, UFrag `+0x68`).
  Without it, lightmapped surfaces are too bright or too dark compared with
  each other. See
  [Lightmap brightness](docs/formats/resistance_3.md#lightmap-brightness).
- [ ] RFoM baked lightmaps (`0x5500`), with the lightmap UVs and light color of
  terrain and Ties. Whether the three channels are light directions is not
  proven. See
  [Part 2 of the audit](docs/audit_2026-12-28.md#part-2-what-the-pc-recompilation-adds-for-resistance-fall-of-man).
- [ ] RFoM terrain normals (`+0x10`) and tangents (`+0x14`).
- [ ] Second terrain material: R3 (UFrag `+0x52`, weighted by the vertex
  coverage) and RFoM (region `+0x4E`, whose blend mask is not proven).
- [ ] Baked light per vertex on Ties without a lightmap: R3 (`+0x54`) and RFoM
  (`+0x88`).
- [ ] R2 baked lightmaps, then R2 vertex light. The light alone turns some
  props black on one side.
- [ ] TOD light-direction pool (`0x5410`) and lightmap light scales.
- [ ] R3 frost overlay: dark vertex light should make the snow thicker.

## 11. Audit follow-ups

- [ ] Compare lighting and blending with the running games. Nothing in the audit
  or its fixes has been compared yet.
- [ ] Check the Burning Skies empty-LOD fix (L7) on a decrypted archive.
- [ ] Run the portable test suite automatically. There is no continuous
  integration.
- [ ] Remove the unused `_generate_asset_library_v1` from
  `insomniac_asset_io/blender/asset_cache.py`.

## Explicitly deferred or evidence-blocked

- [ ] Full-disc Asset Browser batch generation: intentionally deferred in
  favor of selected-level generation.
- [ ] R2 root motion: sampled animation root-motion pointers are zero.
- [ ] Automatic Capelli body/head pairing: no embedded relationship is known,
  and the skeletons are incompatible.
- [x] TOD/RFoM retail names: TOD level `DEBUG.DAT` and RFoM `ps3debug.dat`
  tables are decoded (see [extension.md](docs/extension.md)).
- [x] Regenerate the bundled TOD catalog with `DEBUG.DAT` prototype names.
- [x] TOD/RFoM gameplay class names from the game-wide enum tables, and the
  TOD collision "no wall jump" flag (extension.md items 3 and 12).
- [x] TOD collision material names from `kMaterialID`, and the interleaved
  collision vertex slot order.
- [x] TOD gameplay context: volumes, paths, Clues, controllers, pods, areas,
  and scents (extension.md item 5).
- [x] TOD/RFoM level lighting and fog: ambient, two directional lights, fog
  range, and bloom settings (extension.md item 8).
- [x] TOD baked lightmaps on Ties and UFrags (extension.md item 6).
- [x] TOD/RFoM environment cubemaps (extension.md item 7).
- [x] TOD animated UVs (extension.md item 9).
- [x] TOD sky shells (extension.md item 10).
- [ ] RFoM sky: its `0x8160`/`0x8170` shell records are `0x10` bytes.
- [x] TOD Tie shader use bits and constant vectors as material metadata
  (extension.md item 11).
- [ ] R2/R3 gameplay class names: the `BUILT/GAME/DEBUG.DAT` enum table is
  present, but the class number has not been located in their Moby records.
- [ ] Global R3 effect-slot wiring: the slots contain unrelated runtime
  families and must be handled individually.
- [ ] Runtime vegetation wind: lower priority than static geometry,
  materials, normals, and placement correctness.
- [ ] Broad VFX, audio, and cutscene import: separate domains requiring their
  own format investigations.
