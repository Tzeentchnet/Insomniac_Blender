from __future__ import annotations

import json
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import bpy

from ..core.errors import InsomniacError
from ..core.source import GameSource
from ..games.registry import GameAdapter, get_game_adapter
from ..games.resistance_2.formats import AssetKind
from .datablocks import remove_new_datablocks, snapshot_datablocks
from .importer import (
    AssetImportOptions,
    import_materials,
    import_moby,
    import_tie,
)

ASSET_LIBRARY_NAME = "Insomniac Assets"
ASSET_LIBRARY_DIRECTORY = "asset_library"
ASSET_CACHE_SCHEMA_VERSION = 2
_CATALOG_NAMESPACE = uuid.UUID("23cceef5-2adc-420f-a221-5242aa1fc438")
_ASSET_CACHE_TIMEOUT_SECONDS = 6 * 60 * 60
_COMMIT_GRACE_SECONDS = 10
_BACKUP_DIRECTORY = "_backup"
_JOURNAL_FILENAME = "journal.json"
_STATIC_ASSET_KINDS = (
    AssetKind.TIE,
    AssetKind.SHRUB,
    AssetKind.FOLIAGE,
)
_ASSET_KIND_LABELS = {
    AssetKind.MOBY: ("Moby", "Mobys"),
    AssetKind.TIE: ("Tie", "Ties"),
    AssetKind.SHRUB: ("Shrub", "Shrubs"),
    AssetKind.FOLIAGE: ("Foliage", "Foliage"),
    AssetKind.SHADER: ("Material", "Materials"),
}


@dataclass(frozen=True, slots=True)
class AssetCacheOptions:
    materials: bool = True
    animations: bool = False
    convert_axes: bool = True
    cycles_materials: bool = False
    generate_previews: bool = True
    damage_permutations: bool = False
    lower_lods: bool = False
    collision_geometry: bool = False
    source_default_parts: bool = True
    vegetation: bool = True
    asset_limit: int = 0


@dataclass(slots=True)
class AssetCacheJob:
    process: subprocess.Popen[str]
    report_path: Path
    progress_path: Path
    log_path: Path
    staging_root: Path
    started_at: float
    _result: dict[str, object] | None = None
    _error: str | None = None
    _progress: dict[str, object] | None = None

    def progress(self) -> dict[str, object] | None:
        try:
            payload = json.loads(
                self.progress_path.read_text(encoding="utf-8")
            )
        except FileNotFoundError:
            return None
        except PermissionError:
            # The worker is replacing the file; report the last known state.
            return self._progress
        if not isinstance(payload, dict):
            raise InsomniacError(
                "The Asset Browser cache progress report is invalid"
            )
        self._progress = payload
        return payload

    def poll(self) -> dict[str, object] | None:
        if self._result is not None:
            return self._result
        if self._error is not None:
            raise InsomniacError(self._error)
        return_code = self.process.poll()
        if return_code is None:
            return None

        try:
            report = self._read_report()
            if return_code != 0 or "error" in report:
                detail = str(report.get("error") or "").strip()
                if not detail:
                    detail = self._log_tail()
                raise InsomniacError(
                    "Asset Browser cache generation failed"
                    + (f":\n{detail}" if detail else "")
                )
            self._result = report
            return report
        except InsomniacError as exc:
            self._error = str(exc)
            try:
                if discard_staging(self.staging_root):
                    self._error += "\nThe previous assets were restored"
            except InsomniacError as restore_error:
                self._error += f"\n{restore_error}"
            raise InsomniacError(self._error) from exc
        finally:
            self._cleanup_control_files()

    def cancel(self, *, force: bool = False) -> bool:
        try:
            progress = self.progress()
        except (InsomniacError, OSError, ValueError):
            if not force:
                raise
            progress = self._progress
        committing = progress is not None and not bool(
            progress.get("cancellable", True)
        )
        if committing and not force:
            return False
        if committing:
            # Moving the finished files into place takes moments, and stopping
            # halfway would only mean moving them back.
            with suppress(subprocess.TimeoutExpired):
                self.process.wait(timeout=_COMMIT_GRACE_SECONDS)
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        try:
            discard_staging(self.staging_root)
        finally:
            self._cleanup_control_files()
        return True

    def _read_report(self) -> dict[str, object]:
        if not self.report_path.is_file():
            detail = self._log_tail()
            raise InsomniacError(
                "The Asset Browser cache worker finished without a report"
                + (f":\n{detail}" if detail else "")
            )
        try:
            report = json.loads(
                self.report_path.read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError) as exc:
            raise InsomniacError(
                f"Could not read the Asset Browser cache report: {exc}"
            ) from exc
        if not isinstance(report, dict):
            raise InsomniacError(
                "The Asset Browser cache report is invalid"
            )
        return report

    def _log_tail(self) -> str:
        if not self.log_path.is_file():
            return ""
        try:
            lines = self.log_path.read_text(
                encoding="utf-8",
                errors="replace",
            ).splitlines()
        except OSError as exc:
            return f"Could not read worker log: {exc}"
        return "\n".join(lines[-20:])

    def _cleanup_control_files(self) -> None:
        self.report_path.unlink(missing_ok=True)
        self.progress_path.unlink(missing_ok=True)
        self.progress_path.with_suffix(
            self.progress_path.suffix + ".tmp"
        ).unlink(missing_ok=True)
        self.log_path.unlink(missing_ok=True)


