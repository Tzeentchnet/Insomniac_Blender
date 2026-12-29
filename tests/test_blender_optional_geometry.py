from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


try:
    import bpy
except ModuleNotFoundError:
    bpy = None


if bpy is not None:
    from mathutils import Matrix, Vector
    from insomniac_asset_io.blender.importer import (
        AssetImportOptions,
        LevelImportOptions,
        _build_mesh,
        import_level,
        import_moby,
        import_static_asset,
        import_tie,
    )
    from insomniac_asset_io.blender.preferences import (
        InsomniacAddonPreferences,
    )
    from insomniac_asset_io.core.collision import (
        CollisionInstance,
        CollisionScene,
    )
    from insomniac_asset_io.core.collision import (
        CollisionMesh as LevelCollisionMesh,
    )
    from insomniac_asset_io.core.errors import FormatError, InsomniacError
    from insomniac_asset_io.games.old_engine_cubemaps import (
        EnvironmentCubemap,
    )
    from insomniac_asset_io.games.old_engine_sky import LevelSky, SkyShell
    from insomniac_asset_io.games.level_environment import (
        LevelBloom,
        LevelEnvironment,
        LevelFog,
        LevelLight,
    )
    from insomniac_asset_io.games.resistance_2.formats import (
        AssetKind,
        CollisionMesh,
        CollisionPrimitive,
        DecodedTexture,
        GameplayArea,
        GameplayClue,
        GameplayClueGroup,
        GameplayEffect,
        GameplayMarker,
        GameplayMobyGroup,
        GameplayPath,
        GameplayRegion,
        GameplayTrigger,
        MeshGeometry,
        MobyAsset,
        PlacedInstance,
        ShaderInfo,
        TerrainMesh,
        TextureInfo,
        TieAsset,
        UvAnimation,
        Zone,
    )


class _Reader:
    warnings: list[str] = []

    def __init__(self, asset):
        self.asset = asset

    def read_moby(self, _tuid):
        return self.asset

    def clear_texture_cache(self):
        pass


class _LevelReader:
    resource_prefix = "fixture"
    asset_prefix = "RFOM"
    game_id = "RESISTANCE_FOM"
    game_label = "Resistance: Fall of Man"

    def __init__(self):
        self.warnings: list[str] = []
        self.collision_scene = CollisionScene()
        matrix = np.eye(4, dtype=np.float32)
        self.zones = [
            Zone(
                tuid=0,
                tie_instances=[],
                terrain_meshes=[],
                shader_tuids=(),
                shrub_instances=[
                    PlacedInstance(
                        asset_tuid=1,
                        instance_tuid=10,
                        name="Shrub_0",
                        matrix=matrix.copy(),
                    )
                ],
                foliage_instances=[
                    PlacedInstance(
                        asset_tuid=2,
                        instance_tuid=20,
                        name="Foliage_0",
                        matrix=matrix.copy(),
                    )
                ],
            )
        ]

    @staticmethod
    def _asset(tuid: int) -> TieAsset:
        return TieAsset(
            tuid=tuid,
            meshes=[
                MeshGeometry(
                    shader_index=0,
                    positions=np.asarray(
                        ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
                        dtype=np.float32,
                    ),
                    uvs=np.zeros((3, 2), dtype=np.float32),
                    indices=np.asarray((0, 1, 2), dtype=np.int32),
                )
            ],
            shader_tuids=(),
        )

    def read_zones(self):
        return self.zones

    def read_shrub(self, tuid):
        return self._asset(tuid)

    def read_tie(self, tuid):
        return self._asset(tuid)

    def read_foliage(self, tuid):
        return self._asset(tuid)

    def read_gameplay_regions(self):
        return [GameplayRegion(name="fixture", moby_instances=[])]

    def read_level_collision(self):
        return self.collision_scene

    def clear_texture_cache(self):
        pass


