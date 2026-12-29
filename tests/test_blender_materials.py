from __future__ import annotations

import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


try:
    import bpy
except ModuleNotFoundError:
    bpy = None


if bpy is not None:
    from insomniac_asset_io.blender.importer import (
        _MaterialFactory,
        _static_asset_geometry_and_materials,
        _uv_animated_material,
        import_materials,
    )
    from insomniac_asset_io.core.errors import InsomniacError
    from insomniac_asset_io.games.resistance_2.formats import (
        DecodedTexture,
        MeshGeometry,
        PlacedInstance,
        ShaderInfo,
        TextureInfo,
        TieAsset,
        UvAnimation,
        Zone,
    )
    from insomniac_asset_io.games.resistance_3.reader import (
        DISSOLVE_EFFECT_FAMILY,
        DISSOLVE_EFFECT_PROGRAM_TUID,
        DISSOLVE_EFFECT_TEXTURE_PATH,
        FIRE_EFFECT_FAMILY,
        FIRE_EFFECT_PROGRAM_TUID,
        FIRE_EFFECT_TEXTURE_PATH,
        FLASH_OVERLAY_EFFECT_FAMILY,
        FLASH_OVERLAY_EFFECT_PROGRAM_TUID,
        FLASH_OVERLAY_EFFECT_TEXTURE_PATH,
        FROZEN_EFFECT_FAMILY,
        FROZEN_EFFECT_PROGRAM_TUID,
        FROZEN_EFFECT_TEXTURE_PATH,
        WEAPON_UPGRADE_EFFECT_FAMILY,
        WEAPON_UPGRADE_EFFECT_PROGRAM_TUID,
        WEAPON_UPGRADE_EFFECT_TEXTURE_PATH,
    )


    class _MaterialReader:
        def __init__(
            self,
            game_id: str,
            shader: ShaderInfo,
            textures: dict[int, DecodedTexture],
        ) -> None:
            self.game_id = game_id
            self.game_label = (
                "Resistance 3"
                if game_id == "RESISTANCE_3"
                else (
                    "Ratchet & Clank Future: Tools of Destruction"
                    if game_id == "RATCHET_TOD"
                    else (
                        "Resistance: Burning Skies"
                        if game_id == "RESISTANCE_BURNING_SKIES"
                        else "Resistance 2"
                    )
                )
            )
            self.asset_prefix = (
                "R3"
                if game_id == "RESISTANCE_3"
                else (
                    "TOD"
                    if game_id == "RATCHET_TOD"
                    else (
                        "RBS"
                        if game_id == "RESISTANCE_BURNING_SKIES"
                        else "R2"
                    )
                )
            )
            self.resource_prefix = ""
            self.material_surface_channels_by_default = True
            self.material_base_color_factor_supported = (
                game_id != "RATCHET_TOD"
            )
            self.material_uses_base_color_factor_by_default = (
                game_id == "RESISTANCE_BURNING_SKIES"
            )
            self.material_emission_uses_albedo = True
            self.material_additive_uses_lighting = game_id in {
                "RESISTANCE_2",
                "RESISTANCE_3",
            }
            self.material_lifted_blend_modes = (
                frozenset((2, 5)) if game_id == "RATCHET_TOD" else frozenset()
            )
            self.vertex_light_scales_emission = game_id in (
                "RATCHET_TOD",
                "RESISTANCE_FOM",
                "RESISTANCE_3",
            )
            self.material_emission_disabled_control_mask = (
                0x08 if game_id == "RESISTANCE_3" else 0
            )
            self.material_luminance_alpha_shader_tuids = (
                frozenset({0x5966_249F_D0D6_149B})
                if game_id == "RESISTANCE_3"
                else frozenset()
            )
            self.zone_directional_lightmaps = game_id == "RESISTANCE_3"
            self.shader = shader
            self.textures = textures
            self.directional_lightmaps: dict[int, DecodedTexture] = {}
            self.texture_reads: list[tuple[int, str | None]] = []
            self.clear_texture_cache_calls = 0

        def read_shader(self, _tuid: int) -> ShaderInfo:
            return self.shader

        def read_texture(
            self,
            texture_id: int,
            *,
            lookup_path: str | None = None,
        ) -> DecodedTexture:
            self.texture_reads.append((texture_id, lookup_path))
            return self.textures[texture_id]

        def clear_texture_cache(self) -> None:
            self.clear_texture_cache_calls += 1

        def zone_directional_lightmap_infos(
            self,
            _zone_tuid: int,
        ) -> dict[int, TextureInfo]:
            return {
                index: texture.info
                for index, texture in self.directional_lightmaps.items()
            }

        def read_zone_directional_lightmap(
            self,
            _zone_tuid: int,
            lightmap_index: int,
        ) -> DecodedTexture:
            return self.directional_lightmaps[lightmap_index]