def begin_commit(
    staging_root: Path,
    targets: Sequence[Path],
) -> list[Path]:
    """Record what a commit will touch, and return where to back each up.

    The journal exists before the first file moves, so whoever finds the
    staging folder after the worker was stopped can put everything back.
    """

    backup_root = staging_root / _BACKUP_DIRECTORY
    backup_root.mkdir(parents=True, exist_ok=False)
    journal = backup_root / _JOURNAL_FILENAME
    draft = journal.with_suffix(".tmp")
    draft.write_text(
        json.dumps(
            [
                {"path": str(target), "existed": target.exists()}
                for target in targets
            ],
            indent=2,
        ),
        encoding="utf-8",
    )
    draft.replace(journal)
    return [_backup_path(backup_root, index) for index in range(len(targets))]


def finish_commit(staging_root: Path) -> None:
    """Accept the new files; from here on the backups are not needed."""

    (staging_root / _BACKUP_DIRECTORY / _JOURNAL_FILENAME).unlink()


def discard_staging(staging_root: Path) -> bool:
    """Delete a staging folder, first undoing a commit that did not finish.

    Returns whether there was one. If older assets cannot be put back, the
    folder stays, because it holds the only copy of them.
    """

    try:
        undone = _undo_commit(staging_root / _BACKUP_DIRECTORY)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InsomniacError(
            "The previous assets could not be put back after an unfinished "
            f"cache commit: {exc}. They are kept in "
            f"{staging_root / _BACKUP_DIRECTORY}, where {_JOURNAL_FILENAME} "
            "lists their locations in order"
        ) from exc
    shutil.rmtree(staging_root, ignore_errors=True)
    return undone


def _undo_commit(backup_root: Path) -> bool:
    journal = backup_root / _JOURNAL_FILENAME
    if not journal.is_file():
        return False
    entries = json.loads(journal.read_text(encoding="utf-8"))
    for index, entry in reversed(list(enumerate(entries))):
        target = Path(entry["path"])
        backup = _backup_path(backup_root, index)
        if backup.exists():
            _remove_path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            backup.replace(target)
        elif not entry["existed"]:
            _remove_path(target)
    journal.unlink()
    return True


def _backup_path(backup_root: Path, index: int) -> Path:
    return backup_root / f"{index:08d}"