@unittest.skipUnless(bpy is not None, "Blender Python is not available")
class BlenderOptionalGeometryTests(unittest.TestCase):
    def tearDown(self) -> None:
        for obj in tuple(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        for collection in tuple(bpy.data.collections):
            bpy.data.collections.remove(collection)
        for mesh in tuple(bpy.data.meshes):
            bpy.data.meshes.remove(mesh)
        for material in tuple(bpy.data.materials):
            bpy.data.materials.remove(material)

    def test_optional_geometry_is_excluded_by_default(self) -> None:
        result = import_moby(
            bpy.context,
            _Reader(self._asset()),
            1,
            AssetImportOptions(materials=False, animations=False),
            source_path="fixture",
        )
        asset_collection = result.root.users_collection[0]
        base_object = next(
            obj
            for obj in asset_collection.objects
            if obj.type == "MESH"
        )
        children = {
            child.get("insomniac_geometry_kind"): child
            for child in asset_collection.children
        }
        customization_collection = children["CUSTOMIZATIONS"]
        bangle_collections = tuple(customization_collection.children)

        self.assertEqual(set(children), {"CUSTOMIZATIONS"})
        self.assertEqual(len(bangle_collections), 1)
        self.assertTrue(bangle_collections[0].hide_viewport)
        self.assertTrue(bangle_collections[0].hide_render)
        self.assertFalse(bangle_collections[0].hide_select)
        self.assertEqual(len(base_object.data.polygons), 1)
        self.assertFalse(
            any(
                obj.get("insomniac_damage_permutation")
                or obj.get("insomniac_lod_level")
                or obj.get("insomniac_collision_geometry")
                for obj in bpy.data.objects
            )
        )

    def test_imports_vegetation_as_standalone_collections(self) -> None:
        for kind, tuid, label in (
            (AssetKind.SHRUB, 1, "Shrub"),
            (AssetKind.FOLIAGE, 2, "Foliage"),
        ):
            with self.subTest(kind=kind.name):
                result = import_static_asset(
                    bpy.context,
                    _LevelReader(),
                    tuid,
                    AssetImportOptions(materials=False, animations=False),
                    kind=kind,
                    source_path="fixture",
                )

                collection = result.root.users_collection[0]
                mesh_object = next(
                    obj for obj in collection.objects if obj.type == "MESH"
                )
                self.assertEqual(
                    collection.name,
                    f"RFOM_{label}_{tuid:016X}",
                )
                self.assertEqual(
                    mesh_object["insomniac_asset_kind"],
                    kind.name,
                )
                self.assertEqual(
                    mesh_object["insomniac_asset_tuid"],
                    f"0x{tuid:016X}",
                )

    def test_addon_preferences_default_optional_geometry_off(self) -> None:
        bpy.utils.register_class(InsomniacAddonPreferences)
        try:
            properties = InsomniacAddonPreferences.bl_rna.properties
            self.assertFalse(
                properties["asset_import_damage_permutations"].default
            )
            self.assertFalse(
                properties["asset_import_lower_lods"].default
            )
            self.assertFalse(
                properties["asset_import_collision_geometry"].default
            )
            self.assertFalse(
                properties["asset_import_source_default_parts"].default
            )
        finally:
            bpy.utils.unregister_class(InsomniacAddonPreferences)

    def test_level_vegetation_is_enabled_by_default(self) -> None:
        bpy.utils.register_class(InsomniacAddonPreferences)
        try:
            properties = InsomniacAddonPreferences.bl_rna.properties
            self.assertTrue(properties["level_import_vegetation"].default)
            self.assertFalse(
                properties["level_import_collision_geometry"].default
            )
            self.assertTrue(properties["level_import_environment"].default)
            self.assertTrue(properties["asset_cache_vegetation"].default)
            self.assertTrue(
                properties[
                    "asset_cache_source_default_parts"
                ].default
            )
        finally:
            bpy.utils.unregister_class(InsomniacAddonPreferences)

    def test_level_vegetation_uses_dedicated_collections(self) -> None:
        result = import_level(
            bpy.context,
            _LevelReader(),
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=True,
                gameplay=False,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        level_collection = result.root.users_collection[0]
        child_objects = {
            child.name: tuple(child.objects)
            for child in level_collection.children
        }

        self.assertEqual(set(child_objects), {"Shrubs", "Foliage"})
        self.assertEqual(
            child_objects["Shrubs"][0]["insomniac_asset_kind"],
            "SHRUB",
        )
        self.assertEqual(
            child_objects["Foliage"][0]["insomniac_asset_kind"],
            "FOLIAGE",
        )
        self.assertEqual(result.objects, 3)
        self.assertEqual(result.meshes, 2)

    def test_level_source_names_and_guids_persist(self) -> None:
        reader = _LevelReader()
        reader.provides_source_names = True
        reader.read_asset_name = lambda kind, tuid: (
            "object/plant/test_shrub" if kind.name == "SHRUB" else None
        )
        shrub = reader.zones[0].shrub_instances[0]
        shrub.name = "grass_7"
        shrub.source_guid = "48577f73-3e0a-43e8-b5be-5608b1c28779"
        shrub.class_id = 489
        shrub.class_name = "BreakableBoltCrate_CLASS"
        import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=True,
                gameplay=False,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source_names.blend"
            bpy.ops.wm.save_as_mainfile(filepath=str(path))
            bpy.ops.wm.open_mainfile(filepath=str(path))
            obj = bpy.data.objects["grass_7"]
            self.assertEqual(
                obj["insomniac_source_guid"],
                "48577f73-3e0a-43e8-b5be-5608b1c28779",
            )
            self.assertEqual(obj["insomniac_instance_tuid"], f"0x{10:016X}")
            self.assertEqual(obj["insomniac_class_id"], 489)
            self.assertEqual(
                obj["insomniac_class_name"],
                "BreakableBoltCrate_CLASS",
            )
            self.assertEqual(
                obj.data["insomniac_source_name"],
                "object/plant/test_shrub",
            )
            foliage = next(
                item
                for item in bpy.data.objects
                if item.get("insomniac_asset_kind") == "FOLIAGE"
            )
            self.assertNotIn("insomniac_source_guid", foliage)
            self.assertNotIn("insomniac_class_id", foliage)
            self.assertNotIn("insomniac_source_name", foliage.data)

    def test_mesh_preserves_secondary_uvs_and_point_colors(self) -> None:
        material = bpy.data.materials.new("Terrain")
        geometry = MeshGeometry(
            shader_index=0,
            positions=np.asarray(
                ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
                dtype=np.float32,
            ),
            uvs=np.asarray(
                ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)),
                dtype=np.float32,
            ),
            indices=np.asarray((0, 1, 2), dtype=np.int32),
            secondary_uvs=np.asarray(
                ((0.25, 0.5), (0.5, 0.75), (0.75, 1.0)),
                dtype=np.float32,
            ),
            colors=np.asarray(
                (
                    (0.25, 0.25, 0.25, 0.0),
                    (0.5, 0.5, 0.5, 0.5),
                    (1.0, 1.0, 1.0, 1.0),
                ),
                dtype=np.float32,
            ),
        )

        mesh = _build_mesh("Terrain", (geometry,), (material,)).mesh

        self.assertEqual(
            {layer.name for layer in mesh.uv_layers},
            {"UVMap", "LightmapUV"},
        )
        color = mesh.color_attributes["InsomniacVertexColor"]
        self.assertEqual(color.domain, "POINT")
        self.assertEqual(color.data_type, "BYTE_COLOR")
        self.assertEqual(len(color.data), 3)

        # Byte colors cannot hold light above 1.
        geometry.colors[1, :3] = 2.5
        mesh = _build_mesh("Bright", (geometry,), (material,)).mesh
        color = mesh.color_attributes["InsomniacVertexColor"]
        self.assertEqual(color.data_type, "FLOAT_COLOR")
        self.assertEqual(tuple(color.data[1].color), (2.5, 2.5, 2.5, 0.5))

    def test_mesh_preserves_shrub_metadata_after_reopen(self) -> None:
        material = bpy.data.materials.new("Shrub")
        geometry = MeshGeometry(
            shader_index=0,
            positions=np.asarray(
                ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
                dtype=np.float32,
            ),
            uvs=np.asarray(
                ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)),
                dtype=np.float32,
            ),
            indices=np.asarray((0, 1, 2), dtype=np.int32),
            shrub_position_w=np.asarray(
                (0, 1057, 32767),
                dtype=np.int32,
            ),
            shrub_height_weights=np.asarray(
                (0.0, 0.5, 1.0),
                dtype=np.float32,
            ),
            shrub_runtime_remap=np.asarray(
                (0x00FE, 0x0100, 0x1234),
                dtype=np.uint16,
            ),
        )
        mesh = _build_mesh("Shrub", (geometry,), (material,)).mesh
        obj = bpy.data.objects.new("Shrub", mesh)
        bpy.context.scene.collection.objects.link(obj)
        mesh_name = mesh.name

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "shrub_metadata.blend"
            self.assertEqual(
                bpy.ops.wm.save_as_mainfile(filepath=str(output)),
                {"FINISHED"},
            )
            self.assertEqual(
                bpy.ops.wm.open_mainfile(filepath=str(output)),
                {"FINISHED"},
            )

        persisted = bpy.data.meshes[mesh_name]
        self.assertEqual(
            tuple(
                item.value
                for item in persisted.attributes[
                    "insomniac_shrub_position_w"
                ].data
            ),
            (0, 1057, 32767),
        )
        self.assertEqual(
            tuple(
                item.value
                for item in persisted.attributes[
                    "insomniac_shrub_height_weight"
                ].data
            ),
            (0.0, 0.5, 1.0),
        )
        self.assertEqual(
            tuple(
                item.value
                for item in persisted.attributes[
                    "insomniac_shrub_runtime_remap"
                ].data
            ),
            (0x00FE, 0x0100, 0x1234),
        )
        self.assertEqual(
            persisted["insomniac_shrub_metadata_layout"],
            "POSITION_W_I16,HEIGHT_WEIGHT_F16,RUNTIME_REMAP_LE_U16",
        )
        self.assertFalse(persisted["insomniac_shrub_runtime_wind"])

    def test_mesh_preserves_foliage_metadata_after_reopen(self) -> None:
        material = bpy.data.materials.new("Foliage")
        centers = np.asarray(
            ((0.5, 1.0, 1.5), (0.5, 1.0, 1.5), (0.5, 1.0, 1.5)),
            dtype=np.float32,
        )
        offsets = np.asarray(
            ((-0.5, -1.0, 0.0), (0.5, -1.0, 0.0), (-0.5, 1.0, 0.0)),
            dtype=np.float32,
        )
        normals = np.asarray(
            ((0.0, -1.0, 0.0), (0.0, -0.8, 0.6), (0.0, 0.0, 1.0)),
            dtype=np.float32,
        )
        runtime_words = np.asarray(
            ((0x0000, 0x0001), (0x0002, 0x001F), (0x0202, 0x011F)),
            dtype=np.uint16,
        )
        geometry = MeshGeometry(
            shader_index=0,
            positions=centers + offsets,
            uvs=np.asarray(
                ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)),
                dtype=np.float32,
            ),
            indices=np.asarray((0, 1, 2), dtype=np.int32),
            foliage_card_centers=centers,
            foliage_card_offsets=offsets,
            foliage_normals=normals,
            foliage_runtime_words=runtime_words,
        )
        mesh = _build_mesh("Foliage", (geometry,), (material,)).mesh
        obj = bpy.data.objects.new("Foliage", mesh)
        bpy.context.scene.collection.objects.link(obj)
        mesh_name = mesh.name

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "foliage_metadata.blend"
            self.assertEqual(
                bpy.ops.wm.save_as_mainfile(filepath=str(output)),
                {"FINISHED"},
            )
            self.assertEqual(
                bpy.ops.wm.open_mainfile(filepath=str(output)),
                {"FINISHED"},
            )

        persisted = bpy.data.meshes[mesh_name]
        self.assertTrue(persisted.has_custom_normals)
        np.testing.assert_allclose(
            tuple(
                item.vector
                for item in persisted.attributes[
                    "insomniac_foliage_center"
                ].data
            ),
            centers,
        )
        np.testing.assert_allclose(
            tuple(
                item.vector
                for item in persisted.attributes[
                    "insomniac_foliage_corner_offset"
                ].data
            ),
            offsets,
        )
        np.testing.assert_allclose(
            tuple(
                item.vector
                for item in persisted.attributes[
                    "insomniac_foliage_normal"
                ].data
            ),
            normals,
        )
        for index in range(2):
            self.assertEqual(
                tuple(
                    item.value
                    for item in persisted.attributes[
                        f"insomniac_foliage_runtime_word_{index}"
                    ].data
                ),
                tuple(int(value) for value in runtime_words[:, index]),
            )
        np.testing.assert_allclose(
            tuple(item.vector for item in persisted.corner_normals),
            normals,
            atol=1e-4,
        )
        self.assertEqual(
            persisted["insomniac_foliage_metadata_layout"],
            "CENTER_XYZ_METERS,CORNER_OFFSET_XYZ_METERS,"
            "NORMAL_R11G11B10_SNORM,RUNTIME_U16X2",
        )
        self.assertFalse(
            persisted["insomniac_foliage_runtime_billboarding"]
        )

    def test_level_tie_preserves_instance_lightmap_index(self) -> None:
        reader = _LevelReader()
        reader.zones[0].tie_instances = [
            PlacedInstance(
                asset_tuid=3,
                instance_tuid=30,
                name="Tie_0",
                matrix=np.eye(4, dtype=np.float32),
                lightmap_index=17,
            )
        ]

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=True,
                vegetation=False,
                gameplay=False,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        level_collection = result.root.users_collection[0]
        tie = tuple(level_collection.children["Static Props"].objects)[0]

        self.assertEqual(tie["insomniac_lightmap_index"], 17)

    def test_level_lightmap_scales_reach_terrain_and_ties(self) -> None:
        def texture(index: int) -> DecodedTexture:
            info = TextureInfo(index, index, 0x06, 1, 4, 4, 0, 0)
            return DecodedTexture(info, np.full((4, 4, 4), 255, np.uint8))

        scales = {0: 0.5, 1: 0.05, 2: 0.5}
        textures = {index: texture(index) for index in scales}
        reader = _LevelReader()
        reader.game_id = "RESISTANCE_3"
        reader.asset_prefix = "R3"
        reader.terrain_lightmaps = True
        reader.tie_instance_lightmaps = True
        reader.zone_directional_lightmaps = True
        reader.lightmap_scales_brightness = True
        reader.read_shader = lambda tuid: ShaderInfo(
            tuid, None, None, None, None, material_word=0
        )
        reader.zone_lightmap_infos = lambda _zone: {
            index: value.info for index, value in textures.items()
        }
        reader.zone_directional_lightmap_infos = reader.zone_lightmap_infos
        reader.read_zone_lightmap = lambda _zone, index: textures[index]
        reader.read_zone_directional_lightmap = reader.read_zone_lightmap
        zone = reader.zones[0]
        zone.shader_tuids = (0x51,)
        zone.lightmaps = {index: textures[index] for index in (0, 1)}
        zone.directional_lightmaps = dict(zone.lightmaps)
        zone.terrain_meshes = [
            TerrainMesh(
                tuid=index,
                shader_index=0,
                positions=np.eye(3, dtype=np.float32),
                uvs=np.zeros((3, 2), dtype=np.float32),
                indices=np.asarray((0, 1, 2), dtype=np.int32),
                secondary_uvs=np.zeros((3, 2), dtype=np.float32),
                lightmap_index=index,
                lightmap_scale=scales[index],
            )
            for index in (0, 1)
        ]
        zone.tie_instances = [
            PlacedInstance(
                asset_tuid=3,
                instance_tuid=30,
                name="Tie_0",
                matrix=np.eye(4, dtype=np.float32),
                lightmap_index=2,
                lightmap_zone_tuid=0,
                lightmap_scale=scales[2],
            )
        ]

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(vegetation=False, gameplay=False),
            source_path="fixture",
        )

        name = "insomniac_lightmap_brightness"
        level = result.root.users_collection[0]
        terrain = level.children["Terrain"].objects[0].data
        tie = level.children["Static Props"].objects[0]
        self.assertAlmostEqual(
            result.root["insomniac_lightmap_reference"],
            0.5,
            places=5,
        )
        for material, brightness in zip(terrain.materials, (1.0, 0.1)):
            self.assertAlmostEqual(material[name], brightness, places=5)
        self.assertAlmostEqual(tie[name], 1.0, places=5)
        self.assertEqual(tie["insomniac_lightmap_scale"], 0.5)

    def test_rfom_baked_light_shows_as_the_game_applies_it(self) -> None:
        reader = self._baked_light_reader()

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(vegetation=False, gameplay=False),
            source_path="fixture",
        )

        self.assertEqual(reader.warnings, [])
        self.assertEqual(result.warnings, [])
        # The brightest lightmap has the most texels: 204/255 x 1.5.
        reference = result.root["insomniac_lightmap_reference"]
        self.assertAlmostEqual(reference, 1.2, places=5)
        level = result.root.users_collection[0]
        terrain = level.children["Terrain"].objects[0]
        lit, unlit = sorted(
            level.children["Static Props"].objects,
            key=lambda obj: obj.name,
        )
        self.assertIs(lit.data, unlit.data)
        self.assertIn("insomniac_lightmap_uv_scale", lit)
        self.assertNotIn("insomniac_lightmap_uv_scale", unlit)

        # Both textures store Y with an inverted sign: 64 stands for 0.498.
        normal = np.asarray((0.6, 0.498, 0.626))
        lit_part = normal @ (0.6, 0.498, 0.8)
        flat_part = normal[2]
        ramp = np.linspace(0.0, 1.0, 17)[:-1] + 1.0 / 32.0
        albedo = 128.0 / 255.0
        red = np.asarray((1.0, 0.5, 0.25))
        cases = (
            # Rendered object, X position, and expected light at each column.
            (terrain, 0.0, 1.5 * lit_part * red * np.ones((16, 1))),
            (terrain, 1.0, np.outer(0.2 + 0.8 * ramp, (1.0, 1.0, 1.0))),
            (lit, 0.0, 0.6 * lit_part * red * np.ones((16, 1))),
            (lit, 1.0, np.outer(0.2 + 0.8 * ramp, (1.0, 1.0, 1.0))),
            # Without a lightmap, the first part has vertex light as well.
            # It keeps the normal map: the vector points straight up.
            (unlit, 0.0, np.full((16, 3), 0.4 * flat_part)),
            (unlit, 1.0, np.full((16, 3), 0.1)),
        )
        for obj, left, light in cases:
            with self.subTest(obj=obj.name, left=left):
                pixels = self._render_base_color(obj, left)
                np.testing.assert_allclose(
                    pixels,
                    np.broadcast_to(
                        np.clip(albedo * light / reference, 0.0, 1.0),
                        pixels.shape,
                    ),
                    atol=0.006,
                )

    def test_rfom_level_reports_unreadable_tie_light(self) -> None:
        reader = self._baked_light_reader()

        def fail(_instance):
            raise InsomniacError("no light")

        reader.read_tie_instance_light = fail
        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(vegetation=False, gameplay=False),
            source_path="fixture",
        )

        self.assertEqual(
            result.warnings,
            ["Baked light of 2 Tie placements skipped: no light"],
        )
        tie = result.root.users_collection[0].children["Static Props"].objects[0]
        # The lightmap alone would show a wrong brightness.
        self.assertNotIn("insomniac_lightmap_uv_scale", tie)
        self.assertNotIn("LightTileUV", tie.data.uv_layers)
        for material in tie.data.materials:
            self.assertNotIn("insomniac_baked_light", material)

    @staticmethod
    def _baked_light_reader() -> _LevelReader:
        """Return a level with two terrain quads and a Tie of two quads.

        The first quad of each has a lightmap, except in the Tie's second
        placement.
        """

        def texture(index: int, rgba: tuple[int, ...], size: int = 4):
            info = TextureInfo(index, index, 0x88, 1, size, size, 0, 0)
            return DecodedTexture(
                info,
                np.full((size, size, 4), rgba, dtype=np.uint8),
            )

        def quad(left: float) -> dict[str, np.ndarray]:
            corners = np.asarray(
                ((0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)),
                dtype=np.float32,
            )
            return {
                "positions": corners + np.asarray((left, 0, 0), np.float32),
                "uvs": corners[:, :2],
                "indices": np.asarray((0, 1, 2, 2, 1, 3), dtype=np.int32),
            }

        # Light in the vertex order of the quad: a ramp from left to right.
        ramp = np.asarray((0.2, 1.0, 0.2, 1.0), dtype=np.float32)
        ramp = np.repeat(ramp[:, np.newaxis], 3, axis=1)
        red = np.asarray((1.0, 0.5, 0.25), dtype=np.float32)
        flat = np.ones((4, 3), dtype=np.float32)

        textures = {
            1: texture(1, (128, 128, 128, 255)),
            # A normal map has X in alpha and Y in green.
            2: texture(2, (0, 64, 0, 204)),
        }
        lightmaps = {
            0: texture(0, (204, 64, 204, 255), 16),
            1: texture(1, (204, 64, 204, 255)),
        }
        reader = _LevelReader()
        reader.terrain_lightmaps = True
        reader.tie_instance_lightmaps = True
        reader.tie_instance_vertex_light = True
        reader.tie_lightmap_atlas_downsample = 1
        reader.lightmap_scales_brightness = True
        reader.directional_lightmap_model = "TANGENT_VECTOR"
        reader.material_surface_channels_by_default = True
        reader.read_shader = lambda tuid: ShaderInfo(
            tuid,
            1,
            2,
            None,
            None,
            material_word=0,
        )
        reader.read_texture = lambda index, **_options: textures[index]
        reader.zone_lightmap_infos = lambda _zone: {
            index: value.info for index, value in lightmaps.items()
        }
        reader.read_zone_lightmap = lambda _zone, index: lightmaps[index]
        reader.read_tie = lambda tuid: TieAsset(
            tuid=tuid,
            meshes=[
                MeshGeometry(
                    shader_index=0,
                    # Far outside the map: the game clamps to its edge.
                    secondary_uvs=np.full((4, 2), 30.0, dtype=np.float32),
                    **quad(0.0),
                ),
                MeshGeometry(shader_index=0, **quad(1.0)),
            ],
            shader_tuids=(0x51,),
        )
        lights = {
            30: [red * 0.6 * flat, ramp],
            31: [flat * 0.4, flat * 0.1],
        }
        reader.read_tie_instance_light = (
            lambda instance: lights[instance.instance_tuid]
        )
        zone = reader.zones[0]
        zone.shader_tuids = (0x51,)
        zone.directional_lightmaps = {0: lightmaps[0]}
        zone.terrain_meshes = [
            TerrainMesh(
                tuid=0,
                shader_index=0,
                secondary_uvs=np.zeros((4, 2), dtype=np.float32),
                lightmap_index=0,
                lightmap_scale=1.5,
                light_colors=red * 1.5 * flat,
                **quad(0.0),
            ),
            TerrainMesh(
                tuid=1,
                shader_index=0,
                light_colors=ramp,
                **quad(1.0),
            ),
        ]
        zone.tie_instances = [
            PlacedInstance(
                asset_tuid=3,
                instance_tuid=index,
                name=f"Tie_{index}",
                matrix=np.eye(4, dtype=np.float32),
                lightmap_index=lightmap,
                lightmap_zone_tuid=None if lightmap is None else 0,
                lightmap_scale=None if lightmap is None else 0.6,
            )
            for index, lightmap in ((30, 1), (31, None))
        ]
        return reader

    def _render_base_color(self, obj, left: float) -> np.ndarray:
        """Render the base color of a quad, encoded as the game stores it."""

        for material in obj.data.materials:
            nodes = material.node_tree.nodes
            emission = nodes.get("Test_Emission")
            if emission is None:
                emission = nodes.new("ShaderNodeEmission")
                emission.name = "Test_Emission"
                color = nodes["Principled BSDF"].inputs["Base Color"]
                links = material.node_tree.links
                links.new(
                    color.links[0].from_socket,
                    emission.inputs["Color"],
                )
                links.new(
                    emission.outputs["Emission"],
                    nodes["Material Output"].inputs["Surface"],
                )
        scene = bpy.data.scenes.new("Base_Color")
        view = obj.copy()
        view.parent = None
        view.matrix_world = Matrix.Identity(4)
        scene.collection.objects.link(view)
        data = bpy.data.cameras.new("Camera")
        data.type = "ORTHO"
        data.ortho_scale = 1.0
        camera = bpy.data.objects.new("Camera", data)
        camera.location = (left + 0.5, 0.5, 5.0)
        scene.collection.objects.link(camera)
        scene.camera = camera
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 1
        scene.cycles.use_denoising = False
        scene.cycles.pixel_filter_type = "BOX"
        scene.cycles.filter_width = 0.01
        scene.render.resolution_x = scene.render.resolution_y = 16
        scene.view_settings.view_transform = "Standard"
        scene.render.image_settings.file_format = "PNG"
        with tempfile.TemporaryDirectory() as temporary:
            path = str(Path(temporary) / "color.png")
            scene.render.filepath = path
            bpy.ops.render.render(write_still=True, scene=scene.name)
            image = bpy.data.images.load(path)
            pixels = np.array(image.pixels[:]).reshape(16, 16, 4)[..., :3]
            bpy.data.images.remove(image)
        bpy.data.scenes.remove(scene)
        return pixels

    def test_faded_terrain_does_not_split_on_unused_lightmaps(self) -> None:
        def terrain(lightmap_index: int, coverage: float | None):
            colors = None
            if coverage is not None:
                colors = np.ones((3, 4), dtype=np.float32)
                colors[:, 3] = coverage
            return TerrainMesh(
                tuid=lightmap_index,
                shader_index=0,
                positions=np.eye(3, dtype=np.float32),
                uvs=np.zeros((3, 2), dtype=np.float32),
                indices=np.asarray((0, 1, 2), dtype=np.int32),
                colors=colors,
                lightmap_index=lightmap_index,
            )

        for imports_lightmaps, count in ((False, 2), (True, 4)):
            with self.subTest(terrain_lightmaps=imports_lightmaps):
                self.tearDown()
                reader = _LevelReader()
                reader.terrain_lightmaps = imports_lightmaps
                reader.read_shader = lambda tuid: ShaderInfo(
                    tuid, None, None, None, None, material_word=0x0001_0000
                )
                reader.zones[0].shader_tuids = (0x51,)
                reader.zones[0].terrain_meshes = [
                    terrain(0, None),
                    terrain(1, 0.5),
                    terrain(2, 0.25),
                    terrain(3, 0.0),
                ]
                result = import_level(
                    bpy.context,
                    reader,
                    LevelImportOptions(
                        ties=False,
                        vegetation=False,
                        gameplay=False,
                    ),
                    source_path="fixture",
                )
                mesh = result.root.users_collection[0].children[
                    "Terrain"
                ].objects[0].data

                self.assertEqual(len(mesh.materials), count)
                self.assertEqual(
                    [
                        bool(
                            mesh.materials[polygon.material_index].get(
                                "insomniac_vertex_lighting"
                            )
                        )
                        for polygon in mesh.polygons
                    ],
                    [False, True, True, True],
                )

    def test_tie_material_variant_is_chosen_per_mesh(self) -> None:
        asset = _LevelReader._asset(1)
        solid = asset.meshes[0]
        colors = np.ones((3, 4), dtype=np.float32)
        colors[:, 3] = (0.0, 0.5, 1.0)
        reader = _LevelReader()
        reader.read_shader = lambda tuid: ShaderInfo(
            tuid, None, None, None, None, material_word=0x0001_0000
        )
        reader.read_tie = lambda tuid: TieAsset(
            tuid=tuid,
            meshes=[solid, replace(solid, colors=colors), solid],
            shader_tuids=(0x61,),
        )

        result = import_tie(
            bpy.context,
            reader,
            1,
            AssetImportOptions(),
            source_path="fixture",
        )
        mesh = next(
            obj.data
            for obj in result.root.users_collection[0].objects
            if obj.type == "MESH"
        )

        self.assertEqual(len(mesh.materials), 2)
        self.assertEqual(
            [
                bool(
                    mesh.materials[polygon.material_index].get(
                        "insomniac_vertex_lit_material"
                    )
                )
                for polygon in mesh.polygons
            ],
            [False, True, False],
        )

    def test_placements_keep_shear(self) -> None:
        plain = np.eye(4, dtype=np.float32)
        plain[:3, 3] = (10.0, 20.0, 30.0)
        sheared = plain.copy()
        sheared[:3, :3] = ((2.0, 0.5, 0.0), (0.0, 1.0, 0.0), (0.0, 0.3, -1.0))
        reader = _LevelReader()
        reader.zones[0].tie_instances = [
            PlacedInstance(
                asset_tuid=3,
                instance_tuid=30 + index,
                name=name,
                matrix=matrix,
            )
            for index, (name, matrix) in enumerate(
                (("Plain", plain), ("Sheared", sheared))
            )
        ]

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=True,
                vegetation=False,
                gameplay=False,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        bpy.context.view_layer.update()
        ties = {
            obj.name: obj
            for obj in result.root.users_collection[0]
            .children["Static Props"]
            .objects
        }

        for name, matrix in (("Plain", plain), ("Sheared", sheared)):
            np.testing.assert_allclose(
                np.asarray(ties[name].matrix_world),
                matrix,
                atol=1e-5,
            )
            np.testing.assert_allclose(
                tuple(ties[name].location),
                (10.0, 20.0, 30.0),
            )
        np.testing.assert_array_equal(
            np.asarray(ties["Plain"].matrix_parent_inverse),
            np.eye(4),
        )

    def test_level_import_survives_unreadable_collision(self) -> None:
        reader = _LevelReader()

        def fail():
            raise FormatError("fixture collision is malformed")

        reader.read_level_collision = fail
        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                vegetation=False,
                gameplay=False,
                collision_geometry=True,
                convert_axes=False,
            ),
            source_path="fixture",
        )

        self.assertIn(
            "Level collision skipped: fixture collision is malformed",
            result.warnings,
        )

    def test_level_collision_reuses_meshes_and_persists_metadata(self) -> None:
        reader = _LevelReader()
        translated = np.eye(4, dtype=np.float32)
        translated[0, 3] = 3.0
        reader.collision_scene = CollisionScene(
            meshes=(
                LevelCollisionMesh(
                    mesh_id="tie:0x1234",
                    name="Barrier",
                    positions=np.asarray(
                        (
                            (0, 0, 0),
                            (1, 0, 0),
                            (1, 1, 0),
                            (0, 1, 0),
                        ),
                        dtype=np.float32,
                    ),
                    indices=np.asarray(
                        ((0, 1, 2), (0, 2, 3)),
                        dtype=np.int32,
                    ),
                    surface_ids=np.asarray((7, 8), dtype=np.int32),
                    material_ids=np.asarray((2, 5), dtype=np.int32),
                    face_flags={
                        "insomniac_no_wall_jump": np.asarray((True, False)),
                    },
                    source_kind="TIE",
                    source_id="0x1234",
                    metadata={"prototype_flags": 5},
                ),
            ),
            instances=(
                CollisionInstance(
                    mesh_id="tie:0x1234",
                    name="Barrier B",
                    matrix=translated,
                    source_group="Static Props",
                    source_id="0xB",
                    metadata={"zone": "fixture", "group": 3},
                ),
                CollisionInstance(
                    mesh_id="tie:0x1234",
                    name="Barrier A",
                    matrix=np.eye(4, dtype=np.float32),
                    source_group="Static Props",
                    source_id="0xA",
                    metadata={"zone": "fixture", "group": 3},
                ),
            ),
            material_names={2: "COLL_MATERIAL_METAL_SLIDE"},
        )

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=False,
                gameplay=False,
                collision_geometry=True,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        level_collection = result.root.users_collection[0]
        collision = level_collection.children["Collision Geometry"]
        group = collision.children["Static Props"]
        objects = {
            obj["insomniac_collision_source_id"]: obj
            for obj in group.objects
        }

        self.assertTrue(collision.hide_render)
        self.assertTrue(group.hide_render)
        self.assertEqual(tuple(obj.name for obj in group.objects), (
            "Barrier A",
            "Barrier B",
        ))
        self.assertEqual(set(objects), {"0xA", "0xB"})
        self.assertIs(objects["0xA"].data, objects["0xB"].data)
        self.assertTrue(
            all(obj["insomniac_collision_geometry"] for obj in objects.values())
        )
        self.assertTrue(all(obj.hide_render for obj in objects.values()))
        self.assertTrue(all(obj.show_in_front for obj in objects.values()))
        self.assertTrue(
            all(obj.display_type == "SOLID" for obj in objects.values())
        )
        self.assertTrue(
            all(obj.show_wire for obj in objects.values())
        )
        self.assertTrue(
            all(obj.show_all_edges for obj in objects.values())
        )
        self.assertAlmostEqual(objects["0xB"].location.x, 3.0)

        mesh = objects["0xA"].data
        self.assertEqual(len(mesh.vertices), 4)
        self.assertEqual(len(mesh.polygons), 2)
        self.assertEqual(
            tuple(
                item.value
                for item in mesh.attributes["insomniac_surface_id"].data
            ),
            (7, 8),
        )
        self.assertEqual(
            tuple(
                item.value
                for item in mesh.attributes["insomniac_material_id"].data
            ),
            (2, 5),
        )
        self.assertEqual(
            [material.name for material in mesh.materials],
            [
                "Collision_02_COLL_MATERIAL_METAL_SLIDE",
                "Collision_05_Material",
            ],
        )
        self.assertEqual(
            [polygon.material_index for polygon in mesh.polygons],
            [0, 1],
        )
        self.assertEqual(
            mesh.materials[0]["insomniac_collision_material_name"],
            "COLL_MATERIAL_METAL_SLIDE",
        )
        self.assertEqual(
            mesh.materials[1]["insomniac_collision_material_id"],
            5,
        )
        self.assertNotIn(
            "insomniac_collision_material_name",
            mesh.materials[1],
        )
        self.assertEqual(
            json.loads(collision["insomniac_collision_material_names"]),
            {"2": "COLL_MATERIAL_METAL_SLIDE"},
        )
        self.assertEqual(
            tuple(
                item.value
                for item in mesh.attributes["insomniac_no_wall_jump"].data
            ),
            (True, False),
        )
        self.assertEqual(
            json.loads(mesh["insomniac_collision_metadata"]),
            {"prototype_flags": 5},
        )
        self.assertEqual(
            json.loads(
                objects["0xA"]["insomniac_collision_metadata"]
            ),
            {"group": 3, "zone": "fixture"},
        )
        self.assertEqual(result.objects, 3)
        self.assertEqual(result.meshes, 1)

        mesh_name = mesh.name
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "collision.blend"
            self.assertEqual(
                bpy.ops.wm.save_as_mainfile(filepath=str(output)),
                {"FINISHED"},
            )
            self.assertEqual(
                bpy.ops.wm.open_mainfile(filepath=str(output)),
                {"FINISHED"},
            )

        persisted = bpy.data.meshes[mesh_name]
        persisted_instances = [
            obj
            for obj in bpy.data.objects
            if obj.get("insomniac_collision_mesh_id") == "tie:0x1234"
        ]
        self.assertEqual(len(persisted_instances), 2)
        self.assertTrue(
            all(obj.data is persisted for obj in persisted_instances)
        )
        self.assertTrue(
            all(
                obj.display_type == "SOLID"
                and obj.show_wire
                and obj.show_all_edges
                for obj in persisted_instances
            )
        )
        self.assertEqual(
            tuple(
                item.value
                for item in persisted.attributes[
                    "insomniac_surface_id"
                ].data
            ),
            (7, 8),
        )

    def test_level_collision_reports_an_unimplemented_backend(self) -> None:
        reader = _LevelReader()
        reader.read_level_collision = None

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=False,
                gameplay=False,
                collision_geometry=True,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        level_collection = result.root.users_collection[0]

        self.assertNotIn("Collision Geometry", level_collection.children)
        self.assertIn(
            "Resistance: Fall of Man does not implement level collision "
            "geometry",
            result.warnings,
        )

    def test_source_default_customizations_can_be_shown(self) -> None:
        result = import_moby(
            bpy.context,
            _Reader(self._asset()),
            1,
            AssetImportOptions(
                materials=False,
                animations=False,
                source_default_parts=True,
            ),
            source_path="fixture",
        )
        asset_collection = result.root.users_collection[0]
        customization_collection = next(
            child
            for child in asset_collection.children
            if child.get("insomniac_geometry_kind") == "CUSTOMIZATIONS"
        )
        bangle_collection = customization_collection.children[0]

        self.assertTrue(
            bangle_collection["insomniac_source_default_visible"]
        )
        self.assertFalse(bangle_collection.hide_viewport)
        self.assertFalse(bangle_collection.hide_render)
        self.assertFalse(bangle_collection.hide_select)

    def test_level_gameplay_uses_source_default_customizations(self) -> None:
        reader = _LevelReader()
        asset = self._asset()
        asset.meshes.append(
            MeshGeometry(
                shader_index=0,
                positions=np.asarray(
                    ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
                    dtype=np.float32,
                ),
                uvs=np.zeros((3, 2), dtype=np.float32),
                indices=np.asarray((0, 1, 2), dtype=np.int32),
                segment_index=4,
            )
        )
        asset.customization_segments = (3, 4)
        reader.read_moby = lambda _tuid: asset
        reader.read_gameplay_regions = lambda: [
            GameplayRegion(
                name="fixture",
                moby_instances=[
                    PlacedInstance(
                        asset_tuid=1,
                        instance_tuid=30,
                        name="Jeep",
                        matrix=np.eye(4, dtype=np.float32),
                    )
                ],
            )
        ]

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=False,
                gameplay=True,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        level_collection = result.root.users_collection[0]
        gameplay = level_collection.children["Gameplay Instances"]
        jeep = tuple(gameplay.children["fixture"].objects)[0]

        self.assertEqual(len(jeep.data.polygons), 2)
        self.assertEqual(
            jeep.data["insomniac_default_draw_mask"],
            "0x0000000000000009",
        )
        self.assertTrue(jeep.data["insomniac_source_default_parts"])
        self.assertEqual(
            jeep["insomniac_default_draw_mask"],
            "0x0000000000000009",
        )
        self.assertTrue(jeep["insomniac_source_default_parts"])

    def test_level_gameplay_creates_non_rendering_context(self) -> None:
        reader = _LevelReader()
        reader.read_moby = lambda _tuid: self._asset()
        trigger_matrix = np.eye(4, dtype=np.float32)
        trigger_matrix[:3, 3] = (3.0, 4.0, 5.0)
        effect_matrix = np.eye(4, dtype=np.float32)
        effect_matrix[:3, 3] = (6.0, 7.0, 8.0)
        marker_matrix = np.diag((2.0, 3.0, 4.0, 1.0)).astype(np.float32)
        marker_matrix[:3, 3] = (9.0, 10.0, 11.0)
        reader.read_gameplay_regions = lambda: [
            GameplayRegion(
                name="fixture",
                moby_instances=[
                    PlacedInstance(
                        asset_tuid=1,
                        instance_tuid=0,
                        name="Moby",
                        matrix=np.eye(4, dtype=np.float32),
                    )
                ],
                paths=[
                    GameplayPath(
                        index=0,
                        points=np.asarray(
                            ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0)),
                            dtype=np.float32,
                        ),
                    )
                ],
                triggers=[
                    GameplayTrigger(
                        index=0,
                        shape_kind=2,
                        matrix=trigger_matrix,
                    )
                ],
                effects=[
                    GameplayEffect(
                        index=0,
                        effect_class=2,
                        flags=7,
                        matrix=effect_matrix,
                        payload_size=64,
                    )
                ],
                markers=[
                    GameplayMarker(
                        index=0,
                        marker_class=0x43E,
                        matrix=marker_matrix,
                        scale=(2.0, 3.0, 4.0),
                        payload_size=80,
                        class_name="FxController_CLASS",
                    )
                ],
                moby_groups=[GameplayMobyGroup(index=0, moby_indices=(0,))],
                areas=[
                    GameplayArea(
                        index=0,
                        name="FixtureArea",
                        path_indices=(0,),
                        trigger_indices=(0,),
                        flags=14,
                    )
                ],
            )
        ]

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=False,
                gameplay=True,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        level_collection = result.root.users_collection[0]
        region = level_collection.children["Gameplay Instances"].children[
            "fixture"
        ]
        expected_groups = {
            "Paths",
            "Trigger Volumes",
            "Effects",
            "Markers",
            "Moby Groups",
            "Areas",
        }

        self.assertEqual(
            {child.name for child in region.children},
            expected_groups,
        )
        self.assertTrue(all(child.hide_render for child in region.children))
        self.assertEqual(result.objects, 8)

        path = next(iter(region.children["Paths"].objects))
        self.assertEqual(path.type, "CURVE")
        self.assertTrue(path.hide_render)
        self.assertEqual(path["insomniac_point_count"], 2)
        self.assertEqual(path["insomniac_source_group"], "Paths")

        trigger = next(iter(region.children["Trigger Volumes"].objects))
        self.assertIsNone(trigger.data)
        self.assertEqual(trigger.empty_display_type, "CIRCLE")
        self.assertEqual(trigger["insomniac_shape_kind"], "CYLINDER")
        self.assertEqual(trigger["insomniac_gameplay_kind"], "TRIGGER")

        effect = next(iter(region.children["Effects"].objects))
        self.assertIsNone(effect.data)
        self.assertEqual(effect["insomniac_effect_class"], 2)
        self.assertEqual(effect["insomniac_effect_flags"], 7)
        self.assertEqual(effect["insomniac_payload_size"], 64)

        marker = next(iter(region.children["Markers"].objects))
        self.assertIsNone(marker.data)
        self.assertEqual(marker["insomniac_marker_class"], 0x43E)
        self.assertEqual(marker["insomniac_class_name"], "FxController_CLASS")
        self.assertEqual(marker["insomniac_payload_size"], 80)

        group = next(iter(region.children["Moby Groups"].objects))
        self.assertEqual(json.loads(group["insomniac_moby_indices"]), [0])
        self.assertEqual(group["insomniac_member_count"], 1)

        area = next(iter(region.children["Areas"].objects))
        self.assertEqual(area.name, "FixtureArea")
        self.assertEqual(area["insomniac_area_flags"], 14)
        self.assertEqual(json.loads(area["insomniac_path_indices"]), [0])
        self.assertEqual(
            json.loads(area["insomniac_trigger_indices"]),
            [0],
        )
        self.assertTrue(
            all(
                obj.hide_render and obj.show_in_front
                for child in region.children
                for obj in child.objects
            )
        )

    def test_level_gameplay_imports_tod_clues_and_controllers(self) -> None:
        reader = _LevelReader()
        volume_matrix = np.diag((2.0, 1.0, 3.0, 1.0)).astype(np.float32)
        volume_matrix[:3, 3] = (1.0, 2.0, 3.0)
        controller_matrix = np.eye(4, dtype=np.float32)
        controller_matrix[:3, 3] = (4.0, 5.0, 6.0)
        reader.read_gameplay_regions = lambda: [
            GameplayRegion(
                name="art",
                moby_instances=[],
                paths=[
                    GameplayPath(
                        index=0,
                        points=np.asarray(
                            ((0.0, 0.0, 0.0), (3.0, 4.0, 0.0)),
                            dtype=np.float32,
                        ),
                        flags=0x100,
                        length=5.0,
                    )
                ],
                triggers=[
                    GameplayTrigger(
                        index=0,
                        shape_kind=0,
                        matrix=volume_matrix,
                        source_name="volume197",
                        half_extent=1.0,
                    )
                ],
                clues=[
                    GameplayClue(
                        index=0,
                        class_id=0x371,
                        trigger_index=0,
                        payload_size=16,
                        class_name="ClueFallToDeath_CLASS",
                        source_name="fall_zone",
                    )
                ],
                controllers=[
                    GameplayMarker(
                        index=0,
                        marker_class=0x2A,
                        matrix=controller_matrix,
                        scale=(1.0, 1.0, 1.0),
                        payload_size=0xA0,
                        class_name="SoundEmitter_CLASS",
                        source_name="emitter_a",
                    )
                ],
                clue_groups=[
                    GameplayClueGroup(
                        index=0,
                        clue_indices=(0,),
                        source_name="scent_a",
                    )
                ],
            )
        ]

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=False,
                gameplay=True,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        region = result.root.users_collection[0].children[
            "Gameplay Instances"
        ].children["art"]
        self.assertEqual(
            {child.name for child in region.children},
            {"Paths", "Trigger Volumes", "Clues", "Controllers", "Scents"},
        )

        path = next(iter(region.children["Paths"].objects))
        self.assertEqual(path["insomniac_path_flags"], 0x100)
        self.assertAlmostEqual(path["insomniac_path_length"], 5.0)

        volume = next(iter(region.children["Trigger Volumes"].objects))
        self.assertEqual(volume.name, "volume197")
        self.assertEqual(volume.empty_display_size, 1.0)

        clue = next(iter(region.children["Clues"].objects))
        self.assertEqual(clue.name, "fall_zone")
        self.assertEqual(clue["insomniac_gameplay_kind"], "CLUE")
        self.assertEqual(clue["insomniac_class_name"], "ClueFallToDeath_CLASS")
        self.assertEqual(clue["insomniac_trigger_name"], "volume197")
        self.assertEqual(clue.empty_display_type, "PLAIN_AXES")
        self.assertAlmostEqual(clue.location.z, 3.0)

        controller = next(iter(region.children["Controllers"].objects))
        self.assertEqual(controller.name, "emitter_a")
        self.assertEqual(controller["insomniac_gameplay_kind"], "CONTROLLER")
        self.assertEqual(
            controller["insomniac_class_name"],
            "SoundEmitter_CLASS",
        )

        scent = next(iter(region.children["Scents"].objects))
        self.assertEqual(scent.name, "scent_a")
        self.assertEqual(json.loads(scent["insomniac_clue_indices"]), [0])

    def test_level_environment_creates_suns_and_world(self) -> None:
        reader = _LevelReader()
        reader.read_level_environment = lambda: LevelEnvironment(
            ambient=(0.25, 0.3, 0.35),
            lights=(
                LevelLight(colour=(2.0, 1.0, 0.5), direction=(0.0, 1.0, 0.0)),
                LevelLight(colour=(0.0, 0.0, 0.0), direction=(1.0, 0.0, 0.0)),
            ),
            light_volume_count=3,
            version=2,
            fog=LevelFog(
                colour=(0.1, 0.2, 0.3),
                near=20.0,
                far=120.0,
                amount=0.5,
            ),
            bloom=LevelBloom(
                mip_weight=0.4,
                history=0.3,
                extract_scale=0.6,
                extract_exponent=2.2,
                intensity=0.6,
                colour_extract=True,
            ),
            source="fixture",
        )
        faces = np.zeros((6, 2, 2, 4), dtype=np.uint8)
        faces[2, ..., :3] = (10, 20, 250)
        faces[..., 3] = 255
        reader.read_environment_cubemaps = lambda: [
            EnvironmentCubemap(index=0, size=2, format_code=0x85, faces=faces)
        ]

        def shell(index: int, bloom: bool) -> SkyShell:
            return SkyShell(
                section_id=0x8170,
                index=index,
                texture_index=0xFFFF_FFFF,
                draw_order=index,
                bloom=bloom,
                rotation_z=0.0,
                rotation_y=0.0,
                spin_rate=0.0,
                phase=0.0,
                positions=np.asarray(
                    ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
                    dtype=np.float32,
                ),
                colors=np.ones((3, 4), dtype=np.float32),
                uvs=np.zeros((3, 2), dtype=np.float32),
                indices=np.asarray(((0, 1, 2),), dtype=np.int32),
            )

        reader.read_sky = lambda: LevelSky(
            shells=(shell(0, False), shell(1, True)),
            cloud_texture_indices=(None, None, None),
            time_scale=1.0,
        )

        result = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=False,
                gameplay=False,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        level_collection = result.root.users_collection[0]
        sky_collection = level_collection.children["Sky"]
        colour_shells = [
            obj for obj in sky_collection.objects if obj.type == "MESH"
        ]
        self.assertEqual(len(colour_shells), 1)
        self.assertFalse(colour_shells[0].visible_shadow)
        self.assertFalse(colour_shells[0].visible_diffuse)
        self.assertTrue(colour_shells[0].visible_camera)
        bloom = sky_collection.children["Bloom Shells"]
        self.assertTrue(bloom.hide_render)
        self.assertEqual(len(bloom.objects), 1)
        environment = level_collection.children["Environment"]
        suns = sorted(environment.objects, key=lambda obj: obj.name)
        self.assertEqual([obj.data.type for obj in suns], ["SUN", "SUN"])
        key = suns[0]
        self.assertAlmostEqual(key.data.energy, 2.0)
        np.testing.assert_allclose(tuple(key.data.color), (1.0, 0.5, 0.25))
        # The Sun's +Z axis points towards the light (source +Y here).
        z_axis = key.rotation_euler.to_matrix() @ Vector((0.0, 0.0, 1.0))
        np.testing.assert_allclose(tuple(z_axis), (0.0, 1.0, 0.0), atol=1e-6)
        self.assertAlmostEqual(suns[1].data.energy, 0.0)

        world = bpy.context.scene.world
        self.assertEqual(world.name, result.root["insomniac_world"])
        np.testing.assert_allclose(tuple(world.color), (0.25, 0.3, 0.35))
        self.assertAlmostEqual(world.mist_settings.start, 20.0)
        self.assertAlmostEqual(world.mist_settings.depth, 100.0)
        self.assertAlmostEqual(world["insomniac_fog_amount"], 0.5)
        self.assertEqual(
            json.loads(world["insomniac_bloom"])["extract_exponent"],
            2.2,
        )
        cube_node = world.node_tree.nodes["Insomniac_Cubemap_0"]
        self.assertFalse(cube_node.outputs["Color"].is_linked)
        self.assertEqual(tuple(cube_node.image.size), (8, 4))
        self.assertEqual(
            cube_node.image["insomniac_texture_role"],
            "environment_cubemap",
        )
        # With axes unconverted, source +Y (face 2) is Blender +Y; the
        # equirectangular column for +Y sits at u = 0.25, mid-height.
        pixels = np.asarray(cube_node.image.pixels[:]).reshape(4, 8, 4)
        np.testing.assert_allclose(
            pixels[1, 2, :3],
            (10 / 255, 20 / 255, 250 / 255),
            atol=1e-3,
        )

        disabled = import_level(
            bpy.context,
            reader,
            LevelImportOptions(
                materials=False,
                terrain=False,
                ties=False,
                vegetation=False,
                gameplay=False,
                environment=False,
                convert_axes=False,
            ),
            source_path="fixture",
        )
        self.assertNotIn(
            "Environment",
            disabled.root.users_collection[0].children,
        )

    def test_uv_animation_drives_a_material_variant(self) -> None:
        import math

        material = bpy.data.materials.new("UVAnimFixture")
        material.use_nodes = True
        image_node = material.node_tree.nodes.new("ShaderNodeTexImage")
        lightmap_uv = material.node_tree.nodes.new("ShaderNodeUVMap")
        lightmap_uv.uv_map = "LightmapUV"
        lightmap_node = material.node_tree.nodes.new("ShaderNodeTexImage")
        material.node_tree.links.new(
            lightmap_uv.outputs["UV"],
            lightmap_node.inputs["Vector"],
        )
        positions = np.asarray(
            ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
            dtype=np.float32,
        )
        uvs = np.zeros((3, 2), dtype=np.float32)
        indices = np.asarray((0, 1, 2), dtype=np.int32)
        animation = UvAnimation(scroll_u=0.5, scroll_v=-0.25, rotation=0.3)
        combined = _build_mesh(
            "UVAnimMesh",
            [
                MeshGeometry(0, positions, uvs, indices),
                MeshGeometry(
                    0,
                    positions,
                    uvs,
                    indices,
                    uv_animation=animation,
                ),
            ],
            [material],
        )
        mesh = combined.mesh
        self.assertEqual(len(mesh.materials), 2)
        self.assertIs(mesh.materials[0], material)
        variant = mesh.materials[1]
        self.assertEqual(
            [polygon.material_index for polygon in mesh.polygons],
            [0, 1],
        )
        self.assertEqual(
            json.loads(variant["insomniac_uv_animation"])["scroll_u"],
            0.5,
        )
        nodes = variant.node_tree.nodes
        mapping = nodes["Insomniac_UV_Animation"]
        animated = [
            node
            for node in nodes
            if node.bl_idname == "ShaderNodeTexImage"
            and node.inputs["Vector"].links
            and node.inputs["Vector"].links[0].from_node == mapping
        ]
        self.assertEqual(len(animated), 1)
        # A mapping that feeds itself renders the whole material black.
        self.assertEqual(
            [
                link.from_node.name
                for link in mapping.inputs["Vector"].links
            ],
            ["Insomniac_UV_Animation_Coordinates"],
        )
        fcurves = variant.node_tree.animation_data.drivers
        self.assertEqual(len(fcurves), 3)
        self.assertTrue(
            all(curve.driver.is_simple_expression for curve in fcurves)
        )

        scene = bpy.context.scene
        holder = bpy.data.objects.new("UVAnimHolder", mesh)
        scene.collection.objects.link(holder)
        previous = (scene.render.fps, scene.render.fps_base, scene.frame_current)
        try:
            scene.render.fps = 30
            scene.render.fps_base = 1.0
            scene.frame_set(60)
            t = 2.0
            angle = 0.3 * t
            location = mapping.inputs["Location"].default_value
            self.assertAlmostEqual(
                location[0],
                0.5 * t - math.sin(angle),
                5,
            )
            self.assertAlmostEqual(
                location[1],
                1.0 - math.cos(angle) + 0.25 * t,
                5,
            )
            self.assertAlmostEqual(
                mapping.inputs["Rotation"].default_value[2],
                -angle,
                5,
            )
        finally:
            scene.render.fps, scene.render.fps_base = previous[:2]
            scene.frame_set(previous[2])
            bpy.data.objects.remove(holder)

        again = _build_mesh(
            "UVAnimMesh2",
            [
                MeshGeometry(
                    0,
                    positions,
                    uvs,
                    indices,
                    uv_animation=animation,
                )
            ],
            [material],
        )
        self.assertIs(again.mesh.materials[1], variant)

        # A cached asset must not carry the Scene it was generated in.
        with tempfile.TemporaryDirectory() as temporary:
            library = Path(temporary) / "material.blend"
            bpy.data.libraries.write(str(library), {variant})
            with bpy.data.libraries.load(str(library)) as (stored, _loaded):
                self.assertEqual(list(stored.scenes), [])
                self.assertEqual(list(stored.materials), [variant.name])

    def test_optional_geometry_uses_dedicated_collections(self) -> None:
        result = import_moby(
            bpy.context,
            _Reader(self._asset()),
            1,
            AssetImportOptions(
                materials=False,
                animations=False,
                damage_permutations=True,
                lower_lods=True,
                collision_geometry=True,
            ),
            source_path="fixture",
        )
        asset_collection = result.root.users_collection[0]
        children = {
            child.get("insomniac_geometry_kind"): child
            for child in asset_collection.children
        }
        damage_objects = tuple(children["DAMAGE_PERMUTATIONS"].objects)
        lod_objects = tuple(children["LOWER_LODS"].objects)
        collision_objects = tuple(children["COLLISION"].objects)
        customization_collections = tuple(
            children["CUSTOMIZATIONS"].children
        )
        customization_objects = tuple(
            obj
            for child in customization_collections
            for obj in child.objects
        )

        self.assertEqual(len(customization_collections), 1)
        self.assertTrue(customization_collections[0].hide_viewport)
        self.assertTrue(customization_collections[0].hide_render)
        self.assertFalse(customization_collections[0].hide_select)
        self.assertEqual(len(customization_objects), 1)
        self.assertEqual(
            customization_objects[0]["insomniac_segment_index"],
            3,
        )
        self.assertTrue(
            customization_objects[0]["insomniac_customization"]
        )
        self.assertEqual(len(damage_objects), 2)
        self.assertEqual(
            {obj["insomniac_segment_index"] for obj in damage_objects},
            {1, 2},
        )
        self.assertTrue(
            all(len(obj.data.polygons) == 1 for obj in damage_objects)
        )
        self.assertEqual(len(lod_objects), 2)
        self.assertEqual(
            {obj["insomniac_lod_level"] for obj in lod_objects},
            {1, 2},
        )
        self.assertTrue(
            all(len(obj.data.polygons) == 1 for obj in lod_objects)
        )
        self.assertEqual(len(collision_objects), 4)
        self.assertEqual(
            {
                obj["insomniac_collision_kind"]
                for obj in collision_objects
            },
            {"BOX", "SPHERE", "CAPSULE", "TRIANGLE_MESH"},
        )
        self.assertTrue(
            all(obj.display_type == "SOLID" for obj in collision_objects)
        )
        self.assertTrue(all(obj.show_wire for obj in collision_objects))
        self.assertTrue(all(obj.show_all_edges for obj in collision_objects))
        self.assertTrue(all(obj.show_in_front for obj in collision_objects))
        self.assertTrue(all(obj.hide_render for obj in collision_objects))
        self.assertEqual(result.meshes, 10)

    @staticmethod
    def _asset():
        def geometry(
            segment_index: int,
            damage: bool,
            lod_level: int = 0,
        ) -> MeshGeometry:
            return MeshGeometry(
                shader_index=0,
                positions=np.asarray(
                    ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
                    dtype=np.float32,
                ),
                uvs=np.zeros((3, 2), dtype=np.float32),
                indices=np.asarray((0, 1, 2), dtype=np.int32),
                segment_index=segment_index,
                is_damage_permutation=damage,
                lod_level=lod_level,
            )

        box = np.asarray(
            (
                (1, 0, 0, 1),
                (0, 1, 0, 1),
                (0, 0, 1, 1),
                (0, 0, 0, 1),
            ),
            dtype=np.float32,
        )
        sphere = np.zeros((4, 4), dtype=np.float32)
        sphere[0] = (2.0, 3.0, 4.0, 1.5)
        capsule = np.zeros((4, 4), dtype=np.float32)
        capsule[0] = (0.0, 0.0, -1.0, 0.5)
        capsule[1, :3] = (0.0, 0.0, 1.0)
        return MobyAsset(
            tuid=1,
            name="Optional Geometry Fixture",
            meshes=[
                geometry(0, False),
                geometry(1, True),
                geometry(2, True),
                geometry(0, False, 1),
                geometry(0, False, 2),
                geometry(3, False),
            ],
            bounding_sphere=(0.0, 0.0, 0.0, 2.0),
            shader_tuids=(1,),
            skeleton=None,
            animset_hash=None,
            bind_pose_inverse_offset=0,
            collision_primitives=(
                CollisionPrimitive(4, None, box),
                CollisionPrimitive(5, None, sphere),
                CollisionPrimitive(6, None, capsule),
            ),
            collision_meshes=(
                CollisionMesh(
                    positions=np.asarray(
                        ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
                        dtype=np.float32,
                    ),
                    indices=np.asarray(((0, 1, 2),), dtype=np.int32),
                    face_types=np.asarray((7,), dtype=np.uint8),
                ),
            ),
            customization_segments=(3,),
            default_draw_mask=0x09,
        )


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
