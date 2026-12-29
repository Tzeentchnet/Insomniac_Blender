from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


try:
    import bpy
except ModuleNotFoundError:
    bpy = None


if bpy is not None:
    from insomniac_asset_io.blender import operators, register, unregister
    from insomniac_asset_io.blender import properties as scene_properties
    from insomniac_asset_io.core.errors import FormatError
    from insomniac_asset_io.games.catalog import CatalogAsset, GameCatalog
    from insomniac_asset_io.games.resistance_2.formats import AssetKind


@unittest.skipUnless(bpy is not None, "Blender Python is not available")
class BlenderSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.assertFalse(hasattr(bpy.types.Scene, "insomniac_asset_io"))
        register()
        self.preferences = SimpleNamespace(
            last_game="RESISTANCE_2",
            source_paths_initialized=True,
            resistance_fom_last_source_path="",
            resistance_2_last_source_path="",
            resistance_3_last_source_path="",
            resistance_burning_skies_last_source_path="",
            ratchet_tod_last_source_path="",
        )
        self.preferences_patch = mock.patch.object(
            scene_properties,
            "_addon_preferences",
            return_value=self.preferences,
        )
        self.preferences_patch.start()
        scene_properties._RESTORING_PERSISTED_SELECTION = True
        try:
            settings = bpy.context.scene.insomniac_asset_io
            settings.game = "RESISTANCE_2"
            settings.source_path = ""
        finally:
            scene_properties._RESTORING_PERSISTED_SELECTION = False
        scene_properties._SESSION_SETTINGS.clear()

    def tearDown(self) -> None:
        if hasattr(bpy.types.Scene, "insomniac_asset_io"):
            unregister()
        self.preferences_patch.stop()

    def test_selected_imported_action_updates_playback_range(self) -> None:
        scene = bpy.context.scene
        armature_data = bpy.data.armatures.new("Range_Rig")
        armature = bpy.data.objects.new("Range_Rig", armature_data)
        scene.collection.objects.link(armature)
        action = bpy.data.actions.new("Range_Action")
        action["insomniac_frame_rate"] = 60.0
        action.frame_range = (5.25, 42.2)
        slot = action.slots.new("OBJECT", armature.name)
        armature.animation_data_create()

        try:
            bpy.context.view_layer.objects.active = armature
            armature.select_set(True)
            scene.frame_start = 1
            scene.frame_end = 250
            scene.use_preview_range = True
            scene.frame_preview_start = 1
            scene.frame_preview_end = 250
            scene.frame_set(100)

            armature.animation_data.action = action
            bpy.context.view_layer.update()

            armature.animation_data.action_slot = None
            bpy.context.view_layer.update()

            self.assertEqual(armature.animation_data.action_slot, slot)
            self.assertEqual(scene.frame_start, 5)
            self.assertEqual(scene.frame_end, 43)
            self.assertEqual(scene.frame_preview_start, 5)
            self.assertEqual(scene.frame_preview_end, 43)
            self.assertEqual(scene.frame_current, 43)
        finally:
            armature.animation_data.action = None
            scene.use_preview_range = False
            scene.frame_start = 1
            scene.frame_end = 250
            scene.frame_set(1)
            bpy.data.objects.remove(armature, do_unlink=True)
            bpy.data.armatures.remove(armature_data)
            bpy.data.actions.remove(action)

    def test_opening_a_file_keeps_its_frame_range(self) -> None:
        scene = bpy.context.scene
        armature_data = bpy.data.armatures.new("Saved_Rig")
        armature = bpy.data.objects.new("Saved_Rig", armature_data)
        scene.collection.objects.link(armature)
        actions = []
        for name, end in (("Saved_Action", 40.0), ("Other_Action", 60.0)):
            action = bpy.data.actions.new(name)
            action["insomniac_frame_rate"] = 30.0
            action.frame_range = (1.0, end)
            action.slots.new("OBJECT", armature.name)
            action.use_fake_user = True
            actions.append(action)
        armature.animation_data_create()
        bpy.context.view_layer.objects.active = armature
        armature.animation_data.action = actions[0]
        bpy.context.view_layer.update()
        self.assertEqual(scene.frame_end, 40)
        # The user trims the range and saves.
        scene.frame_start = 10
        scene.frame_end = 20

        with tempfile.TemporaryDirectory() as temporary:
            path = str(Path(temporary) / "trimmed.blend")
            bpy.ops.wm.save_as_mainfile(filepath=path)
            try:
                bpy.ops.wm.open_mainfile(filepath=path)
                scene = bpy.context.scene
                armature = bpy.data.objects["Saved_Rig"]
                armature.location.x = 1.0
                bpy.context.view_layer.update()
                self.assertEqual((scene.frame_start, scene.frame_end), (10, 20))

                # Enabling the extension in an open file changes nothing.
                unregister()
                register()
                armature.location.x = 2.0
                bpy.context.view_layer.update()
                self.assertEqual((scene.frame_start, scene.frame_end), (10, 20))

                # Choosing another Action still updates the range.
                armature.animation_data.action = bpy.data.actions[
                    "Other_Action"
                ]
                bpy.context.view_layer.update()
                self.assertEqual((scene.frame_start, scene.frame_end), (1, 60))
            finally:
                bpy.ops.wm.read_homefile(use_empty=True)

    def test_registers_without_the_cache_drive(self) -> None:
        unregister()
        preferences = SimpleNamespace(asset_cache_directory="Q:/missing")
        with (
            mock.patch(
                "insomniac_asset_io.blender.addon_preferences",
                return_value=preferences,
            ),
            mock.patch(
                "insomniac_asset_io.blender.ensure_asset_library_registered",
                side_effect=FileNotFoundError("synthetic missing drive"),
            ),
            self.assertLogs(
                "insomniac_asset_io.blender",
                level="WARNING",
            ) as logs,
        ):
            register()

        self.assertIn("synthetic missing drive", logs.output[0])
        self.assertTrue(hasattr(bpy.types.Scene, "insomniac_asset_io"))

    def test_failed_import_leaves_the_file_unchanged(self) -> None:
        scene = bpy.context.scene
        view_layer = bpy.context.view_layer
        world = bpy.data.worlds.new("User_World")
        scene.world = world
        user_object = bpy.data.objects.new("User_Object", None)
        scene.collection.objects.link(user_object)
        view_layer.objects.active = user_object
        user_object.select_set(True)
        scene.frame_set(7)
        kinds = (
            "armatures",
            "collections",
            "curves",
            "lights",
            "materials",
            "meshes",
            "objects",
            "worlds",
        )

        def contents():
            return {
                kind: {item.name for item in getattr(bpy.data, kind)}
                for kind in kinds
            }

        before = contents()

        def partial_import(context, *_args, **_kwargs):
            collection = bpy.data.collections.new("Partial")
            context.scene.collection.children.link(collection)
            for data in (
                bpy.data.meshes.new("Partial"),
                bpy.data.curves.new("Partial", "CURVE"),
                bpy.data.lights.new("Partial", "SUN"),
                bpy.data.armatures.new("Partial"),
            ):
                obj = bpy.data.objects.new("Partial", data)
                collection.objects.link(obj)
            bpy.data.materials.new("Partial")
            context.scene.world = bpy.data.worlds.new("Partial")
            context.scene.frame_set(3)
            user_object.select_set(False)
            context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode="EDIT")
            raise FormatError("synthetic late failure")

        adapter = SimpleNamespace(
            supports_levels=True,
            create_reader=lambda _source: object(),
        )
        settings = scene.insomniac_asset_io
        try:
            with (
                mock.patch.object(operators, "_adapter", return_value=adapter),
                mock.patch.object(
                    operators,
                    "_catalog",
                    return_value=SimpleNamespace(
                        levels=(settings.level_id,)
                    ),
                ),
                mock.patch.object(
                    operators,
                    "_resolved_level_source",
                    return_value=(str(ROOT), str(ROOT)),
                ),
                mock.patch.object(
                    operators,
                    "_preferences",
                    return_value=mock.MagicMock(),
                ),
                mock.patch.object(
                    operators,
                    "cycles_materials_enabled",
                    return_value=False,
                ),
                mock.patch.object(
                    operators,
                    "import_level",
                    side_effect=partial_import,
                ) as import_level,
                self.assertRaisesRegex(
                    RuntimeError,
                    "synthetic late failure",
                ),
            ):
                bpy.ops.insomniac.import_level()

            import_level.assert_called_once()
            self.assertEqual(contents(), before)
            self.assertEqual(scene.world, world)
            self.assertEqual(scene.frame_current, 7)
            self.assertEqual(view_layer.objects.active, user_object)
            self.assertTrue(user_object.select_get())
            self.assertEqual(bpy.context.mode, "OBJECT")
        finally:
            scene.world = None
            scene.frame_set(1)
            bpy.data.objects.remove(user_object, do_unlink=True)
            bpy.data.worlds.remove(world)

    def test_user_choices_survive_new_file(self) -> None:
        original_scene = bpy.context.scene
        original_scene_pointer = original_scene.as_pointer()
        settings = original_scene.insomniac_asset_io
        settings.game = "RESISTANCE_2"
        settings.source_path = r"E:\Tests\resistance_2.iso"
        settings.asset_filter = "vtol approach"
        settings.asset_kind_filter = "MOBY"
        settings.asset_level_filter = "badlands"
        settings.asset_tuid = "MOBY:E083951C9DF29723"
        settings.level_id = "badlands"
        settings.source_summary = "Transient source summary"
        settings.source_inspection_busy = True
        settings.last_message = "Transient result"

        self.assertEqual(
            bpy.ops.wm.read_homefile(use_empty=True),
            {"FINISHED"},
        )

        self.assertNotEqual(
            original_scene_pointer,
            bpy.context.scene.as_pointer(),
        )
        restored = bpy.context.scene.insomniac_asset_io
        self.assertEqual(restored.game, "RESISTANCE_2")
        self.assertEqual(
            restored.source_path,
            r"E:\Tests\resistance_2.iso",
        )
        self.assertEqual(restored.asset_filter, "vtol approach")
        self.assertEqual(restored.asset_kind_filter, "MOBY")
        self.assertEqual(restored.asset_level_filter, "badlands")
        self.assertEqual(
            restored.asset_tuid,
            "MOBY:E083951C9DF29723",
        )
        self.assertEqual(restored.level_id, "badlands")
        self.assertEqual(restored.source_summary, "")
        self.assertFalse(restored.source_inspection_busy)
        self.assertEqual(restored.last_message, "")

    def test_untouched_scene_does_not_erase_remembered_sources(self) -> None:
        path = r"E:\Tests\resistance_2.iso"
        settings = bpy.context.scene.insomniac_asset_io
        settings.source_path = path
        settings.game = "RESISTANCE_3"
        settings.game = "RESISTANCE_2"
        self.assertEqual(settings.source_path, path)

        second = bpy.data.scenes.new("Untouched")
        try:
            # Switching games in a scene that never had a path.
            second.insomniac_asset_io.game = "RESISTANCE_3"
            self.assertEqual(self.preferences.resistance_2_last_source_path, path)

            # Opening another file while such a scene is active.
            scene_properties._remember_game_source(
                bpy.data.scenes.new("Active").insomniac_asset_io,
                bpy.context,
            )
            self.assertEqual(self.preferences.resistance_2_last_source_path, path)

            # Clearing the field is a choice and is remembered.
            settings.source_path = ""
            self.assertEqual(self.preferences.resistance_2_last_source_path, "")
        finally:
            for name in ("Untouched", "Active"):
                scene = bpy.data.scenes.get(name)
                if scene is not None:
                    bpy.data.scenes.remove(scene)

    def test_disabling_the_extension_stops_a_running_job(self) -> None:
        operator = operators.INSOMNIAC_OT_rebuild_asset_library
        job = mock.Mock()
        operator._active_job = job
        try:
            unregister()
            job.cancel.assert_called_once_with(force=True)
            self.assertIsNone(operator._active_job)
        finally:
            operator._active_job = None

    def test_damaged_local_catalog_keeps_the_sidebar_working(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resistance_2" / "disc_catalog.json"
            path.parent.mkdir()
            path.write_bytes(b"\xff not a catalog")
            settings = bpy.context.scene.insomniac_asset_io
            with (
                mock.patch.object(
                    scene_properties,
                    "_cache_directory",
                    return_value=temporary,
                ),
                self.assertLogs(scene_properties.LOGGER, "WARNING") as logs,
            ):
                states = [
                    scene_properties.asset_selector_state(
                        settings,
                        bpy.context,
                    )
                    for _redraw in range(3)
                ]

        self.assertGreater(states[0].total_count, 0)
        self.assertIn("disc_catalog.json", states[0].catalog_error)
        self.assertEqual(len(logs.output), 1)

    def test_switching_games_resets_game_specific_scene_choices(self) -> None:
        settings = bpy.context.scene.insomniac_asset_io

        self.preferences.resistance_3_last_source_path = r"E:\Tests\resistance_3.iso"
        settings.source_path = r"E:\Tests\resistance_2.iso"
        settings.asset_filter = "vtol"
        settings.asset_kind_filter = "MOBY"

        settings.game = "RESISTANCE_3"

        self.assertEqual(
            settings.source_path,
            r"E:\Tests\resistance_3.iso",
        )
        self.assertEqual(settings.asset_filter, "")
        self.assertEqual(settings.asset_kind_filter, "ALL")
        self.assertTrue(settings.asset_tuid.startswith(("MOBY:", "TIE:")))
        self.assertEqual(settings.level_id, "lobby")

        settings.game = "RESISTANCE_2"
        self.assertEqual(
            settings.source_path,
            r"E:\Tests\resistance_2.iso",
        )

    def test_selecting_iso_switches_to_detected_game(self) -> None:
        settings = bpy.context.scene.insomniac_asset_io
        settings.game = "RESISTANCE_2"
        settings.source_path = r"E:\Tests\resistance_2.iso"
        detected = scene_properties.GAME_ADAPTERS["RESISTANCE_3"]

        with (
            mock.patch.object(
                operators,
                "detect_game_iso",
                return_value=detected,
            ),
            mock.patch.object(
                operators,
                "addon_preferences",
                return_value=self.preferences,
            ),
        ):
            adapter, switched = operators._synchronize_iso_game(
                bpy.context,
                r"E:\Tests\resistance_3.iso",
            )

        self.assertIs(adapter, detected)
        self.assertTrue(switched)
        self.assertEqual(settings.game, "RESISTANCE_3")
        self.assertEqual(
            settings.source_path,
            r"E:\Tests\resistance_3.iso",
        )
        self.assertEqual(
            self.preferences.resistance_2_last_source_path,
            r"E:\Tests\resistance_2.iso",
        )
        self.assertEqual(
            self.preferences.resistance_3_last_source_path,
            r"E:\Tests\resistance_3.iso",
        )
        self.assertEqual(
            self.preferences.resistance_3_iso_path,
            r"E:\Tests\resistance_3.iso",
        )

    def test_game_and_source_restore_from_preferences(self) -> None:
        self.preferences.last_game = "RESISTANCE_3"
        self.preferences.resistance_3_last_source_path = (
            r"E:\Tests\persisted_resistance_3.iso"
        )
        scene_properties._SESSION_SETTINGS.clear()
        scene_properties._RESTORING_PERSISTED_SELECTION = True
        try:
            settings = bpy.context.scene.insomniac_asset_io
            settings.game = "RESISTANCE_2"
            settings.source_path = ""
        finally:
            scene_properties._RESTORING_PERSISTED_SELECTION = False

        scene_properties._restore_scene_settings()

        restored = bpy.context.scene.insomniac_asset_io
        self.assertEqual(restored.game, "RESISTANCE_3")
        self.assertEqual(
            restored.source_path,
            r"E:\Tests\persisted_resistance_3.iso",
        )

    def test_switching_to_tod_uses_level_scoped_catalog_selection(self) -> None:
        settings = bpy.context.scene.insomniac_asset_io
        self.preferences.ratchet_tod_last_source_path = (
            r"E:\Tests\ratchet_tod.iso"
        )

        settings.game = "RATCHET_TOD"

        self.assertEqual(
            settings.source_path,
            r"E:\Tests\ratchet_tod.iso",
        )
        self.assertEqual(settings.level_id, "apogee_space_station")
        self.assertEqual(len(settings.asset_tuid.split(":")), 3)

    def test_switching_to_rfom_uses_level_scoped_catalog_selection(
        self,
    ) -> None:
        settings = bpy.context.scene.insomniac_asset_io
        self.preferences.resistance_fom_last_source_path = (
            r"E:\Tests\resistance_fom.iso"
        )

        settings.game = "RESISTANCE_FOM"

        self.assertEqual(
            settings.source_path,
            r"E:\Tests\resistance_fom.iso",
        )
        self.assertEqual(settings.level_id, "level100")
        self.assertEqual(len(settings.asset_tuid.split(":")), 3)

    def test_rfom_material_filter_lists_level_scoped_shaders(self) -> None:
        settings = bpy.context.scene.insomniac_asset_io
        settings.game = "RESISTANCE_FOM"
        settings.asset_kind_filter = "SHADER"
        settings.asset_level_filter = "level20"

        state = scene_properties.asset_selector_state(
            settings,
            bpy.context,
        )

        self.assertEqual(state.match_count, 633)
        self.assertTrue(
            all(
                identifier.startswith("SHADER:level20:")
                for identifier, *_rest in state.items
            )
        )

    def test_tod_material_filter_lists_level_scoped_shaders(self) -> None:
        settings = bpy.context.scene.insomniac_asset_io
        settings.game = "RATCHET_TOD"
        settings.asset_kind_filter = "SHADER"
        settings.asset_level_filter = "metropolis"

        state = scene_properties.asset_selector_state(
            settings,
            bpy.context,
        )

        self.assertGreater(state.match_count, 600)
        self.assertTrue(
            all(
                identifier.startswith("SHADER:metropolis:")
                for identifier, *_rest in state.items
            )
        )

    def test_vegetation_kind_filters_list_only_selected_kind(self) -> None:
        settings = bpy.context.scene.insomniac_asset_io
        settings.asset_filter = ""
        settings.asset_level_filter = "__ALL__"
        catalog = GameCatalog(
            game_id="RESISTANCE_2",
            game_label="Resistance 2",
            path=Path("test_catalog.json"),
            region="Test",
            levels=("test_level",),
            assets=(
                CatalogAsset(
                    identifier="SHRUB:0000000000000001",
                    kind=AssetKind.SHRUB,
                    tuid=1,
                    levels=("test_level",),
                ),
                CatalogAsset(
                    identifier="FOLIAGE:0000000000000002",
                    kind=AssetKind.FOLIAGE,
                    tuid=2,
                    levels=("test_level",),
                ),
            ),
        )

        with (
            mock.patch.object(
                scene_properties,
                "_catalog_and_error",
                return_value=(catalog, ""),
            ),
            mock.patch.object(
                scene_properties,
                "_selector_preferences",
                return_value=(False, False, False),
            ),
        ):
            for filter_name, identifier in (
                ("SHRUB", "SHRUB:0000000000000001"),
                ("FOLIAGE", "FOLIAGE:0000000000000002"),
            ):
                with self.subTest(filter_name=filter_name):
                    settings.asset_kind_filter = filter_name
                    state = scene_properties.asset_selector_state(
                        settings,
                        bpy.context,
                    )

                    self.assertEqual(state.match_count, 1)
                    self.assertEqual(state.items[0][0], identifier)

    def test_vegetation_catalog_dispatch_preserves_asset_kind(self) -> None:
        reader = object()
        options = mock.sentinel.options
        result = mock.sentinel.result

        for kind in (AssetKind.SHRUB, AssetKind.FOLIAGE):
            with self.subTest(kind=kind.name):
                asset = CatalogAsset(
                    identifier=f"{kind.name}:0000000000001234",
                    kind=kind,
                    tuid=0x1234,
                    levels=("test_level",),
                )
                with mock.patch.object(
                    operators,
                    "import_static_asset",
                    return_value=result,
                ) as import_static_asset:
                    imported = operators._import_catalog_asset(
                        bpy.context,
                        reader,
                        asset,
                        options,
                        source_path=r"E:\Tests\level_cached.psarc",
                    )

                self.assertIs(imported, result)
                import_static_asset.assert_called_once_with(
                    bpy.context,
                    reader,
                    0x1234,
                    options,
                    kind=kind,
                    source_path=r"E:\Tests\level_cached.psarc",
                )

    def test_animation_search_selects_first_matching_clip(self) -> None:
        picker = SimpleNamespace(
            clips=[
                SimpleNamespace(search_text="idle 30 frames"),
                SimpleNamespace(search_text="crumbling 151 frames"),
            ],
            clip_index=0,
            asset_search="crumbling",
        )

        operators._update_animation_picker_search(picker, None)

        self.assertEqual(picker.clip_index, 1)

        picker.asset_search = "missing"
        operators._update_animation_picker_search(picker, None)

        self.assertEqual(picker.clip_index, -1)

    def test_import_completion_selects_new_asset_collection(self) -> None:
        scene = bpy.context.scene
        collection = bpy.data.collections.new("Focused_Import")
        scene.collection.children.link(collection)
        root = bpy.data.objects.new("Focused_Import_Root", None)
        collection.objects.link(root)
        mesh = bpy.data.meshes.new("Focused_Import_Mesh")
        mesh.from_pydata(
            [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
            [],
            [(0, 1, 2)],
        )
        mesh_object = bpy.data.objects.new("Focused_Import", mesh)
        collection.objects.link(mesh_object)
        unrelated = bpy.data.objects.new("Previously_Selected", None)
        scene.collection.objects.link(unrelated)

        try:
            bpy.context.view_layer.objects.active = unrelated
            unrelated.select_set(True)

            operators._focus_imported_asset(bpy.context, root)

            self.assertEqual(
                set(bpy.context.selected_objects),
                {root, mesh_object},
            )
            self.assertIs(bpy.context.view_layer.objects.active, mesh_object)
            self.assertFalse(unrelated.select_get())
        finally:
            bpy.data.objects.remove(unrelated, do_unlink=True)
            bpy.data.objects.remove(mesh_object, do_unlink=True)
            bpy.data.objects.remove(root, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            bpy.data.collections.remove(collection)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