def _remove_path(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def asset_library_path(cache_directory: str | Path) -> Path:
    return Path(cache_directory).expanduser() / ASSET_LIBRARY_DIRECTORY


def ensure_asset_library_registered(
    context: bpy.types.Context,
    cache_directory: str | Path,
    *,
    enable: bool = False,
) -> bpy.types.UserAssetLibrary:
    """Find or add the library; ``enable`` also turns on a disabled one."""

    library_path = asset_library_path(cache_directory).resolve()
    library_path.mkdir(parents=True, exist_ok=True)
    libraries = context.preferences.filepaths.asset_libraries
    for library in libraries:
        configured = Path(bpy.path.abspath(library.path)).expanduser()
        try:
            same_path = configured.resolve() == library_path
        except OSError:
            same_path = False
        if same_path:
            # The library is the user's to configure once it exists.
            if enable:
                library.enabled = True
            return library

    names = {library.name for library in libraries}
    name = ASSET_LIBRARY_NAME
    suffix = 2
    while name in names:
        name = f"{ASSET_LIBRARY_NAME} {suffix}"
        suffix += 1
    library = libraries.new(name=name, directory=str(library_path))
    library.enabled = True
    library.import_method = "APPEND"
    return library


def start_asset_cache_worker(
    *,
    game_id: str,
    iso_path: str | Path,
    level_name: str,
    cache_directory: str | Path,
    options: AssetCacheOptions,
) -> AssetCacheJob:
    cache_root = Path(cache_directory).expanduser().resolve()
    cache_root.mkdir(parents=True, exist_ok=True)
    job_id = uuid.uuid4().hex
    report_path = cache_root / f".asset-cache-report-{job_id}.json"
    progress_path = cache_root / f".asset-cache-progress-{job_id}.json"
    log_path = cache_root / f".asset-cache-log-{job_id}.txt"
    staging_root = cache_root / f".asset-cache-staging-{job_id}"
    worker = Path(__file__).with_name("asset_cache_worker.py")
    command = [
        bpy.app.binary_path,
        "--background",
        "--factory-startup",
        "--python-exit-code",
        "1",
        "--python",
        str(worker),
        "--",
        "--game",
        game_id,
        "--iso",
        str(Path(iso_path).expanduser()),
        "--level",
        level_name,
        "--cache-directory",
        str(cache_root),
        "--report",
        str(report_path),
        "--progress",
        str(progress_path),
        "--job-id",
        job_id,
    ]
    if not options.materials:
        command.append("--no-materials")
    if options.animations:
        command.append("--animations")
    if not options.convert_axes:
        command.append("--no-convert-axes")
    if options.cycles_materials:
        command.append("--cycles-materials")
    if options.damage_permutations:
        command.append("--damage-permutations")
    if options.lower_lods:
        command.append("--lower-lods")
    if options.collision_geometry:
        command.append("--collision-geometry")
    if not options.source_default_parts:
        command.append("--no-source-default-parts")
    if not options.vegetation:
        command.append("--no-vegetation")
    if not options.generate_previews:
        command.append("--no-previews")
    if options.asset_limit:
        command.extend(("--asset-limit", str(options.asset_limit)))

    try:
        log_stream = log_path.open("w", encoding="utf-8")
    except OSError as exc:
        raise InsomniacError(
            f"Could not create Asset Browser worker log: {exc}"
        ) from exc
    try:
        process = subprocess.Popen(
            command,
            stdout=log_stream,
            stderr=subprocess.STDOUT,
            text=True,
        )
    except OSError as exc:
        log_path.unlink(missing_ok=True)
        raise InsomniacError(
            f"Could not start Asset Browser cache worker: {exc}"
        ) from exc
    finally:
        log_stream.close()
    return AssetCacheJob(
        process=process,
        report_path=report_path,
        progress_path=progress_path,
        log_path=log_path,
        staging_root=staging_root,
        started_at=time.monotonic(),
    )


def run_asset_cache_worker(
    *,
    game_id: str,
    iso_path: str | Path,
    level_name: str,
    cache_directory: str | Path,
    options: AssetCacheOptions,
) -> dict[str, object]:
    job = start_asset_cache_worker(
        game_id=game_id,
        iso_path=iso_path,
        level_name=level_name,
        cache_directory=cache_directory,
        options=options,
    )
    while True:
        report = job.poll()
        if report is not None:
            return report
        if (
            time.monotonic() - job.started_at
            > _ASSET_CACHE_TIMEOUT_SECONDS
        ):
            job.cancel(force=True)
            adapter = get_game_adapter(game_id)
            raise InsomniacError(
                f"{adapter.label} Asset Browser cache generation timed out"
            )
        time.sleep(0.1)


def _generate_asset_library_v1(
    context: bpy.types.Context,
    *,
    game_id: str,
    iso_path: str | Path,
    level_name: str,
    cache_directory: str | Path,
    options: AssetCacheOptions,
) -> dict[str, object]:
    adapter = get_game_adapter(game_id)
    iso = Path(iso_path).expanduser().resolve()
    cache_root = Path(cache_directory).expanduser().resolve()
    cached_level = adapter.prepare_level(iso, level_name, cache_root)
    library_root = asset_library_path(cache_root)
    level_parts = tuple(
        _safe_component(part)
        for part in level_name.replace("\\", "/").split("/")
        if part
    )
    if not level_parts:
        raise InsomniacError("The Asset Browser cache level is empty")

    relative_level = Path(adapter.cache_key, *level_parts)
    final_level = library_root / relative_level
    staging_root = cache_root / f".asset-cache-staging-{uuid.uuid4().hex}"
    staged_level = staging_root / relative_level
    staged_level.mkdir(parents=True, exist_ok=False)

    assets: list[dict[str, object]] = []
    warnings: list[str] = []
    catalogs: dict[str, tuple[uuid.UUID, str]] = {}
    try:
        with GameSource.open(cached_level) as source:
            reader = adapter.create_reader(source)
            for kind in (AssetKind.MOBY, AssetKind.TIE):
                pointers = reader.asset_pointers(kind)
                if options.asset_limit:
                    pointers = pointers[: options.asset_limit]
                catalog_path = (
                    f"{adapter.label}/{level_name.replace('\\', '/')}/"
                    f"{'Mobys' if kind is AssetKind.MOBY else 'Ties'}"
                )
                catalog_id = uuid.uuid5(_CATALOG_NAMESPACE, catalog_path)
                catalogs[catalog_path] = (catalog_id, catalog_path.rsplit("/", 1)[-1])
                kind_directory = staged_level / kind.name.casefold()
                kind_directory.mkdir(parents=True, exist_ok=True)

                for pointer in pointers:
                    snapshot = snapshot_datablocks()
                    try:
                        import_options = AssetImportOptions(
                            materials=options.materials,
                            animations=(
                                options.animations
                                if kind is AssetKind.MOBY
                                else False
                            ),
                            convert_axes=options.convert_axes,
                            cycles_materials=options.cycles_materials,
                            damage_permutations=(
                                options.damage_permutations
                            ),
                            lower_lods=options.lower_lods,
                            collision_geometry=options.collision_geometry,
                            source_default_parts=(
                                options.source_default_parts
                            ),
                        )
                        if kind is AssetKind.MOBY:
                            result = import_moby(
                                context,
                                reader,
                                pointer.tuid,
                                import_options,
                                source_path=str(iso),
                            )
                        else:
                            result = import_tie(
                                context,
                                reader,
                                pointer.tuid,
                                import_options,
                                source_path=str(iso),
                            )
                        created_actions = tuple(
                            sorted(
                                set(bpy.data.actions)
                                - snapshot["actions"],
                                key=lambda action: action.name.casefold(),
                            )
                        )
                        collection = _asset_collection(result.root)
                        _mark_asset(
                            collection,
                            kind=kind,
                            tuid=pointer.tuid,
                            level_name=level_name,
                            catalog_id=catalog_id,
                            generate_preview=options.generate_previews,
                            adapter=adapter,
                        )
                        filename = (
                            f"{kind.name.casefold()}_{pointer.tuid:016x}.blend"
                        )
                        output = kind_directory / filename
                        if created_actions:
                            animation_catalog_path = (
                                f"{adapter.label}/"
                                f"{level_name.replace('\\', '/')}/"
                                f"Animations/{collection.name}"
                            )
                            animation_catalog_id = uuid.uuid5(
                                _CATALOG_NAMESPACE,
                                animation_catalog_path,
                            )
                            catalogs[animation_catalog_path] = (
                                animation_catalog_id,
                                collection.name,
                            )
                            for action in created_actions:
                                _mark_action_asset(
                                    action,
                                    moby_tuid=pointer.tuid,
                                    moby_name=collection.name,
                                    level_name=level_name,
                                    catalog_id=animation_catalog_id,
                                    adapter=adapter,
                                )
                        bpy.data.libraries.write(
                            str(output),
                            {collection, *created_actions},
                            fake_user=True,
                            compress=True,
                        )
                        relative_file = relative_level / kind.name.casefold() / filename
                        assets.append(
                            {
                                "kind": kind.name,
                                "tuid": f"0x{pointer.tuid:016X}",
                                "name": collection.name,
                                "file": relative_file.as_posix(),
                                "objects": result.objects,
                                "meshes": result.meshes,
                                "materials": result.materials,
                                "images": result.images,
                                "actions": result.actions,
                            }
                        )
                        assets.extend(
                            {
                                "kind": "ANIMATION",
                                "tuid": f"0x{pointer.tuid:016X}",
                                "name": action.name,
                                "file": relative_file.as_posix(),
                                "moby_tuid": f"0x{pointer.tuid:016X}",
                                "frame_rate": action.get(
                                    "insomniac_frame_rate"
                                ),
                            }
                            for action in created_actions
                        )
                        warnings.extend(result.warnings or ())
                    except Exception as exc:
                        raise InsomniacError(
                            f"Failed to cache {kind.name} "
                            f"0x{pointer.tuid:016X}: {exc}"
                        ) from exc
                    finally:
                        remove_new_datablocks(snapshot)

            if options.materials:
                material_pointers = reader.asset_pointers(
                    AssetKind.SHADER
                )
                if options.asset_limit:
                    material_pointers = material_pointers[
                        : options.asset_limit
                    ]
                if material_pointers:
                    snapshot = snapshot_datablocks()
                    try:
                        material_catalog_path = (
                            f"{adapter.label}/"
                            f"{level_name.replace('\\', '/')}/Materials"
                        )
                        material_catalog_id = uuid.uuid5(
                            _CATALOG_NAMESPACE,
                            material_catalog_path,
                        )
                        catalogs[material_catalog_path] = (
                            material_catalog_id,
                            "Materials",
                        )
                        material_result = import_materials(
                            reader,
                            (
                                pointer.tuid
                                for pointer in material_pointers
                            ),
                            cycles_materials=options.cycles_materials,
                        )
                        for pointer, material in zip(
                            material_pointers,
                            material_result.materials,
                            strict=True,
                        ):
                            _mark_material_asset(
                                material,
                                shader_tuid=pointer.tuid,
                                level_name=level_name,
                                catalog_id=material_catalog_id,
                                generate_preview=options.generate_previews,
                                adapter=adapter,
                            )
                        material_directory = staged_level / "material"
                        material_directory.mkdir(
                            parents=True,
                            exist_ok=True,
                        )
                        material_filename = "materials.blend"
                        material_output = (
                            material_directory / material_filename
                        )
                        bpy.data.libraries.write(
                            str(material_output),
                            set(material_result.materials),
                            fake_user=True,
                            compress=True,
                        )
                        material_relative_file = (
                            relative_level
                            / "material"
                            / material_filename
                        )
                        assets.extend(
                            {
                                "kind": AssetKind.SHADER.name,
                                "tuid": f"0x{pointer.tuid:016X}",
                                "name": material.name,
                                "file": (
                                    material_relative_file.as_posix()
                                ),
                                "materials": 1,
                                "images": len(
                                    {
                                        node.image
                                        for node in material.node_tree.nodes
                                        if (
                                            node.type == "TEX_IMAGE"
                                            and node.image is not None
                                        )
                                    }
                                ),
                            }
                            for pointer, material in zip(
                                material_pointers,
                                material_result.materials,
                                strict=True,
                            )
                        )
                        warnings.extend(material_result.warnings)
                    except Exception as exc:
                        raise InsomniacError(
                            f"Failed to cache level materials: {exc}"
                        ) from exc
                    finally:
                        remove_new_datablocks(snapshot)

        manifest = {
            "schema_version": ASSET_CACHE_SCHEMA_VERSION,
            "game": adapter.id,
            "level": level_name.replace("\\", "/"),
            "generated_at": datetime.now(UTC).isoformat(),
            "source": {
                "iso": str(iso),
                "size": iso.stat().st_size,
                "modified_ns": iso.stat().st_mtime_ns,
            },
            "options": {
                "materials": options.materials,
                "animations": options.animations,
                "convert_axes": options.convert_axes,
                "cycles_materials": options.cycles_materials,
                "generate_previews": options.generate_previews,
                "damage_permutations": options.damage_permutations,
                "lower_lods": options.lower_lods,
                "collision_geometry": options.collision_geometry,
                "source_default_parts": options.source_default_parts,
                "asset_limit": options.asset_limit,
            },
            "assets": assets,
            "warnings": warnings,
        }
        (staged_level / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        _commit_level(staged_level, final_level, staging_root)
        _merge_catalogs(library_root, catalogs)
    except Exception:
        shutil.rmtree(staging_root, ignore_errors=True)
        raise

    return {
        "game": adapter.id,
        "library": str(library_root),
        "level": level_name.replace("\\", "/"),
        "assets": len(assets),
        "mobys": sum(asset["kind"] == "MOBY" for asset in assets),
        "ties": sum(asset["kind"] == "TIE" for asset in assets),
        "materials": sum(
            asset["kind"] == "SHADER" for asset in assets
        ),
        "animations": sum(
            asset["kind"] == "ANIMATION" for asset in assets
        ),
        "warnings": len(warnings),
        "manifest": str(final_level / "manifest.json"),
    }


def generate_asset_library(
    context: bpy.types.Context,
    *,
    game_id: str,
    iso_path: str | Path,
    level_name: str,
    cache_directory: str | Path,
    options: AssetCacheOptions,
    progress: Callable[[dict[str, object]], None] | None = None,
    job_id: str | None = None,
) -> dict[str, object]:
    from .asset_cache_generation import generate_asset_library_v2

    return generate_asset_library_v2(
        context,
        game_id=game_id,
        iso_path=iso_path,
        level_name=level_name,
        cache_directory=cache_directory,
        options=options,
        progress=progress,
        job_id=job_id,
    )


def _safe_component(value: str) -> str:
    invalid = '<>:"/\\|?*'
    cleaned = "".join("_" if character in invalid else character for character in value)
    cleaned = cleaned.strip().rstrip(".")
    return cleaned or "unnamed"


def _asset_collection(root: bpy.types.Object) -> bpy.types.Collection:
    collections = tuple(root.users_collection)
    if len(collections) != 1:
        raise InsomniacError(
            f"Imported root {root.name!r} belongs to {len(collections)} collections"
        )
    return collections[0]


def _mark_asset(
    collection: bpy.types.Collection,
    *,
    kind: AssetKind,
    tuid: int,
    level_name: str,
    catalog_id: uuid.UUID,
    generate_preview: bool,
    adapter: GameAdapter,
) -> None:
    try:
        kind_label = _ASSET_KIND_LABELS[kind][0]
    except KeyError as exc:
        raise ValueError(
            f"{kind.name} is not a Collection asset kind"
        ) from exc
    collection["insomniac_game"] = adapter.id
    collection["insomniac_asset_kind"] = kind.name
    collection["insomniac_asset_tuid"] = f"0x{tuid:016X}"
    collection["insomniac_cache_level"] = level_name.replace("\\", "/")
    collection.asset_mark()
    metadata = collection.asset_data
    metadata.catalog_id = str(catalog_id)
    metadata.description = (
        f"{adapter.label} {kind_label} 0x{tuid:016X} from {level_name}"
    )
    metadata.tags.new(adapter.label, skip_if_exists=True)
    metadata.tags.new(kind_label, skip_if_exists=True)
    metadata.tags.new(f"0x{tuid:016X}", skip_if_exists=True)
    if generate_preview:
        collection.asset_generate_preview()


def _mark_material_asset(
    material: bpy.types.Material,
    *,
    shader_tuid: int,
    level_name: str,
    catalog_id: uuid.UUID,
    generate_preview: bool,
    adapter: GameAdapter,
) -> None:
    material["insomniac_game"] = adapter.id
    material["insomniac_asset_kind"] = AssetKind.SHADER.name
    material["insomniac_shader_tuid"] = f"0x{shader_tuid:016X}"
    material["insomniac_cache_level"] = level_name.replace("\\", "/")
    material.asset_mark()
    metadata = material.asset_data
    metadata.catalog_id = str(catalog_id)
    metadata.description = (
        f"{adapter.label} Material 0x{shader_tuid:016X} from {level_name}"
    )
    metadata.tags.new(adapter.label, skip_if_exists=True)
    metadata.tags.new("Material", skip_if_exists=True)
    metadata.tags.new(f"0x{shader_tuid:016X}", skip_if_exists=True)
    if generate_preview:
        material.asset_generate_preview()


def _mark_action_asset(
    action: bpy.types.Action,
    *,
    moby_tuid: int,
    moby_name: str,
    level_name: str,
    catalog_id: uuid.UUID,
    adapter: GameAdapter,
) -> None:
    action["insomniac_game"] = adapter.id
    action["insomniac_asset_kind"] = "ANIMATION"
    action["insomniac_source_moby_tuid"] = f"0x{moby_tuid:016X}"
    action["insomniac_cache_level"] = level_name.replace("\\", "/")
    action.asset_mark()
    metadata = action.asset_data
    metadata.catalog_id = str(catalog_id)
    metadata.description = (
        f"{adapter.label} animation for {moby_name} "
        f"(0x{moby_tuid:016X}) from {level_name}"
    )
    metadata.tags.new(adapter.label, skip_if_exists=True)
    metadata.tags.new("Animation", skip_if_exists=True)
    metadata.tags.new(moby_name, skip_if_exists=True)
    metadata.tags.new(f"0x{moby_tuid:016X}", skip_if_exists=True)


def _commit_level(
    staged_level: Path,
    final_level: Path,
    staging_root: Path,
) -> None:
    final_level.parent.mkdir(parents=True, exist_ok=True)
    previous = staging_root / "_previous"
    if final_level.exists():
        final_level.replace(previous)
    try:
        staged_level.replace(final_level)
    except Exception:
        if previous.exists() and not final_level.exists():
            previous.replace(final_level)
        raise
    shutil.rmtree(staging_root, ignore_errors=True)


def _merge_catalogs(
    library_root: Path,
    catalogs: dict[str, tuple[uuid.UUID, str]],
) -> None:
    library_root.mkdir(parents=True, exist_ok=True)
    catalog_file = library_root / "blender_assets.cats.txt"
    entries: dict[str, tuple[str, str]] = {}
    if catalog_file.is_file():
        for raw_line in catalog_file.read_text(encoding="utf-8").splitlines():
            if not raw_line or raw_line.startswith("#") or raw_line == "VERSION 1":
                continue
            try:
                catalog_id, remainder = raw_line.split(":", 1)
                path, simple_name = remainder.rsplit(":", 1)
            except ValueError:
                continue
            entries[catalog_id] = (path, simple_name)
    for catalog_path, (catalog_id, simple_name) in catalogs.items():
        entries[str(catalog_id)] = (catalog_path, simple_name)

    lines = [
        "# This is an Asset Catalog Definition file for Blender.",
        "# Generated and updated by Insomniac Asset IO.",
        "VERSION 1",
        "",
    ]
    lines.extend(
        f"{catalog_id}:{path}:{simple_name}"
        for catalog_id, (path, simple_name) in sorted(
            entries.items(),
            key=lambda item: item[1][0].casefold(),
        )
    )
    temporary = catalog_file.with_suffix(".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary.replace(catalog_file)
