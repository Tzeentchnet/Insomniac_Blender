from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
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
    from insomniac_asset_io.blender import (
        asset_cache_generation,
        asset_cache_worker,
    )
    from insomniac_asset_io.blender.asset_cache import (
        AssetCacheJob,
        AssetCacheOptions,
        _mark_action_asset,
        _mark_asset,
        _mark_material_asset,
        begin_commit,
        discard_staging,
        ensure_asset_library_registered,
    )
    from insomniac_asset_io.blender.asset_cache_generation import (
        _asset_catalog_path,
        _asset_relative_file,
        _transactional_replace,
        _unique_asset_pointers,
        _write_catalog_file,
        generate_asset_library_v2,
    )
    from insomniac_asset_io.core.errors import FormatError, InsomniacError
    from insomniac_asset_io.games.registry import get_game_adapter
    from insomniac_asset_io.games.resistance_2.formats import (
        AssetKind,
        AssetPointer,
        MeshGeometry,
        TieAsset,
    )


@unittest.skipUnless(bpy is not None, "Blender Python is not available")
class BlenderAssetCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = {
            name: set(getattr(bpy.data, name))
            for name in (
                "actions",
                "collections",
                "materials",
                "meshes",
                "objects",
            )
        }

    def tearDown(self) -> None:
        created = set()
        for name, existing in self.snapshot.items():
            created.update(set(getattr(bpy.data, name)) - existing)
        if created:
            bpy.data.batch_remove(created)

    def test_marks_material_and_action_assets_in_separate_catalogs(self) -> None:
        adapter = SimpleNamespace(
            id="RATCHET_TOD",
            label="Ratchet & Clank Future: Tools of Destruction",
        )
        material_catalog = uuid.uuid4()
        animation_catalog = uuid.uuid4()
        material = bpy.data.materials.new("TOD_Material")
        action = bpy.data.actions.new("TOD_Action")

        _mark_material_asset(
            material,
            shader_tuid=7,
            level_name="metropolis",
            catalog_id=material_catalog,
            generate_preview=False,
            adapter=adapter,
        )
        _mark_action_asset(
            action,
            moby_tuid=2,
            moby_name="Moby_0002",
            level_name="metropolis",
            catalog_id=animation_catalog,
            adapter=adapter,
        )

        self.assertEqual(
            material.asset_data.catalog_id,
            str(material_catalog),
        )
        self.assertEqual(
            material["insomniac_asset_kind"],
            "SHADER",
        )
        self.assertIn("Material", material.asset_data.tags)
        self.assertEqual(
            action.asset_data.catalog_id,
            str(animation_catalog),
        )
        self.assertEqual(
            action["insomniac_asset_kind"],
            "ANIMATION",
        )
        self.assertEqual(
            action["insomniac_source_moby_tuid"],
            "0x0000000000000002",
        )
        self.assertIn("Animation", action.asset_data.tags)

    def test_marks_foliage_collection_asset(self) -> None:
        adapter = SimpleNamespace(
            id="RESISTANCE_3",
            label="Resistance 3",
        )
        collection = bpy.data.collections.new("R3_Foliage")
        catalog_id = uuid.uuid4()

        _mark_asset(
            collection,
            kind=AssetKind.FOLIAGE,
            tuid=19,
            level_name="mine",
            catalog_id=catalog_id,
            generate_preview=False,
            adapter=adapter,
        )

        self.assertEqual(collection.asset_data.catalog_id, str(catalog_id))
        self.assertEqual(
            collection["insomniac_asset_kind"],
            "FOLIAGE",
        )
        self.assertIn("Foliage", collection.asset_data.tags)

    def test_deduplicates_asset_pointers_by_tuid(self) -> None:
        pointers = (
            AssetPointer(tuid=3, offset=10, length=20),
            AssetPointer(tuid=3, offset=30, length=40),
            AssetPointer(tuid=4, offset=50, length=60),
        )

        unique, duplicates = _unique_asset_pointers(pointers)

        self.assertEqual([pointer.tuid for pointer in unique], [3, 4])
        self.assertEqual(unique[0].offset, 10)
        self.assertEqual(duplicates, 1)

    def test_uses_game_scope_only_for_global_asset_ids(self) -> None:
        r3 = get_game_adapter("RESISTANCE_3")
        rfom = get_game_adapter("RESISTANCE_FOM")

        self.assertEqual(
            _asset_catalog_path(r3, "mine", AssetKind.FOLIAGE),
            "Resistance 3/Foliage",
        )
        self.assertEqual(
            _asset_relative_file(
                r3,
                ("mine",),
                AssetKind.FOLIAGE,
                7,
            ).as_posix(),
            "resistance_3/_shared/foliage/"
            "foliage_0000000000000007.blend",
        )
        self.assertEqual(
            _asset_catalog_path(rfom, "level20", AssetKind.SHRUB),
            "Resistance - Fall of Man/level20/Shrubs",
        )
        self.assertEqual(
            _asset_relative_file(
                rfom,
                ("level20",),
                AssetKind.SHRUB,
                7,
            ).as_posix(),
            "resistance_fom/level20/shrub/"
            "shrub_0000000000000007.blend",
        )

    def test_asset_cache_defaults_to_complete_mobys_and_vegetation(
        self,
    ) -> None:
        options = AssetCacheOptions()

        self.assertTrue(options.source_default_parts)
        self.assertTrue(options.vegetation)

    def test_importer_change_invalidates_cached_assets(self) -> None:
        adapter = get_game_adapter("RESISTANCE_2")
        source = {"size": 1, "modified_ns": 2}

        def signature() -> str:
            return asset_cache_generation._generation_signature(
                adapter,
                AssetKind.TIE,
                source,
                AssetCacheOptions(),
            )

        current = signature()
        self.assertEqual(signature(), current)
        with mock.patch.object(
            asset_cache_generation,
            "importer_fingerprint",
            return_value="another importer",
        ):
            self.assertNotEqual(signature(), current)

    def test_progress_survives_a_concurrent_reader(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch.object(asset_cache_worker, "_PROGRESS_ATTEMPTS", 2),
        ):
            path = Path(temporary) / "progress.json"
            asset_cache_worker._write_progress(path, {"current": 1})
            # Windows refuses to replace a file that is open for reading.
            with path.open(encoding="utf-8"):
                asset_cache_worker._write_progress(path, {"current": 2})
            asset_cache_worker._write_progress(path, {"current": 3})

            job = AssetCacheJob(
                process=None,
                report_path=path,
                progress_path=path,
                log_path=path,
                staging_root=path,
                started_at=0.0,
            )
            self.assertEqual(job.progress(), {"current": 3})
            with mock.patch.object(
                Path,
                "read_text",
                side_effect=PermissionError,
            ):
                self.assertEqual(job.progress(), {"current": 3})

    def _generate(self, root: Path, failures: dict[int, Exception]):
        """Cache Ties 1, 2, and 3, where some raise when they are read."""

        class Reader:
            game_id = "RATCHET_TOD"
            game_label = "Ratchet & Clank Future: Tools of Destruction"
            asset_prefix = "TOD"
            resource_prefix = "levels/one"
            warnings: list[str] = []

            def asset_pointers(self, kind):
                if kind is not AssetKind.TIE:
                    return ()
                return tuple(
                    AssetPointer(tuid=tuid, offset=0, length=0)
                    for tuid in (1, 2, 3)
                )

            def read_tie(self, tuid):
                self.warnings.append(f"note about {tuid}")
                if tuid in failures:
                    raise failures[tuid]
                return TieAsset(
                    tuid=tuid,
                    meshes=[
                        MeshGeometry(
                            shader_index=0,
                            positions=np.eye(3, dtype=np.float32),
                            uvs=np.zeros((3, 2), dtype=np.float32),
                            indices=np.arange(3, dtype=np.int32),
                        )
                    ],
                    shader_tuids=(),
                )

            def consume_import_warnings(self):
                warnings = tuple(self.warnings)
                self.warnings.clear()
                return warnings

            def clear_texture_cache(self):
                pass

        iso = root / "game.iso"
        iso.touch()
        source = root / "source"
        source.mkdir()
        adapter = SimpleNamespace(
            id="RATCHET_TOD",
            label="Ratchet & Clank Future: Tools of Destruction",
            cache_key="ratchet_tod",
            level_local_asset_ids=True,
            prepare_level=lambda *_args: source,
            create_reader=lambda _source: Reader(),
            catalog_identifier=lambda kind, tuid, level: (
                f"{kind.name}:{level}:{tuid}"
            ),
        )
        progress: list[dict[str, object]] = []
        with mock.patch.object(
            asset_cache_generation,
            "get_game_adapter",
            return_value=adapter,
        ):
            report = generate_asset_library_v2(
                bpy.context,
                game_id="RATCHET_TOD",
                iso_path=iso,
                level_name="one",
                cache_directory=root / "cache",
                options=AssetCacheOptions(
                    materials=False,
                    animations=False,
                    generate_previews=False,
                ),
                progress=progress.append,
            )
        return report, progress

    def test_unreadable_asset_does_not_stop_the_level(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            report, progress = self._generate(
                Path(temporary),
                {2: FormatError("synthetic truncated Tie")},
            )
            manifest = json.loads(
                Path(report["manifest"]).read_text(encoding="utf-8")
            )

        self.assertEqual(
            (report["generated"], report["skipped"], report["ties"]),
            (2, 1, 2),
        )
        self.assertEqual(
            {asset["tuid"] for asset in manifest["assets"]},
            {"0x0000000000000001", "0x0000000000000003"},
        )
        self.assertIn(
            "Failed to cache TIE 0x0000000000000002: "
            "synthetic truncated Tie",
            manifest["warnings"],
        )
        # Reader notes stay with the asset that caused them.
        third = next(
            asset
            for asset in manifest["assets"]
            if asset["tuid"] == "0x0000000000000003"
        )
        self.assertEqual(third["warnings"], ["note about 3"])
        self.assertIn(
            (3, 3),
            {(item.get("current"), item.get("total")) for item in progress},
        )

    def test_level_without_readable_assets_is_not_cached(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(
                InsomniacError,
                "None of the 3 assets in one could be read.*bad Tie",
            ):
                self._generate(
                    root,
                    {tuid: FormatError("bad Tie") for tuid in (1, 2, 3)},
                )
            self.assertEqual(list(root.rglob("manifest.json")), [])

    def test_unexpected_error_still_stops_the_worker(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(InsomniacError, "disk full"):
                self._generate(root, {2: OSError("disk full")})
            self.assertEqual(list(root.rglob("manifest.json")), [])

    def test_transaction_rolls_back_installed_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staging = root / "staging"
            staging.mkdir()
            staged_one = staging / "one"
            staged_two = staging / "two"
            staged_one.write_text("new-one", encoding="utf-8")
            staged_two.write_text("new-two", encoding="utf-8")
            final_one = root / "final-one"
            final_one.write_text("old-one", encoding="utf-8")
            blocker = root / "blocker"
            blocker.write_text("not-a-directory", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                _transactional_replace(
                    (
                        (staged_one, final_one),
                        (staged_two, blocker / "final-two"),
                    ),
                    (),
                    staging_root=staging,
                )

            self.assertEqual(
                final_one.read_text(encoding="utf-8"),
                "old-one",
            )

    @staticmethod
    def _prepare_commit(root: Path):
        """A library with one level to replace, one to add, one to delete."""

        def write(path: Path, text: str) -> Path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            return path

        library = root / "library"
        staging = root / "staging"
        write(library / "level" / "manifest.json", "old manifest")
        write(library / "level" / "assets" / "a.blend", "old a")
        write(library / "catalog.txt", "old catalog")
        write(library / "stale.blend", "stale")
        write(staging / "level" / "manifest.json", "new manifest")
        write(staging / "level" / "assets" / "b.blend", "new b")
        write(staging / "catalog.txt", "new catalog")
        write(staging / "shared.blend", "new shared")
        replacements = (
            (staging / "level", library / "level"),
            (staging / "shared.blend", library / "_shared" / "c.blend"),
            (staging / "catalog.txt", library / "catalog.txt"),
        )
        return library, staging, replacements, (library / "stale.blend",)

    @staticmethod
    def _files(root: Path) -> dict[str, str]:
        return {
            path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
            for path in root.rglob("*")
            if path.is_file()
        }

    def test_commit_stopped_at_any_move_is_undone(self) -> None:
        class WorkerKilled(BaseException):
            """Ends the commit without running its own error handling."""

        real_replace = Path.replace
        stopped_at = 0
        for allowed_moves in range(20):
            with tempfile.TemporaryDirectory() as temporary:
                library, staging, replacements, deletions = (
                    self._prepare_commit(Path(temporary))
                )
                before = self._files(library)
                moves = 0

                def replace(path, target, limit=allowed_moves):
                    nonlocal moves
                    if moves == limit:
                        raise WorkerKilled
                    moves += 1
                    return real_replace(path, target)

                try:
                    with mock.patch.object(Path, "replace", replace):
                        _transactional_replace(
                            replacements,
                            deletions,
                            staging_root=staging,
                        )
                except WorkerKilled:
                    stopped_at += 1
                    undone = discard_staging(staging)
                    self.assertEqual(undone, allowed_moves > 0)
                    self.assertEqual(self._files(library), before)
                    self.assertFalse(staging.exists())
                    continue
                self.assertEqual(
                    self._files(library),
                    {
                        "_shared/c.blend": "new shared",
                        "catalog.txt": "new catalog",
                        "level/assets/b.blend": "new b",
                        "level/manifest.json": "new manifest",
                    },
                )
                self.assertFalse(staging.exists())
                break
        # The journal, three backups, and three installed paths.
        self.assertEqual(stopped_at, 7)

    def test_backups_survive_when_they_cannot_be_put_back(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            library, staging, replacements, deletions = self._prepare_commit(
                Path(temporary)
            )
            before = self._files(library)
            real_replace = Path.replace

            def replace(path, target):
                # The catalog cannot be installed and the level cannot return.
                if path == staging / "catalog.txt" or path.name == "00000000":
                    raise PermissionError("synthetic lock")
                return real_replace(path, target)

            with (
                mock.patch.object(Path, "replace", replace),
                self.assertRaisesRegex(InsomniacError, "They are kept in"),
            ):
                _transactional_replace(
                    replacements,
                    deletions,
                    staging_root=staging,
                )
            self.assertTrue((staging / "_backup" / "00000000").is_dir())

            # Once the lock is gone, the same call finishes the job.
            self.assertTrue(discard_staging(staging))
            self.assertEqual(self._files(library), before)
            self.assertFalse(staging.exists())

    def test_quitting_during_a_commit_keeps_the_library_whole(self) -> None:
        for finishes in (True, False):
            with (
                self.subTest(worker_finishes_in_time=finishes),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                library, staging, replacements, _deletions = (
                    self._prepare_commit(root)
                )
                before = self._files(library)
                # The worker has moved the old level away and stopped there.
                (backup, *_rest) = begin_commit(
                    staging,
                    [target for _staged, target in replacements],
                )
                (library / "level").replace(backup)
                progress = root / "progress.json"
                progress.write_text('{"cancellable": false}', encoding="utf-8")

                class Process:
                    running = True

                    def poll(self):
                        return None if self.running else 0

                    def wait(self, timeout, finishes=finishes):
                        if self.running and not finishes:
                            raise subprocess.TimeoutExpired("worker", timeout)
                        self.running = False

                    def terminate(self):
                        self.running = False

                process = Process()
                job = AssetCacheJob(
                    process=process,
                    report_path=root / "report.json",
                    progress_path=progress,
                    log_path=root / "log.txt",
                    staging_root=staging,
                    started_at=0.0,
                )
                self.assertFalse(job.cancel())
                self.assertTrue(process.running)
                with mock.patch.object(
                    process,
                    "terminate",
                    wraps=process.terminate,
                ) as terminate:
                    self.assertTrue(job.cancel(force=True))

                self.assertEqual(terminate.called, not finishes)
                self.assertEqual(self._files(library), before)
                self.assertFalse(staging.exists())
                self.assertFalse(progress.exists())

    def test_worker_that_dies_during_a_commit_is_undone(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            library, staging, replacements, _deletions = self._prepare_commit(
                root
            )
            before = self._files(library)
            (backup, *_rest) = begin_commit(
                staging,
                [target for _staged, target in replacements],
            )
            (library / "level").replace(backup)
            job = AssetCacheJob(
                process=SimpleNamespace(poll=lambda: 1),
                report_path=root / "report.json",
                progress_path=root / "progress.json",
                log_path=root / "log.txt",
                staging_root=staging,
                started_at=0.0,
            )
            with self.assertRaisesRegex(
                InsomniacError,
                "previous assets were restored",
            ):
                job.poll()
            self.assertEqual(self._files(library), before)

    def test_existing_library_keeps_the_choices_of_the_user(self) -> None:
        libraries = bpy.context.preferences.filepaths.asset_libraries
        with tempfile.TemporaryDirectory() as temporary:
            library = ensure_asset_library_registered(bpy.context, temporary)
            try:
                self.assertTrue(library.enabled)
                self.assertEqual(library.import_method, "APPEND")
                library.enabled = False
                library.import_method = "LINK"

                again = ensure_asset_library_registered(bpy.context, temporary)
                self.assertEqual(again.path, library.path)
                self.assertFalse(again.enabled)
                self.assertEqual(again.import_method, "LINK")

                ensure_asset_library_registered(
                    bpy.context,
                    temporary,
                    enable=True,
                )
                self.assertTrue(library.enabled)
                self.assertEqual(library.import_method, "LINK")
            finally:
                libraries.remove(library)

    def test_catalog_rebuild_prunes_stale_insomniac_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            existing = root / "existing.cats.txt"
            output = root / "output.cats.txt"
            existing.write_text(
                "VERSION 1\n\n"
                f"{uuid.uuid4()}:Resistance 3/mine/Actions:Actions\n"
                f"{uuid.uuid4()}:Resistance: Fall of Man/"
                "level20/Foliage:Foliage\n"
                f"{uuid.uuid4()}:User: Library/Props:Props\n",
                encoding="utf-8",
            )
            path = "Resistance 3/Mobys"
            catalog_id = uuid.uuid4()

            _write_catalog_file(
                existing,
                output,
                {path: (catalog_id, "Mobys")},
            )

            text = output.read_text(encoding="utf-8")
            self.assertNotIn("Resistance 3/mine/Actions", text)
            self.assertNotIn(
                "Resistance: Fall of Man/level20/Foliage",
                text,
            )
            self.assertIn("User: Library/Props", text)
            self.assertIn(f"{catalog_id}:{path}:Mobys", text)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