@unittest.skipUnless(bpy is not None, "Blender Python is not available")
class BlenderMaterialTests(unittest.TestCase):
    def tearDown(self) -> None:
        for material in tuple(bpy.data.materials):
            bpy.data.materials.remove(material)
        for image in tuple(bpy.data.images):
            bpy.data.images.remove(image)

    def test_tod_standalone_material_names_are_level_scoped(self) -> None:
        shader = ShaderInfo(7, None, None, None, None)
        metropolis = _MaterialReader("RATCHET_TOD", shader, {})
        metropolis.resource_prefix = (
            "PS3_GAME/USRDIR/packed/levels/metropolis"
        )
        apogee = _MaterialReader("RATCHET_TOD", shader, {})
        apogee.resource_prefix = (
            "PS3_GAME/USRDIR/packed/levels/apogee_space_station"
        )

        metropolis_result = import_materials(metropolis, (7,))
        apogee_result = import_materials(apogee, (7,))

        metropolis_material = metropolis_result.materials[0]
        apogee_material = apogee_result.materials[0]
        self.assertNotEqual(
            metropolis_material.name,
            apogee_material.name,
        )
        self.assertEqual(
            metropolis_material["insomniac_asset_scope"],
            "metropolis",
        )
        self.assertEqual(
            apogee_material["insomniac_asset_scope"],
            "apogee_space_station",
        )
        self.assertTrue(metropolis_material.use_fake_user)
        self.assertEqual(metropolis_result.images, ())
        self.assertEqual(metropolis_result.warnings, [])

    def test_authored_alpha_mode_controls_diffuse_alpha(self) -> None:
        image = bpy.data.images.new(
            "Transparent_Albedo",
            width=1,
            height=1,
            alpha=True,
        )
        image.pixels.foreach_set((1.0, 1.0, 1.0, 0.0))
        image.update()
        factory = _MaterialFactory(None, True, [])
        factory.image = lambda texture_id, **kwargs: image

        opaque, opaque_principled = self._material("Opaque")
        opaque_render_method = opaque.surface_render_method
        factory._add_diffuse(
            opaque,
            opaque_principled,
            ShaderInfo(1, 0x1234, None, None, None, material_word=0),
        )

        self.assertFalse(opaque_principled.inputs["Alpha"].is_linked)
        self.assertEqual(opaque_principled.inputs["Alpha"].default_value, 1.0)
        self.assertEqual(opaque.surface_render_method, opaque_render_method)

        masked, masked_principled = self._material("Masked")
        factory._add_diffuse(
            masked,
            masked_principled,
            ShaderInfo(
                2,
                0x1234,
                None,
                None,
                None,
                material_word=0x0004_0000,
            ),
        )

        self.assertTrue(masked_principled.inputs["Alpha"].is_linked)
        alpha_link = masked_principled.inputs["Alpha"].links[0]
        self.assertEqual(alpha_link.from_node.name, "Alpha_Clip_0000000000000002")
        self.assertEqual(alpha_link.from_node.operation, "GREATER_THAN")
        self.assertEqual(masked.surface_render_method, "DITHERED")

    def test_tod_additive_shader_uses_emissive_add(self) -> None:
        texture_id = 0x710
        textures = {
            texture_id: DecodedTexture(
                TextureInfo(
                    id=texture_id,
                    tuid=texture_id,
                    format_code=0x86,
                    mip_count=1,
                    width=2,
                    height=2,
                    offset=0,
                    length=0,
                ),
                np.full((2, 2, 4), 200, dtype=np.uint8),
            )
        }
        shader = ShaderInfo(
            tuid=0x2A,
            albedo_texture_id=texture_id,
            normal_texture_id=None,
            specular_texture_id=None,
            detail_texture_id=None,
            material_word=0x0002_0000,
            alpha_mode_override="ADDITIVE",
            lookup_path="glow_card",
        )
        reader = _MaterialReader("RATCHET_TOD", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        nodes = material.node_tree.nodes
        add = nodes["Additive_Blend_000000000000002A"]
        emission = nodes["Additive_Emission_000000000000002A"]
        output = next(
            node for node in nodes if node.type == "OUTPUT_MATERIAL"
        )

        self.assertEqual(material.surface_render_method, "BLENDED")
        self.assertEqual(material["insomniac_blend_equation"], "SRC_ALPHA_ONE")
        self.assertEqual(material["insomniac_alpha_mode"], "ADDITIVE")
        self.assertEqual(material["insomniac_blend_mode"], 2)
        self.assertEqual(material["insomniac_shader_lookup_path"], "glow_card")
        self.assertTrue(self._has_link(material, add, output, "Surface"))
        self.assertTrue(emission.inputs["Color"].is_linked)
        self.assertEqual(
            emission.inputs["Strength"].links[0].from_socket.name,
            "Alpha",
        )

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "additive.blend"
            material.use_fake_user = True
            material_name = material.name
            bpy.ops.wm.save_as_mainfile(filepath=str(path))
            bpy.ops.wm.open_mainfile(filepath=str(path))
            reopened = bpy.data.materials[material_name]
            self.assertEqual(reopened.surface_render_method, "BLENDED")
            self.assertIn(
                "Additive_Blend_000000000000002A",
                reopened.node_tree.nodes,
            )

    @staticmethod
    def _additive_shader(
        texture_id: int,
        *,
        packed_id: int | None = None,
        factor: tuple[float, float, float, float] = (0.0, 0.25, 0.5, 1.0),
        material_word: int = 0x0002_0000,
    ) -> tuple[ShaderInfo, dict[int, DecodedTexture]]:
        textures = {
            key: DecodedTexture(
                TextureInfo(
                    id=key,
                    tuid=key,
                    format_code=0x88,
                    mip_count=1,
                    width=2,
                    height=2,
                    offset=0,
                    length=0,
                ),
                np.full((2, 2, 4), 255, dtype=np.uint8),
            )
            for key in (texture_id, packed_id)
            if key is not None
        }
        return (
            ShaderInfo(
                tuid=0x2B,
                albedo_texture_id=texture_id,
                normal_texture_id=None,
                specular_texture_id=packed_id,
                detail_texture_id=None,
                material_word=material_word,
                material_values=(factor,),
            ),
            textures,
        )

    def test_r2_r3_additive_shader_adds_the_lit_surface(self) -> None:
        for game_id in ("RESISTANCE_2", "RESISTANCE_3"):
            with self.subTest(game=game_id):
                shader, textures = self._additive_shader(
                    0x720,
                    packed_id=0x721,
                )
                warnings: list[str] = []
                material = _MaterialFactory(
                    _MaterialReader(game_id, shader, textures),
                    True,
                    warnings,
                ).material(shader.tuid)
                nodes = material.node_tree.nodes
                principled = nodes["Principled BSDF"]
                scale = nodes["Additive_Scale_000000000000002B"]
                add = nodes["Additive_Blend_000000000000002B"]
                transparent = nodes["Additive_Transparent_000000000000002B"]
                output = next(
                    node for node in nodes if node.type == "OUTPUT_MATERIAL"
                )

                self.assertEqual(warnings, [])
                self.assertEqual(material["insomniac_alpha_mode"], "ADDITIVE")
                self.assertEqual(material.surface_render_method, "BLENDED")
                self.assertEqual(
                    material["insomniac_additive_source"],
                    "LIT_SURFACE",
                )
                self.assertTrue(
                    self._has_link(material, add, output, "Surface")
                )
                self.assertTrue(self._has_link(material, transparent, add, 0))
                self.assertTrue(self._has_link(material, scale, add, 1))
                self.assertTrue(self._has_link(material, principled, scale, 2))
                self.assertFalse(scale.inputs[1].is_linked)
                self.assertTrue(
                    self._has_link(
                        material,
                        nodes["Diffuse_00000720"],
                        scale,
                        0,
                        from_socket="Alpha",
                    )
                )
                # Alpha must scale the light once and never hide the
                # background.
                self.assertFalse(principled.inputs["Alpha"].is_linked)
                self.assertEqual(principled.inputs["Alpha"].default_value, 1.0)
                self.assertTrue(principled.inputs["Emission Color"].is_linked)
                self.assertNotIn(
                    "Additive_Emission_000000000000002B",
                    nodes,
                )

    def test_overlay_is_blended_and_lifted_off_its_surface(self) -> None:
        for game_id in ("RATCHET_TOD", "RESISTANCE_2", "RESISTANCE_3"):
            tod = game_id == "RATCHET_TOD"
            for mode, method, lifted in (
                (1, "BLENDED", True),
                (2, "BLENDED", tod),
                (3, "BLENDED", True),
                (5, "DITHERED", tod),
                (6, "DITHERED", False),
            ):
                with self.subTest(game=game_id, mode=mode):
                    for material in tuple(bpy.data.materials):
                        bpy.data.materials.remove(material)
                    shader, textures = self._additive_shader(
                        0x780,
                        material_word=mode << 16,
                    )
                    material = _MaterialFactory(
                        _MaterialReader(game_id, shader, textures),
                        True,
                        [],
                    ).material(shader.tuid)
                    output = material.node_tree.nodes["Material Output"]

                    self.assertEqual(
                        material["insomniac_alpha_mode"],
                        "ADDITIVE" if mode == 2 else "BLEND",
                    )
                    self.assertEqual(
                        (
                            material.surface_render_method,
                            material.displacement_method,
                            output.inputs["Displacement"].is_linked,
                        ),
                        (method, "DISPLACEMENT" if lifted else "BUMP", lifted),
                    )
                    if mode != 2:
                        self.assertTrue(
                            material.node_tree.nodes[
                                "Principled BSDF"
                            ].inputs["Alpha"].is_linked
                        )

    def test_rebuilt_overlay_loses_its_lift(self) -> None:
        overlay, textures = self._additive_shader(
            0x790,
            material_word=0x0001_0000,
        )
        opaque = replace(overlay, material_word=0)
        for shader, expected in (
            (overlay, ("BLENDED", "DISPLACEMENT")),
            (opaque, ("DITHERED", "BUMP")),
        ):
            material = _MaterialFactory(
                _MaterialReader("RESISTANCE_2", shader, textures),
                True,
                [],
            ).material(shader.tuid)
            self.assertEqual(
                (material.surface_render_method, material.displacement_method),
                expected,
            )
        self.assertEqual(len(bpy.data.materials), 1)

    def test_clear_overlay_shows_the_surface_on_the_same_triangles(
        self,
    ) -> None:
        for game_id, mode in (
            ("RESISTANCE_2", 1),
            ("RATCHET_TOD", 2),
            ("RATCHET_TOD", 5),
        ):
            with self.subTest(game=game_id, mode=mode):
                self.tearDown()
                pixels = self._render_clear_layer(game_id, mode)
                self.assertGreater(pixels[:, :3].min(), 0.9)

    def _render_clear_layer(self, game_id: str, mode: int) -> np.ndarray:
        shader, textures = self._additive_shader(
            0x7A0,
            material_word=mode << 16,
        )
        textures[0x7A0].rgba[..., 3] = 0
        overlay = _MaterialFactory(
            _MaterialReader(game_id, shader, textures),
            True,
            [],
        ).material(shader.tuid)
        surface = bpy.data.materials.new("Glowing_Surface")
        surface.use_nodes = True
        nodes = surface.node_tree.nodes
        emission = nodes.new("ShaderNodeEmission")
        surface.node_tree.links.new(
            emission.outputs["Emission"],
            nodes["Material Output"].inputs["Surface"],
        )
        steps = range(-4, 4)
        corners = [
            (x + dx, y + dy, 0.0)
            for x in steps
            for y in steps
            for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))
        ]
        count = len(corners)
        quads = [tuple(range(at, at + 4)) for at in range(0, count, 4)]
        mesh = bpy.data.meshes.new("Coincident_Layers")
        mesh.from_pydata(
            corners * 2,
            [],
            quads + [tuple(at + count for at in quad) for quad in quads],
        )
        mesh.materials.append(surface)
        mesh.materials.append(overlay)
        for polygon in mesh.polygons[len(quads):]:
            polygon.material_index = 1

        scene = bpy.data.scenes.new("Coincident_Layers")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "layers.png"
            scene.collection.objects.link(bpy.data.objects.new("Layers", mesh))
            data = bpy.data.cameras.new("Camera")
            data.type = "ORTHO"
            data.ortho_scale = 7.5
            camera = bpy.data.objects.new("Camera", data)
            camera.location = (0.0, 0.0, 10.0)
            scene.collection.objects.link(camera)
            scene.camera = camera
            scene.render.engine = "CYCLES"
            scene.cycles.device = "CPU"
            scene.cycles.samples = 1
            scene.cycles.use_denoising = False
            scene.render.resolution_x = scene.render.resolution_y = 32
            scene.view_settings.view_transform = "Standard"
            scene.render.filepath = str(path)
            scene.render.image_settings.file_format = "PNG"
            bpy.ops.render.render(write_still=True, scene=scene.name)
            image = bpy.data.images.load(str(path))
            pixels = np.array(image.pixels[:]).reshape(-1, 4)
            bpy.data.images.remove(image)
        bpy.data.scenes.remove(scene)
        return pixels

    def test_additive_color_factor_applies_in_the_standard_mode(self) -> None:
        # A white shield texture gets its color from the factor alone.
        for game_id, target in (
            ("RESISTANCE_2", "Principled BSDF"),
            ("RATCHET_TOD", "Additive_Emission_000000000000002B"),
        ):
            for material_word, tinted in (
                (0x0002_0000, True),
                (0x0006_0000, False),
                (0x0000_0000, False),
            ):
                with self.subTest(game=game_id, word=material_word):
                    shader, textures = self._additive_shader(
                        0x730,
                        material_word=material_word,
                    )
                    material = _MaterialFactory(
                        _MaterialReader(game_id, shader, textures),
                        True,
                        [],
                    ).material(shader.tuid)
                    nodes = material.node_tree.nodes
                    tint = nodes.get("Base_Color_Tint_000000000000002B")

                    self.assertEqual(tint is not None, tinted)
                    if tint is None:
                        continue
                    self.assertEqual(
                        tuple(tint.inputs[1].default_value),
                        (0.0, 0.25, 0.5),
                    )
                    color = (
                        "Base Color" if target == "Principled BSDF" else "Color"
                    )
                    self.assertTrue(
                        self._has_link(material, tint, nodes[target], color)
                    )
                    self.assertTrue(
                        material["insomniac_base_color_factor_valid"]
                    )
                    # The solid viewport color stays a per-material color.
                    self.assertNotEqual(
                        tuple(material.diffuse_color)[:3],
                        (0.0, 0.25, 0.5),
                    )

    def test_additive_variant_keeps_vertex_light_and_alpha(self) -> None:
        shader, textures = self._additive_shader(0x740)
        factory = _MaterialFactory(
            _MaterialReader("RESISTANCE_3", shader, textures),
            True,
            [],
        )
        material = factory.vertex_lit_material(shader.tuid, variant_kind="TIE")
        nodes = material.node_tree.nodes
        principled = nodes["Principled BSDF"]

        self.assertTrue(
            self._has_link(
                material,
                nodes["R3_TIE_Vertex_Color_Multiply"],
                principled,
                "Base Color",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                nodes["R3_TIE_Vertex_Alpha_Multiply"],
                nodes["Additive_Scale_000000000000002B"],
                0,
            )
        )
        self.assertFalse(principled.inputs["Alpha"].is_linked)

    def test_full_bright_additive_variant_fades_by_coverage(self) -> None:
        for game_id in ("RATCHET_TOD", "RESISTANCE_FOM"):
            with self.subTest(game=game_id):
                shader, textures = self._additive_shader(0x750)
                material = _MaterialFactory(
                    _MaterialReader(game_id, shader, textures),
                    True,
                    [],
                ).vertex_lit_material(shader.tuid, variant_kind="TIE")
                nodes = material.node_tree.nodes
                fade = nodes["R3_TIE_Vertex_Alpha_Multiply"]

                self.assertTrue(
                    self._has_link(
                        material,
                        fade,
                        nodes["Additive_Emission_000000000000002B"],
                        "Strength",
                    )
                )
                self.assertTrue(
                    self._has_link(
                        material,
                        nodes["R3_TIE_Vertex_Color"],
                        fade,
                        1,
                        from_socket="Alpha",
                    )
                )

    def test_vertex_light_scales_emitted_light(self) -> None:
        additive = self._additive_shader(0x770)
        masked = self._emission_fixture(0x106, material_word=0x0400_0008)
        # Bit 3 of the material word turns emission off on R3.
        lit = self._emission_fixture(0x106, material_word=0x0400_0000)
        for game_id, (shader, textures), target, socket in (
            (
                "RATCHET_TOD",
                additive,
                "Additive_Emission_000000000000002B",
                "Color",
            ),
            ("RATCHET_TOD", masked, "Principled BSDF", "Emission Color"),
            ("RESISTANCE_FOM", masked, "Principled BSDF", "Emission Color"),
            ("RESISTANCE_3", lit, "Principled BSDF", "Emission Color"),
            ("RESISTANCE_2", masked, "Principled BSDF", "Emission Color"),
        ):
            with self.subTest(game=game_id, target=target):
                factory = _MaterialFactory(
                    _MaterialReader(game_id, shader, textures),
                    True,
                    [],
                )
                base = factory.material(shader.tuid).node_tree.nodes[target]
                source = base.inputs[socket].links[0].from_node.name
                material = factory.vertex_lit_material(
                    shader.tuid,
                    variant_kind="TIE",
                )
                nodes = material.node_tree.nodes
                scale = nodes.get("R3_TIE_Vertex_Emission_Multiply")
                if game_id == "RESISTANCE_2":
                    self.assertIsNone(scale)
                    continue

                self.assertEqual(scale.blend_type, "MULTIPLY")
                self.assertEqual(scale.inputs[0].default_value, 1.0)
                self.assertTrue(
                    self._has_link(material, nodes[source], scale, 1)
                )
                self.assertTrue(
                    self._has_link(
                        material,
                        nodes["R3_TIE_Vertex_Color"],
                        scale,
                        2,
                        from_socket="Color",
                    )
                )
                self.assertTrue(
                    self._has_link(material, scale, nodes[target], socket)
                )

    def test_lightmapped_terrain_keeps_faded_and_solid_materials_apart(
        self,
    ) -> None:
        shader, textures = self._additive_shader(
            0x760,
            material_word=0x0005_0000,
        )
        factory = _MaterialFactory(
            _MaterialReader("RATCHET_TOD", shader, textures),
            True,
            [],
        )
        solid, faded = (
            factory.terrain_material(
                shader.tuid,
                0,
                7,
                textures[0x760],
                vertex_colors=vertex_colors,
            )
            for vertex_colors in (False, True)
        )

        self.assertNotIn("R3_Terrain_Vertex_Color", solid.node_tree.nodes)
        self.assertIn("R3_Terrain_Vertex_Color", faded.node_tree.nodes)

    def test_color_textures_keep_rgb_independent_from_alpha(self) -> None:
        image = bpy.data.images.new(
            "Packed_Albedo",
            width=1,
            height=1,
            alpha=True,
        )
        self.assertEqual(image.alpha_mode, "STRAIGHT")

        _MaterialFactory._apply_colorspace(image, "color")

        self.assertEqual(image.alpha_mode, "CHANNEL_PACKED")

    def test_r3_terrain_material_multiplies_vertex_and_zone_lighting(
        self,
    ) -> None:
        shader_tuid = 0x1234
        albedo_id = 0x200
        zone_tuid = 0x1020_3040_5060_7080
        shader = ShaderInfo(
            shader_tuid,
            albedo_id,
            None,
            None,
            None,
            material_word=0,
        )
        albedo = self._decoded_texture(albedo_id)
        lightmap = self._decoded_texture(
            5,
            tuid=zone_tuid,
            format_code=0x88,
            value=192,
        )
        directional = self._decoded_texture(
            5,
            tuid=zone_tuid,
            format_code=0x86,
            value=128,
        )
        reader = _MaterialReader(
            "RESISTANCE_3",
            shader,
            {albedo_id: albedo},
        )
        factory = _MaterialFactory(reader, True, [])

        material = factory.terrain_material(
            shader_tuid,
            zone_tuid,
            5,
            lightmap,
            directional,
            vertex_colors=True,
        )
        cached = factory.terrain_material(
            shader_tuid,
            zone_tuid,
            5,
            lightmap,
            directional,
            vertex_colors=True,
        )

        self.assertIs(material, cached)
        self.assertTrue(material["insomniac_terrain_material"])
        self.assertTrue(material["insomniac_vertex_lighting"])
        self.assertEqual(material["insomniac_lightmap_index"], 5)
        nodes = material.node_tree.nodes
        principled = nodes["Principled BSDF"]
        vertex = nodes["R3_Terrain_Vertex_Color"]
        vertex_multiply = nodes["R3_Terrain_Vertex_Color_Multiply"]
        lightmap_texture = nodes["R3_Terrain_Lightmap_0005"]
        lightmap_multiply = nodes["R3_Terrain_Lightmap_Multiply"]
        directional_texture = nodes[
            "R3_Terrain_Directional_Lightmap_0005"
        ]
        directional_multiply = nodes["R3_Terrain_Directional_Multiply"]
        self.assertEqual(vertex.layer_name, "InsomniacVertexColor")
        self.assertEqual(
            nodes["R3_Terrain_Lightmap_UV"].uv_map,
            "LightmapUV",
        )
        self.assertEqual(
            lightmap_texture.image.colorspace_settings.name,
            "sRGB",
        )
        self.assertEqual(
            principled.inputs["Base Color"].links[0].from_node,
            directional_multiply,
        )
        self.assertEqual(
            directional_multiply.inputs[1].links[0].from_node,
            lightmap_multiply,
        )
        self.assertEqual(
            lightmap_multiply.inputs[1].links[0].from_node,
            vertex_multiply,
        )
        self.assertEqual(
            lightmap_multiply.inputs[2].links[0].from_node,
            lightmap_texture,
        )
        self.assertEqual(
            vertex_multiply.inputs[2].links[0].from_node,
            vertex,
        )
        self.assertEqual(
            lightmap_texture.image["insomniac_zone_tuid"],
            f"0x{zone_tuid:016X}",
        )
        self.assertEqual(
            directional_texture.image.colorspace_settings.name,
            "Non-Color",
        )
        self.assertEqual(
            directional_texture.image["insomniac_texture_role"],
            "directional_lightmap",
        )
        self.assertEqual(
            directional_multiply.inputs[2].links[0].from_node,
            nodes["R3_Terrain_RNM_Factor"],
        )
        self.assertEqual(
            material["insomniac_directional_lightmap_model"],
            "RADIOSITY_NORMAL_MAPPING",
        )
        for index, expected in enumerate(
            (
                (0.81649658, 0.0, 0.57735027),
                (-0.40824829, 0.70710678, 0.57735027),
                (-0.40824829, -0.70710678, 0.57735027),
            )
        ):
            np.testing.assert_allclose(
                nodes[f"R3_Terrain_RNM_Basis_{index}_Dot"]
                .inputs[1]
                .default_value[:3],
                expected,
            )

    def _lightmap_scale_fixture(
        self,
        game_id: str = "RESISTANCE_3",
    ) -> tuple[_MaterialFactory, Zone, dict[int, DecodedTexture]]:
        """Return two lightmaps of equal color, one with 8x the scale."""

        zone_tuid = 0x1020_3040_5060_7080
        shader = ShaderInfo(0x1234, None, None, None, None, material_word=0)
        reader = _MaterialReader(game_id, shader, {})
        lightmaps = {
            index: self._decoded_texture(index, tuid=zone_tuid, value=192)
            for index in (3, 4)
        }
        reader.tie_instance_lightmaps = True
        reader.lightmap_scales_brightness = game_id == "RESISTANCE_3"
        reader.zone_lightmap_infos = lambda _zone_tuid: {
            index: texture.info for index, texture in lightmaps.items()
        }
        reader.read_zone_lightmap = lambda _zone, index: lightmaps[index]
        reader.directional_lightmaps = {
            index: self._decoded_texture(index, tuid=zone_tuid, value=128)
            for index in lightmaps
        }
        matrix = np.eye(4, dtype=np.float32)
        zone = Zone(
            tuid=zone_tuid,
            tie_instances=[
                PlacedInstance(
                    asset_tuid=1,
                    instance_tuid=index,
                    name=f"Tie_{index}",
                    matrix=matrix,
                    lightmap_index=index,
                    lightmap_zone_tuid=zone_tuid,
                    lightmap_scale=scale,
                )
                for index, scale in ((3, 0.25), (4, 2.0))
            ]
            + [
                PlacedInstance(
                    asset_tuid=1,
                    instance_tuid=5,
                    name="Tie_Without_Lightmap",
                    matrix=matrix,
                )
            ],
            terrain_meshes=[],
            shader_tuids=(),
        )
        factory = _MaterialFactory(reader, True, [])
        factory.prepare_lightmap_brightness((zone,))
        factory.prepare_tie_lightmap_atlas((zone,))
        return factory, zone, lightmaps

    def test_r3_lightmap_scales_are_relative_to_the_bright_areas(self) -> None:
        factory, zone, _lightmaps = self._lightmap_scale_fixture()

        # Half of the texels belong to the brighter map, so it is the
        # reference: linear color x directional response x scale.
        light = ((192 / 255 + 0.055) / 1.055) ** 2.4 * (128 / 255)
        self.assertAlmostEqual(
            factory.lightmap_reference,
            light * 2.0,
            places=5,
        )

        objects = []
        for instance in zone.tie_instances:
            obj = bpy.data.objects.new(instance.name, None)
            self.addCleanup(bpy.data.objects.remove, obj)
            factory.apply_tie_lightmap_transform(obj, instance)
            objects.append(obj)
        dark, bright, unlit = objects
        name = "insomniac_lightmap_brightness"
        self.assertAlmostEqual(bright[name], 1.0 / light, places=4)
        self.assertAlmostEqual(dark[name], bright[name] / 8.0, places=4)
        self.assertNotIn(name, unlit)

        # A stored scale of 0 must not read as a missing brightness.
        zone.tie_instances[0].lightmap_scale = 0.0
        factory.apply_tie_lightmap_transform(dark, zone.tie_instances[0])
        self.assertGreater(dark[name], 1e-5)
        self.assertLess(dark[name], 1e-3)

    def test_r3_tie_material_applies_the_lightmap_brightness(self) -> None:
        factory, _zone, _lightmaps = self._lightmap_scale_fixture()

        nodes = factory.vertex_lit_material(
            0x1234,
            variant_kind="TIE",
            lightmapped=True,
        ).node_tree.nodes

        multiply = nodes["R3_TIE_Lightmap_Brightness_Multiply"]
        attribute = nodes["R3_TIE_Lightmap_Brightness"]
        missing = nodes["R3_TIE_Lightmap_Brightness_Missing"]
        brightness = nodes["R3_TIE_Lightmap_Brightness_Or_One"]
        self.assertEqual(
            nodes["Principled BSDF"]
            .inputs["Base Color"]
            .links[0]
            .from_node,
            multiply,
        )
        self.assertTrue(multiply.use_clamp)
        self.assertEqual(
            multiply.inputs[1].links[0].from_node,
            nodes["R3_TIE_Directional_Multiply"],
        )
        self.assertEqual(multiply.inputs[2].links[0].from_node, brightness)
        self.assertEqual(attribute.attribute_type, "OBJECT")
        self.assertEqual(
            attribute.attribute_name,
            "insomniac_lightmap_brightness",
        )
        self.assertEqual(brightness.operation, "ADD")
        self.assertEqual(brightness.inputs[0].links[0].from_node, attribute)
        self.assertEqual(brightness.inputs[1].links[0].from_node, missing)
        self.assertEqual(missing.operation, "COMPARE")
        self.assertEqual(missing.inputs[0].links[0].from_node, attribute)

    def test_r3_terrain_material_applies_the_lightmap_brightness(self) -> None:
        factory, zone, lightmaps = self._lightmap_scale_fixture()

        dark, bright = (
            factory.terrain_material(
                0x1234,
                zone.tuid,
                index,
                lightmaps[index],
                factory.reader.directional_lightmaps[index],
                vertex_colors=False,
                lightmap_scale=scale,
            )
            for index, scale in ((3, 0.25), (4, 2.0))
        )

        for material, scale in ((dark, 0.25), (bright, 2.0)):
            nodes = material.node_tree.nodes
            multiply = nodes["R3_Terrain_Lightmap_Brightness_Multiply"]
            value = nodes["R3_Terrain_Lightmap_Brightness"].outputs["Value"]
            self.assertEqual(
                nodes["Principled BSDF"]
                .inputs["Base Color"]
                .links[0]
                .from_node,
                multiply,
            )
            self.assertTrue(multiply.use_clamp)
            self.assertAlmostEqual(
                value.default_value,
                scale / factory.lightmap_reference,
                places=4,
            )
            self.assertEqual(material["insomniac_lightmap_scale"], scale)
            self.assertAlmostEqual(
                material["insomniac_lightmap_brightness"],
                value.default_value,
                places=4,
            )

    def test_unproven_lightmap_scales_are_not_applied(self) -> None:
        factory, zone, _lightmaps = self._lightmap_scale_fixture("RATCHET_TOD")

        self.assertIsNone(factory.lightmap_reference)
        obj = bpy.data.objects.new("Tie", None)
        self.addCleanup(bpy.data.objects.remove, obj)
        factory.apply_tie_lightmap_transform(obj, zone.tie_instances[0])
        self.assertIn("insomniac_lightmap_uv_scale", obj)
        self.assertNotIn("insomniac_lightmap_brightness", obj)
        material = factory.vertex_lit_material(
            0x1234,
            variant_kind="TIE",
            lightmapped=True,
        )
        self.assertNotIn(
            "R3_TIE_Lightmap_Brightness_Multiply",
            material.node_tree.nodes,
        )

    def test_r3_directional_material_survives_save_and_reopen(self) -> None:
        shader_tuid = 0x1234
        zone_tuid = 0x1020_3040_5060_7080
        albedo_id = 0x200
        shader = ShaderInfo(
            shader_tuid,
            albedo_id,
            None,
            None,
            None,
            material_word=0,
        )
        reader = _MaterialReader(
            "RESISTANCE_3",
            shader,
            {albedo_id: self._decoded_texture(albedo_id)},
        )
        factory = _MaterialFactory(reader, True, [])
        material = factory.terrain_material(
            shader_tuid,
            zone_tuid,
            5,
            self._decoded_texture(5, tuid=zone_tuid, value=192),
            self._decoded_texture(5, tuid=zone_tuid, value=128),
            vertex_colors=True,
        )
        material_name = material.name
        material.use_fake_user = True

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "r3_directional.blend"
            self.assertEqual(
                bpy.ops.wm.save_as_mainfile(filepath=str(output)),
                {"FINISHED"},
            )
            self.assertEqual(
                bpy.ops.wm.open_mainfile(filepath=str(output)),
                {"FINISHED"},
            )

        persisted = bpy.data.materials[material_name]
        directional = persisted.node_tree.nodes[
            "R3_Terrain_Directional_Lightmap_0005"
        ]
        self.assertTrue(directional.image.packed_file)
        self.assertEqual(
            directional.image.colorspace_settings.name,
            "Non-Color",
        )
        self.assertIsNotNone(
            persisted.node_tree.nodes.get("R3_Terrain_RNM_Factor")
        )

    def test_r3_directional_atlas_resizes_integral_sentinel_maps(self) -> None:
        source = np.full((4, 4, 4), 251, dtype=np.uint8)

        expanded = _MaterialFactory._resize_directional_lightmap(
            source,
            16,
            16,
        )
        reduced = _MaterialFactory._resize_directional_lightmap(
            expanded,
            2,
            2,
        )

        self.assertEqual(expanded.shape, (16, 16, 4))
        self.assertEqual(reduced.shape, (2, 2, 4))
        self.assertTrue(np.all(expanded == 251))
        self.assertTrue(np.all(reduced == 251))

    def test_r3_tie_material_multiplies_vertex_lighting(self) -> None:
        shader_tuid = 0x1234
        albedo_id = 0x200
        shader = ShaderInfo(
            shader_tuid,
            albedo_id,
            None,
            None,
            None,
            material_word=0,
        )
        reader = _MaterialReader(
            "RESISTANCE_3",
            shader,
            {albedo_id: self._decoded_texture(albedo_id)},
        )
        zone_tuid = 0x1020_3040_5060_7080
        lightmap_index = 7
        lightmap = self._decoded_texture(
            lightmap_index,
            tuid=zone_tuid,
            format_code=0x88,
            value=192,
        )
        reader.tie_instance_lightmaps = True
        reader.zone_lightmap_infos = lambda _zone_tuid: {
            lightmap_index: lightmap.info
        }
        reader.read_zone_lightmap = (
            lambda _zone_tuid, _lightmap_index: lightmap
        )
        reader.directional_lightmaps[lightmap_index] = self._decoded_texture(
            lightmap_index,
            tuid=zone_tuid,
            format_code=0x86,
            value=128,
        )
        factory = _MaterialFactory(reader, True, [])
        factory.prepare_tie_lightmap_atlas(
            (
                Zone(
                    tuid=zone_tuid,
                    tie_instances=[
                        PlacedInstance(
                            asset_tuid=1,
                            instance_tuid=2,
                            name="Tie",
                            matrix=np.eye(4, dtype=np.float32),
                            lightmap_index=lightmap_index,
                            lightmap_zone_tuid=zone_tuid,
                        )
                    ],
                    terrain_meshes=[],
                    shader_tuids=(),
                ),
            )
        )

        material = factory.vertex_lit_material(
            shader_tuid,
            variant_kind="TIE",
            lightmapped=True,
        )
        cached = factory.vertex_lit_material(
            shader_tuid,
            variant_kind="TIE",
            lightmapped=True,
        )

        self.assertIs(material, cached)
        self.assertTrue(material["insomniac_vertex_lit_material"])
        self.assertEqual(material["insomniac_vertex_lit_kind"], "TIE")
        self.assertEqual(
            factory.tie_lightmap_atlas["insomniac_lightmap_count"],
            1,
        )
        nodes = material.node_tree.nodes
        vertex = nodes["R3_TIE_Vertex_Color"]
        multiply = nodes["R3_TIE_Vertex_Color_Multiply"]
        principled = nodes["Principled BSDF"]
        self.assertEqual(vertex.layer_name, "InsomniacVertexColor")
        lightmap_multiply = nodes["R3_TIE_Lightmap_Multiply"]
        self.assertEqual(
            principled.inputs["Base Color"].links[0].from_node,
            nodes["R3_TIE_Directional_Multiply"],
        )
        self.assertEqual(
            nodes["R3_TIE_Directional_Multiply"]
            .inputs[1]
            .links[0]
            .from_node,
            lightmap_multiply,
        )
        self.assertEqual(
            lightmap_multiply.inputs[1].links[0].from_node,
            multiply,
        )
        self.assertEqual(
            multiply.inputs[2].links[0].from_node,
            vertex,
        )
        atlas = nodes["R3_TIE_Lightmap_Atlas"]
        self.assertIs(atlas.image, factory.tie_lightmap_atlas)
        directional_atlas = nodes["R3_TIE_Directional_Lightmap_Atlas"]
        self.assertIs(
            directional_atlas.image,
            factory.tie_directional_lightmap_atlas,
        )
        self.assertEqual(
            directional_atlas.image.colorspace_settings.name,
            "Non-Color",
        )
        self.assertEqual(
            directional_atlas.image["insomniac_lightmap_count"],
            1,
        )
        self.assertEqual(
            nodes["R3_TIE_Lightmap_Scale"].attribute_name,
            "insomniac_lightmap_uv_scale",
        )
        self.assertEqual(
            nodes["R3_TIE_Lightmap_Offset"].attribute_name,
            "insomniac_lightmap_uv_offset",
        )

        positions = np.asarray(
            ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
            dtype=np.float32,
        )
        uvs = np.zeros((3, 2), dtype=np.float32)
        indices = np.asarray((0, 1, 2), dtype=np.int32)
        colors = np.ones((3, 4), dtype=np.float32)
        geometries, routed_materials = (
            _static_asset_geometry_and_materials(
                factory,
                TieAsset(
                    tuid=1,
                    meshes=[
                        MeshGeometry(
                            shader_index=0,
                            positions=positions,
                            uvs=uvs,
                            indices=indices,
                            colors=colors,
                        ),
                        MeshGeometry(
                            shader_index=0,
                            positions=positions,
                            uvs=uvs,
                            indices=indices,
                            secondary_uvs=uvs,
                            colors=colors,
                        ),
                    ],
                    shader_tuids=(shader_tuid,),
                ),
                variant_kind="TIE",
            )
        )
        self.assertNotEqual(
            geometries[0].shader_index,
            geometries[1].shader_index,
        )
        self.assertEqual(len(routed_materials), 2)
        self.assertIsNone(
            routed_materials[geometries[0].shader_index]
            .node_tree.nodes.get("R3_TIE_Lightmap_Atlas")
        )
        self.assertIsNotNone(
            routed_materials[geometries[1].shader_index]
            .node_tree.nodes.get("R3_TIE_Lightmap_Atlas")
        )

    def test_tod_shader_vectors_are_named(self) -> None:
        shader_tuid = 0x77
        albedo_id = 0x300
        shader = ShaderInfo(
            shader_tuid,
            albedo_id,
            None,
            None,
            None,
            material_word=0x19 << 24,
            material_values=(
                (0.0, 0.0, 0.0, 0.0),
                (0.0, 1.0, 1.0, 3.0),
                (1.0, 1.0, 1.0, 0.4),
                (0.02, -0.01, 8.0, 0.0),
                (0.0, 0.0, 99.0, 0.0),
                (0.0, 0.0, 0.0, 0.0),
            ),
            detail_uv_scale_index=(3, 2),
        )
        reader = _MaterialReader(
            "RATCHET_TOD",
            shader,
            {albedo_id: self._decoded_texture(albedo_id)},
        )
        material = _MaterialFactory(reader, True, []).material(shader_tuid)

        self.assertEqual(material["insomniac_tod_use_bits"], 0x19)
        self.assertEqual(
            list(material["insomniac_tod_use_bit_names"]),
            ["PARALLAX", "NORMAL_MAP", "DETAIL_MAP"],
        )
        self.assertAlmostEqual(material["insomniac_tod_parallax_scale"], 0.02)
        self.assertAlmostEqual(material["insomniac_tod_parallax_bias"], -0.01)
        self.assertAlmostEqual(material["insomniac_tod_detail_tiling"], 8.0)
        self.assertAlmostEqual(
            material["insomniac_tod_reflection_tint"][3],
            0.4,
            places=6,
        )
        self.assertEqual(shader.detail_uv_scale, 8.0)

    def test_tod_tie_lightmap_without_vertex_colors(self) -> None:
        shader_tuid = 0x1234
        albedo_id = 0x200
        shader = ShaderInfo(
            shader_tuid,
            albedo_id,
            None,
            None,
            None,
            material_word=0,
        )
        reader = _MaterialReader(
            "RATCHET_TOD",
            shader,
            {albedo_id: self._decoded_texture(albedo_id)},
        )
        lightmap = self._decoded_texture(0x5400, format_code=0x86, value=96)
        reader.tie_instance_lightmaps = True
        reader.tie_lightmap_atlas_downsample = 1
        reader.zone_lightmap_infos = lambda _zone_tuid: {3: lightmap.info}
        reader.read_zone_lightmap = lambda _zone, _index: lightmap
        factory = _MaterialFactory(reader, True, [])
        factory.prepare_tie_lightmap_atlas(
            (
                Zone(
                    tuid=0,
                    tie_instances=[
                        PlacedInstance(
                            asset_tuid=1,
                            instance_tuid=2,
                            name="Tie",
                            matrix=np.eye(4, dtype=np.float32),
                            lightmap_index=3,
                            lightmap_zone_tuid=0,
                            lightmap_scale=1.5,
                        )
                    ],
                    terrain_meshes=[],
                    shader_tuids=(),
                ),
            )
        )
        self.assertEqual(
            factory.tie_lightmap_atlas["insomniac_lightmap_downsample"],
            1,
        )

        positions = np.asarray(
            ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
            dtype=np.float32,
        )
        uvs = np.zeros((3, 2), dtype=np.float32)
        indices = np.asarray((0, 1, 2), dtype=np.int32)
        geometries, routed_materials = (
            _static_asset_geometry_and_materials(
                factory,
                TieAsset(
                    tuid=1,
                    meshes=[
                        MeshGeometry(
                            shader_index=0,
                            positions=positions,
                            uvs=uvs,
                            indices=indices,
                        ),
                        MeshGeometry(
                            shader_index=0,
                            positions=positions,
                            uvs=uvs,
                            indices=indices,
                            secondary_uvs=uvs,
                        ),
                    ],
                    shader_tuids=(shader_tuid,),
                ),
                variant_kind="TIE",
            )
        )
        unlit = routed_materials[geometries[0].shader_index]
        lit = routed_materials[geometries[1].shader_index]
        self.assertIs(unlit, factory.material(shader_tuid))
        self.assertTrue(lit.name.endswith("_TIE_Lightmap"))
        self.assertFalse(lit["insomniac_vertex_lit_material"])
        nodes = lit.node_tree.nodes
        self.assertIsNone(nodes.get("R3_TIE_Vertex_Color"))
        self.assertIsNotNone(nodes.get("R3_TIE_Lightmap_Atlas"))
        self.assertEqual(
            nodes["Principled BSDF"]
            .inputs["Base Color"]
            .links[0]
            .from_node,
            nodes["R3_TIE_Lightmap_Multiply"],
        )

    def test_all_supported_games_import_verified_data_maps(self) -> None:
        texture_ids = {
            "albedo": 0x710,
            "normal": 0x720,
            "surface": 0x730,
            "detail": 0x740,
        }
        textures = {
            role: self._decoded_texture(
                texture_id,
                format_code=0x08 if role == "normal" else 0x06,
                value=128 if role == "normal" else 255,
            )
            for role, texture_id in texture_ids.items()
        }
        by_id = {
            texture.info.id: texture for texture in textures.values()
        }

        for index, game_id in enumerate(
            (
                "RATCHET_TOD",
                "RESISTANCE_2",
                "RESISTANCE_3",
                "RESISTANCE_BURNING_SKIES",
            )
        ):
            with self.subTest(game_id=game_id):
                is_vita = game_id == "RESISTANCE_BURNING_SKIES"
                shader = ShaderInfo(
                    tuid=0x200 + index,
                    albedo_texture_id=texture_ids["albedo"],
                    normal_texture_id=texture_ids["normal"],
                    specular_texture_id=texture_ids["surface"],
                    detail_texture_id=texture_ids["detail"],
                    texture_lookup_paths=(
                        "fixture/albedo",
                        "fixture/normal",
                        "fixture/surface",
                        "fixture/detail",
                    ),
                    texture_map_indices=(0, 1, 2, 3),
                    material_word=0x1C00_0000,
                    normal_texture_encoding=(
                        "DIRECT" if is_vita else "RECONSTRUCTED"
                    ),
                    specular_texture_semantics=(
                        "GLOSS" if is_vita else "PACKED"
                    ),
                )
                reader = _MaterialReader(game_id, shader, by_id)
                material = _MaterialFactory(
                    reader,
                    True,
                    [],
                ).material(shader.tuid)
                data_nodes = (
                    material.node_tree.nodes[
                        f"Normal_{texture_ids['normal']:08X}"
                    ],
                    material.node_tree.nodes[
                        (
                            "Gloss"
                            if is_vita
                            else "Packed"
                        )
                        + f"_{texture_ids['surface']:08X}"
                    ],
                    material.node_tree.nodes[
                        f"Detail_{texture_ids['detail']:08X}"
                    ],
                )
                diffuse = material.node_tree.nodes[
                    f"Diffuse_{texture_ids['albedo']:08X}"
                ]
                detail = data_nodes[-1]

                self.assertEqual(
                    diffuse.image.colorspace_settings.name,
                    "sRGB",
                )
                for node in data_nodes:
                    self.assertEqual(
                        node.image.colorspace_settings.name,
                        "Non-Color",
                    )
                    self.assertEqual(
                        node.image.alpha_mode,
                        "CHANNEL_PACKED",
                    )
                self.assertFalse(detail.outputs["Color"].is_linked)
                self.assertTrue(material["insomniac_detail_data_only"])
                self.assertEqual(reader.clear_texture_cache_calls, 1)

    def test_r2_r3_compose_verified_signed_detail_maps(self) -> None:
        for index, game_id in enumerate(("RESISTANCE_2", "RESISTANCE_3")):
            with self.subTest(game_id=game_id):
                shader, textures = self._detail_fixture(0x800 + index)
                reader = _MaterialReader(game_id, shader, textures)
                material = _MaterialFactory(reader, True, []).material(
                    shader.tuid
                )
                nodes = material.node_tree.nodes
                detail_id = shader.detail_texture_id
                normal_id = shader.normal_texture_id
                packed_id = shader.specular_texture_id
                self.assertIsNotNone(detail_id)
                self.assertIsNotNone(normal_id)
                self.assertIsNotNone(packed_id)

                detail = nodes[f"Detail_{detail_id:08X}"]
                coordinates = nodes[f"Detail_UV_{shader.tuid:016X}"]
                mapping = nodes[f"Detail_Mapping_{shader.tuid:016X}"]
                channels = nodes[f"Detail_Channels_{detail_id:08X}"]
                weight = nodes[f"Detail_Weight_{detail_id:08X}"]
                packed = nodes[f"Packed_{packed_id:08X}"]
                diffuse = nodes[f"Detail_Diffuse_Multiply_{detail_id:08X}"]
                normal = nodes[f"Normal_Map_{normal_id:08X}"]
                normal_rgb = nodes[f"Detail_Normal_RGB_{detail_id:08X}"]
                roughness = nodes[f"Roughness_{packed_id:08X}"]
                gloss = nodes[f"Detail_Gloss_Multiply_{detail_id:08X}"]
                principled = nodes["Principled BSDF"]

                self.assertFalse(material["insomniac_detail_data_only"])
                self.assertTrue(material["insomniac_detail_composed"])
                self.assertEqual(material["insomniac_detail_uv_scale"], 8.0)
                self.assertEqual(
                    material["insomniac_detail_sampler_address"],
                    "0x00031101",
                )
                self.assertEqual(
                    material["insomniac_detail_channels"],
                    "RG=TANGENT_NORMAL,B=DIFFUSE,A=GLOSS",
                )
                self.assertEqual(
                    tuple(mapping.inputs["Scale"].default_value),
                    (8.0, 8.0, 1.0),
                )
                self.assertTrue(
                    self._has_link(
                        material,
                        coordinates,
                        mapping,
                        "Vector",
                        from_socket="UV",
                    )
                )
                self.assertTrue(
                    self._has_link(
                        material,
                        mapping,
                        detail,
                        "Vector",
                        from_socket="Vector",
                    )
                )
                self.assertTrue(
                    self._has_link(material, detail, channels, "Color")
                )
                self.assertTrue(
                    self._has_link(
                        material,
                        packed,
                        weight,
                        0,
                        from_socket="Alpha",
                    )
                )
                self.assertEqual(weight.operation, "MULTIPLY")
                self.assertEqual(weight.inputs[1].default_value, 1.0)
                for channel in "RGBA":
                    quantized = nodes[
                        f"Detail_Quantized_{channel}_{detail_id:08X}"
                    ]
                    rounded = nodes[
                        f"Detail_Rounded_{channel}_{detail_id:08X}"
                    ]
                    signed = nodes[
                        f"Detail_Signed_{channel}_{detail_id:08X}"
                    ]
                    self.assertEqual(quantized.operation, "MULTIPLY")
                    self.assertEqual(
                        quantized.inputs[1].default_value,
                        255.0,
                    )
                    self.assertEqual(rounded.operation, "ROUND")
                    self.assertEqual(signed.operation, "MULTIPLY_ADD")
                    self.assertAlmostEqual(
                        signed.inputs[1].default_value,
                        1.0 / 127.0,
                    )
                    self.assertAlmostEqual(
                        signed.inputs[2].default_value,
                        -128.0 / 127.0,
                    )
                self.assertTrue(
                    self._has_link(
                        material,
                        diffuse,
                        principled,
                        "Base Color",
                    )
                )
                self.assertTrue(
                    self._has_link(
                        material,
                        normal_rgb,
                        normal,
                        "Color",
                    )
                )
                self.assertTrue(
                    self._has_link(material, gloss, roughness, 1)
                )

    def test_detail_composition_rejects_unverified_layouts(self) -> None:
        shader, textures = self._detail_fixture(0x810)
        cases = (
            (
                "DETAIL_FLAG_DISABLED",
                replace(shader, material_word=0x0C00_0000),
            ),
            (
                "CUSTOM_MATERIAL_PROGRAM",
                replace(shader, material_program_tuid=1),
            ),
            (
                "UNSIGNED_OR_UNKNOWN_SAMPLER",
                replace(shader, detail_sampler_address=0x0003_0101),
            ),
        )
        for reason, candidate in cases:
            with self.subTest(reason=reason):
                reader = _MaterialReader("RESISTANCE_3", candidate, textures)
                material = _MaterialFactory(reader, True, []).material(
                    candidate.tuid
                )
                detail = material.node_tree.nodes[
                    f"Detail_{candidate.detail_texture_id:08X}"
                ]

                self.assertTrue(material["insomniac_detail_data_only"])
                self.assertFalse(material["insomniac_detail_composed"])
                self.assertEqual(
                    material["insomniac_detail_data_only_reason"],
                    reason,
                )
                self.assertFalse(detail.outputs["Color"].is_linked)

    def test_importing_again_keeps_the_material_and_its_edits(self) -> None:
        shader, textures = self._detail_fixture(0x820)
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        first = _MaterialFactory(reader, True, [])
        material = first.material(shader.tuid)
        note = material.node_tree.nodes.new("NodeFrame")
        note.label = "added by the user"
        principled = material.node_tree.nodes["Principled BSDF"]
        principled.inputs["Roughness"].default_value = 0.125
        node_names = [node.name for node in material.node_tree.nodes]
        reader.texture_reads.clear()

        for enabled in (True, False):
            with self.subTest(materials=enabled):
                again = _MaterialFactory(reader, enabled, [])
                self.assertIs(again.material(shader.tuid), material)
                self.assertEqual(
                    [node.name for node in material.node_tree.nodes],
                    node_names,
                )
                self.assertAlmostEqual(
                    principled.inputs["Roughness"].default_value,
                    0.125,
                )
                if enabled:
                    self.assertEqual(again.images, first.images)
        self.assertEqual(reader.texture_reads, [])

    def test_changed_import_rebuilds_the_material_from_scratch(self) -> None:
        shader, textures = self._detail_fixture(0x830)
        reader = _MaterialReader("RESISTANCE_3", shader, textures)

        def build(enabled=True, warnings=None, **options):
            return _MaterialFactory(
                reader,
                enabled,
                [] if warnings is None else warnings,
                **options,
            ).material(shader.tuid)

        def describe(material):
            tree = material.node_tree
            return (
                sorted(node.name for node in tree.nodes),
                sorted(
                    (
                        link.from_node.name,
                        link.from_socket.identifier,
                        link.to_node.name,
                        link.to_socket.identifier,
                    )
                    for link in tree.links
                ),
                sorted(material.keys()),
                material["insomniac_material_build"],
            )

        def fresh(**options):
            for material in tuple(bpy.data.materials):
                bpy.data.materials.remove(material)
            return describe(build(**options))

        standard = fresh()
        enhanced = fresh(cycles_materials=True)
        self.assertNotEqual(standard, enhanced)

        def older_version():
            material = build()
            material["insomniac_material_build"] = "R3_STANDARD:older"
            material["insomniac_retired_property"] = True

        def missing_texture():
            saved = dict(textures)
            for image in tuple(bpy.data.images):
                bpy.data.images.remove(image)
            reader.read_texture = mock.Mock(
                side_effect=InsomniacError("synthetic missing texture"),
            )
            try:
                warnings: list[str] = []
                build(warnings=warnings)
                self.assertTrue(warnings)
            finally:
                del reader.read_texture
            self.assertEqual(textures, saved)

        for label, previous in (
            ("without textures", lambda: build(enabled=False)),
            ("other mode", lambda: build(cycles_materials=True)),
            ("older version", older_version),
            ("missing texture", missing_texture),
        ):
            with self.subTest(previous=label):
                for material in tuple(bpy.data.materials):
                    bpy.data.materials.remove(material)
                previous()
                self.assertEqual(describe(build()), standard)
                self.assertEqual(len(bpy.data.materials), 1)

    def test_unreadable_shader_does_not_replace_a_built_material(self) -> None:
        shader, textures = self._detail_fixture(0x840)
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        node_count = len(material.node_tree.nodes)
        reader.read_shader = mock.Mock(
            side_effect=InsomniacError("synthetic missing shader"),
        )
        warnings: list[str] = []

        again = _MaterialFactory(reader, True, warnings).material(shader.tuid)

        self.assertIs(again, material)
        self.assertEqual(len(material.node_tree.nodes), node_count)
        self.assertEqual(len(warnings), 1)

    def test_animated_uv_variant_follows_a_rebuilt_material(self) -> None:
        shader, textures = self._detail_fixture(0x850)
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        animation = UvAnimation(scroll_u=0.5, scroll_v=0.0, rotation=0.0)

        def variant(enabled: bool) -> bpy.types.Material:
            material = _MaterialFactory(reader, enabled, []).material(
                shader.tuid
            )
            return _uv_animated_material(material, animation)

        def image_nodes(material: bpy.types.Material) -> int:
            return sum(
                node.bl_idname == "ShaderNodeTexImage"
                for node in material.node_tree.nodes
            )

        plain = variant(enabled=False)
        self.assertEqual(image_nodes(plain), 0)
        textured = variant(enabled=True)
        self.assertGreater(image_nodes(textured), 0)
        self.assertIs(variant(enabled=True), textured)
        self.assertIsNot(
            _uv_animated_material(
                bpy.data.materials[textured.name.split("_UVAnim")[0]],
                replace(animation, scroll_u=0.25),
            ),
            textured,
        )

        # Deleting a variant, as undo also does, must not break the next one.
        name = textured.name
        bpy.data.materials.remove(textured)
        self.assertEqual(variant(enabled=True).name, name)

    def test_burning_skies_connects_dedicated_specular_data(self) -> None:
        texture_id = 0x750
        shader = ShaderInfo(
            tuid=0x250,
            albedo_texture_id=None,
            normal_texture_id=None,
            specular_texture_id=texture_id,
            detail_texture_id=None,
            texture_lookup_paths=(None, None, "fixture/specular", None),
            specular_texture_semantics="SPECULAR",
        )
        reader = _MaterialReader(
            "RESISTANCE_BURNING_SKIES",
            shader,
            {
                texture_id: self._decoded_texture(
                    texture_id,
                    format_code=0x85000000,
                )
            },
        )
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]
        specular = material.node_tree.nodes[f"Specular_{texture_id:08X}"]

        self.assertEqual(
            specular.image.colorspace_settings.name,
            "Non-Color",
        )
        self.assertEqual(
            material["insomniac_specular_texture_id"],
            f"0x{texture_id:08X}",
        )
        self.assertTrue(
            self._has_link(
                material,
                specular,
                principled,
                "Specular IOR Level",
                from_socket="Color",
            )
        )
        self.assertIsNone(
            material.node_tree.nodes.get(f"Gloss_{texture_id:08X}")
        )

    def test_tod_texture_images_are_level_scoped(self) -> None:
        texture_id = 0x760
        shader = ShaderInfo(texture_id, texture_id, None, None, None)
        metropolis = _MaterialReader(
            "RATCHET_TOD",
            shader,
            {texture_id: self._decoded_texture(texture_id, value=64)},
        )
        metropolis.resource_prefix = (
            "PS3_GAME/USRDIR/packed/levels/metropolis"
        )
        apogee = _MaterialReader(
            "RATCHET_TOD",
            shader,
            {texture_id: self._decoded_texture(texture_id, value=192)},
        )
        apogee.resource_prefix = (
            "PS3_GAME/USRDIR/packed/levels/apogee_space_station"
        )

        metropolis_material = _MaterialFactory(
            metropolis,
            True,
            [],
        ).material(shader.tuid)
        apogee_material = _MaterialFactory(
            apogee,
            True,
            [],
        ).material(shader.tuid)
        metropolis_image = metropolis_material.node_tree.nodes[
            f"Diffuse_{texture_id:08X}"
        ].image
        apogee_image = apogee_material.node_tree.nodes[
            f"Diffuse_{texture_id:08X}"
        ].image

        self.assertIsNot(metropolis_image, apogee_image)
        self.assertIn("metropolis", metropolis_image.name)
        self.assertIn("apogee_space_station", apogee_image.name)
        self.assertEqual(
            metropolis_image["insomniac_asset_scope"],
            "metropolis",
        )
        self.assertEqual(
            apogee_image["insomniac_asset_scope"],
            "apogee_space_station",
        )

    def test_tod_raw_vectors_are_not_applied_as_base_color(self) -> None:
        shader = ShaderInfo(
            0x265,
            None,
            None,
            None,
            None,
            material_values=((0.25, 0.5, 0.75, 1.0),),
        )
        reader = _MaterialReader("RATCHET_TOD", shader, {})

        material = _MaterialFactory(
            reader,
            True,
            [],
            cycles_materials=True,
        ).material(shader.tuid)

        self.assertFalse(
            material["insomniac_base_color_factor_valid"]
        )
        self.assertEqual(
            tuple(material["insomniac_base_color_factor"]),
            (1.0, 1.0, 1.0, 1.0),
        )
        self.assertNotEqual(
            tuple(
                material.node_tree.nodes["Principled BSDF"]
                .inputs["Base Color"]
                .default_value
            ),
            (0.25, 0.5, 0.75, 1.0),
        )

    def test_lookup_paths_disambiguate_colliding_texture_ids(self) -> None:
        texture_id = 0x770
        shader = ShaderInfo(0x270, None, None, None, None)
        reader = _MaterialReader("RESISTANCE_2", shader, {})
        textures = {
            "textures/first": self._decoded_texture(
                texture_id,
                tuid=0x1111_1111_0000_0770,
                value=32,
            ),
            "textures/second": self._decoded_texture(
                texture_id,
                tuid=0x2222_2222_0000_0770,
                value=224,
            ),
        }

        def read_texture(
            requested_id: int,
            *,
            lookup_path: str | None = None,
        ) -> DecodedTexture:
            reader.texture_reads.append((requested_id, lookup_path))
            return textures[
                (lookup_path or "").replace("\\", "/").casefold()
            ]

        reader.read_texture = read_texture
        factory = _MaterialFactory(reader, True, [])
        first = factory.image(
            texture_id,
            lookup_path="textures/first",
        )
        second = factory.image(
            texture_id,
            lookup_path="textures/second",
        )
        first_again = factory.image(
            texture_id,
            lookup_path=r"Textures\First",
        )

        self.assertIs(first, first_again)
        self.assertIsNot(first, second)
        self.assertNotEqual(first.name, second.name)
        self.assertEqual(
            first["insomniac_texture_tuid"],
            "0x1111111100000770",
        )
        self.assertEqual(
            second["insomniac_texture_tuid"],
            "0x2222222200000770",
        )
        self.assertEqual(len(reader.texture_reads), 2)

    def test_reuses_map_analysis_after_releasing_reader_cache(self) -> None:
        shader, textures = self._surface_fixture(0x280)
        reader = _MaterialReader("RESISTANCE_2", shader, textures)
        factory = _MaterialFactory(reader, True, [])

        factory.material(0x280)
        reads_after_first = len(reader.texture_reads)
        factory.material(0x281)

        self.assertEqual(len(reader.texture_reads), reads_after_first)
        self.assertEqual(reader.clear_texture_cache_calls, 2)

    def test_r3_standard_material_builds_normal_and_gloss_nodes(self) -> None:
        shader, textures = self._surface_fixture(0x100)
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]
        normal_texture = material.node_tree.nodes["Normal_00000200"]
        normal_map = material.node_tree.nodes["Normal_Map_00000200"]
        separate = material.node_tree.nodes["Packed_Channels_00000300"]
        roughness = material.node_tree.nodes["Roughness_00000300"]

        self.assertFalse(material["insomniac_cycles_material"])
        self.assertTrue(material["insomniac_surface_material_channels"])
        self.assertEqual(material["insomniac_material_mode"], "R3_STANDARD")
        self.assertEqual(
            normal_texture.image.colorspace_settings.name,
            "Non-Color",
        )
        self.assertTrue(
            self._has_link(
                material,
                normal_map,
                principled,
                "Normal",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                separate,
                roughness,
                1,
                from_socket="Red",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                roughness,
                principled,
                "Roughness",
            )
        )
        self.assertFalse(principled.inputs["Metallic"].is_linked)
        self.assertEqual(principled.inputs["Metallic"].default_value, 0.0)

    def test_r2_standard_material_builds_normal_and_packed_gloss(self) -> None:
        shader, textures = self._surface_fixture(0x101)
        reader = _MaterialReader("RESISTANCE_2", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]
        normal_texture = material.node_tree.nodes["Normal_00000200"]
        normal_map = material.node_tree.nodes["Normal_Map_00000200"]
        packed = material.node_tree.nodes["Packed_00000300"]
        separate = material.node_tree.nodes["Packed_Channels_00000300"]
        roughness = material.node_tree.nodes["Roughness_00000300"]

        self.assertFalse(material["insomniac_cycles_material"])
        self.assertTrue(material["insomniac_surface_material_channels"])
        self.assertEqual(material["insomniac_material_mode"], "R2_STANDARD")
        self.assertEqual(
            normal_texture.image.colorspace_settings.name,
            "Non-Color",
        )
        self.assertEqual(separate.label, "R=gloss G=specular B=emission")
        self.assertTrue(
            self._has_link(
                material,
                normal_map,
                principled,
                "Normal",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                separate,
                roughness,
                1,
                from_socket="Red",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                roughness,
                principled,
                "Roughness",
            )
        )
        self.assertFalse(packed.outputs["Alpha"].is_linked)

    def test_r2_standard_material_connects_flagged_packed_specular(self) -> None:
        shader, textures = self._surface_fixture(
            0x102,
            material_word=0x0E00_0008,
        )
        reader = _MaterialReader("RESISTANCE_2", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]
        separate = material.node_tree.nodes["Packed_Channels_00000300"]

        self.assertTrue(
            self._has_link(
                material,
                separate,
                principled,
                "Specular IOR Level",
                from_socket="Green",
            )
        )

    def test_burning_skies_uses_direct_normal_and_dedicated_maps(self) -> None:
        texture_ids = {
            "albedo": 0x610,
            "normal": 0x620,
            "gloss": 0x630,
            "emissive": 0x640,
            "alpha": 0x650,
        }
        textures = {
            texture_id: DecodedTexture(
                TextureInfo(
                    id=texture_id,
                    tuid=texture_id,
                    format_code=0x83000000,
                    mip_count=1,
                    width=2,
                    height=2,
                    offset=0,
                    length=0,
                ),
                np.full((2, 2, 4), 255, dtype=np.uint8),
            )
            for texture_id in texture_ids.values()
        }
        shader = ShaderInfo(
            tuid=0x106,
            albedo_texture_id=texture_ids["albedo"],
            normal_texture_id=texture_ids["normal"],
            specular_texture_id=texture_ids["gloss"],
            detail_texture_id=None,
            texture_lookup_paths=(
                "albedo",
                "normal",
                "gloss",
                None,
            ),
            material_values=((0.5, 0.75, 1.0, 1.0),),
            normal_texture_encoding="DIRECT",
            specular_texture_semantics="GLOSS",
            emissive_texture_id=texture_ids["emissive"],
            emissive_texture_lookup_path="emissive",
            alpha_texture_id=texture_ids["alpha"],
            alpha_texture_lookup_path="alpha",
            emissive_color=(0.25, 0.5, 1.0),
            emissive_strength=2.5,
            emissive_enabled=True,
            use_emissive_texture=True,
            specular_power=100.0,
            alpha_mode_override="BLEND",
        )
        reader = _MaterialReader(
            "RESISTANCE_BURNING_SKIES",
            shader,
            textures,
        )
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]
        normal_texture = material.node_tree.nodes["Normal_00000620"]
        normal_map = material.node_tree.nodes["Normal_Map_00000620"]
        gloss_channel = material.node_tree.nodes["Gloss_Channel_00000630"]
        roughness = material.node_tree.nodes["Roughness_00000630"]
        emissive = material.node_tree.nodes["Emissive_00000640"]
        emissive_tint = material.node_tree.nodes[
            "Emissive_Tint_0000000000000106"
        ]
        alpha_channel = material.node_tree.nodes["Alpha_Channel_00000650"]

        self.assertEqual(material["insomniac_material_mode"], "RBS_STANDARD")
        self.assertIn("direct RGB normal", normal_texture.label)
        self.assertEqual(
            normal_texture.image.colorspace_settings.name,
            "Non-Color",
        )
        self.assertTrue(
            self._has_link(material, normal_map, principled, "Normal")
        )
        self.assertTrue(
            self._has_link(
                material,
                gloss_channel,
                roughness,
                1,
                from_socket="Red",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                roughness,
                principled,
                "Roughness",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                emissive,
                emissive_tint,
                0,
                from_socket="Color",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                emissive_tint,
                principled,
                "Emission Color",
            )
        )
        self.assertEqual(
            principled.inputs["Emission Strength"].default_value,
            2.5,
        )
        self.assertTrue(
            self._has_link(
                material,
                alpha_channel,
                principled,
                "Alpha",
                from_socket="Red",
            )
        )
        self.assertEqual(material.surface_render_method, "DITHERED")

    def test_burning_skies_uses_color_only_emissive_parameters(self) -> None:
        shader = ShaderInfo(
            tuid=0x107,
            albedo_texture_id=None,
            normal_texture_id=None,
            specular_texture_id=None,
            detail_texture_id=None,
            material_values=((0.25, 0.5, 0.75, 1.0),),
            specular_texture_semantics="GLOSS",
            emissive_color=(1.0, 0.5, 0.25),
            emissive_strength=2.0,
            emissive_enabled=True,
            use_emissive_texture=False,
        )
        reader = _MaterialReader(
            "RESISTANCE_BURNING_SKIES",
            shader,
            {},
        )
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]

        self.assertEqual(
            tuple(principled.inputs["Base Color"].default_value),
            (0.25, 0.5, 0.75, 1.0),
        )
        self.assertEqual(
            tuple(principled.inputs["Emission Color"].default_value),
            (1.0, 0.5, 0.25, 1.0),
        )
        self.assertEqual(
            principled.inputs["Emission Strength"].default_value,
            2.0,
        )
        self.assertTrue(material["insomniac_emissive_enabled"])
        self.assertFalse(material["insomniac_use_emissive_texture"])
        self.assertTrue(material["insomniac_emissive"])
        self.assertEqual(
            material["insomniac_emissive_color_source"],
            "AUTHORED_COLOR",
        )

    def test_burning_skies_reports_missing_enabled_emissive_map(self) -> None:
        shader = ShaderInfo(
            tuid=0x108,
            albedo_texture_id=None,
            normal_texture_id=None,
            specular_texture_id=None,
            detail_texture_id=None,
            emissive_color=(1.0, 0.5, 0.25),
            emissive_enabled=True,
            use_emissive_texture=True,
        )
        reader = _MaterialReader("RESISTANCE_BURNING_SKIES", shader, {})
        warnings: list[str] = []
        material = _MaterialFactory(reader, True, warnings).material(
            shader.tuid
        )
        principled = material.node_tree.nodes["Principled BSDF"]

        self.assertTrue(material["insomniac_use_emissive_texture"])
        self.assertFalse(principled.inputs["Emission Color"].is_linked)
        self.assertEqual(
            principled.inputs["Emission Strength"].default_value,
            0.0,
        )
        self.assertNotIn("insomniac_emissive_color_source", material)
        self.assertEqual(len(warnings), 1)
        self.assertIn("texture is enabled but no map was resolved", warnings[0])

    @unittest.skipUnless(
        os.environ.get("BURNING_SKIES_ARCHIVE"),
        "BURNING_SKIES_ARCHIVE is not set",
    )
    def test_burning_skies_real_color_only_emissive_materials(self) -> None:
        from insomniac_asset_io.core.source import GameSource
        from insomniac_asset_io.games.resistance_burning_skies.reader import (
            BurningSkiesReader,
        )

        expected = {
            0x6C1660E1224715A1: (
                (1.0, 0.5019608, 0.2509804, 1.0),
                (1.0, 0.5019608, 0.0, 1.0),
            ),
            0x98FE2F2A92B89201: (
                (1.0, 1.0, 0.0, 1.0),
                (1.0, 0.5019608, 0.2509804, 1.0),
            ),
        }
        with GameSource.open(Path(os.environ["BURNING_SKIES_ARCHIVE"])) as source:
            reader = BurningSkiesReader(source)
            warnings: list[str] = []
            factory = _MaterialFactory(reader, True, warnings)
            for shader_tuid, (base_color, emission_color) in expected.items():
                with self.subTest(shader_tuid=f"0x{shader_tuid:016X}"):
                    material = factory.material(shader_tuid)
                    principled = material.node_tree.nodes["Principled BSDF"]
                    for name, expected_color in (
                        ("Base Color", base_color),
                        ("Emission Color", emission_color),
                    ):
                        socket = principled.inputs[name]
                        self.assertFalse(socket.is_linked)
                        for actual, component in zip(
                            socket.default_value,
                            expected_color,
                            strict=True,
                        ):
                            self.assertAlmostEqual(actual, component)
                    for actual, component in zip(
                        material.diffuse_color,
                        base_color,
                        strict=True,
                    ):
                        self.assertAlmostEqual(actual, component)
                    self.assertEqual(
                        principled.inputs["Emission Strength"].default_value,
                        1.0,
                    )
                    self.assertTrue(material["insomniac_emissive"])
                    self.assertEqual(
                        material["insomniac_emissive_color_source"],
                        "AUTHORED_COLOR",
                    )
            self.assertEqual(warnings, [])

    def test_r3_goliath_wet_overlay_uses_luminance_coverage(self) -> None:
        shader, textures = self._alpha_fixture()
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]
        diffuse = material.node_tree.nodes["Diffuse_00000100"]
        coverage = material.node_tree.nodes[
            "Alpha_Coverage_5966249FD0D6149B"
        ]
        strength = material.node_tree.nodes[
            "Alpha_Strength_5966249FD0D6149B"
        ]

        self.assertEqual(
            material["insomniac_alpha_source"],
            "ALBEDO_LUMINANCE_X_MATERIAL_ALPHA",
        )
        self.assertEqual(
            material["insomniac_alpha_approximation"],
            "R3_MODE_1_BC1_LUMINANCE",
        )
        self.assertAlmostEqual(
            material["insomniac_alpha_factor"],
            1.2744,
            places=4,
        )
        self.assertFalse(material["insomniac_base_color_factor_valid"])
        self.assertEqual(strength.operation, "MULTIPLY")
        self.assertTrue(strength.use_clamp)
        self.assertAlmostEqual(
            strength.inputs[1].default_value,
            1.2744,
            places=4,
        )
        self.assertTrue(
            self._has_link(
                material,
                diffuse,
                coverage,
                "Color",
                from_socket="Color",
            )
        )
        self.assertTrue(self._has_link(material, coverage, strength, 0))
        self.assertTrue(
            self._has_link(material, strength, principled, "Alpha")
        )

        r2_reader = _MaterialReader("RESISTANCE_2", shader, textures)
        r2_material = _MaterialFactory(r2_reader, True, []).material(
            shader.tuid
        )
        r2_principled = r2_material.node_tree.nodes["Principled BSDF"]
        r2_diffuse = r2_material.node_tree.nodes["Diffuse_00000100"]

        self.assertIsNone(
            r2_material.node_tree.nodes.get(
                "Alpha_Coverage_5966249FD0D6149B"
            )
        )
        self.assertTrue(
            self._has_link(
                r2_material,
                r2_diffuse,
                r2_principled,
                "Alpha",
                from_socket="Alpha",
            )
        )

    def test_r3_frozen_overlay_uses_normal_projection_and_grazing(self) -> None:
        shader, textures = self._frozen_fixture()
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        warnings: list[str] = []
        material = _MaterialFactory(reader, True, warnings).material(
            shader.tuid
        )
        nodes = material.node_tree.nodes
        principled = nodes["Principled BSDF"]
        camera_normal = nodes[
            f"Frozen_Camera_Normal_{shader.tuid:016X}"
        ]
        normalize = nodes[f"Frozen_Normalize_{shader.tuid:016X}"]
        texture = nodes["Frozen_Texture_00000400"]
        coverage = nodes[f"Frozen_Coverage_{shader.tuid:016X}"]
        layer_weight = nodes[
            f"Frozen_Layer_Weight_{shader.tuid:016X}"
        ]
        grazing = nodes[f"Frozen_Grazing_{shader.tuid:016X}"]
        fresnel = nodes[f"Frozen_Fresnel_{shader.tuid:016X}"]
        strength = nodes[f"Frozen_Strength_{shader.tuid:016X}"]
        tint = nodes[f"Frozen_Tint_{shader.tuid:016X}"]
        screen = nodes[f"Frozen_Screen_{shader.tuid:016X}"]
        roughness = nodes[f"Frozen_Roughness_{shader.tuid:016X}"]
        normal = nodes["Normal_Map_00000200"]

        self.assertEqual(warnings, [])
        self.assertEqual(
            material["insomniac_effect_family"],
            FROZEN_EFFECT_FAMILY,
        )
        self.assertTrue(material["insomniac_frozen_overlay"])
        self.assertEqual(
            material["insomniac_frozen_projection"],
            "CAMERA_NORMAL_XY",
        )
        self.assertEqual(
            material["insomniac_frozen_program_tuid"],
            f"0x{FROZEN_EFFECT_PROGRAM_TUID:016X}",
        )
        self.assertEqual(texture.image["insomniac_texture_role"], "frozen")
        self.assertEqual(camera_normal.vector_type, "NORMAL")
        self.assertEqual(camera_normal.convert_from, "WORLD")
        self.assertEqual(camera_normal.convert_to, "CAMERA")
        self.assertEqual(texture.extension, "REPEAT")
        self.assertEqual(fresnel.operation, "POWER")
        self.assertEqual(screen.blend_type, "SCREEN")
        self.assertEqual(roughness.operation, "MULTIPLY")
        for actual, expected in zip(
            tint.inputs[1].default_value,
            (0.55, 0.65, 0.75),
            strict=True,
        ):
            self.assertAlmostEqual(actual, expected)
        self.assertTrue(
            self._has_link(
                material,
                normal,
                camera_normal,
                "Vector",
                from_socket="Normal",
            )
        )
        self.assertTrue(
            self._has_link(material, camera_normal, normalize, 0)
        )
        self.assertTrue(
            self._has_link(material, normalize, texture, "Vector")
        )
        self.assertTrue(
            self._has_link(
                material,
                texture,
                coverage,
                "Color",
                from_socket="Color",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                layer_weight,
                grazing,
                1,
                from_socket="Facing",
            )
        )
        self.assertTrue(
            self._has_link(material, strength, screen, "Fac")
        )
        self.assertTrue(
            self._has_link(material, screen, principled, "Base Color")
        )
        self.assertTrue(
            self._has_link(material, roughness, principled, "Roughness")
        )
        self.assertIn(
            (0x400, FROZEN_EFFECT_TEXTURE_PATH),
            reader.texture_reads,
        )

    def test_r3_molten_program_does_not_use_frozen_overlay(self) -> None:
        frozen, textures = self._frozen_fixture()
        shader = replace(
            frozen,
            tuid=frozen.tuid + 1,
            lookup_path="fixture/new_hulk_armor_molten",
            material_program_tuid=0x2B4B_1424_D6F6_0B51,
            effect_family=None,
        )
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)

        self.assertIsNone(
            material.node_tree.nodes.get("Frozen_Texture_00000400")
        )
        self.assertNotIn(
            (0x400, FROZEN_EFFECT_TEXTURE_PATH),
            reader.texture_reads,
        )

    def test_r3_dissolve_family_remains_runtime_metadata_only(self) -> None:
        frozen, textures = self._frozen_fixture()
        shader = replace(
            frozen,
            tuid=frozen.tuid + 1,
            lookup_path="fixture/cap_boots_dissolve/cap_boots_dissolve",
            extra_texture_lookup_paths=(
                DISSOLVE_EFFECT_TEXTURE_PATH,
                None,
            ),
            material_program_tuid=DISSOLVE_EFFECT_PROGRAM_TUID,
            material_word=0x1C04_1328,
            effect_family=DISSOLVE_EFFECT_FAMILY,
        )
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        nodes = material.node_tree.nodes

        self.assertEqual(
            material["insomniac_effect_family"],
            DISSOLVE_EFFECT_FAMILY,
        )
        self.assertEqual(
            material["insomniac_material_program_tuid"],
            f"0x{DISSOLVE_EFFECT_PROGRAM_TUID:016X}",
        )
        self.assertNotIn("insomniac_frozen_overlay", material)
        self.assertFalse(
            any(node.name.startswith("Frozen_") for node in nodes)
        )
        self.assertTrue(
            self._has_link(
                material,
                nodes["Diffuse_00000100"],
                nodes["Principled BSDF"],
                "Base Color",
                from_socket="Color",
            )
        )
        self.assertNotIn(
            (0x400, DISSOLVE_EFFECT_TEXTURE_PATH),
            reader.texture_reads,
        )

    def test_r3_on_fire_family_remains_runtime_metadata_only(self) -> None:
        frozen, textures = self._frozen_fixture()
        shader = replace(
            frozen,
            tuid=frozen.tuid + 1,
            lookup_path="fixture/cap_boots_onfire/cap_boots_onfire",
            extra_texture_lookup_paths=(
                FIRE_EFFECT_TEXTURE_PATH,
                None,
            ),
            material_program_tuid=FIRE_EFFECT_PROGRAM_TUID,
            material_word=0x1C00_1328,
            effect_family=FIRE_EFFECT_FAMILY,
        )
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        nodes = material.node_tree.nodes

        self.assertEqual(
            material["insomniac_effect_family"],
            FIRE_EFFECT_FAMILY,
        )
        self.assertEqual(
            material["insomniac_material_program_tuid"],
            f"0x{FIRE_EFFECT_PROGRAM_TUID:016X}",
        )
        self.assertNotIn("insomniac_frozen_overlay", material)
        self.assertFalse(
            any(node.name.startswith("Frozen_") for node in nodes)
        )
        self.assertTrue(
            self._has_link(
                material,
                nodes["Diffuse_00000100"],
                nodes["Principled BSDF"],
                "Base Color",
                from_socket="Color",
            )
        )
        self.assertNotIn(
            (0x400, FIRE_EFFECT_TEXTURE_PATH),
            reader.texture_reads,
        )

    def test_r3_flash_overlay_family_remains_runtime_metadata_only(
        self,
    ) -> None:
        frozen, textures = self._frozen_fixture()
        shader = replace(
            frozen,
            tuid=frozen.tuid + 1,
            lookup_path=(
                "fixture/pickup_electricgun_ammo_sheen/"
                "pickup_electricgun_ammo_sheen"
            ),
            extra_texture_lookup_paths=(
                FLASH_OVERLAY_EFFECT_TEXTURE_PATH,
                None,
            ),
            material_program_tuid=FLASH_OVERLAY_EFFECT_PROGRAM_TUID,
            material_word=0x1C00_1328,
            effect_family=FLASH_OVERLAY_EFFECT_FAMILY,
        )
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        nodes = material.node_tree.nodes

        self.assertEqual(
            material["insomniac_effect_family"],
            FLASH_OVERLAY_EFFECT_FAMILY,
        )
        self.assertEqual(
            material["insomniac_material_program_tuid"],
            f"0x{FLASH_OVERLAY_EFFECT_PROGRAM_TUID:016X}",
        )
        self.assertNotIn("insomniac_frozen_overlay", material)
        self.assertFalse(
            any(node.name.startswith("Frozen_") for node in nodes)
        )
        self.assertTrue(
            self._has_link(
                material,
                nodes["Diffuse_00000100"],
                nodes["Principled BSDF"],
                "Base Color",
                from_socket="Color",
            )
        )
        self.assertNotIn(
            (0x400, FLASH_OVERLAY_EFFECT_TEXTURE_PATH),
            reader.texture_reads,
        )

    def test_r3_weapon_upgrade_family_remains_runtime_metadata_only(
        self,
    ) -> None:
        frozen, textures = self._frozen_fixture()
        shader = replace(
            frozen,
            tuid=frozen.tuid + 1,
            lookup_path=(
                "fixture/plaguethrower_1024_upgrading/"
                "plaguethrower_1024_upgrading"
            ),
            extra_texture_lookup_paths=(
                WEAPON_UPGRADE_EFFECT_TEXTURE_PATH,
                None,
            ),
            material_program_tuid=WEAPON_UPGRADE_EFFECT_PROGRAM_TUID,
            material_word=0x1C00_1328,
            effect_family=WEAPON_UPGRADE_EFFECT_FAMILY,
        )
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        nodes = material.node_tree.nodes

        self.assertEqual(
            material["insomniac_effect_family"],
            WEAPON_UPGRADE_EFFECT_FAMILY,
        )
        self.assertEqual(
            material["insomniac_material_program_tuid"],
            f"0x{WEAPON_UPGRADE_EFFECT_PROGRAM_TUID:016X}",
        )
        self.assertNotIn("insomniac_frozen_overlay", material)
        self.assertFalse(
            any(node.name.startswith("Frozen_") for node in nodes)
        )
        self.assertTrue(
            self._has_link(
                material,
                nodes["Diffuse_00000100"],
                nodes["Principled BSDF"],
                "Base Color",
                from_socket="Color",
            )
        )
        self.assertNotIn(
            (0x400, WEAPON_UPGRADE_EFFECT_TEXTURE_PATH),
            reader.texture_reads,
        )

    def test_unbound_r3_texture_references_remain_metadata_only(self) -> None:
        shader, textures = self._surface_fixture(
            0x102,
            texture_map_indices=(0, -1, -1, -1, -1, -1),
        )
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)

        self.assertEqual(material["insomniac_normal_map_index"], -1)
        self.assertFalse(material["insomniac_normal_texture_bound"])
        self.assertEqual(material["insomniac_packed_map_index"], -1)
        self.assertFalse(material["insomniac_packed_texture_bound"])
        self.assertIsNone(material.node_tree.nodes.get("Normal_00000200"))
        self.assertIsNone(material.node_tree.nodes.get("Packed_00000300"))

    def test_unsupported_normal_format_is_reported_and_skipped(self) -> None:
        shader, textures = self._surface_fixture(
            0x103,
            normal_format=0x06,
        )
        warnings: list[str] = []
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, warnings).material(
            shader.tuid
        )

        self.assertFalse(material["insomniac_normal_map_supported"])
        self.assertIsNone(material.node_tree.nodes.get("Normal_00000200"))
        self.assertTrue(
            any("unsupported texture format 0x06" in item for item in warnings)
        )

    def test_r3_emission_uses_tinted_albedo_and_source_control(self) -> None:
        shader, textures = self._emission_fixture(
            0x104,
            material_word=0x0400_0020,
            base_color_factor=(1.0, 0.5, 0.25, 1.0),
        )
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]
        diffuse = material.node_tree.nodes["Diffuse_00000100"]
        separate = material.node_tree.nodes["Packed_Channels_00000300"]
        tint = material.node_tree.nodes[
            "Emission_Tint_0000000000000104"
        ]
        emission = material.node_tree.nodes[
            "Emission_Color_0000000000000104"
        ]

        self.assertTrue(material["insomniac_emissive_mask"])
        self.assertTrue(material["insomniac_emissive_control_enabled"])
        self.assertTrue(material["insomniac_emissive"])
        self.assertEqual(
            material["insomniac_emissive_color_source"],
            "ALBEDO_X_BASE_COLOR_FACTOR_X_PACKED_BLUE",
        )
        self.assertEqual(tuple(tint.inputs[1].default_value), (1.0, 0.5, 0.25))
        self.assertTrue(
            self._has_link(
                material,
                diffuse,
                principled,
                "Base Color",
                from_socket="Color",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                diffuse,
                tint,
                0,
                from_socket="Color",
            )
        )
        self.assertTrue(self._has_link(material, tint, emission, 0))
        self.assertTrue(
            self._has_link(
                material,
                separate,
                emission,
                1,
                from_socket="Blue",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                emission,
                principled,
                "Emission Color",
            )
        )
        self.assertEqual(
            principled.inputs["Emission Strength"].default_value,
            1.0,
        )

    def test_r3_emission_control_disables_stale_blue_mask(self) -> None:
        shader, textures = self._emission_fixture(
            0x105,
            material_word=0x0400_0028,
        )
        reader = _MaterialReader("RESISTANCE_3", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]

        self.assertTrue(material["insomniac_emissive_mask"])
        self.assertFalse(material["insomniac_emissive_control_enabled"])
        self.assertFalse(material["insomniac_emissive"])
        self.assertIsNotNone(
            material.node_tree.nodes.get("Packed_00000300")
        )
        self.assertIsNone(
            material.node_tree.nodes.get(
                "Emission_Color_0000000000000105"
            )
        )
        self.assertFalse(principled.inputs["Emission Color"].is_linked)

    def test_r2_emission_uses_albedo_color(self) -> None:
        shader, textures = self._emission_fixture(
            0x106,
            material_word=0x0400_0008,
        )
        reader = _MaterialReader("RESISTANCE_2", shader, textures)
        material = _MaterialFactory(reader, True, []).material(shader.tuid)
        principled = material.node_tree.nodes["Principled BSDF"]
        diffuse = material.node_tree.nodes["Diffuse_00000100"]
        separate = material.node_tree.nodes["Packed_Channels_00000300"]
        emission = material.node_tree.nodes[
            "Emission_Color_0000000000000106"
        ]

        self.assertTrue(material["insomniac_emissive"])
        self.assertEqual(
            material["insomniac_emissive_color_source"],
            "ALBEDO_X_BASE_COLOR_FACTOR_X_PACKED_BLUE",
        )
        self.assertTrue(
            self._has_link(
                material,
                diffuse,
                emission,
                0,
                from_socket="Color",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                separate,
                emission,
                1,
                from_socket="Blue",
            )
        )
        self.assertTrue(
            self._has_link(
                material,
                emission,
                principled,
                "Emission Color",
            )
        )

    @staticmethod
    def _surface_fixture(
        tuid: int,
        *,
        texture_map_indices: tuple[int, ...] = (0, 1, 2, -1, -1, -1),
        normal_format: int = 0x08,
        material_word: int = 0x0C00_0008,
    ) -> tuple[ShaderInfo, dict[int, DecodedTexture]]:
        normal_id = 0x200
        packed_id = 0x300
        normal_rgba = np.full((2, 2, 4), 128, dtype=np.uint8)
        packed_rgba = np.zeros((2, 2, 4), dtype=np.uint8)
        packed_rgba[..., 0] = np.array(((0, 64), (128, 255)))
        packed_rgba[..., 3] = 255
        textures = {
            normal_id: DecodedTexture(
                TextureInfo(
                    id=normal_id,
                    tuid=normal_id,
                    format_code=normal_format,
                    mip_count=1,
                    width=2,
                    height=2,
                    offset=0,
                    length=0,
                ),
                normal_rgba,
            ),
            packed_id: DecodedTexture(
                TextureInfo(
                    id=packed_id,
                    tuid=packed_id,
                    format_code=0x06,
                    mip_count=1,
                    width=2,
                    height=2,
                    offset=0,
                    length=0,
                ),
                packed_rgba,
            ),
        }
        shader = ShaderInfo(
            tuid=tuid,
            albedo_texture_id=None,
            normal_texture_id=normal_id,
            specular_texture_id=packed_id,
            detail_texture_id=None,
            texture_lookup_paths=(None, None, None, None),
            extra_texture_ids=(0x400, 0x500),
            extra_texture_lookup_paths=(None, None),
            texture_map_indices=texture_map_indices,
            material_pre_control_values=(0x1111, 0x2222),
            material_word=material_word,
        )
        return shader, textures

    @classmethod
    def _frozen_fixture(
        cls,
    ) -> tuple[ShaderInfo, dict[int, DecodedTexture]]:
        shader, textures = cls._surface_fixture(
            0x030C_48D2_E3FD_8A07,
            texture_map_indices=(0, 1, 2, -1, 3, -1),
            material_word=0x1C00_1328,
        )
        albedo_id = 0x100
        frozen_id = 0x400
        albedo = np.full((2, 2, 4), 255, dtype=np.uint8)
        albedo[..., :3] = (96, 64, 32)
        frozen = np.full((2, 2, 4), 255, dtype=np.uint8)
        frozen[..., :3] = np.array(
            (
                ((32, 128, 255), (96, 224, 192)),
                ((255, 160, 64), (128, 64, 224)),
            ),
            dtype=np.uint8,
        )
        textures[albedo_id] = DecodedTexture(
            TextureInfo(
                id=albedo_id,
                tuid=albedo_id,
                format_code=0x06,
                mip_count=1,
                width=2,
                height=2,
                offset=0,
                length=0,
            ),
            albedo,
        )
        textures[frozen_id] = DecodedTexture(
            TextureInfo(
                id=frozen_id,
                tuid=frozen_id,
                format_code=0x06,
                mip_count=1,
                width=2,
                height=2,
                offset=0,
                length=0,
            ),
            frozen,
        )
        return (
            replace(
                shader,
                albedo_texture_id=albedo_id,
                lookup_path="fixture/cap_boots_frozen/cap_boots_frozen",
                texture_lookup_paths=(
                    "fixture/cap_boots_c",
                    "fixture/cap_boots_n",
                    "fixture/cap_boots_e",
                    None,
                ),
                extra_texture_ids=(frozen_id, None),
                extra_texture_lookup_paths=(
                    FROZEN_EFFECT_TEXTURE_PATH,
                    None,
                ),
                material_program_tuid=FROZEN_EFFECT_PROGRAM_TUID,
                effect_family=FROZEN_EFFECT_FAMILY,
            ),
            textures,
        )

    @staticmethod
    def _decoded_texture(
        texture_id: int,
        *,
        tuid: int | None = None,
        format_code: int = 0x06,
        value: int = 255,
    ) -> DecodedTexture:
        return DecodedTexture(
            TextureInfo(
                id=texture_id,
                tuid=texture_id if tuid is None else tuid,
                format_code=format_code,
                mip_count=1,
                width=2,
                height=2,
                offset=0,
                length=0,
            ),
            np.full((2, 2, 4), value, dtype=np.uint8),
        )

    @classmethod
    def _detail_fixture(
        cls,
        tuid: int,
    ) -> tuple[ShaderInfo, dict[int, DecodedTexture]]:
        albedo_id = 0x810
        normal_id = 0x820
        packed_id = 0x830
        detail_id = 0x840
        textures = {
            albedo_id: cls._decoded_texture(albedo_id, value=192),
            normal_id: cls._decoded_texture(
                normal_id,
                format_code=0x08,
                value=128,
            ),
            packed_id: cls._decoded_texture(packed_id, value=128),
            detail_id: cls._decoded_texture(detail_id, value=128),
        }
        shader = ShaderInfo(
            tuid=tuid,
            albedo_texture_id=albedo_id,
            normal_texture_id=normal_id,
            specular_texture_id=packed_id,
            detail_texture_id=detail_id,
            texture_lookup_paths=(
                "fixture/detail_c",
                "fixture/detail_n",
                "fixture/detail_e",
                "fixture/detail_d",
            ),
            texture_map_indices=(0, 1, 2, 3),
            material_word=0x1C00_0000,
            material_values=(
                (1.0, 1.0, 1.0, 1.0),
                (0.0, 0.0, 0.0, 0.0),
                (0.0, 0.0, 0.0, 0.0),
                (0.0, 0.0, 0.0, 0.0),
                (0.0, 0.0, 8.0, 0.0),
            ),
            detail_sampler_address=0x0003_1101,
        )
        return shader, textures

    @staticmethod
    def _emission_fixture(
        tuid: int,
        *,
        material_word: int,
        base_color_factor: tuple[float, float, float, float] = (
            1.0,
            1.0,
            1.0,
            1.0,
        ),
    ) -> tuple[ShaderInfo, dict[int, DecodedTexture]]:
        albedo_id = 0x100
        packed_id = 0x300
        albedo_rgba = np.full((2, 2, 4), 255, dtype=np.uint8)
        albedo_rgba[..., :3] = (192, 128, 32)
        packed_rgba = np.zeros((2, 2, 4), dtype=np.uint8)
        packed_rgba[..., 0] = 128
        packed_rgba[..., 2] = 255
        packed_rgba[..., 3] = 255
        textures = {
            albedo_id: DecodedTexture(
                TextureInfo(
                    id=albedo_id,
                    tuid=albedo_id,
                    format_code=0x06,
                    mip_count=1,
                    width=2,
                    height=2,
                    offset=0,
                    length=0,
                ),
                albedo_rgba,
            ),
            packed_id: DecodedTexture(
                TextureInfo(
                    id=packed_id,
                    tuid=packed_id,
                    format_code=0x06,
                    mip_count=1,
                    width=2,
                    height=2,
                    offset=0,
                    length=0,
                ),
                packed_rgba,
            ),
        }
        shader = ShaderInfo(
            tuid=tuid,
            albedo_texture_id=albedo_id,
            normal_texture_id=None,
            specular_texture_id=packed_id,
            detail_texture_id=None,
            texture_lookup_paths=(None, None, None, None),
            texture_map_indices=(0, -1, 1, -1, -1, -1),
            material_word=material_word,
            material_values=(base_color_factor,),
        )
        return shader, textures

    @staticmethod
    def _alpha_fixture() -> tuple[
        ShaderInfo,
        dict[int, DecodedTexture],
    ]:
        albedo_id = 0x100
        albedo_rgba = np.full((2, 2, 4), 255, dtype=np.uint8)
        albedo_rgba[..., :3] = np.array(
            (
                ((0, 0, 0), (64, 64, 64)),
                ((128, 128, 128), (192, 192, 192)),
            ),
            dtype=np.uint8,
        )
        texture = DecodedTexture(
            TextureInfo(
                id=albedo_id,
                tuid=albedo_id,
                format_code=0x06,
                mip_count=1,
                width=2,
                height=2,
                offset=0,
                length=0,
            ),
            albedo_rgba,
        )
        shader = ShaderInfo(
            tuid=0x5966_249F_D0D6_149B,
            albedo_texture_id=albedo_id,
            normal_texture_id=None,
            specular_texture_id=None,
            detail_texture_id=None,
            texture_lookup_paths=(None, None, None, None),
            texture_map_indices=(0, -1, -1, -1, -1, -1),
            material_word=0x1C01_0008,
            material_values=((1.0, 1.0, 1.0, 1.2744),),
        )
        return shader, {albedo_id: texture}

    @staticmethod
    def _has_link(
        material,
        from_node,
        to_node,
        to_socket: str | int,
        *,
        from_socket: str | None = None,
    ) -> bool:
        target_socket = to_node.inputs[to_socket]
        return any(
            link.from_node == from_node
            and link.to_node == to_node
            and link.to_socket == target_socket
            and (
                from_socket is None
                or link.from_socket == from_node.outputs[from_socket]
            )
            for link in material.node_tree.links
        )

    @staticmethod
    def _material(name: str):
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        principled = material.node_tree.nodes.get("Principled BSDF")
        return material, principled


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
