from __future__ import annotations

import colorsys
import itertools
import json
import logging
import math
import re
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

from ..core.collision import (
    CollisionMesh as LevelCollisionMesh,
)
from ..core.collision import (
    CollisionScene,
    validate_collision_scene,
)
from ..core.errors import InsomniacError
from ..core.light_tiles import LightTileLayout, build_light_tile_layout
from ..games.level_environment import LevelEnvironment
from ..games.old_engine_cubemaps import (
    EnvironmentCubemap,
    sample_directions,
)
from ..games.old_engine_sky import LevelSky, shell_rotation
from ..games.resistance_2.formats import (
    AssetKind,
    CollisionMesh,
    CollisionPrimitive,
    DecodedClip,
    DecodedTexture,
    GameplayArea,
    GameplayClue,
    GameplayClueGroup,
    GameplayEffect,
    GameplayMarker,
    GameplayMobyGroup,
    GameplayPath,
    GameplayRegion,
    MeshGeometry,
    MobyAsset,
    PlacedInstance,
    ShaderInfo,
    Skeleton,
    TextureInfo,
    TieAsset,
    UvAnimation,
    Zone,
)
from ..games.resistance_2.materials import (
    EMISSIVE_CHANNEL_NAME,
    can_reconstruct_normal_map,
    has_emissive_mask,
    reconstruct_normal_map,
)
from ..games.resistance_2.reader import Resistance2Reader
from .fingerprint import importer_fingerprint

LOGGER = logging.getLogger(__name__)

_MATERIAL_BUILD_KEY = "insomniac_material_build"
_ADDITIVE_SCALE_PREFIX = "Additive_Scale_"
_ADDITIVE_EMISSION_PREFIX = "Additive_Emission_"
# In mesh units (meters). Too small to see, large enough for Cycles.
_OVERLAY_LIFT = 0.001
_IMAGE_HAS_ALPHA_KEY = "insomniac_has_alpha"
_LINEAR_INTERPOLATION = (
    bpy.types.Keyframe.bl_rna.properties["interpolation"]
    .enum_items["LINEAR"]
    .value
)
_ACTION_VALUE_EPSILON = 1e-6
_SHEAR_EPSILON = 1e-4
_TIE_LIGHTMAP_ATLAS_DOWNSAMPLE = 4
_TIE_LIGHTMAP_ATLAS_PADDING = 2
_TIE_LIGHTMAP_ATLAS_WIDTHS = (4096, 8192)
_TIE_LIGHTMAP_ATLAS_MAX_HEIGHT = 8192
_TIE_LIGHTMAP_SCALE_ATTRIBUTE = "insomniac_lightmap_uv_scale"
_TIE_LIGHTMAP_OFFSET_ATTRIBUTE = "insomniac_lightmap_uv_offset"
_LIGHTMAP_BRIGHTNESS_ATTRIBUTE = "insomniac_lightmap_brightness"
_TIE_LIGHT_TILE_SCALE_ATTRIBUTE = "insomniac_light_tile_uv_scale"
_TIE_LIGHT_TILE_OFFSET_ATTRIBUTE = "insomniac_light_tile_uv_offset"
_BAKED_LIGHT_ATTRIBUTE = "InsomniacBakedLight"
_LIGHT_TILE_UV_MAP = "LightTileUV"
# How the light that a level's lightmaps are shown relative to is measured.
_LIGHTMAP_REFERENCE_SAMPLES = 400
_LIGHTMAP_REFERENCE_PERCENTILE = 0.9
_RNM_BASIS = (
    (math.sqrt(2.0 / 3.0), 0.0, math.sqrt(1.0 / 3.0)),
    (-math.sqrt(1.0 / 6.0), math.sqrt(1.0 / 2.0), math.sqrt(1.0 / 3.0)),
    (-math.sqrt(1.0 / 6.0), -math.sqrt(1.0 / 2.0), math.sqrt(1.0 / 3.0)),
)


def _reader_game_id(reader: object | None) -> str:
    return str(getattr(reader, "game_id", "RESISTANCE_2"))


def _reader_game_label(reader: object | None) -> str:
    return str(getattr(reader, "game_label", "Resistance 2"))


def _reader_engine_id(reader: object | None) -> str:
    return str(getattr(reader, "engine_id", "V2"))


def _reader_asset_prefix(reader: object | None) -> str:
    return str(getattr(reader, "asset_prefix", "R2"))


def _reader_axis_conversion_x_degrees(reader: object | None) -> float:
    return float(getattr(reader, "axis_conversion_x_degrees", 90.0))


def _reader_asset_scope(reader: object | None) -> str:
    level_local = getattr(reader, "level_local_asset_ids", None)
    if level_local is None:
        level_local = _reader_game_id(reader) == "RATCHET_TOD"
    if not bool(level_local):
        return ""
    prefix = str(getattr(reader, "resource_prefix", "")).replace("\\", "/")
    if not prefix:
        source = getattr(reader, "source", None)
        root = getattr(source, "root", None)
        prefix = str(getattr(root, "name", ""))
    marker = "/levels/"
    normalized = "/" + prefix.lstrip("/")
    if marker in normalized.casefold():
        marker_index = normalized.casefold().index(marker) + len(marker)
        prefix = normalized[marker_index:]
    return _safe_name(prefix.replace("/", "_")) if prefix else ""


def _normalized_texture_lookup_path(path: str | None) -> str:
    return (path or "").replace("\\", "/").strip("/").casefold()


@dataclass(frozen=True, slots=True)
class AssetImportOptions:
    materials: bool = True
    animations: bool = True
    animation_clip_limit: int = 0
    convert_axes: bool = True
    cycles_materials: bool = False
    damage_permutations: bool = False
    lower_lods: bool = False
    collision_geometry: bool = False
    source_default_parts: bool = False


@dataclass(frozen=True, slots=True)
class LevelImportOptions:
    materials: bool = True
    terrain: bool = True
    ties: bool = True
    vegetation: bool = True
    gameplay: bool = True
    collision_geometry: bool = False
    environment: bool = True
    convert_axes: bool = True
    cycles_materials: bool = False


@dataclass(slots=True)
class ImportResult:
    root: bpy.types.Object
    objects: int = 0
    meshes: int = 0
    materials: int = 0
    images: int = 0
    actions: int = 0
    warnings: list[str] | None = None

    def summary(self) -> str:
        warning_count = len(self.warnings or ())
        return (
            f"{self.objects} objects, {self.meshes} meshes, "
            f"{self.materials} materials, {self.images} images, "
            f"{self.actions} actions, {warning_count} warnings"
        )


@dataclass(slots=True)
class MaterialImportResult:
    materials: tuple[bpy.types.Material, ...]
    images: tuple[bpy.types.Image, ...]
    warnings: list[str]

    def summary(self) -> str:
        return (
            f"{len(self.materials)} materials, {len(self.images)} images, "
            f"{len(self.warnings)} warnings"
        )


@dataclass(slots=True)
class _CombinedMesh:
    mesh: bpy.types.Mesh
    bone_indices: np.ndarray | None
    bone_weights: np.ndarray | None


def _reset_material(material: bpy.types.Material) -> None:
    """Return a material to the state in which Blender creates one."""

    for key in list(material.keys()):
        if key.startswith("insomniac_"):
            del material[key]
    material.surface_render_method = "DITHERED"
    material.displacement_method = "BUMP"
    material.alpha_threshold = 0.5
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    principled = tree.nodes.new("ShaderNodeBsdfPrincipled")
    principled.name = "Principled BSDF"
    principled.location = (-200.0, 100.0)
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.name = "Material Output"
    output.location = (200.0, 100.0)
    tree.links.new(principled.outputs["BSDF"], output.inputs["Surface"])


class _MaterialFactory:
    def __init__(
        self,
        reader: Resistance2Reader,
        enabled: bool,
        warnings: list[str],
        *,
        cycles_materials: bool = False,
    ) -> None:
        self.reader = reader
        self.enabled = enabled
        self.warnings = warnings
        self.cycles_materials = cycles_materials
        self.surface_material_channels = cycles_materials or bool(
            getattr(
                reader,
                "material_surface_channels_by_default",
                False,
            )
        )
        self.base_color_factor_supported = bool(
            getattr(reader, "material_base_color_factor_supported", True)
        )
        self.additive_uses_lighting = bool(
            getattr(reader, "material_additive_uses_lighting", False)
        )
        self.lifted_blend_modes = frozenset(
            getattr(reader, "material_lifted_blend_modes", ())
        )
        self.use_base_color_factor = self.base_color_factor_supported and (
            cycles_materials
            or bool(
                getattr(
                    reader,
                    "material_uses_base_color_factor_by_default",
                    False,
                )
            )
        )
        self.materials: dict[int, bpy.types.Material] = {}
        self.terrain_materials: dict[
            tuple[int, int, int | None, float | None, bool, bool],
            bpy.types.Material,
        ] = {}
        self.vertex_lit_materials: dict[
            tuple[str, int, bool, bool, bool],
            bpy.types.Material,
        ] = {}
        # RFoM lightmaps hold a light vector, and the light's color is stored
        # per vertex. R3's hold a color and the radiosity normal map basis.
        self.vector_lightmaps = (
            getattr(reader, "directional_lightmap_model", None)
            == "TANGENT_VECTOR"
        )
        self.tie_light_atlas: bpy.types.Image | None = None
        self.tie_light_layouts: dict[int, LightTileLayout] = {}
        # UV scale, UV offset, and brightness of each placement's light tile.
        self.tie_light_tiles: dict[
            tuple[int, int],
            tuple[float, float, float, float, float],
        ] = {}
        self.tie_lightmap_atlas: bpy.types.Image | None = None
        self.tie_directional_lightmap_atlas: bpy.types.Image | None = None
        self.tie_lightmap_transforms: dict[
            tuple[int, int],
            tuple[float, float, float, float],
        ] = {}
        self.lightmap_reference: float | None = None
        self.images: dict[
            tuple[int, str, str],
            bpy.types.Image,
        ] = {}
        self._normal_map_support: dict[
            tuple[int, str, str],
            tuple[bool, int],
        ] = {}
        self._emissive_masks: dict[
            tuple[int, str, str],
            bool,
        ] = {}

    @property
    def material_count(self) -> int:
        return (
            len(self.materials)
            + len(self.terrain_materials)
            + len(self.vertex_lit_materials)
        )

    def prepare_lightmap_brightness(self, zones: Iterable[Zone]) -> None:
        """Measure the light that the level's lightmaps are shown relative to.

        The game multiplies each lightmap by a stored scale and brightens the
        result with its exposure, which is not known. The lit surfaces are
        therefore shown relative to the level's bright areas. Those come out
        at about 1, like the surfaces that have no lightmap.
        """

        if not self.enabled or not getattr(
            self.reader,
            "lightmap_scales_brightness",
            False,
        ):
            return
        scales: dict[tuple[int, int], float] = {}
        for zone in zones:
            for terrain in zone.terrain_meshes:
                if (
                    terrain.lightmap_index is not None
                    and terrain.lightmap_scale is not None
                ):
                    scales[(zone.tuid, terrain.lightmap_index)] = (
                        terrain.lightmap_scale
                    )
            for instance in zone.tie_instances:
                if (
                    instance.lightmap_zone_tuid is not None
                    and instance.lightmap_index is not None
                    and instance.lightmap_scale is not None
                ):
                    scales[
                        (instance.lightmap_zone_tuid, instance.lightmap_index)
                    ] = instance.lightmap_scale
        references = []
        sizes = []
        for key in sorted(scales):
            info = self.reader.zone_lightmap_infos(key[0]).get(key[1])
            if info is not None and scales[key] > 0.0:
                references.append(key)
                sizes.append(info.width * info.height)
        if not references:
            return

        # Every sample stands for the same number of texels.
        ends = np.cumsum(sizes, dtype=np.float64)
        samples = (
            np.arange(_LIGHTMAP_REFERENCE_SAMPLES) + 0.5
        ) * (ends[-1] / _LIGHTMAP_REFERENCE_SAMPLES)
        chosen, repeats = np.unique(
            np.searchsorted(ends, samples),
            return_counts=True,
        )
        lights: list[np.ndarray] = []
        weights: list[np.ndarray] = []
        for index, repeat in zip(chosen.tolist(), repeats.tolist()):
            key = references[index]
            try:
                lightmap = self.reader.read_zone_lightmap(*key).rgba
                light = (
                    # Blue is the light on a surface without a normal map.
                    lightmap[::4, ::4, 2].astype(np.float32).ravel() / 255.0
                    if self.vector_lightmaps
                    else self._lightmap_light(
                        lightmap,
                        self.reader.read_zone_directional_lightmap(*key).rgba,
                    )
                )
            except InsomniacError:
                # Reported when the lightmap itself is imported.
                continue
            lights.append(light * scales[key])
            weights.append(np.full(light.size, repeat / light.size))
        if not lights:
            return
        values = np.concatenate(lights)
        order = np.argsort(values)
        totals = np.cumsum(np.concatenate(weights)[order])
        position = np.searchsorted(
            totals,
            totals[-1] * _LIGHTMAP_REFERENCE_PERCENTILE,
        )
        reference = float(values[order[min(position, order.size - 1)]])
        if reference > 0.0:
            self.lightmap_reference = reference

    @staticmethod
    def _lightmap_light(
        lightmap: np.ndarray,
        directional: np.ndarray,
    ) -> np.ndarray:
        """Return the luminance of every fourth texel on a flat surface."""

        texels = _srgb_to_linear(
            lightmap[::4, ::4, :3].astype(np.float32) / 255.0
        )
        height, width = texels.shape[:2]
        rows = np.arange(height) * directional.shape[0] // height
        columns = np.arange(width) * directional.shape[1] // width
        response = (
            directional[rows[:, np.newaxis], columns, :3].mean(axis=2) / 255.0
        )
        luminance = texels @ np.array((0.2126, 0.7152, 0.0722), np.float32)
        return (luminance * response).ravel()

    def lightmap_brightness(self, scale: float | None) -> float | None:
        if self.lightmap_reference is None or scale is None:
            return None
        return scale / self.lightmap_reference

    def relative_light(self, light: np.ndarray) -> np.ndarray:
        """Return stored light relative to the level's bright areas."""

        return light / (self.lightmap_reference or 1.0)

    def prepare_tie_light_atlas(self, zones: Iterable[Zone]) -> None:
        """Pack the vertex light of all Tie placements into one image."""

        if not self.enabled or not getattr(
            self.reader,
            "tie_instance_vertex_light",
            False,
        ):
            return
        instances = {
            (instance.asset_tuid, instance.instance_tuid): instance
            for zone in zones
            for instance in zone.tie_instances
        }
        layouts: dict[int, LightTileLayout | None] = {}
        for instance in instances.values():
            tuid = instance.asset_tuid
            if tuid in layouts:
                continue
            try:
                layouts[tuid] = build_light_tile_layout(
                    [
                        (mesh.indices, len(mesh.positions))
                        for mesh in self.reader.read_tie(tuid).meshes
                    ]
                )
            except InsomniacError:
                # Reported when the Tie itself is imported.
                layouts[tuid] = None
        tiles: dict[tuple[int, int], tuple[np.ndarray, float]] = {}
        skipped: list[InsomniacError] = []
        for key, instance in instances.items():
            layout = layouts[instance.asset_tuid]
            if layout is None:
                continue
            try:
                lights = self.reader.read_tie_instance_light(instance)
            except InsomniacError as exc:
                skipped.append(exc)
                continue
            tiles[key] = layout.fill(np.concatenate(lights))
        if skipped:
            self._warn(
                f"Baked light of {len(skipped)} Tie placements skipped: "
                f"{skipped[0]}"
            )
        if not tiles:
            return
        try:
            atlas_width, atlas_height, placements = (
                self._pack_tie_lightmap_atlas(
                    [
                        (key, None, tile.shape[1], tile.shape[0])
                        for key, (tile, _peak) in tiles.items()
                    ],
                    # The UVs are at texel centers, so nothing can bleed in.
                    padding=0,
                )
            )
        except InsomniacError as exc:
            self._warn(f"Baked light of Ties skipped: {exc}")
            return
        # Objects without a tile use the first texels, which stay white.
        atlas = np.full((atlas_height, atlas_width, 4), 255, dtype=np.uint8)
        for key, (x, y, width, height) in placements.items():
            tile, peak = tiles.pop(key)
            atlas[y : y + height, x : x + width, :3] = tile
            self.tie_light_tiles[key] = (
                width / atlas_width,
                height / atlas_height,
                x / atlas_width,
                y / atlas_height,
                float(self.relative_light(peak)),
            )
        scope = _reader_asset_scope(self.reader)
        name = "_".join(
            part
            for part in (_reader_asset_prefix(self.reader), scope)
            if part
        )
        self.tie_light_atlas = self._level_atlas_image(
            f"{name}_Tie_Light_Atlas",
            scope,
            "tie_light_atlas",
            atlas,
        )
        self.tie_light_atlas["insomniac_light_tile_count"] = len(placements)
        self.images[(0, "tie_light_atlas", scope)] = self.tie_light_atlas
        self.tie_light_layouts = {
            tuid: layout
            for tuid, layout in layouts.items()
            if layout is not None
        }

    def _level_atlas_image(
        self,
        name: str,
        scope: str,
        role: str,
        atlas: np.ndarray,
    ) -> bpy.types.Image:
        """Return a packed data image of the atlas, bottom row first."""

        height, width = atlas.shape[:2]
        image = next(
            (
                candidate
                for candidate in bpy.data.images
                if candidate.name == name
                and candidate.get("insomniac_texture_role") == role
                and tuple(candidate.size) == (width, height)
            ),
            None,
        )
        if image is None:
            image = bpy.data.images.new(
                name,
                width=width,
                height=height,
                alpha=True,
                float_buffer=False,
                is_data=True,
            )
            pixels = np.multiply(
                atlas,
                np.float32(1.0 / 255.0),
                dtype=np.float32,
            ).ravel()
            image.pixels.foreach_set(pixels)
            image.pack()
            image.update()
        self._apply_colorspace(image, role)
        image["insomniac_texture_role"] = role
        image["insomniac_asset_scope"] = scope
        image[_IMAGE_HAS_ALPHA_KEY] = False
        return image

    def prepare_tie_lightmap_atlas(
        self,
        zones: Iterable[Zone],
    ) -> None:
        if (
            not self.enabled
            or not bool(
                getattr(self.reader, "tie_instance_lightmaps", False)
            )
        ):
            return
        if self.vector_lightmaps and self.tie_light_atlas is None:
            # The lightmaps have no color or brightness of their own.
            return
        # R3 zone lightmaps are large and reduced 4x; TOD's per-placement
        # bakes are 32-256 texels and keep their resolution.
        downsample = int(
            getattr(
                self.reader,
                "tie_lightmap_atlas_downsample",
                _TIE_LIGHTMAP_ATLAS_DOWNSAMPLE,
            )
        )
        references = {
            (instance.lightmap_zone_tuid, instance.lightmap_index)
            for zone in zones
            for instance in zone.tie_instances
            if instance.lightmap_zone_tuid is not None
            and instance.lightmap_index is not None
        }
        if not references:
            return
        info_reader = getattr(self.reader, "zone_lightmap_infos", None)
        texture_reader = getattr(self.reader, "read_zone_lightmap", None)
        if not callable(info_reader) or not callable(texture_reader):
            message = (
                "Tie instances reference baked lightmaps, but the reader "
                "does not expose zone lightmap data"
            )
            LOGGER.warning(message)
            self.warnings.append(message)
            return

        directional_enabled = bool(
            getattr(self.reader, "zone_directional_lightmaps", False)
        )
        directional_info_reader = getattr(
            self.reader,
            "zone_directional_lightmap_infos",
            None,
        )
        directional_texture_reader = getattr(
            self.reader,
            "read_zone_directional_lightmap",
            None,
        )
        if directional_enabled and (
            not callable(directional_info_reader)
            or not callable(directional_texture_reader)
        ):
            message = (
                "Tie instances reference paired directional lightmaps, but "
                "the reader does not expose their zone texture data"
            )
            LOGGER.warning(message)
            self.warnings.append(message)
            return

        records = []
        infos_by_zone: dict[int, dict[int, TextureInfo]] = {}
        directional_infos_by_zone: dict[int, dict[int, TextureInfo]] = {}
        for zone_tuid, lightmap_index in sorted(references):
            infos = infos_by_zone.get(zone_tuid)
            if infos is None:
                infos = info_reader(zone_tuid)
                infos_by_zone[zone_tuid] = infos
            info = infos.get(lightmap_index)
            if info is None:
                message = (
                    f"Zone 0x{zone_tuid:016X} has no Tie lightmap "
                    f"{lightmap_index}"
                )
                LOGGER.warning(message)
                self.warnings.append(message)
                continue
            width = max(1, info.width // downsample)
            height = max(1, info.height // downsample)
            if directional_enabled:
                directional_infos = directional_infos_by_zone.get(zone_tuid)
                if directional_infos is None:
                    directional_infos = directional_info_reader(zone_tuid)
                    directional_infos_by_zone[zone_tuid] = directional_infos
                directional_info = directional_infos.get(lightmap_index)
                if directional_info is None:
                    message = (
                        f"Zone 0x{zone_tuid:016X} has no paired directional "
                        f"Tie lightmap {lightmap_index}"
                    )
                    LOGGER.warning(message)
                    self.warnings.append(message)
                    continue
                can_reduce = (
                    directional_info.width % width == 0
                    and directional_info.height % height == 0
                )
                can_expand = (
                    width % directional_info.width == 0
                    and height % directional_info.height == 0
                )
                if not (can_reduce or can_expand):
                    raise InsomniacError(
                        f"Directional Tie lightmap "
                        f"{directional_info.width}x{directional_info.height} "
                        f"cannot be resized to paired atlas tile "
                        f"{width}x{height}"
                    )
            records.append(
                ((zone_tuid, lightmap_index), info, width, height)
            )
        if not records:
            return

        atlas_width, atlas_height, placements = (
            self._pack_tie_lightmap_atlas(records)
        )
        scope = (
            _reader_asset_scope(self.reader)
            if self.vector_lightmaps
            else ""
        ) or _safe_name(
            str(getattr(self.reader, "resource_prefix", "level"))
            .replace("\\", "_")
            .replace("/", "_")
        )
        base_name = "_".join(
            part
            for part in (
                _reader_asset_prefix(self.reader),
                scope,
            )
            if part
        )
        name = f"{base_name}_Tie_Lightmap_Atlas"
        image = self._create_tie_lightmap_atlas_image(
            name=name,
            scope=scope,
            texture_role="tie_lightmap_atlas",
            colorspace_role=(
                "directional_lightmap" if self.vector_lightmaps else "lightmap"
            ),
            label="Tie lightmap",
            atlas_width=atlas_width,
            atlas_height=atlas_height,
            records=records,
            placements=placements,
            texture_reader=texture_reader,
            resize=self._downsample_tie_lightmap,
            is_data=self.vector_lightmaps,
            # Objects without a lightmap use the first texels. Those must not
            # change the light: white, or the vector straight up.
            background=(
                (128, 128, 255, 255)
                if self.vector_lightmaps
                else (255, 255, 255, 255)
            ),
        )
        self.images[(0, "tie_lightmap_atlas", scope)] = image
        self.tie_lightmap_atlas = image
        if directional_enabled:
            directional_name = (
                f"{base_name}_Tie_Directional_Lightmap_Atlas"
            )
            directional_image = self._create_tie_lightmap_atlas_image(
                name=directional_name,
                scope=scope,
                texture_role="tie_directional_lightmap_atlas",
                colorspace_role="directional_lightmap",
                label="Directional Tie lightmap",
                atlas_width=atlas_width,
                atlas_height=atlas_height,
                records=records,
                placements=placements,
                texture_reader=directional_texture_reader,
                resize=self._resize_directional_lightmap,
                is_data=True,
                background=(255, 255, 255, 255),
            )
            self.images[
                (0, "tie_directional_lightmap_atlas", scope)
            ] = directional_image
            self.tie_directional_lightmap_atlas = directional_image
        self.tie_lightmap_transforms = {
            reference: (
                width / atlas_width,
                height / atlas_height,
                (packed_x + _TIE_LIGHTMAP_ATLAS_PADDING) / atlas_width,
                (packed_y + _TIE_LIGHTMAP_ATLAS_PADDING) / atlas_height,
            )
            for reference, (
                packed_x,
                packed_y,
                width,
                height,
            ) in placements.items()
        }

    def _create_tie_lightmap_atlas_image(
        self,
        *,
        name: str,
        scope: str,
        texture_role: str,
        colorspace_role: str,
        label: str,
        atlas_width: int,
        atlas_height: int,
        records: list[tuple[tuple[int, int], TextureInfo, int, int]],
        placements: dict[
            tuple[int, int],
            tuple[int, int, int, int],
        ],
        texture_reader: Callable[[int, int], DecodedTexture],
        resize: Callable[[np.ndarray, int, int], np.ndarray],
        is_data: bool,
        background: tuple[int, int, int, int],
    ) -> bpy.types.Image:
        image = next(
            (
                candidate
                for candidate in bpy.data.images
                if candidate.name == name
                and candidate.get("insomniac_texture_role")
                == texture_role
                and candidate.size[0] == atlas_width
                and candidate.size[1] == atlas_height
            ),
            None,
        )
        if image is None:
            image = bpy.data.images.new(
                name,
                width=atlas_width,
                height=atlas_height,
                alpha=True,
                float_buffer=False,
                is_data=is_data,
            )
            atlas = np.full(
                (atlas_height, atlas_width, 4),
                background,
                dtype=np.uint8,
            )
            for key, _info, width, height in records:
                placement = placements[key]
                try:
                    texture = texture_reader(*key)
                except InsomniacError as exc:
                    message = (
                        f"{label} {key[1]} in zone "
                        f"0x{key[0]:016X} skipped: {exc}"
                    )
                    LOGGER.warning(message)
                    self.warnings.append(message)
                    continue
                reduced = resize(
                    texture.rgba,
                    width,
                    height,
                )
                tile = np.pad(
                    np.flipud(reduced),
                    (
                        (
                            _TIE_LIGHTMAP_ATLAS_PADDING,
                            _TIE_LIGHTMAP_ATLAS_PADDING,
                        ),
                        (
                            _TIE_LIGHTMAP_ATLAS_PADDING,
                            _TIE_LIGHTMAP_ATLAS_PADDING,
                        ),
                        (0, 0),
                    ),
                    mode="edge",
                )
                packed_x, packed_y = placement[:2]
                atlas[
                    packed_y : packed_y + tile.shape[0],
                    packed_x : packed_x + tile.shape[1],
                ] = tile
            pixels = np.multiply(
                atlas,
                np.float32(1.0 / 255.0),
                dtype=np.float32,
            ).ravel()
            image.pixels.foreach_set(pixels)
            image.pack()
            image.update()
        self._apply_colorspace(image, colorspace_role)
        image["insomniac_texture_role"] = texture_role
        image["insomniac_asset_scope"] = scope
        image["insomniac_lightmap_count"] = len(placements)
        image["insomniac_lightmap_downsample"] = int(
            getattr(
                self.reader,
                "tie_lightmap_atlas_downsample",
                _TIE_LIGHTMAP_ATLAS_DOWNSAMPLE,
            )
        )
        image[_IMAGE_HAS_ALPHA_KEY] = False
        return image

    @staticmethod
    def _pack_tie_lightmap_atlas(
        records: list[
            tuple[tuple[int, int], TextureInfo | None, int, int]
        ],
        padding: int = _TIE_LIGHTMAP_ATLAS_PADDING,
    ) -> tuple[
        int,
        int,
        dict[tuple[int, int], tuple[int, int, int, int]],
    ]:
        ordered = sorted(
            records,
            key=lambda record: (record[3], record[2], record[0]),
            reverse=True,
        )
        for atlas_width in _TIE_LIGHTMAP_ATLAS_WIDTHS:
            placements: dict[
                tuple[int, int],
                tuple[int, int, int, int],
            ] = {}
            x = 4
            y = 0
            row_height = 4
            for key, _info, width, height in ordered:
                packed_width = width + padding * 2
                packed_height = height + padding * 2
                if x + packed_width > atlas_width:
                    y += row_height
                    x = 0
                    row_height = 0
                placements[key] = (x, y, width, height)
                x += packed_width
                row_height = max(row_height, packed_height)
            atlas_height = (y + row_height + 3) & ~3
            if atlas_height <= _TIE_LIGHTMAP_ATLAS_MAX_HEIGHT:
                return atlas_width, max(4, atlas_height), placements
        raise InsomniacError(
            "Tie lightmaps exceed the supported 8192x8192 compact atlas"
        )

    @staticmethod
    def _downsample_tie_lightmap(
        rgba: np.ndarray,
        width: int,
        height: int,
    ) -> np.ndarray:
        source_height, source_width = rgba.shape[:2]
        if source_width == width and source_height == height:
            return rgba
        if source_width % width or source_height % height:
            raise InsomniacError(
                f"Tie lightmap {source_width}x{source_height} cannot be "
                f"reduced to {width}x{height} with integral blocks"
            )
        block_width = source_width // width
        block_height = source_height // height
        encoded = rgba.astype(np.float32) * np.float32(1.0 / 255.0)
        linear_rgb = _srgb_to_linear(encoded[..., :3])
        reduced_rgb = linear_rgb.reshape(
            height,
            block_height,
            width,
            block_width,
            3,
        ).mean(axis=(1, 3), dtype=np.float32)
        encoded_rgb = np.where(
            reduced_rgb <= 0.0031308,
            reduced_rgb * 12.92,
            1.055 * (reduced_rgb ** (1.0 / 2.4)) - 0.055,
        )
        reduced_alpha = encoded[..., 3].reshape(
            height,
            block_height,
            width,
            block_width,
        ).mean(axis=(1, 3), dtype=np.float32)
        reduced = np.concatenate(
            (encoded_rgb, reduced_alpha[..., np.newaxis]),
            axis=2,
        )
        return np.rint(reduced * 255.0).astype(np.uint8)

    @staticmethod
    def _resize_directional_lightmap(
        rgba: np.ndarray,
        width: int,
        height: int,
    ) -> np.ndarray:
        source_height, source_width = rgba.shape[:2]
        if source_width == width and source_height == height:
            return rgba
        if source_width % width == 0 and source_height % height == 0:
            block_width = source_width // width
            block_height = source_height // height
            reduced = rgba.astype(np.float32).reshape(
                height,
                block_height,
                width,
                block_width,
                4,
            ).mean(axis=(1, 3), dtype=np.float32)
            return np.rint(reduced).astype(np.uint8)
        if width % source_width == 0 and height % source_height == 0:
            return np.repeat(
                np.repeat(rgba, height // source_height, axis=0),
                width // source_width,
                axis=1,
            )
        raise InsomniacError(
            f"Directional Tie lightmap {source_width}x{source_height} "
            f"cannot be resized to {width}x{height} with integral blocks"
        )

    def material(self, shader_tuid: int) -> bpy.types.Material:
        cached = self.materials.get(shader_tuid)
        if cached is not None:
            return cached
        scope = _reader_asset_scope(self.reader)
        name = "_".join(
            part
            for part in (
                _reader_asset_prefix(self.reader),
                scope,
                "Shader",
                f"{shader_tuid:016X}",
            )
            if part
        )
        mode = (
            "ENHANCED"
            if self.cycles_materials
            else (
                f"{_reader_asset_prefix(self.reader)}_STANDARD"
                if self.surface_material_channels
                else "STANDARD"
            )
        )
        previous_warnings = len(self.warnings)
        shader: ShaderInfo | None = None
        build = "UNTEXTURED"
        if self.enabled:
            try:
                shader = self.reader.read_shader(shader_tuid)
            except InsomniacError as exc:
                self._warn(
                    f"Shader 0x{shader_tuid:016X} metadata fallback: {exc}"
                )
            else:
                definition = zlib.crc32(repr(shader).encode("utf-8"))
                build = (
                    f"{mode}:{importer_fingerprint()[:16]}:{definition:08X}"
                )
        # The library part of the key leaves out materials that are linked
        # from another file, which cannot be changed here.
        material = bpy.data.materials.get((name, None))
        if material is None:
            material = bpy.data.materials.new(name)
            material.use_nodes = True
        elif shader is None or material.get(_MATERIAL_BUILD_KEY) == build:
            # Keep it as it is, with any changes the user made since.
            if shader is not None:
                self._adopt_images(material)
            self.materials[shader_tuid] = material
            return material
        else:
            _reset_material(material)
        material["insomniac_game"] = _reader_game_id(self.reader)
        if scope:
            material["insomniac_asset_scope"] = scope
        material["insomniac_shader_tuid"] = f"0x{shader_tuid:016X}"
        color = _stable_color(shader_tuid)
        material.diffuse_color = (*color, 1.0)
        principled = material.node_tree.nodes.get("Principled BSDF")
        if principled is not None:
            principled.inputs["Base Color"].default_value = (*color, 1.0)

        if shader is not None:
            self._store_shader_metadata(material, shader)
            if principled is not None:
                self._apply_base_color_factor(
                    material,
                    principled,
                    shader,
                )
                diffuse_color = self._add_diffuse(
                    material,
                    principled,
                    shader,
                )
                normal = None
                if self.surface_material_channels:
                    normal = self._add_normal(
                        material,
                        principled,
                        shader,
                    )
                self._add_packed(
                    material,
                    principled,
                    shader,
                    diffuse_color=diffuse_color,
                )
                self._add_frozen_overlay(
                    material,
                    principled,
                    shader,
                    normal=normal,
                )
                self._add_detail(material, principled, shader)
                self._add_dedicated_emission(
                    material,
                    principled,
                    shader,
                )
                self._add_dedicated_alpha(
                    material,
                    principled,
                    shader,
                )
                self._apply_specular_power(
                    material,
                    principled,
                    shader,
                )
                if shader.alpha_mode == "ADDITIVE":
                    self._apply_additive_output(
                        material,
                        principled,
                        shader,
                    )
                elif shader.is_overlay:
                    # Drawn after the opaque surfaces, as in the games.
                    material.surface_render_method = "BLENDED"
                if shader.is_overlay or (
                    shader.alpha_mode != "OPAQUE"
                    and shader.blend_mode in self.lifted_blend_modes
                ):
                    self._lift_off_surface(material, shader)
        material["insomniac_cycles_material"] = self.cycles_materials
        material["insomniac_surface_material_channels"] = (
            self.surface_material_channels
        )
        material["insomniac_material_mode"] = mode
        problems = self.warnings[previous_warnings:]
        if problems:
            # Built again next time, when the missing data may be available.
            digest = zlib.crc32("\n".join(problems).encode("utf-8"))
            build = f"{build}:INCOMPLETE:{digest:08X}"
        material[_MATERIAL_BUILD_KEY] = build
        self.materials[shader_tuid] = material
        self.release_decoded_textures()
        return material

    def _adopt_images(self, material: bpy.types.Material) -> None:
        """Take over the imported images of a material that is reused."""

        for node in material.node_tree.nodes:
            image = getattr(node, "image", None)
            if image is None or "insomniac_requested_texture_id" not in image:
                continue
            key = (
                int(image["insomniac_requested_texture_id"], 16),
                image.get("insomniac_texture_role", ""),
                image.get("insomniac_texture_lookup_key", ""),
            )
            self.images.setdefault(key, image)

    def terrain_material(
        self,
        shader_tuid: int,
        zone_tuid: int,
        lightmap_index: int | None,
        lightmap: DecodedTexture | None,
        directional_lightmap: DecodedTexture | None = None,
        *,
        vertex_colors: bool,
        lightmap_scale: float | None = None,
        baked_light: bool = False,
    ) -> bpy.types.Material:
        base_material = self.material(shader_tuid)
        if not self.enabled or (
            not vertex_colors
            and not baked_light
            and lightmap is None
            and directional_lightmap is None
        ):
            return base_material
        key = (
            zone_tuid,
            shader_tuid,
            lightmap_index,
            lightmap_scale,
            vertex_colors,
            baked_light,
        )
        cached = self.terrain_materials.get(key)
        if cached is not None:
            return cached

        suffix = (
            f"Lightmap_{lightmap_index:04X}"
            if lightmap_index is not None
            else "Vertex_Lighting"
        )
        material = base_material.copy()
        material.name = (
            f"{base_material.name}_Zone_{zone_tuid:016X}_{suffix}"
        )
        material["insomniac_terrain_material"] = True
        material["insomniac_zone_tuid"] = f"0x{zone_tuid:016X}"
        material["insomniac_vertex_lighting"] = vertex_colors
        if lightmap_index is not None:
            material["insomniac_lightmap_index"] = lightmap_index

        principled = material.node_tree.nodes.get("Principled BSDF")
        if principled is not None:
            color_socket = principled.inputs["Base Color"]
            color_output = self._disconnect_color_input(material, color_socket)
            if vertex_colors:
                color_output = self._multiply_vertex_color(
                    material,
                    principled,
                    color_output,
                    prefix="R3_Terrain",
                    node_label=_reader_game_label(self.reader),
                )
            lightmap_uv: bpy.types.NodeSocket | None = None
            light_vector: bpy.types.NodeSocket | None = None
            if (
                lightmap is not None or directional_lightmap is not None
            ) and lightmap_index is not None:
                uv_map = material.node_tree.nodes.new("ShaderNodeUVMap")
                if self.vector_lightmaps:
                    uv_map.name = "Baked_Light_Lightmap_UV"
                    uv_map.label = "Terrain lightmap UV"
                else:
                    uv_map.name = "R3_Terrain_Lightmap_UV"
                    uv_map.label = "R3 lightmap UV1"
                uv_map.uv_map = "LightmapUV"
                uv_map.location = (-600.0, -100.0)
                lightmap_uv = uv_map.outputs["UV"]
            if lightmap is not None and lightmap_index is not None:
                image = self.terrain_lightmap_image(
                    zone_tuid,
                    lightmap_index,
                    lightmap,
                )
                texture = material.node_tree.nodes.new("ShaderNodeTexImage")
                texture.name = (
                    f"R3_Terrain_Lightmap_{lightmap_index:04X}"
                )
                texture.label = "R3 baked zone lightmap"
                texture.image = image
                texture.extension = "EXTEND"
                texture.location = (-350.0, -100.0)
                material.node_tree.links.new(
                    lightmap_uv,
                    texture.inputs["Vector"],
                )
                multiply = material.node_tree.nodes.new("ShaderNodeMixRGB")
                multiply.name = "R3_Terrain_Lightmap_Multiply"
                multiply.label = "R3 lit albedo x zone lightmap"
                multiply.blend_type = "MULTIPLY"
                multiply.inputs[0].default_value = 1.0
                multiply.location = (200.0, 175.0)
                material.node_tree.links.new(
                    color_output,
                    multiply.inputs[1],
                )
                material.node_tree.links.new(
                    texture.outputs["Color"],
                    multiply.inputs[2],
                )
                color_output = multiply.outputs["Color"]
                material["insomniac_lightmap_image"] = image.name
            if (
                directional_lightmap is not None
                and lightmap_index is not None
            ):
                directional_image = (
                    self.terrain_directional_lightmap_image(
                        zone_tuid,
                        lightmap_index,
                        directional_lightmap,
                    )
                )
                directional_texture = material.node_tree.nodes.new(
                    "ShaderNodeTexImage"
                )
                if self.vector_lightmaps:
                    directional_texture.name = (
                        f"Baked_Light_Terrain_Lightmap_{lightmap_index:04X}"
                    )
                    directional_texture.label = (
                        "Baked tangent-space light vector"
                    )
                else:
                    directional_texture.name = (
                        f"R3_Terrain_Directional_Lightmap_"
                        f"{lightmap_index:04X}"
                    )
                    directional_texture.label = (
                        "R3 radiosity-normal-map coefficients"
                    )
                directional_texture.image = directional_image
                directional_texture.extension = "EXTEND"
                directional_texture.location = (-350.0, -275.0)
                material.node_tree.links.new(
                    lightmap_uv,
                    directional_texture.inputs["Vector"],
                )
                if self.vector_lightmaps:
                    light_vector = directional_texture.outputs["Color"]
                else:
                    color_output = self._multiply_directional_lightmap(
                        material,
                        principled,
                        color_output,
                        directional_texture.outputs["Color"],
                        prefix="R3_Terrain",
                    )
                material["insomniac_directional_lightmap_image"] = (
                    directional_image.name
                )
            if baked_light:
                light = material.node_tree.nodes.new("ShaderNodeAttribute")
                light.name = "Baked_Light_Vertex_Color"
                light.label = "Baked light of each vertex"
                light.attribute_type = "GEOMETRY"
                light.attribute_name = _BAKED_LIGHT_ATTRIBUTE
                color_output = self._multiply_baked_light(
                    material,
                    principled,
                    color_output,
                    light.outputs["Vector"],
                    vector=light_vector,
                )
                if lightmap_scale is not None:
                    # The vertex light includes it.
                    material["insomniac_lightmap_scale"] = lightmap_scale
            brightness = self.lightmap_brightness(lightmap_scale)
            if lightmap is not None and brightness is not None:
                value = material.node_tree.nodes.new("ShaderNodeValue")
                value.name = "R3_Terrain_Lightmap_Brightness"
                value.label = "R3 lightmap scale / level reference"
                value.outputs["Value"].default_value = brightness
                color_output = self._multiply_lightmap_brightness(
                    material,
                    color_output,
                    value.outputs["Value"],
                    prefix="R3_Terrain",
                )
                material["insomniac_lightmap_scale"] = lightmap_scale
                material[_LIGHTMAP_BRIGHTNESS_ATTRIBUTE] = brightness
            material.node_tree.links.new(
                color_output,
                color_socket,
            )

        self.terrain_materials[key] = material
        return material

    def vertex_lit_material(
        self,
        shader_tuid: int,
        *,
        variant_kind: str,
        lightmapped: bool = False,
        vertex_colors: bool = True,
        baked_light: bool = False,
    ) -> bpy.types.Material:
        base_material = self.material(shader_tuid)
        if not self.enabled or not (
            vertex_colors or lightmapped or baked_light
        ):
            return base_material
        key = (
            variant_kind,
            shader_tuid,
            lightmapped,
            vertex_colors,
            baked_light,
        )
        cached = self.vertex_lit_materials.get(key)
        if cached is not None:
            return cached
        material = base_material.copy()
        if vertex_colors:
            suffix = "_Lightmap" if lightmapped else ""
            material.name = (
                f"{base_material.name}_{variant_kind}_Vertex_Lighting"
                f"{suffix}"
            )
        elif lightmapped:
            material.name = f"{base_material.name}_{variant_kind}_Lightmap"
        else:
            material.name = f"{base_material.name}_{variant_kind}_Baked_Light"
        material["insomniac_vertex_lit_material"] = vertex_colors
        material["insomniac_vertex_lit_kind"] = variant_kind
        material["insomniac_tie_lightmap_material"] = lightmapped
        principled = material.node_tree.nodes.get("Principled BSDF")
        if principled is not None:
            color_socket = principled.inputs["Base Color"]
            color_output = self._disconnect_color_input(material, color_socket)
            if vertex_colors:
                color_output = self._multiply_vertex_color(
                    material,
                    principled,
                    color_output,
                    prefix=f"R3_{variant_kind}",
                    node_label=(
                        f"{_reader_game_label(self.reader)} "
                        f"{variant_kind.lower()}"
                    ),
                )
            if baked_light and self.tie_light_atlas is not None:
                color_output = self._multiply_tie_baked_light(
                    material,
                    principled,
                    color_output,
                    lightmapped=lightmapped,
                )
            elif (
                variant_kind == "TIE"
                and lightmapped
                and self.tie_lightmap_atlas is not None
            ):
                color_output = self._multiply_tie_lightmap(
                    material,
                    color_output,
                )
            material.node_tree.links.new(color_output, color_socket)
        self.vertex_lit_materials[key] = material
        return material

    def _multiply_vertex_color(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        color_output: bpy.types.NodeSocket,
        *,
        prefix: str,
        node_label: str,
    ) -> bpy.types.NodeSocket:
        vertex_color = material.node_tree.nodes.new("ShaderNodeVertexColor")
        vertex_color.name = f"{prefix}_Vertex_Color"
        vertex_color.label = f"{node_label} per-vertex light and coverage"
        vertex_color.layer_name = "InsomniacVertexColor"
        vertex_color.location = (-350.0, 250.0)
        multiply = material.node_tree.nodes.new("ShaderNodeMixRGB")
        multiply.name = f"{prefix}_Vertex_Color_Multiply"
        multiply.label = f"{node_label} albedo x per-vertex light"
        multiply.blend_type = "MULTIPLY"
        multiply.inputs[0].default_value = 1.0
        multiply.location = (-50.0, 225.0)
        material.node_tree.links.new(color_output, multiply.inputs[1])
        material.node_tree.links.new(
            vertex_color.outputs["Color"],
            multiply.inputs[2],
        )
        if getattr(self.reader, "vertex_light_scales_emission", False):
            self._multiply_vertex_emission(
                material,
                principled,
                vertex_color,
                prefix=prefix,
                node_label=node_label,
            )
        self._multiply_vertex_alpha(
            material,
            principled,
            vertex_color,
            prefix=prefix,
            node_label=node_label,
        )
        return multiply.outputs["Color"]

    @staticmethod
    def _multiply_vertex_emission(
        material: bpy.types.Material,
        principled: bpy.types.Node,
        vertex_color: bpy.types.Node,
        *,
        prefix: str,
        node_label: str,
    ) -> None:
        """Scale emitted light, and full-bright additive color, too."""

        links = material.node_tree.links
        sockets = [
            node.inputs["Color"]
            for node in material.node_tree.nodes
            if node.name.startswith(_ADDITIVE_EMISSION_PREFIX)
        ]
        if principled.inputs["Emission Color"].is_linked:
            sockets.append(principled.inputs["Emission Color"])
        for socket in sockets:
            multiply = material.node_tree.nodes.new("ShaderNodeMixRGB")
            multiply.name = f"{prefix}_Vertex_Emission_Multiply"
            multiply.label = f"{node_label} emission x per-vertex light"
            multiply.blend_type = "MULTIPLY"
            multiply.inputs[0].default_value = 1.0
            multiply.location = (200.0, -400.0)
            if socket.is_linked:
                links.new(socket.links[0].from_socket, multiply.inputs[1])
            else:
                multiply.inputs[1].default_value = socket.default_value
            links.new(vertex_color.outputs["Color"], multiply.inputs[2])
            links.new(multiply.outputs["Color"], socket)

    @staticmethod
    def _tie_atlas_uv(
        material: bpy.types.Material,
        *,
        name: str,
        uv_label: str,
        uv_map_name: str,
        scale_attribute: str,
        offset_attribute: str,
        clamp: bool = False,
        location_y: float = 0.0,
    ) -> bpy.types.NodeSocket:
        """Return the UV of a placement's tile in an atlas."""

        uv_map = material.node_tree.nodes.new("ShaderNodeUVMap")
        uv_map.name = f"{name}_UV"
        uv_map.label = uv_label
        uv_map.uv_map = uv_map_name
        uv_map.location = (-350.0, location_y - 75.0)
        tile_uv = uv_map.outputs["UV"]
        if clamp:
            # The atlas has other tiles where the game repeats the edge.
            for operation, limit in (("MAXIMUM", 0.0), ("MINIMUM", 1.0)):
                node = material.node_tree.nodes.new("ShaderNodeVectorMath")
                node.name = f"{name}_UV_{operation.title()}"
                node.operation = operation
                node.inputs[1].default_value = (limit, limit, limit)
                node.location = (-200.0, location_y - 75.0)
                material.node_tree.links.new(tile_uv, node.inputs[0])
                tile_uv = node.outputs["Vector"]
        scale = material.node_tree.nodes.new("ShaderNodeAttribute")
        scale.name = f"{name}_Scale"
        scale.label = "Per-instance atlas scale"
        scale.attribute_type = "OBJECT"
        scale.attribute_name = scale_attribute
        scale.location = (-350.0, location_y - 225.0)
        offset = material.node_tree.nodes.new("ShaderNodeAttribute")
        offset.name = f"{name}_Offset"
        offset.label = "Per-instance atlas offset"
        offset.attribute_type = "OBJECT"
        offset.attribute_name = offset_attribute
        offset.location = (-350.0, location_y - 375.0)
        scale_uv = material.node_tree.nodes.new("ShaderNodeVectorMath")
        scale_uv.name = f"{name}_UV_Scale"
        scale_uv.operation = "MULTIPLY"
        scale_uv.location = (-75.0, location_y - 100.0)
        material.node_tree.links.new(tile_uv, scale_uv.inputs[0])
        material.node_tree.links.new(
            scale.outputs["Vector"],
            scale_uv.inputs[1],
        )
        offset_uv = material.node_tree.nodes.new("ShaderNodeVectorMath")
        offset_uv.name = f"{name}_UV_Offset"
        offset_uv.operation = "ADD"
        offset_uv.location = (125.0, location_y - 100.0)
        material.node_tree.links.new(
            scale_uv.outputs["Vector"],
            offset_uv.inputs[0],
        )
        material.node_tree.links.new(
            offset.outputs["Vector"],
            offset_uv.inputs[1],
        )
        return offset_uv.outputs["Vector"]

    def _multiply_tie_baked_light(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        color_output: bpy.types.NodeSocket,
        *,
        lightmapped: bool,
    ) -> bpy.types.NodeSocket:
        nodes = material.node_tree.nodes
        links = material.node_tree.links
        light = nodes.new("ShaderNodeTexImage")
        light.name = "Baked_Light_Tie_Atlas"
        light.label = "Baked light of each placement's vertices"
        light.image = self.tie_light_atlas
        light.extension = "EXTEND"
        light.location = (350.0, -500.0)
        links.new(
            self._tie_atlas_uv(
                material,
                name="Baked_Light_Tile",
                uv_label="Baked light tile UV",
                uv_map_name=_LIGHT_TILE_UV_MAP,
                scale_attribute=_TIE_LIGHT_TILE_SCALE_ATTRIBUTE,
                offset_attribute=_TIE_LIGHT_TILE_OFFSET_ATTRIBUTE,
                location_y=-400.0,
            ),
            light.inputs["Vector"],
        )
        material["insomniac_light_image"] = self.tie_light_atlas.name
        vector = None
        if lightmapped and self.tie_lightmap_atlas is not None:
            texture = nodes.new("ShaderNodeTexImage")
            texture.name = "Baked_Light_Tie_Lightmap_Atlas"
            texture.label = "Baked tangent-space light vector"
            texture.image = self.tie_lightmap_atlas
            texture.extension = "EXTEND"
            texture.location = (350.0, -100.0)
            links.new(
                self._tie_atlas_uv(
                    material,
                    name="Baked_Light_Lightmap",
                    uv_label="Tie lightmap UV",
                    uv_map_name="LightmapUV",
                    scale_attribute=_TIE_LIGHTMAP_SCALE_ATTRIBUTE,
                    offset_attribute=_TIE_LIGHTMAP_OFFSET_ATTRIBUTE,
                    clamp=True,
                ),
                texture.inputs["Vector"],
            )
            vector = texture.outputs["Color"]
            material["insomniac_lightmap_image"] = self.tie_lightmap_atlas.name
        return self._multiply_baked_light(
            material,
            principled,
            color_output,
            light.outputs["Color"],
            vector=vector,
            brightness=self._object_lightmap_brightness(
                material,
                prefix="Baked_Light",
                label="Light that a full texel stands for",
            ),
        )

    def _multiply_baked_light(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        color_output: bpy.types.NodeSocket,
        light: bpy.types.NodeSocket,
        *,
        vector: bpy.types.NodeSocket | None,
        brightness: bpy.types.NodeSocket | None = None,
    ) -> bpy.types.NodeSocket:
        """Multiply a color by light that is stored as the game applies it.

        ``vector`` is a lightmap's light vector. Its dot product with the
        tangent-space normal scales the light.
        """

        nodes = material.node_tree.nodes
        links = material.node_tree.links
        factor = brightness
        if vector is not None:
            decode = nodes.new("ShaderNodeVectorMath")
            decode.name = "Baked_Light_Vector"
            decode.label = "Signed X, inverted signed Y, and light"
            decode.operation = "MULTIPLY_ADD"
            decode.inputs[1].default_value = (2.0, -2.0, 1.0)
            decode.inputs[2].default_value = (-1.0, 1.0, 0.0)
            links.new(vector, decode.inputs[0])
            dot = nodes.new("ShaderNodeVectorMath")
            dot.name = "Baked_Light_Dot"
            dot.operation = "DOT_PRODUCT"
            links.new(decode.outputs["Vector"], dot.inputs[0])
            links.new(
                self._tangent_normal_output(
                    material,
                    principled,
                    prefix="Baked_Light",
                ),
                dot.inputs[1],
            )
            response = nodes.new("ShaderNodeMath")
            response.name = "Baked_Light_Response"
            response.operation = "MAXIMUM"
            response.inputs[1].default_value = 0.0
            links.new(dot.outputs["Value"], response.inputs[0])
            factor = response.outputs["Value"]
            if brightness is not None:
                combine = nodes.new("ShaderNodeMath")
                combine.name = "Baked_Light_Factor"
                combine.operation = "MULTIPLY"
                links.new(factor, combine.inputs[0])
                links.new(brightness, combine.inputs[1])
                factor = combine.outputs["Value"]
            material["insomniac_directional_lightmap"] = True
            material["insomniac_directional_lightmap_model"] = "TANGENT_VECTOR"
        if factor is not None:
            scale = nodes.new("ShaderNodeVectorMath")
            scale.name = "Baked_Light_Scale"
            scale.operation = "SCALE"
            links.new(light, scale.inputs[0])
            links.new(factor, scale.inputs["Scale"])
            light = scale.outputs["Vector"]
        # The game multiplies stored textures without decoding their gamma.
        # Blender does decode them, so encode the color for this step. With
        # the sRGB curve, x is stored as 1.055 * (x ** (1 / 2.4) - bias).
        bias = (0.055 / 1.055,) * 3
        encode = nodes.new("ShaderNodeGamma")
        encode.name = "Baked_Light_Encode"
        encode.inputs["Gamma"].default_value = 1.0 / 2.4
        links.new(color_output, encode.inputs["Color"])
        remove_bias = nodes.new("ShaderNodeVectorMath")
        remove_bias.name = "Baked_Light_Remove_Bias"
        remove_bias.operation = "SUBTRACT"
        remove_bias.inputs[1].default_value = bias
        links.new(encode.outputs["Color"], remove_bias.inputs[0])
        multiply = nodes.new("ShaderNodeVectorMath")
        multiply.name = "Baked_Light_Multiply"
        multiply.label = "Stored albedo x baked light"
        multiply.operation = "MULTIPLY"
        links.new(remove_bias.outputs["Vector"], multiply.inputs[0])
        links.new(light, multiply.inputs[1])
        add_bias = nodes.new("ShaderNodeMixRGB")
        add_bias.name = "Baked_Light_Add_Bias"
        add_bias.blend_type = "ADD"
        # A base color above 1 would add light with every bounce in Cycles.
        add_bias.use_clamp = True
        add_bias.inputs[0].default_value = 1.0
        add_bias.inputs[2].default_value = (*bias, 1.0)
        links.new(multiply.outputs["Vector"], add_bias.inputs[1])
        decode_color = nodes.new("ShaderNodeGamma")
        decode_color.name = "Baked_Light_Decode"
        decode_color.inputs["Gamma"].default_value = 2.4
        links.new(add_bias.outputs["Color"], decode_color.inputs["Color"])
        material["insomniac_baked_light"] = True
        return decode_color.outputs["Color"]

    def _multiply_tie_lightmap(
        self,
        material: bpy.types.Material,
        color_output: bpy.types.NodeSocket,
    ) -> bpy.types.NodeSocket:
        atlas_uv = self._tie_atlas_uv(
            material,
            name="R3_TIE_Lightmap",
            uv_label="R3 Tie lightmap UV2",
            uv_map_name="LightmapUV",
            scale_attribute=_TIE_LIGHTMAP_SCALE_ATTRIBUTE,
            offset_attribute=_TIE_LIGHTMAP_OFFSET_ATTRIBUTE,
        )
        texture = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture.name = "R3_TIE_Lightmap_Atlas"
        texture.label = "R3 compact Tie lightmap atlas"
        texture.image = self.tie_lightmap_atlas
        texture.extension = "EXTEND"
        texture.location = (350.0, -100.0)
        material.node_tree.links.new(atlas_uv, texture.inputs["Vector"])
        multiply = material.node_tree.nodes.new("ShaderNodeMixRGB")
        multiply.name = "R3_TIE_Lightmap_Multiply"
        multiply.label = "R3 lit albedo x Tie lightmap"
        multiply.blend_type = "MULTIPLY"
        multiply.inputs[0].default_value = 1.0
        multiply.location = (575.0, 175.0)
        material.node_tree.links.new(color_output, multiply.inputs[1])
        material.node_tree.links.new(
            texture.outputs["Color"],
            multiply.inputs[2],
        )
        material["insomniac_lightmap_image"] = self.tie_lightmap_atlas.name
        color_output = multiply.outputs["Color"]
        if self.tie_directional_lightmap_atlas is None:
            return self._multiply_tie_lightmap_brightness(
                material,
                color_output,
            )
        directional_texture = material.node_tree.nodes.new(
            "ShaderNodeTexImage"
        )
        directional_texture.name = "R3_TIE_Directional_Lightmap_Atlas"
        directional_texture.label = (
            "R3 compact radiosity-normal-map coefficient atlas"
        )
        directional_texture.image = self.tie_directional_lightmap_atlas
        directional_texture.extension = "EXTEND"
        directional_texture.location = (350.0, -275.0)
        material.node_tree.links.new(
            atlas_uv,
            directional_texture.inputs["Vector"],
        )
        material["insomniac_directional_lightmap_image"] = (
            self.tie_directional_lightmap_atlas.name
        )
        color_output = self._multiply_directional_lightmap(
            material,
            material.node_tree.nodes["Principled BSDF"],
            color_output,
            directional_texture.outputs["Color"],
            prefix="R3_TIE",
        )
        return self._multiply_tie_lightmap_brightness(material, color_output)

    def _multiply_tie_lightmap_brightness(
        self,
        material: bpy.types.Material,
        color_output: bpy.types.NodeSocket,
    ) -> bpy.types.NodeSocket:
        if self.lightmap_reference is None:
            return color_output
        return self._multiply_lightmap_brightness(
            material,
            color_output,
            self._object_lightmap_brightness(
                material,
                prefix="R3_TIE",
                label="Per-instance lightmap scale / level reference",
            ),
            prefix="R3_TIE",
        )

    @staticmethod
    def _object_lightmap_brightness(
        material: bpy.types.Material,
        *,
        prefix: str,
        label: str,
    ) -> bpy.types.NodeSocket:
        attribute = material.node_tree.nodes.new("ShaderNodeAttribute")
        attribute.name = f"{prefix}_Lightmap_Brightness"
        attribute.label = label
        attribute.attribute_type = "OBJECT"
        attribute.attribute_name = _LIGHTMAP_BRIGHTNESS_ATTRIBUTE
        # An object without baked light has no brightness, which reads as 0.
        # It keeps the color as it is.
        missing = material.node_tree.nodes.new("ShaderNodeMath")
        missing.name = f"{prefix}_Lightmap_Brightness_Missing"
        missing.operation = "COMPARE"
        missing.inputs[1].default_value = 0.0
        missing.inputs[2].default_value = 0.0
        brightness = material.node_tree.nodes.new("ShaderNodeMath")
        brightness.name = f"{prefix}_Lightmap_Brightness_Or_One"
        brightness.operation = "ADD"
        links = material.node_tree.links
        links.new(attribute.outputs["Fac"], missing.inputs[0])
        links.new(attribute.outputs["Fac"], brightness.inputs[0])
        links.new(missing.outputs["Value"], brightness.inputs[1])
        return brightness.outputs["Value"]

    @staticmethod
    def _multiply_lightmap_brightness(
        material: bpy.types.Material,
        color_output: bpy.types.NodeSocket,
        brightness: bpy.types.NodeSocket,
        *,
        prefix: str,
    ) -> bpy.types.NodeSocket:
        multiply = material.node_tree.nodes.new("ShaderNodeMixRGB")
        multiply.name = f"{prefix}_Lightmap_Brightness_Multiply"
        multiply.label = "R3 baked light x brightness"
        multiply.blend_type = "MULTIPLY"
        # A base color above 1 would add light with every bounce in Cycles.
        multiply.use_clamp = True
        multiply.inputs[0].default_value = 1.0
        material.node_tree.links.new(color_output, multiply.inputs[1])
        material.node_tree.links.new(brightness, multiply.inputs[2])
        return multiply.outputs["Color"]

    def _multiply_directional_lightmap(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        color_output: bpy.types.NodeSocket,
        directional_output: bpy.types.NodeSocket,
        *,
        prefix: str,
    ) -> bpy.types.NodeSocket:
        tangent_normal = self._tangent_normal_output(
            material,
            principled,
            prefix=prefix,
        )
        separate = material.node_tree.nodes.new("ShaderNodeSeparateColor")
        separate.name = f"{prefix}_RNM_Coefficients"
        separate.label = "R3 directional basis coefficients"
        separate.mode = "RGB"
        material.node_tree.links.new(
            directional_output,
            separate.inputs["Color"],
        )

        weighted: list[bpy.types.NodeSocket] = []
        for index, (basis, channel) in enumerate(
            zip(_RNM_BASIS, ("Red", "Green", "Blue"))
        ):
            dot = material.node_tree.nodes.new("ShaderNodeVectorMath")
            dot.name = f"{prefix}_RNM_Basis_{index}_Dot"
            dot.operation = "DOT_PRODUCT"
            dot.inputs[1].default_value = basis
            material.node_tree.links.new(tangent_normal, dot.inputs[0])
            clamp = material.node_tree.nodes.new("ShaderNodeMath")
            clamp.name = f"{prefix}_RNM_Basis_{index}_Clamp"
            clamp.operation = "MAXIMUM"
            clamp.inputs[1].default_value = 0.0
            material.node_tree.links.new(
                dot.outputs["Value"],
                clamp.inputs[0],
            )
            square = material.node_tree.nodes.new("ShaderNodeMath")
            square.name = f"{prefix}_RNM_Basis_{index}_Square"
            square.operation = "MULTIPLY"
            material.node_tree.links.new(
                clamp.outputs["Value"],
                square.inputs[0],
            )
            material.node_tree.links.new(
                clamp.outputs["Value"],
                square.inputs[1],
            )
            weight = material.node_tree.nodes.new("ShaderNodeMath")
            weight.name = f"{prefix}_RNM_Basis_{index}_Weight"
            weight.operation = "MULTIPLY"
            material.node_tree.links.new(
                separate.outputs[channel],
                weight.inputs[0],
            )
            material.node_tree.links.new(
                square.outputs["Value"],
                weight.inputs[1],
            )
            weighted.append(weight.outputs["Value"])

        add_first = material.node_tree.nodes.new("ShaderNodeMath")
        add_first.name = f"{prefix}_RNM_Add_01"
        add_first.operation = "ADD"
        material.node_tree.links.new(weighted[0], add_first.inputs[0])
        material.node_tree.links.new(weighted[1], add_first.inputs[1])
        factor = material.node_tree.nodes.new("ShaderNodeMath")
        factor.name = f"{prefix}_RNM_Factor"
        factor.label = "R3 radiosity-normal-map factor"
        factor.operation = "ADD"
        material.node_tree.links.new(
            add_first.outputs["Value"],
            factor.inputs[0],
        )
        material.node_tree.links.new(weighted[2], factor.inputs[1])

        multiply = material.node_tree.nodes.new("ShaderNodeMixRGB")
        multiply.name = f"{prefix}_Directional_Multiply"
        multiply.label = "R3 baked light x directional response"
        multiply.blend_type = "MULTIPLY"
        multiply.inputs[0].default_value = 1.0
        material.node_tree.links.new(color_output, multiply.inputs[1])
        material.node_tree.links.new(
            factor.outputs["Value"],
            multiply.inputs[2],
        )
        material["insomniac_directional_lightmap"] = True
        material["insomniac_directional_lightmap_model"] = (
            "RADIOSITY_NORMAL_MAPPING"
        )
        return multiply.outputs["Color"]

    @staticmethod
    def _tangent_normal_output(
        material: bpy.types.Material,
        principled: bpy.types.Node,
        *,
        prefix: str,
    ) -> bpy.types.NodeSocket:
        normal_input = principled.inputs["Normal"]
        encoded_normal: bpy.types.NodeSocket | None = None
        if normal_input.is_linked:
            normal_node = normal_input.links[0].from_node
            color_input = normal_node.inputs.get("Color")
            if (
                normal_node.bl_idname == "ShaderNodeNormalMap"
                and color_input is not None
                and color_input.is_linked
            ):
                encoded_normal = color_input.links[0].from_socket
        if encoded_normal is None:
            flat = material.node_tree.nodes.new("ShaderNodeCombineXYZ")
            flat.name = f"{prefix}_RNM_Flat_Normal"
            flat.inputs["Z"].default_value = 1.0
            return flat.outputs["Vector"]

        scale = material.node_tree.nodes.new("ShaderNodeVectorMath")
        scale.name = f"{prefix}_RNM_Normal_Scale"
        scale.operation = "MULTIPLY"
        scale.inputs[1].default_value = (2.0, 2.0, 2.0)
        material.node_tree.links.new(encoded_normal, scale.inputs[0])
        bias = material.node_tree.nodes.new("ShaderNodeVectorMath")
        bias.name = f"{prefix}_RNM_Normal_Bias"
        bias.operation = "ADD"
        bias.inputs[1].default_value = (-1.0, -1.0, -1.0)
        material.node_tree.links.new(
            scale.outputs["Vector"],
            bias.inputs[0],
        )
        normalize = material.node_tree.nodes.new("ShaderNodeVectorMath")
        normalize.name = f"{prefix}_RNM_Normal"
        normalize.operation = "NORMALIZE"
        material.node_tree.links.new(
            bias.outputs["Vector"],
            normalize.inputs[0],
        )
        return normalize.outputs["Vector"]

    def apply_tie_lightmap_transform(
        self,
        obj: bpy.types.Object,
        instance: PlacedInstance,
    ) -> None:
        if (
            instance.lightmap_zone_tuid is None
            or instance.lightmap_index is None
        ):
            return
        transform = self.tie_lightmap_transforms.get(
            (instance.lightmap_zone_tuid, instance.lightmap_index)
        )
        if transform is None:
            return
        scale_x, scale_y, offset_x, offset_y = transform
        obj[_TIE_LIGHTMAP_SCALE_ATTRIBUTE] = (scale_x, scale_y, 1.0)
        obj[_TIE_LIGHTMAP_OFFSET_ATTRIBUTE] = (offset_x, offset_y, 0.0)
        obj["insomniac_lightmap_zone_tuid"] = (
            f"0x{instance.lightmap_zone_tuid:016X}"
        )
        obj["insomniac_lightmap_atlas"] = self.tie_lightmap_atlas.name
        if self.vector_lightmaps:
            # The light tile has the brightness.
            return
        brightness = self.lightmap_brightness(instance.lightmap_scale)
        if brightness is not None:
            # 0 would read as a missing value; see the material.
            obj[_LIGHTMAP_BRIGHTNESS_ATTRIBUTE] = max(brightness, 1e-4)

    def apply_tie_light_tile(
        self,
        obj: bpy.types.Object,
        instance: PlacedInstance,
    ) -> None:
        tile = self.tie_light_tiles.get(
            (instance.asset_tuid, instance.instance_tuid)
        )
        if tile is None or self.tie_light_atlas is None:
            return
        scale_x, scale_y, offset_x, offset_y, brightness = tile
        obj[_TIE_LIGHT_TILE_SCALE_ATTRIBUTE] = (scale_x, scale_y, 1.0)
        obj[_TIE_LIGHT_TILE_OFFSET_ATTRIBUTE] = (offset_x, offset_y, 0.0)
        obj["insomniac_light_atlas"] = self.tie_light_atlas.name
        # 0 would read as a missing value; see the material.
        obj[_LIGHTMAP_BRIGHTNESS_ATTRIBUTE] = max(brightness, 1e-4)

    @staticmethod
    def _disconnect_color_input(
        material: bpy.types.Material,
        socket: bpy.types.NodeSocket,
    ) -> bpy.types.NodeSocket:
        if socket.is_linked:
            link = socket.links[0]
            source = link.from_socket
            material.node_tree.links.remove(link)
            return source
        color = material.node_tree.nodes.new("ShaderNodeRGB")
        color.name = "R3_Terrain_Base_Color"
        color.label = "Source base color"
        color.outputs["Color"].default_value = socket.default_value
        color.location = (-600.0, 350.0)
        return color.outputs["Color"]

    @staticmethod
    def _multiply_vertex_alpha(
        material: bpy.types.Material,
        principled: bpy.types.Node,
        vertex_color: bpy.types.Node,
        *,
        prefix: str,
        node_label: str,
    ) -> None:
        # An additive material keeps its alpha on the scale node when it is
        # lit, and as the emission strength when it is drawn full bright.
        alpha_socket = next(
            (
                node.inputs[
                    0
                    if node.name.startswith(_ADDITIVE_SCALE_PREFIX)
                    else "Strength"
                ]
                for node in material.node_tree.nodes
                if node.name.startswith(
                    (_ADDITIVE_SCALE_PREFIX, _ADDITIVE_EMISSION_PREFIX)
                )
            ),
            principled.inputs["Alpha"],
        )
        if not alpha_socket.is_linked:
            return
        alpha_link = alpha_socket.links[0]
        source = alpha_link.from_socket
        material.node_tree.links.remove(alpha_link)
        multiply = material.node_tree.nodes.new("ShaderNodeMath")
        multiply.name = f"{prefix}_Vertex_Alpha_Multiply"
        multiply.label = f"{node_label} material alpha x vertex alpha"
        multiply.operation = "MULTIPLY"
        multiply.use_clamp = True
        multiply.location = (200.0, -225.0)
        material.node_tree.links.new(source, multiply.inputs[0])
        material.node_tree.links.new(
            vertex_color.outputs["Alpha"],
            multiply.inputs[1],
        )
        material.node_tree.links.new(
            multiply.outputs["Value"],
            alpha_socket,
        )

    def _store_shader_metadata(
        self,
        material: bpy.types.Material,
        shader: ShaderInfo,
    ) -> None:
        if shader.lookup_path is not None:
            material["insomniac_shader_lookup_path"] = shader.lookup_path
        placeholder_kind = shader.source_placeholder_kind
        material["insomniac_source_placeholder"] = (
            placeholder_kind is not None
        )
        if placeholder_kind is not None:
            material["insomniac_source_placeholder_kind"] = placeholder_kind
        if shader.material_word is not None:
            material["insomniac_material_word"] = (
                f"0x{shader.material_word:08X}"
            )
            material["insomniac_material_flags"] = shader.material_flags
            material["insomniac_blend_mode"] = shader.blend_mode
            material["insomniac_material_unknown_0"] = (
                shader.material_unknown_0
            )
            material["insomniac_material_unknown_1"] = (
                shader.material_unknown_1
            )
            material["insomniac_alpha_mode"] = shader.alpha_mode
            material["insomniac_alpha_override"] = (
                shader.uses_implicit_albedo_alpha
            )
        if shader.material_values:
            material["insomniac_material_values"] = [
                value
                for vector in shader.material_values
                for value in vector
            ]
        if shader.material_tail_values:
            material["insomniac_material_tail_values"] = list(
                shader.material_tail_values
            )
        if (
            _reader_game_id(self.reader) == "RATCHET_TOD"
            and len(shader.material_values) >= 4
        ):
            _store_tod_tie_shader_metadata(material, shader)
        if shader.texture_map_indices:
            material["insomniac_texture_map_indices"] = list(
                shader.texture_map_indices
            )
        if shader.material_pre_control_values:
            material["insomniac_material_pre_control_values"] = list(
                shader.material_pre_control_values
            )
        if shader.material_program_tuid is not None:
            material["insomniac_material_program_tuid"] = (
                f"0x{shader.material_program_tuid:016X}"
            )
        if shader.effect_family is not None:
            material["insomniac_effect_family"] = shader.effect_family
        specular_name = {
            "GLOSS": "gloss",
            "SPECULAR": "specular",
        }.get(shader.specular_texture_semantics, "packed")
        texture_names = ("diffuse", "normal", specular_name, "detail")
        texture_ids = (
            shader.albedo_texture_id,
            shader.normal_texture_id,
            shader.expensive_texture_id,
            shader.detail_texture_id,
        )
        for index, (texture_name, texture_id, texture_path) in enumerate(
            zip(
                texture_names,
                texture_ids,
                shader.texture_lookup_paths,
            )
        ):
            if index < len(shader.texture_map_indices):
                material[f"insomniac_{texture_name}_map_index"] = (
                    shader.texture_map_indices[index]
                )
                material[f"insomniac_{texture_name}_texture_bound"] = (
                    shader.is_texture_slot_bound(index)
                )
            if texture_id is not None:
                material[f"insomniac_{texture_name}_texture_id"] = (
                    f"0x{texture_id:08X}"
                )
            if texture_path is not None:
                material[f"insomniac_{texture_name}_texture_path"] = (
                    texture_path
                )
        if shader.emissive_texture_id is not None:
            material["insomniac_emissive_texture_id"] = (
                f"0x{shader.emissive_texture_id:08X}"
            )
        if shader.emissive_texture_lookup_path is not None:
            material["insomniac_emissive_texture_path"] = (
                shader.emissive_texture_lookup_path
            )
        material["insomniac_emissive_enabled"] = shader.emissive_enabled
        if shader.use_emissive_texture is not None:
            material["insomniac_use_emissive_texture"] = (
                shader.use_emissive_texture
            )
        if shader.alpha_texture_id is not None:
            material["insomniac_alpha_texture_id"] = (
                f"0x{shader.alpha_texture_id:08X}"
            )
        if shader.alpha_texture_lookup_path is not None:
            material["insomniac_alpha_texture_path"] = (
                shader.alpha_texture_lookup_path
            )
        if shader.specular_power is not None:
            material["insomniac_specular_power"] = shader.specular_power
        material["insomniac_normal_texture_encoding"] = (
            shader.normal_texture_encoding
        )
        material["insomniac_specular_texture_semantics"] = (
            shader.specular_texture_semantics
        )
        for index, (texture_id, texture_path) in enumerate(
            zip(
                shader.extra_texture_ids,
                shader.extra_texture_lookup_paths,
            ),
            start=1,
        ):
            slot = index + 3
            if slot < len(shader.texture_map_indices):
                material[f"insomniac_extra_{index}_map_index"] = (
                    shader.texture_map_indices[slot]
                )
                material[f"insomniac_extra_{index}_texture_bound"] = (
                    shader.is_texture_slot_bound(slot)
                )
            if texture_id is not None:
                material[f"insomniac_extra_{index}_texture_id"] = (
                    f"0x{texture_id:08X}"
                )
            if texture_path is not None:
                material[f"insomniac_extra_{index}_texture_path"] = (
                    texture_path
                )

    def _apply_base_color_factor(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> None:
        supported = (
            self.base_color_factor_supported
            or shader.alpha_mode == "ADDITIVE"
        )
        factor = (
            self._base_color_factor(shader)
            if supported
            else (1.0, 1.0, 1.0, 1.0)
        )
        material["insomniac_base_color_factor"] = list(factor)
        valid = supported and self._has_base_color_factor(shader)
        material["insomniac_base_color_factor_valid"] = valid
        if not self._tints_base_color(shader):
            return
        if not valid:
            self._warn(
                f"Shader 0x{shader.tuid:016X} has an unsupported, "
                "non-finite, or out-of-range base color factor; the "
                "material uses neutral white"
            )
        if self.use_base_color_factor:
            material.diffuse_color = factor
        principled.inputs["Base Color"].default_value = factor

    def _tints_base_color(self, shader: ShaderInfo) -> bool:
        """Return whether the color factor multiplies the albedo.

        Additive surfaces need it in every mode. Their albedo is often plain
        white with the color, or black for a highlight-only lens, held in the
        factor alone.
        """

        return self.use_base_color_factor or shader.alpha_mode == "ADDITIVE"

    @staticmethod
    def _base_color_factor(
        shader: ShaderInfo,
    ) -> tuple[float, float, float, float]:
        if not _MaterialFactory._has_base_color_factor(shader):
            return (1.0, 1.0, 1.0, 1.0)
        return shader.base_color_factor

    @staticmethod
    def _has_base_color_factor(shader: ShaderInfo) -> bool:
        factor = shader.base_color_factor
        return shader.material_unknown_0 != 14 and all(
            math.isfinite(value) and 0.0 <= value <= 1.0
            for value in factor
        )

    def _add_diffuse(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> bpy.types.NodeSocket | None:
        texture_id = shader.albedo_texture_id
        if texture_id is None or not shader.is_texture_slot_bound(0):
            return None
        try:
            image = self.image(
                texture_id,
                lookup_path=shader.texture_lookup_paths[0],
            )
        except InsomniacError as exc:
            self._warn(
                f"Shader 0x{shader.tuid:016X} diffuse fallback: {exc}"
            )
            return None
        node = material.node_tree.nodes.new("ShaderNodeTexImage")
        node.name = f"Diffuse_{texture_id:08X}"
        node.label = (
            f"{_reader_game_label(self.reader)} source placeholder: "
            "default pink"
            if shader.source_placeholder_kind == "DEFAULT_PINK"
            else f"{_reader_game_label(self.reader)} diffuse"
        )
        node.image = image
        color_output = node.outputs["Color"]
        factor = self._base_color_factor(shader)
        if self._tints_base_color(shader) and factor[:3] != (1.0, 1.0, 1.0):
            tint = material.node_tree.nodes.new("ShaderNodeVectorMath")
            tint.name = f"Base_Color_Tint_{shader.tuid:016X}"
            tint.label = (
                f"{_reader_game_label(self.reader)} base color multiplier"
            )
            tint.operation = "MULTIPLY"
            tint.inputs[1].default_value = factor[:3]
            material.node_tree.links.new(color_output, tint.inputs[0])
            color_output = tint.outputs["Vector"]
        material.node_tree.links.new(
            color_output,
            principled.inputs["Base Color"],
        )

        self._add_alpha(material, principled, node, shader)
        return node.outputs["Color"]

    def _add_alpha(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        texture_node: bpy.types.Node,
        shader: ShaderInfo,
    ) -> None:
        alpha_mode = shader.alpha_mode
        if alpha_mode == "OPAQUE":
            return
        material.surface_render_method = "DITHERED"
        if self._uses_luminance_alpha(shader):
            coverage = material.node_tree.nodes.new("ShaderNodeRGBToBW")
            coverage.name = f"Alpha_Coverage_{shader.tuid:016X}"
            coverage.label = (
                f"{_reader_game_label(self.reader)} albedo-luminance coverage"
            )
            strength = material.node_tree.nodes.new("ShaderNodeMath")
            strength.name = f"Alpha_Strength_{shader.tuid:016X}"
            strength.label = (
                f"{_reader_game_label(self.reader)} authored overlay strength"
            )
            strength.operation = "MULTIPLY"
            strength.use_clamp = True
            alpha_factor = self._material_alpha_factor(shader)
            strength.inputs[1].default_value = alpha_factor
            material.node_tree.links.new(
                texture_node.outputs["Color"],
                coverage.inputs["Color"],
            )
            material.node_tree.links.new(
                coverage.outputs["Val"],
                strength.inputs[0],
            )
            material.node_tree.links.new(
                strength.outputs["Value"],
                principled.inputs["Alpha"],
            )
            material["insomniac_alpha_source"] = (
                "ALBEDO_LUMINANCE_X_MATERIAL_ALPHA"
            )
            material["insomniac_alpha_approximation"] = (
                "R3_MODE_1_BC1_LUMINANCE"
            )
            material["insomniac_alpha_factor"] = alpha_factor
            return
        if alpha_mode == "MASK":
            clip = material.node_tree.nodes.new("ShaderNodeMath")
            clip.name = f"Alpha_Clip_{shader.tuid:016X}"
            clip.label = f"{_reader_game_label(self.reader)} alpha mask"
            clip.operation = "GREATER_THAN"
            clip.inputs[1].default_value = 0.5
            material.node_tree.links.new(
                texture_node.outputs["Alpha"],
                clip.inputs[0],
            )
            material.node_tree.links.new(
                clip.outputs["Value"],
                principled.inputs["Alpha"],
            )
            material.alpha_threshold = 0.5
            return
        material.node_tree.links.new(
            texture_node.outputs["Alpha"],
            principled.inputs["Alpha"],
        )

    def _lift_off_surface(
        self,
        material: bpy.types.Material,
        shader: ShaderInfo,
    ) -> None:
        """Separate a layer from the opaque surface it lies on.

        Many overlays share their triangles with that surface. Dithered
        rendering then shows black where the layer is clear, and Cycles rays
        that pass the layer miss the surface. The lift is part of the
        material and leaves the mesh as it is.
        """

        tree = material.node_tree
        output = next(
            (
                node
                for node in tree.nodes
                if node.type == "OUTPUT_MATERIAL"
            ),
            None,
        )
        if output is None:
            return
        lift = tree.nodes.new("ShaderNodeDisplacement")
        lift.name = f"Overlay_Lift_{shader.tuid:016X}"
        lift.label = f"{_reader_game_label(self.reader)} overlay lift"
        lift.inputs["Height"].default_value = _OVERLAY_LIFT
        lift.inputs["Midlevel"].default_value = 0.0
        lift.inputs["Scale"].default_value = 1.0
        lift.location = (-50.0, -400.0)
        tree.links.new(
            lift.outputs["Displacement"],
            output.inputs["Displacement"],
        )
        material.displacement_method = "DISPLACEMENT"

    def _apply_additive_output(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> None:
        """Route an additive (SRC_ALPHA, ONE) shader to an additive output.

        The background passes through unchanged and the surface color, scaled
        by its alpha, is added to it, which matches the hardware blend.
        """

        tree = material.node_tree
        output = next(
            (
                node
                for node in tree.nodes
                if node.type == "OUTPUT_MATERIAL"
            ),
            None,
        )
        if output is None:
            return
        source = (
            self._lit_additive_source(tree, principled, shader)
            if self.additive_uses_lighting
            else self._full_bright_additive_source(tree, principled, shader)
        )
        transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
        transparent.name = f"Additive_Transparent_{shader.tuid:016X}"
        add = tree.nodes.new("ShaderNodeAddShader")
        add.name = f"Additive_Blend_{shader.tuid:016X}"
        add.label = (
            f"{_reader_game_label(self.reader)} additive blend "
            "(SRC_ALPHA, ONE)"
        )
        tree.links.new(transparent.outputs["BSDF"], add.inputs[0])
        tree.links.new(source, add.inputs[1])
        tree.links.new(add.outputs["Shader"], output.inputs["Surface"])
        material.surface_render_method = "BLENDED"
        material["insomniac_blend_equation"] = "SRC_ALPHA_ONE"
        material["insomniac_additive_source"] = (
            "LIT_SURFACE" if self.additive_uses_lighting else "FULL_BRIGHT"
        )

    def _lit_additive_source(
        self,
        tree: bpy.types.NodeTree,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> bpy.types.NodeSocket:
        """Scale the complete lit surface, highlights included, by its alpha.

        Principled alpha would also let the background through, so the alpha
        moves to a mix with nothing.
        """

        scale = tree.nodes.new("ShaderNodeMixShader")
        scale.name = f"{_ADDITIVE_SCALE_PREFIX}{shader.tuid:016X}"
        scale.label = (
            f"{_reader_game_label(self.reader)} lit additive color x alpha"
        )
        alpha_input = principled.inputs["Alpha"]
        if alpha_input.is_linked:
            alpha_link = alpha_input.links[0]
            alpha_output = alpha_link.from_socket
            tree.links.remove(alpha_link)
            tree.links.new(alpha_output, scale.inputs[0])
        else:
            scale.inputs[0].default_value = alpha_input.default_value
        alpha_input.default_value = 1.0
        tree.links.new(principled.outputs["BSDF"], scale.inputs[2])
        return scale.outputs["Shader"]

    def _full_bright_additive_source(
        self,
        tree: bpy.types.NodeTree,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> bpy.types.NodeSocket:
        emission = tree.nodes.new("ShaderNodeEmission")
        emission.name = f"{_ADDITIVE_EMISSION_PREFIX}{shader.tuid:016X}"
        emission.label = (
            f"{_reader_game_label(self.reader)} additive color x alpha"
        )
        color_input = principled.inputs["Base Color"]
        if color_input.is_linked:
            tree.links.new(
                color_input.links[0].from_socket,
                emission.inputs["Color"],
            )
        else:
            emission.inputs["Color"].default_value = (
                color_input.default_value
            )
        alpha_input = principled.inputs["Alpha"]
        if alpha_input.is_linked:
            tree.links.new(
                alpha_input.links[0].from_socket,
                emission.inputs["Strength"],
            )
        else:
            emission.inputs["Strength"].default_value = (
                alpha_input.default_value
            )
        return emission.outputs["Emission"]

    def _uses_luminance_alpha(self, shader: ShaderInfo) -> bool:
        shader_tuids = getattr(
            self.reader,
            "material_luminance_alpha_shader_tuids",
            (),
        )
        return shader.tuid in shader_tuids

    @staticmethod
    def _material_alpha_factor(shader: ShaderInfo) -> float:
        factor = shader.base_color_factor[3]
        if not math.isfinite(factor) or factor < 0.0:
            return 1.0
        return factor

    def _add_normal(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> bpy.types.NodeSocket | None:
        texture_id = shader.normal_texture_id
        if texture_id is None or not shader.is_texture_slot_bound(1):
            return None
        lookup_path = shader.texture_lookup_paths[1]
        try:
            if shader.normal_texture_encoding != "DIRECT":
                key = self._texture_key(
                    texture_id,
                    "normal",
                    lookup_path,
                )
                support = self._normal_map_support.get(key)
                if support is None:
                    texture = self.reader.read_texture(
                        texture_id,
                        lookup_path=lookup_path,
                    )
                    support = (
                        can_reconstruct_normal_map(texture),
                        texture.info.format_code,
                    )
                    self._normal_map_support[key] = support
                if not support[0]:
                    material["insomniac_normal_map_supported"] = False
                    self._warn(
                        f"Shader 0x{shader.tuid:016X} normal map uses "
                        f"unsupported texture format "
                        f"0x{support[1]:02X}"
                    )
                    return None
            image = self.image(
                texture_id,
                role="normal",
                lookup_path=lookup_path,
            )
        except InsomniacError as exc:
            self._warn(
                f"Shader 0x{shader.tuid:016X} normal map unavailable: {exc}"
            )
            return None
        material["insomniac_normal_map_supported"] = True
        texture_node = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture_node.name = f"Normal_{texture_id:08X}"
        texture_node.label = (
            f"{_reader_game_label(self.reader)} "
            + (
                "direct RGB normal"
                if shader.normal_texture_encoding == "DIRECT"
                else "reconstructed normal"
            )
        )
        texture_node.image = image
        normal = material.node_tree.nodes.new("ShaderNodeNormalMap")
        normal.name = f"Normal_Map_{texture_id:08X}"
        normal.label = f"{_reader_game_label(self.reader)} tangent normal"
        normal.space = "TANGENT"
        material.node_tree.links.new(
            texture_node.outputs["Color"],
            normal.inputs["Color"],
        )
        material.node_tree.links.new(
            normal.outputs["Normal"],
            principled.inputs["Normal"],
        )
        return normal.outputs["Normal"]

    def _add_frozen_overlay(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
        *,
        normal: bpy.types.NodeSocket | None,
    ) -> None:
        if shader.effect_family != "R3_FROZEN":
            return
        if shader.material_program_tuid is None:
            self._warn(
                f"Shader 0x{shader.tuid:016X} frozen overlay is missing "
                "its material program identity"
            )
            return
        texture_id = (
            shader.extra_texture_ids[0]
            if shader.extra_texture_ids
            else None
        )
        if texture_id is None or not shader.is_texture_slot_bound(4):
            return
        lookup_path = (
            shader.extra_texture_lookup_paths[0]
            if shader.extra_texture_lookup_paths
            else None
        )
        try:
            image = self.image(
                texture_id,
                role="frozen",
                lookup_path=lookup_path,
            )
        except InsomniacError as exc:
            self._warn(
                f"Shader 0x{shader.tuid:016X} frozen overlay unavailable: "
                f"{exc}"
            )
            return

        nodes = material.node_tree.nodes
        links = material.node_tree.links
        suffix = f"{shader.tuid:016X}"
        source_normal = normal
        if source_normal is None:
            geometry = nodes.new("ShaderNodeNewGeometry")
            geometry.name = f"Frozen_Geometry_{suffix}"
            geometry.label = "Frozen overlay shading normal"
            source_normal = geometry.outputs["Normal"]

        camera_normal = nodes.new("ShaderNodeVectorTransform")
        camera_normal.name = f"Frozen_Camera_Normal_{suffix}"
        camera_normal.label = "RSX camera-space normal projection"
        camera_normal.vector_type = "NORMAL"
        camera_normal.convert_from = "WORLD"
        camera_normal.convert_to = "CAMERA"
        links.new(source_normal, camera_normal.inputs["Vector"])

        normalized = nodes.new("ShaderNodeVectorMath")
        normalized.name = f"Frozen_Normalize_{suffix}"
        normalized.label = "Frozen overlay normalized projection"
        normalized.operation = "NORMALIZE"
        links.new(camera_normal.outputs["Vector"], normalized.inputs[0])

        texture = nodes.new("ShaderNodeTexImage")
        texture.name = f"Frozen_Texture_{texture_id:08X}"
        texture.label = "Resistance 3 normal-projected frozen overlay"
        texture.image = image
        texture.extension = "REPEAT"
        links.new(normalized.outputs["Vector"], texture.inputs["Vector"])

        coverage = nodes.new("ShaderNodeRGBToBW")
        coverage.name = f"Frozen_Coverage_{suffix}"
        coverage.label = "Frozen overlay texture luminance"
        links.new(texture.outputs["Color"], coverage.inputs["Color"])

        layer_weight = nodes.new("ShaderNodeLayerWeight")
        layer_weight.name = f"Frozen_Layer_Weight_{suffix}"
        layer_weight.label = "Frozen overlay view angle"
        links.new(source_normal, layer_weight.inputs["Normal"])

        grazing = nodes.new("ShaderNodeMath")
        grazing.name = f"Frozen_Grazing_{suffix}"
        grazing.label = "1 - absolute view/normal dot"
        grazing.operation = "SUBTRACT"
        grazing.inputs[0].default_value = 1.0
        links.new(layer_weight.outputs["Facing"], grazing.inputs[1])

        fresnel_power = nodes.new("ShaderNodeMath")
        fresnel_power.name = f"Frozen_Fresnel_{suffix}"
        fresnel_power.label = "Frozen grazing response"
        fresnel_power.operation = "POWER"
        fresnel_power.inputs[1].default_value = 3.0
        links.new(grazing.outputs["Value"], fresnel_power.inputs[0])

        rim_scale = nodes.new("ShaderNodeMath")
        rim_scale.name = f"Frozen_Rim_Scale_{suffix}"
        rim_scale.label = "Frozen rim contribution"
        rim_scale.operation = "MULTIPLY"
        rim_scale.inputs[1].default_value = 0.75
        links.new(fresnel_power.outputs["Value"], rim_scale.inputs[0])

        response = nodes.new("ShaderNodeMath")
        response.name = f"Frozen_Response_{suffix}"
        response.label = "Frozen base plus grazing response"
        response.operation = "ADD"
        response.inputs[1].default_value = 0.25
        links.new(rim_scale.outputs["Value"], response.inputs[0])

        strength = nodes.new("ShaderNodeMath")
        strength.name = f"Frozen_Strength_{suffix}"
        strength.label = "Frozen texture x grazing coverage"
        strength.operation = "MULTIPLY"
        strength.use_clamp = True
        links.new(coverage.outputs["Val"], strength.inputs[0])
        links.new(response.outputs["Value"], strength.inputs[1])

        tint = nodes.new("ShaderNodeVectorMath")
        tint.name = f"Frozen_Tint_{suffix}"
        tint.label = "RSX frozen blue tint"
        tint.operation = "MULTIPLY"
        tint.inputs[1].default_value = (0.55, 0.65, 0.75)
        links.new(texture.outputs["Color"], tint.inputs[0])

        base_input = principled.inputs["Base Color"]
        if base_input.is_linked:
            base_link = base_input.links[0]
            base_color = base_link.from_socket
            links.remove(base_link)
        else:
            base = nodes.new("ShaderNodeRGB")
            base.name = f"Frozen_Base_Color_{suffix}"
            base.label = "Source base color"
            base.outputs["Color"].default_value = base_input.default_value
            base_color = base.outputs["Color"]

        screen = nodes.new("ShaderNodeMixRGB")
        screen.name = f"Frozen_Screen_{suffix}"
        screen.label = "Resistance 3 frozen color response"
        screen.blend_type = "SCREEN"
        screen.use_clamp = True
        links.new(strength.outputs["Value"], screen.inputs["Fac"])
        links.new(base_color, screen.inputs[1])
        links.new(tint.outputs["Vector"], screen.inputs[2])
        links.new(screen.outputs["Color"], base_input)

        roughness_input = principled.inputs["Roughness"]
        if roughness_input.is_linked:
            roughness_link = roughness_input.links[0]
            roughness = roughness_link.from_socket
            links.remove(roughness_link)
        else:
            roughness_value = nodes.new("ShaderNodeValue")
            roughness_value.name = f"Frozen_Base_Roughness_{suffix}"
            roughness_value.label = "Source roughness"
            roughness_value.outputs["Value"].default_value = (
                roughness_input.default_value
            )
            roughness = roughness_value.outputs["Value"]

        roughness_factor = nodes.new("ShaderNodeMath")
        roughness_factor.name = f"Frozen_Roughness_Factor_{suffix}"
        roughness_factor.label = "Frozen gloss response"
        roughness_factor.operation = "MULTIPLY_ADD"
        roughness_factor.use_clamp = True
        roughness_factor.inputs[1].default_value = -0.7
        roughness_factor.inputs[2].default_value = 1.0
        links.new(strength.outputs["Value"], roughness_factor.inputs[0])

        roughness_multiply = nodes.new("ShaderNodeMath")
        roughness_multiply.name = f"Frozen_Roughness_{suffix}"
        roughness_multiply.label = "Source roughness x frozen gloss"
        roughness_multiply.operation = "MULTIPLY"
        roughness_multiply.use_clamp = True
        links.new(roughness, roughness_multiply.inputs[0])
        links.new(
            roughness_factor.outputs["Value"],
            roughness_multiply.inputs[1],
        )
        links.new(
            roughness_multiply.outputs["Value"],
            roughness_input,
        )

        material["insomniac_frozen_overlay"] = True
        material["insomniac_frozen_texture_id"] = f"0x{texture_id:08X}"
        material["insomniac_frozen_texture_path"] = lookup_path or ""
        material["insomniac_frozen_projection"] = "CAMERA_NORMAL_XY"
        material["insomniac_frozen_color_response"] = "SCREEN"
        material["insomniac_frozen_program_tuid"] = (
            f"0x{shader.material_program_tuid:016X}"
        )

    def _add_detail(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> None:
        texture_id = shader.detail_texture_id
        if texture_id is None or not shader.is_texture_slot_bound(3):
            return
        try:
            image = self.image(
                texture_id,
                role="detail",
                lookup_path=shader.texture_lookup_paths[3],
            )
        except InsomniacError as exc:
            self._warn(
                f"Shader 0x{shader.tuid:016X} detail map unavailable: {exc}"
            )
            return
        node = self._texture_node(
            material,
            image,
            name=f"Detail_{texture_id:08X}",
            label=(
                f"{_reader_game_label(self.reader)} "
                "detail data (uncomposed)"
            ),
        )
        node.location = (-600.0, -600.0)
        material["insomniac_detail_data_only"] = True
        material["insomniac_detail_composed"] = False
        if shader.detail_sampler_address is not None:
            material["insomniac_detail_sampler_address"] = (
                f"0x{shader.detail_sampler_address:08X}"
            )
        scale = shader.detail_uv_scale
        if scale is not None:
            material["insomniac_detail_uv_scale"] = scale

        game_id = _reader_game_id(self.reader)
        if game_id not in {"RESISTANCE_2", "RESISTANCE_3"}:
            material["insomniac_detail_data_only_reason"] = "UNVERIFIED_GAME"
            return
        if not shader.use_detail_map:
            material["insomniac_detail_data_only_reason"] = (
                "DETAIL_FLAG_DISABLED"
            )
            return
        if shader.material_program_tuid is not None:
            material["insomniac_detail_data_only_reason"] = (
                "CUSTOM_MATERIAL_PROGRAM"
            )
            return
        if not shader.detail_uses_signed_remap:
            material["insomniac_detail_data_only_reason"] = (
                "UNSIGNED_OR_UNKNOWN_SAMPLER"
            )
            return
        if not self.surface_material_channels:
            material["insomniac_detail_data_only_reason"] = (
                "SURFACE_CHANNELS_DISABLED"
            )
            return
        if scale is None or not math.isfinite(scale) or scale < 0.0:
            material["insomniac_detail_data_only_reason"] = (
                "INVALID_UV_SCALE"
            )
            self._warn(
                f"Shader 0x{shader.tuid:016X} has an invalid detail-map "
                "UV scale"
            )
            return

        packed_id = shader.expensive_texture_id
        if packed_id is None or not shader.is_texture_slot_bound(2):
            material["insomniac_detail_data_only_reason"] = (
                "PACKED_MASK_UNAVAILABLE"
            )
            return
        packed_path = shader.texture_lookup_paths[2]
        try:
            packed_image = self.image(
                packed_id,
                role="packed",
                lookup_path=packed_path,
            )
        except InsomniacError as exc:
            material["insomniac_detail_data_only_reason"] = (
                "PACKED_MASK_UNAVAILABLE"
            )
            self._warn(
                f"Shader 0x{shader.tuid:016X} detail mask unavailable: "
                f"{exc}"
            )
            return

        nodes = material.node_tree.nodes
        links = material.node_tree.links
        suffix = f"{shader.tuid:016X}"

        coordinates = nodes.new("ShaderNodeTexCoord")
        coordinates.name = f"Detail_UV_{suffix}"
        coordinates.label = "Detail-map primary UV"
        coordinates.location = (-1100.0, -650.0)

        mapping = nodes.new("ShaderNodeMapping")
        mapping.name = f"Detail_Mapping_{suffix}"
        mapping.label = f"Authored detail tiling ({scale:g}x)"
        mapping.vector_type = "POINT"
        mapping.inputs["Scale"].default_value = (scale, scale, 1.0)
        mapping.location = (-900.0, -650.0)
        links.new(coordinates.outputs["UV"], mapping.inputs["Vector"])
        links.new(mapping.outputs["Vector"], node.inputs["Vector"])
        node.label = f"{_reader_game_label(self.reader)} signed detail data"
        node.extension = "REPEAT"

        channels = nodes.new("ShaderNodeSeparateColor")
        channels.name = f"Detail_Channels_{texture_id:08X}"
        channels.label = "R/G=normal B=diffuse A=gloss"
        channels.mode = "RGB"
        channels.location = (-350.0, -600.0)
        links.new(node.outputs["Color"], channels.inputs["Color"])

        def signed_channel(
            source: bpy.types.NodeSocket,
            channel: str,
        ) -> bpy.types.Node:
            quantized = nodes.new("ShaderNodeMath")
            quantized.name = (
                f"Detail_Quantized_{channel}_{texture_id:08X}"
            )
            quantized.label = f"Detail {channel} x 255"
            quantized.operation = "MULTIPLY"
            quantized.inputs[1].default_value = 255.0
            links.new(source, quantized.inputs[0])

            rounded = nodes.new("ShaderNodeMath")
            rounded.name = f"Detail_Rounded_{channel}_{texture_id:08X}"
            rounded.label = f"Rounded detail {channel}"
            rounded.operation = "ROUND"
            links.new(quantized.outputs["Value"], rounded.inputs[0])

            signed = nodes.new("ShaderNodeMath")
            signed.name = f"Detail_Signed_{channel}_{texture_id:08X}"
            signed.label = f"Biased signed detail {channel}"
            signed.operation = "MULTIPLY_ADD"
            signed.inputs[1].default_value = 1.0 / 127.0
            signed.inputs[2].default_value = -128.0 / 127.0
            links.new(rounded.outputs["Value"], signed.inputs[0])
            return signed

        signed = {
            "R": signed_channel(channels.outputs["Red"], "R"),
            "G": signed_channel(channels.outputs["Green"], "G"),
            "B": signed_channel(channels.outputs["Blue"], "B"),
            "A": signed_channel(node.outputs["Alpha"], "A"),
        }

        packed = nodes.get(f"Packed_{packed_id:08X}")
        if packed is None or packed.bl_idname != "ShaderNodeTexImage":
            packed = self._texture_node(
                material,
                packed_image,
                name=f"Detail_Mask_{packed_id:08X}",
                label="Packed alpha detail mask",
            )
            packed.location = (-600.0, -900.0)

        weight = nodes.new("ShaderNodeMath")
        weight.name = f"Detail_Weight_{texture_id:08X}"
        weight.label = "Packed alpha x unit runtime fade"
        weight.operation = "MULTIPLY"
        weight.inputs[1].default_value = 1.0
        links.new(packed.outputs["Alpha"], weight.inputs[0])

        weighted: dict[str, bpy.types.Node] = {}
        for channel, signed_node in signed.items():
            multiply = nodes.new("ShaderNodeMath")
            multiply.name = (
                f"Detail_Weighted_{channel}_{texture_id:08X}"
            )
            multiply.label = f"Masked signed detail {channel}"
            multiply.operation = "MULTIPLY"
            links.new(signed_node.outputs["Value"], multiply.inputs[0])
            links.new(weight.outputs["Value"], multiply.inputs[1])
            weighted[channel] = multiply

        base_color = principled.inputs["Base Color"]
        if base_color.is_linked:
            source_color = base_color.links[0].from_socket
            links.remove(base_color.links[0])
        else:
            source = nodes.new("ShaderNodeRGB")
            source.name = f"Detail_Base_Color_{suffix}"
            source.outputs["Color"].default_value = base_color.default_value
            source_color = source.outputs["Color"]

        diffuse_factor = nodes.new("ShaderNodeMath")
        diffuse_factor.name = f"Detail_Diffuse_Factor_{texture_id:08X}"
        diffuse_factor.label = "1 + masked signed detail B"
        diffuse_factor.operation = "ADD"
        diffuse_factor.inputs[1].default_value = 1.0
        links.new(
            weighted["B"].outputs["Value"],
            diffuse_factor.inputs[0],
        )

        diffuse = nodes.new("ShaderNodeMixRGB")
        diffuse.name = f"Detail_Diffuse_Multiply_{texture_id:08X}"
        diffuse.label = "Base color x detail B response"
        diffuse.blend_type = "MULTIPLY"
        diffuse.inputs[0].default_value = 1.0
        links.new(source_color, diffuse.inputs[1])
        links.new(diffuse_factor.outputs["Value"], diffuse.inputs[2])
        links.new(diffuse.outputs["Color"], base_color)

        normal_input = principled.inputs["Normal"]
        if normal_input.is_linked:
            normal = normal_input.links[0].from_node
            normal_color = normal.inputs.get("Color")
            if (
                normal.bl_idname == "ShaderNodeNormalMap"
                and normal_color is not None
                and normal_color.is_linked
            ):
                base_normal = normal_color.links[0].from_socket
                links.remove(normal_color.links[0])

                base_channels = nodes.new("ShaderNodeSeparateColor")
                base_channels.name = (
                    f"Detail_Base_Normal_{texture_id:08X}"
                )
                base_channels.label = "Encoded base tangent normal"
                base_channels.mode = "RGB"
                links.new(base_normal, base_channels.inputs["Color"])

                normal_z = nodes.new("ShaderNodeMath")
                normal_z.name = (
                    f"Detail_Base_Normal_Z_{texture_id:08X}"
                )
                normal_z.operation = "MULTIPLY_ADD"
                normal_z.inputs[1].default_value = 2.0
                normal_z.inputs[2].default_value = -1.0
                links.new(base_channels.outputs["Blue"], normal_z.inputs[0])

                normal_z_squared = nodes.new("ShaderNodeMath")
                normal_z_squared.name = (
                    f"Detail_Base_Normal_Z2_{texture_id:08X}"
                )
                normal_z_squared.operation = "MULTIPLY"
                links.new(
                    normal_z.outputs["Value"],
                    normal_z_squared.inputs[0],
                )
                links.new(
                    normal_z.outputs["Value"],
                    normal_z_squared.inputs[1],
                )

                combined_channels: dict[str, bpy.types.Node] = {}
                for channel, base_channel in (
                    ("R", "Red"),
                    ("G", "Green"),
                ):
                    scaled = nodes.new("ShaderNodeMath")
                    scaled.name = (
                        f"Detail_Normal_{channel}_Z2_{texture_id:08X}"
                    )
                    scaled.operation = "MULTIPLY"
                    links.new(
                        weighted[channel].outputs["Value"],
                        scaled.inputs[0],
                    )
                    links.new(
                        normal_z_squared.outputs["Value"],
                        scaled.inputs[1],
                    )

                    offset = nodes.new("ShaderNodeMath")
                    offset.name = (
                        f"Detail_Normal_{channel}_Offset_"
                        f"{texture_id:08X}"
                    )
                    offset.operation = "MULTIPLY"
                    offset.inputs[1].default_value = -0.5
                    links.new(scaled.outputs["Value"], offset.inputs[0])

                    combined = nodes.new("ShaderNodeMath")
                    combined.name = (
                        f"Detail_Normal_{channel}_{texture_id:08X}"
                    )
                    combined.operation = "ADD"
                    links.new(
                        base_channels.outputs[base_channel],
                        combined.inputs[0],
                    )
                    links.new(offset.outputs["Value"], combined.inputs[1])
                    combined_channels[channel] = combined

                combine = nodes.new("ShaderNodeCombineColor")
                combine.name = f"Detail_Normal_RGB_{texture_id:08X}"
                combine.label = "Detail-composed tangent normal"
                combine.mode = "RGB"
                links.new(
                    combined_channels["R"].outputs["Value"],
                    combine.inputs["Red"],
                )
                links.new(
                    combined_channels["G"].outputs["Value"],
                    combine.inputs["Green"],
                )
                links.new(
                    base_channels.outputs["Blue"],
                    combine.inputs["Blue"],
                )
                links.new(combine.outputs["Color"], normal_color)

        roughness_input = principled.inputs["Roughness"]
        if roughness_input.is_linked:
            invert = roughness_input.links[0].from_node
            if (
                invert.bl_idname == "ShaderNodeMath"
                and invert.operation == "SUBTRACT"
                and invert.inputs[1].is_linked
            ):
                gloss = invert.inputs[1].links[0].from_socket
                links.remove(invert.inputs[1].links[0])

                gloss_factor = nodes.new("ShaderNodeMath")
                gloss_factor.name = (
                    f"Detail_Gloss_Factor_{texture_id:08X}"
                )
                gloss_factor.label = "1 + masked signed detail A"
                gloss_factor.operation = "ADD"
                gloss_factor.inputs[1].default_value = 1.0
                links.new(
                    weighted["A"].outputs["Value"],
                    gloss_factor.inputs[0],
                )

                gloss_multiply = nodes.new("ShaderNodeMath")
                gloss_multiply.name = (
                    f"Detail_Gloss_Multiply_{texture_id:08X}"
                )
                gloss_multiply.label = "Packed gloss x detail A response"
                gloss_multiply.operation = "MULTIPLY"
                links.new(gloss, gloss_multiply.inputs[0])
                links.new(
                    gloss_factor.outputs["Value"],
                    gloss_multiply.inputs[1],
                )
                links.new(
                    gloss_multiply.outputs["Value"],
                    invert.inputs[1],
                )

        material["insomniac_detail_data_only"] = False
        material["insomniac_detail_composed"] = True
        material["insomniac_detail_signed_remap"] = (
            "(round(channel*255)-128)/127"
        )
        material["insomniac_detail_channels"] = (
            "RG=TANGENT_NORMAL,B=DIFFUSE,A=GLOSS"
        )
        material["insomniac_detail_mask"] = "PACKED_ALPHA"
        material["insomniac_detail_runtime_fade"] = 1.0

    def _add_packed(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
        *,
        diffuse_color: bpy.types.NodeSocket | None = None,
    ) -> None:
        texture_id = shader.expensive_texture_id
        if shader.specular_texture_semantics in {"GLOSS", "SPECULAR"}:
            material["insomniac_emissive_mask"] = False
            material["insomniac_emissive"] = False
            if (
                texture_id is not None
                and shader.is_texture_slot_bound(2)
                and self.surface_material_channels
            ):
                add_surface_map = (
                    self._add_gloss
                    if shader.specular_texture_semantics == "GLOSS"
                    else self._add_specular
                )
                add_surface_map(
                    material,
                    principled,
                    shader,
                    texture_id,
                )
            return
        if texture_id is None or not shader.is_texture_slot_bound(2):
            material["insomniac_emissive_mask"] = False
            material["insomniac_emissive"] = False
            return
        material["insomniac_packed_texture_id"] = f"0x{texture_id:08X}"
        material["insomniac_emissive_channel"] = "B"
        lookup_path = shader.texture_lookup_paths[2]
        try:
            key = self._texture_key(
                texture_id,
                "packed",
                lookup_path,
            )
            emissive_mask = self._emissive_masks.get(key)
            if emissive_mask is None:
                texture = self.reader.read_texture(
                    texture_id,
                    lookup_path=lookup_path,
                )
                emissive_mask = has_emissive_mask(texture)
                self._emissive_masks[key] = emissive_mask
        except InsomniacError as exc:
            self._warn(
                f"Shader 0x{shader.tuid:016X} emission unavailable: {exc}"
            )
            return
        disabled_control_mask = int(
            getattr(
                self.reader,
                "material_emission_disabled_control_mask",
                0,
            )
        )
        control_enabled = (
            shader.material_word is None
            or not (
                (shader.material_unknown_1 or 0)
                & disabled_control_mask
            )
        )
        emissive = emissive_mask and control_enabled
        material["insomniac_emissive_mask"] = emissive_mask
        material["insomniac_emissive_control_enabled"] = control_enabled
        material["insomniac_emissive"] = emissive
        use_surface_channels = self.surface_material_channels and (
            shader.use_glossiness or shader.use_specular
        )
        if not emissive and not use_surface_channels:
            return

        image = self.image(
            texture_id,
            role="packed",
            lookup_path=lookup_path,
        )
        texture_node = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture_node.name = f"Packed_{texture_id:08X}"
        texture_node.label = (
            f"{_reader_game_label(self.reader)} packed material map"
        )
        texture_node.image = image
        separate = material.node_tree.nodes.new("ShaderNodeSeparateColor")
        separate.name = f"Packed_Channels_{texture_id:08X}"
        separate.label = "R=gloss G=specular B=emission"
        separate.mode = "RGB"
        material.node_tree.links.new(
            texture_node.outputs["Color"],
            separate.inputs["Color"],
        )
        if self.surface_material_channels and shader.use_glossiness:
            roughness = material.node_tree.nodes.new("ShaderNodeMath")
            roughness.name = f"Roughness_{texture_id:08X}"
            roughness.label = (
                f"{_reader_game_label(self.reader)} inverted red gloss"
            )
            roughness.operation = "SUBTRACT"
            roughness.use_clamp = True
            roughness.inputs[0].default_value = 1.0
            material.node_tree.links.new(
                separate.outputs["Red"],
                roughness.inputs[1],
            )
            material.node_tree.links.new(
                roughness.outputs["Value"],
                principled.inputs["Roughness"],
            )
        if self.surface_material_channels and shader.use_specular:
            material.node_tree.links.new(
                separate.outputs["Green"],
                principled.inputs["Specular IOR Level"],
            )
        if emissive:
            emission_color = separate.outputs[EMISSIVE_CHANNEL_NAME]
            if bool(
                getattr(
                    self.reader,
                    "material_emission_uses_albedo",
                    False,
                )
            ):
                emission_color = self._add_albedo_colored_emission(
                    material,
                    shader,
                    diffuse_color,
                    emission_color,
                )
                material["insomniac_emissive_color_source"] = (
                    "ALBEDO_X_BASE_COLOR_FACTOR_X_PACKED_BLUE"
                )
            else:
                material["insomniac_emissive_color_source"] = "PACKED_BLUE"
            material.node_tree.links.new(
                emission_color,
                principled.inputs["Emission Color"],
            )
            principled.inputs["Emission Strength"].default_value = 1.0
            material["insomniac_emissive_strength"] = 1.0

    def _add_gloss(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
        texture_id: int,
    ) -> None:
        lookup_path = shader.texture_lookup_paths[2]
        try:
            image = self.image(
                texture_id,
                role="gloss",
                lookup_path=lookup_path,
            )
        except InsomniacError as exc:
            self._warn(
                f"Shader 0x{shader.tuid:016X} gloss map unavailable: {exc}"
            )
            return
        texture_node = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture_node.name = f"Gloss_{texture_id:08X}"
        texture_node.label = f"{_reader_game_label(self.reader)} gloss"
        texture_node.image = image
        separate = material.node_tree.nodes.new("ShaderNodeSeparateColor")
        separate.name = f"Gloss_Channel_{texture_id:08X}"
        separate.label = "R=gloss"
        separate.mode = "RGB"
        roughness = material.node_tree.nodes.new("ShaderNodeMath")
        roughness.name = f"Roughness_{texture_id:08X}"
        roughness.label = (
            f"{_reader_game_label(self.reader)} inverted red gloss"
        )
        roughness.operation = "SUBTRACT"
        roughness.use_clamp = True
        roughness.inputs[0].default_value = 1.0
        material.node_tree.links.new(
            texture_node.outputs["Color"],
            separate.inputs["Color"],
        )
        material.node_tree.links.new(
            separate.outputs["Red"],
            roughness.inputs[1],
        )
        material.node_tree.links.new(
            roughness.outputs["Value"],
            principled.inputs["Roughness"],
        )

    def _add_specular(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
        texture_id: int,
    ) -> None:
        lookup_path = shader.texture_lookup_paths[2]
        try:
            image = self.image(
                texture_id,
                role="specular",
                lookup_path=lookup_path,
            )
        except InsomniacError as exc:
            self._warn(
                f"Shader 0x{shader.tuid:016X} specular map unavailable: "
                f"{exc}"
            )
            return
        texture_node = self._texture_node(
            material,
            image,
            name=f"Specular_{texture_id:08X}",
            label=f"{_reader_game_label(self.reader)} specular",
        )
        material.node_tree.links.new(
            texture_node.outputs["Color"],
            principled.inputs["Specular IOR Level"],
        )
        material["insomniac_specular_map_source"] = "DEDICATED_COLOR"

    def _add_dedicated_emission(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> None:
        texture_id = shader.emissive_texture_id
        color_source = "AUTHORED_COLOR"
        if texture_id is None:
            if not shader.emissive_enabled:
                return
            if shader.use_emissive_texture is True:
                self._warn(
                    f"Shader 0x{shader.tuid:016X} emissive map unavailable: "
                    "texture is enabled but no map was resolved"
                )
                return
            principled.inputs["Emission Color"].default_value = (
                *shader.emissive_color,
                1.0,
            )
        else:
            try:
                image = self.image(
                    texture_id,
                    role="color",
                    lookup_path=shader.emissive_texture_lookup_path,
                )
            except InsomniacError as exc:
                self._warn(
                    f"Shader 0x{shader.tuid:016X} emissive map unavailable: "
                    f"{exc}"
                )
                return
            texture_node = material.node_tree.nodes.new(
                "ShaderNodeTexImage"
            )
            texture_node.name = f"Emissive_{texture_id:08X}"
            texture_node.label = (
                f"{_reader_game_label(self.reader)} emissive color"
            )
            texture_node.image = image
            emission_color = texture_node.outputs["Color"]
            if shader.emissive_color != (1.0, 1.0, 1.0):
                tint = material.node_tree.nodes.new(
                    "ShaderNodeVectorMath"
                )
                tint.name = f"Emissive_Tint_{shader.tuid:016X}"
                tint.label = (
                    f"{_reader_game_label(self.reader)} emissive multiplier"
                )
                tint.operation = "MULTIPLY"
                tint.inputs[1].default_value = shader.emissive_color
                material.node_tree.links.new(
                    emission_color,
                    tint.inputs[0],
                )
                emission_color = tint.outputs["Vector"]
            material.node_tree.links.new(
                emission_color,
                principled.inputs["Emission Color"],
            )
            color_source = "DEDICATED_TEXTURE_X_COLOR"
        strength = (
            shader.emissive_strength
            if math.isfinite(shader.emissive_strength)
            and shader.emissive_strength >= 0.0
            else 1.0
        )
        principled.inputs["Emission Strength"].default_value = strength
        material["insomniac_emissive_mask"] = False
        material["insomniac_emissive"] = strength > 0.0
        material["insomniac_emissive_color_source"] = color_source
        material["insomniac_emissive_color"] = list(
            shader.emissive_color
        )
        material["insomniac_emissive_strength"] = strength

    def _add_dedicated_alpha(
        self,
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> None:
        texture_id = shader.alpha_texture_id
        if texture_id is None or shader.alpha_mode == "OPAQUE":
            return
        try:
            image = self.image(
                texture_id,
                role="alpha",
                lookup_path=shader.alpha_texture_lookup_path,
            )
        except InsomniacError as exc:
            self._warn(
                f"Shader 0x{shader.tuid:016X} alpha map unavailable: {exc}"
            )
            return
        texture_node = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture_node.name = f"Alpha_{texture_id:08X}"
        texture_node.label = f"{_reader_game_label(self.reader)} alpha map"
        texture_node.image = image
        separate = material.node_tree.nodes.new("ShaderNodeSeparateColor")
        separate.name = f"Alpha_Channel_{texture_id:08X}"
        separate.label = "R=coverage"
        separate.mode = "RGB"
        material.node_tree.links.new(
            texture_node.outputs["Color"],
            separate.inputs["Color"],
        )
        coverage = separate.outputs["Red"]
        if shader.alpha_mode == "MASK":
            clip = material.node_tree.nodes.new("ShaderNodeMath")
            clip.name = f"Alpha_Map_Clip_{shader.tuid:016X}"
            clip.label = f"{_reader_game_label(self.reader)} alpha mask"
            clip.operation = "GREATER_THAN"
            clip.inputs[1].default_value = 0.5
            material.node_tree.links.new(coverage, clip.inputs[0])
            coverage = clip.outputs["Value"]
            material.alpha_threshold = 0.5
        material.node_tree.links.new(
            coverage,
            principled.inputs["Alpha"],
        )
        material.surface_render_method = "DITHERED"
        material["insomniac_alpha_source"] = "DEDICATED_RED"

    @staticmethod
    def _apply_specular_power(
        material: bpy.types.Material,
        principled: bpy.types.Node,
        shader: ShaderInfo,
    ) -> None:
        power = shader.specular_power
        roughness_input = principled.inputs["Roughness"]
        if (
            power is None
            or not math.isfinite(power)
            or power < 0.0
            or roughness_input.is_linked
        ):
            return
        roughness = min(1.0, math.sqrt(2.0 / (power + 2.0)))
        roughness_input.default_value = roughness
        material["insomniac_roughness_from_specular_power"] = roughness

    def _add_albedo_colored_emission(
        self,
        material: bpy.types.Material,
        shader: ShaderInfo,
        diffuse_color: bpy.types.NodeSocket | None,
        emissive_mask: bpy.types.NodeSocket,
    ) -> bpy.types.NodeSocket:
        factor = self._base_color_factor(shader)
        color = diffuse_color
        if color is not None and factor[:3] != (1.0, 1.0, 1.0):
            tint = material.node_tree.nodes.new("ShaderNodeVectorMath")
            tint.name = f"Emission_Tint_{shader.tuid:016X}"
            tint.label = (
                f"{_reader_game_label(self.reader)} emission color "
                "multiplier"
            )
            tint.operation = "MULTIPLY"
            tint.inputs[1].default_value = factor[:3]
            material.node_tree.links.new(color, tint.inputs[0])
            color = tint.outputs["Vector"]

        combine = material.node_tree.nodes.new("ShaderNodeVectorMath")
        combine.name = f"Emission_Color_{shader.tuid:016X}"
        combine.label = (
            f"{_reader_game_label(self.reader)} albedo-colored emission"
        )
        combine.operation = "MULTIPLY"
        if color is None:
            combine.inputs[0].default_value = factor[:3]
        else:
            material.node_tree.links.new(color, combine.inputs[0])
        material.node_tree.links.new(emissive_mask, combine.inputs[1])
        return combine.outputs["Vector"]

    @staticmethod
    def _texture_node(
        material: bpy.types.Material,
        image: bpy.types.Image,
        *,
        name: str,
        label: str,
    ) -> bpy.types.Node:
        node = material.node_tree.nodes.new("ShaderNodeTexImage")
        node.name = name
        node.label = label
        node.image = image
        return node

    @staticmethod
    def _texture_key(
        texture_id: int,
        role: str,
        lookup_path: str | None,
    ) -> tuple[int, str, str]:
        return (
            texture_id,
            role,
            _normalized_texture_lookup_path(lookup_path),
        )

    def _warn(self, message: str) -> None:
        LOGGER.warning(message)
        self.warnings.append(message)

    def release_decoded_textures(self) -> None:
        clear_texture_cache = getattr(
            self.reader,
            "clear_texture_cache",
            None,
        )
        if callable(clear_texture_cache):
            clear_texture_cache()

    def image(
        self,
        texture_id: int,
        *,
        role: str = "color",
        lookup_path: str | None = None,
    ) -> bpy.types.Image:
        key = self._texture_key(texture_id, role, lookup_path)
        cached = self.images.get(key)
        if cached is not None:
            return cached
        suffixes = {
            "color": "",
            "normal": "_Normal",
            "packed": "_Packed",
        }
        suffix = suffixes.get(role, f"_{role.title()}")
        scope = _reader_asset_scope(self.reader)
        base_name = "_".join(
            part
            for part in (
                _reader_asset_prefix(self.reader),
                scope,
                "Texture",
                f"{texture_id:08X}",
            )
            if part
        )
        name = f"{base_name}{suffix}"
        image = self._compatible_image(name, key, scope)
        if image is None and bpy.data.images.get(name) is not None:
            discriminator = f"{scope}|{key[2]}|{texture_id:016X}|{role}"
            digest = zlib.crc32(discriminator.encode("utf-8"))
            name = f"{name}_{digest:08X}"
            image = self._compatible_image(name, key, scope)
        if image is not None:
            self._apply_colorspace(image, role)
            self.images[key] = image
            return image

        texture = self.reader.read_texture(
            texture_id,
            lookup_path=lookup_path,
        )
        if image is None:
            image = bpy.data.images.new(
                name,
                width=texture.info.width,
                height=texture.info.height,
                alpha=True,
                float_buffer=False,
                is_data=role != "color",
            )
            self._apply_colorspace(image, role)
            rgba = (
                reconstruct_normal_map(texture)
                if role == "normal"
                else texture.rgba
            )
            pixels = np.multiply(
                np.flipud(rgba),
                np.float32(1.0 / 255.0),
                dtype=np.float32,
            ).ravel()
            image.pixels.foreach_set(pixels)
            image.pack()
            image.update()
        image["insomniac_texture_tuid"] = f"0x{texture.info.tuid:016X}"
        image["insomniac_requested_texture_id"] = f"0x{texture_id:08X}"
        image["insomniac_resolved_texture_id"] = (
            f"0x{texture.info.id:08X}"
        )
        image["insomniac_lookup_path_fallback"] = (
            texture.info.id != texture_id
        )
        image["insomniac_texture_format"] = (
            f"0x{texture.info.format_code:02X}"
        )
        image["insomniac_texture_role"] = role
        image["insomniac_texture_lookup_path"] = lookup_path or ""
        image["insomniac_texture_lookup_key"] = key[2]
        image["insomniac_asset_scope"] = scope
        image[_IMAGE_HAS_ALPHA_KEY] = bool(
            np.min(texture.rgba[..., 3]) < 255
        )
        self.images[key] = image
        return image

    def terrain_lightmap_image(
        self,
        zone_tuid: int,
        lightmap_index: int,
        texture: DecodedTexture,
    ) -> bpy.types.Image:
        return self._terrain_lighting_image(
            zone_tuid,
            lightmap_index,
            texture,
            role="lightmap",
            name_component="Lightmap",
            is_data=False,
        )

    def terrain_directional_lightmap_image(
        self,
        zone_tuid: int,
        lightmap_index: int,
        texture: DecodedTexture,
    ) -> bpy.types.Image:
        return self._terrain_lighting_image(
            zone_tuid,
            lightmap_index,
            texture,
            role="directional_lightmap",
            name_component="Directional_Lightmap",
            is_data=True,
        )

    def _terrain_lighting_image(
        self,
        zone_tuid: int,
        lightmap_index: int,
        texture: DecodedTexture,
        *,
        role: str,
        name_component: str,
        is_data: bool,
    ) -> bpy.types.Image:
        lookup_key = f"zone:{zone_tuid:016X}"
        key = (lightmap_index, role, lookup_key)
        cached = self.images.get(key)
        if cached is not None:
            return cached
        scope = _reader_asset_scope(self.reader)
        name = "_".join(
            part
            for part in (
                _reader_asset_prefix(self.reader),
                scope,
                "Zone",
                f"{zone_tuid:016X}",
                name_component,
                f"{lightmap_index:04X}",
            )
            if part
        )
        image = self._compatible_image(name, key, scope)
        if image is None and bpy.data.images.get(name) is not None:
            digest = zlib.crc32(lookup_key.encode("utf-8"))
            name = f"{name}_{digest:08X}"
            image = self._compatible_image(name, key, scope)
        if image is None:
            image = bpy.data.images.new(
                name,
                width=texture.info.width,
                height=texture.info.height,
                alpha=True,
                float_buffer=False,
                is_data=is_data,
            )
            pixels = np.multiply(
                np.flipud(texture.rgba),
                np.float32(1.0 / 255.0),
                dtype=np.float32,
            ).ravel()
            image.pixels.foreach_set(pixels)
            image.pack()
            image.update()
        self._apply_colorspace(image, role)
        image["insomniac_texture_tuid"] = f"0x{texture.info.tuid:016X}"
        image["insomniac_requested_texture_id"] = (
            f"0x{lightmap_index:08X}"
        )
        image["insomniac_resolved_texture_id"] = (
            f"0x{texture.info.id:08X}"
        )
        image["insomniac_lookup_path_fallback"] = False
        image["insomniac_texture_format"] = (
            f"0x{texture.info.format_code:02X}"
        )
        image["insomniac_texture_role"] = role
        image["insomniac_texture_lookup_path"] = ""
        image["insomniac_texture_lookup_key"] = lookup_key
        image["insomniac_asset_scope"] = scope
        image["insomniac_zone_tuid"] = f"0x{zone_tuid:016X}"
        image["insomniac_lightmap_index"] = lightmap_index
        image[_IMAGE_HAS_ALPHA_KEY] = bool(
            np.min(texture.rgba[..., 3]) < 255
        )
        self.images[key] = image
        return image

    @staticmethod
    def _compatible_image(
        name: str,
        key: tuple[int, str, str],
        scope: str,
    ) -> bpy.types.Image | None:
        requested_id = f"0x{key[0]:08X}"
        direct = bpy.data.images.get(name)
        if direct is None:
            return None
        candidates = (direct,) + tuple(
            image
            for image in bpy.data.images
            if image.name.startswith(f"{name}.")
        )
        for image in candidates:
            if (
                _IMAGE_HAS_ALPHA_KEY in image
                and image.get("insomniac_requested_texture_id")
                == requested_id
                and image.get("insomniac_texture_role") == key[1]
                and image.get("insomniac_texture_lookup_key", "") == key[2]
                and image.get("insomniac_asset_scope", "") == scope
            ):
                return image
        return None

    @staticmethod
    def _apply_colorspace(image: bpy.types.Image, role: str) -> None:
        if image.alpha_mode != "CHANNEL_PACKED":
            image.alpha_mode = "CHANNEL_PACKED"
        colorspace = (
            "sRGB" if role in {"color", "lightmap"} else "Non-Color"
        )
        if image.colorspace_settings.name != colorspace:
            image.colorspace_settings.name = colorspace


def _collect_reader_warnings(reader: object, warnings: list[str]) -> None:
    """Move the reader's pending warnings to the import that caused them."""

    consume_warnings = getattr(reader, "consume_import_warnings", None)
    if callable(consume_warnings):
        for warning in consume_warnings():
            if warning not in warnings:
                warnings.append(warning)


def import_materials(
    reader: Resistance2Reader,
    shader_tuids: Iterable[int],
    *,
    cycles_materials: bool = False,
) -> MaterialImportResult:
    warnings: list[str] = []
    factory = _MaterialFactory(
        reader,
        True,
        warnings,
        cycles_materials=cycles_materials,
    )
    materials = tuple(
        factory.material(shader_tuid)
        for shader_tuid in dict.fromkeys(shader_tuids)
    )
    for material in materials:
        material.use_fake_user = True
    factory.release_decoded_textures()
    _collect_reader_warnings(reader, warnings)
    return MaterialImportResult(
        materials=materials,
        images=tuple(dict.fromkeys(factory.images.values())),
        warnings=warnings,
    )


def _source_default_moby_meshes(
    asset: MobyAsset,
    *,
    include_customizations: bool,
) -> list[MeshGeometry]:
    customization_segments = frozenset(asset.customization_segments)
    default_draw_mask = asset.default_draw_mask
    return [
        mesh
        for mesh in asset.meshes
        if (
            not mesh.is_damage_permutation
            and mesh.lod_level == 0
            and (
                mesh.segment_index not in customization_segments
                or (
                    include_customizations
                    and default_draw_mask is not None
                    and mesh.segment_index < 64
                    and bool(default_draw_mask & (1 << mesh.segment_index))
                )
            )
        )
    ]


def import_moby(
    context: bpy.types.Context,
    reader: Resistance2Reader,
    tuid: int,
    options: AssetImportOptions,
    *,
    source_path: str,
) -> ImportResult:
    asset = reader.read_moby(tuid)
    collection = _new_collection(context, _safe_name(asset.name))
    root = _create_root(
        collection,
        _safe_name(asset.name),
        options.convert_axes,
        source_path,
        reader,
    )
    warnings: list[str] = []
    materials = _MaterialFactory(
        reader,
        options.materials,
        warnings,
        cycles_materials=options.cycles_materials,
    )
    blender_materials = [
        materials.material(shader_tuid) for shader_tuid in asset.shader_tuids
    ]
    # All materials are built; see _MaterialFactory.release_decoded_textures.
    materials.release_decoded_textures()
    customization_segments = frozenset(asset.customization_segments)
    base_meshes = _source_default_moby_meshes(
        asset,
        include_customizations=False,
    )
    combined = _build_mesh(
        f"{_safe_name(asset.name)}_Mesh",
        base_meshes,
        blender_materials,
    )
    mesh_object = bpy.data.objects.new(_safe_name(asset.name), combined.mesh)
    collection.objects.link(mesh_object)
    mesh_object["insomniac_asset_tuid"] = f"0x{asset.tuid:016X}"
    mesh_object["insomniac_asset_kind"] = "MOBY"

    armature = None
    if asset.skeleton is not None:
        armature = _create_armature(
            context,
            f"{_safe_name(asset.name)}_Rig",
            asset.skeleton,
            collection,
        )
        armature.parent = root
    _bind_moby_mesh(
        mesh_object,
        combined,
        root,
        armature,
        asset.skeleton,
        _reader_game_label(reader),
    )

    optional_object_count = 0
    customization_meshes = [
        mesh
        for mesh in asset.meshes
        if (
            mesh.segment_index in customization_segments
            and mesh.lod_level == 0
        )
    ]
    if customization_meshes:
        customization_collection = _child_collection(
            collection,
            "Customizations",
        )
        customization_collection["insomniac_geometry_kind"] = (
            "CUSTOMIZATIONS"
        )
        if asset.default_draw_mask is not None:
            customization_collection["insomniac_default_draw_mask"] = (
                f"0x{asset.default_draw_mask:016X}"
            )
        for bangle_index, segment_index in enumerate(
            sorted({mesh.segment_index for mesh in customization_meshes})
        ):
            segment_meshes = [
                mesh
                for mesh in customization_meshes
                if mesh.segment_index == segment_index
            ]
            segment_collection = _child_collection(
                customization_collection,
                f"Bangle {segment_index:02d}",
            )
            segment_collection["insomniac_geometry_kind"] = "CUSTOMIZATION"
            segment_collection["insomniac_bangle_index"] = bangle_index
            segment_collection["insomniac_segment_index"] = segment_index
            source_default_visible = (
                asset.default_draw_mask is not None
                and segment_index < 64
                and bool(asset.default_draw_mask & (1 << segment_index))
            )
            segment_collection["insomniac_source_default_visible"] = (
                source_default_visible
            )
            source_default_enabled = (
                options.source_default_parts and source_default_visible
            )
            segment_collection.hide_viewport = not source_default_enabled
            segment_collection.hide_render = not source_default_enabled

            object_name = (
                f"{_safe_name(asset.name)}_Bangle_{segment_index:02d}"
            )
            customization_combined = _build_mesh(
                object_name,
                segment_meshes,
                blender_materials,
            )
            customization_object = bpy.data.objects.new(
                object_name,
                customization_combined.mesh,
            )
            segment_collection.objects.link(customization_object)
            customization_object["insomniac_asset_tuid"] = (
                f"0x{asset.tuid:016X}"
            )
            customization_object["insomniac_asset_kind"] = "MOBY"
            customization_object["insomniac_customization"] = True
            customization_object["insomniac_bangle_index"] = bangle_index
            customization_object["insomniac_segment_index"] = segment_index
            customization_object["insomniac_source_default_visible"] = (
                source_default_visible
            )
            _bind_moby_mesh(
                customization_object,
                customization_combined,
                root,
                armature,
                asset.skeleton,
                _reader_game_label(reader),
            )
            optional_object_count += 1

    damage_meshes = [
        mesh
        for mesh in asset.meshes
        if (
            mesh.is_damage_permutation
            and mesh.segment_index not in customization_segments
            and mesh.lod_level == 0
        )
    ]
    if options.damage_permutations and damage_meshes:
        damage_collection = _child_collection(
            collection,
            "Damage Permutations",
        )
        damage_collection["insomniac_geometry_kind"] = (
            "DAMAGE_PERMUTATIONS"
        )
        for segment_index in sorted(
            {mesh.segment_index for mesh in damage_meshes}
        ):
            segment_meshes = [
                mesh
                for mesh in damage_meshes
                if mesh.segment_index == segment_index
            ]
            object_name = (
                f"{_safe_name(asset.name)}_Damage_{segment_index:02d}"
            )
            damage_combined = _build_mesh(
                object_name,
                segment_meshes,
                blender_materials,
            )
            damage_object = bpy.data.objects.new(
                object_name,
                damage_combined.mesh,
            )
            damage_collection.objects.link(damage_object)
            damage_object["insomniac_asset_tuid"] = (
                f"0x{asset.tuid:016X}"
            )
            damage_object["insomniac_asset_kind"] = "MOBY"
            damage_object["insomniac_damage_permutation"] = True
            damage_object["insomniac_segment_index"] = segment_index
            _bind_moby_mesh(
                damage_object,
                damage_combined,
                root,
                armature,
                asset.skeleton,
                _reader_game_label(reader),
            )
            optional_object_count += 1

    lower_lod_meshes = [
        mesh
        for mesh in asset.meshes
        if mesh.lod_level > 0
        and mesh.segment_index not in customization_segments
        and (
            not mesh.is_damage_permutation
            or options.damage_permutations
        )
    ]
    if options.lower_lods and lower_lod_meshes:
        lod_collection = _child_collection(
            collection,
            "Lower LODs",
        )
        lod_collection["insomniac_geometry_kind"] = "LOWER_LODS"
        for lod_level in sorted(
            {mesh.lod_level for mesh in lower_lod_meshes}
        ):
            lod_meshes = [
                mesh
                for mesh in lower_lod_meshes
                if mesh.lod_level == lod_level
            ]
            object_name = (
                f"{_safe_name(asset.name)}_LOD_{lod_level:02d}"
            )
            lod_combined = _build_mesh(
                object_name,
                lod_meshes,
                blender_materials,
            )
            lod_object = bpy.data.objects.new(
                object_name,
                lod_combined.mesh,
            )
            lod_collection.objects.link(lod_object)
            lod_object["insomniac_asset_tuid"] = (
                f"0x{asset.tuid:016X}"
            )
            lod_object["insomniac_asset_kind"] = "MOBY"
            lod_object["insomniac_lod_level"] = lod_level
            _bind_moby_mesh(
                lod_object,
                lod_combined,
                root,
                armature,
                asset.skeleton,
                _reader_game_label(reader),
            )
            optional_object_count += 1

    if options.collision_geometry and (
        asset.collision_primitives or asset.collision_meshes
    ):
        collision_collection = _child_collection(
            collection,
            "Collision Geometry",
        )
        collision_collection["insomniac_geometry_kind"] = "COLLISION"
        optional_object_count += _import_collision_geometry(
            asset,
            collision_collection,
            root,
            armature,
            asset.skeleton,
            warnings,
            _reader_game_label(reader),
        )

    created_actions: list[bpy.types.Action] = []
    if (
        options.animations
        and armature is not None
        and asset.animset_hash is not None
    ):
        try:
            clips = reader.read_animations(asset)
        except InsomniacError as exc:
            # The model, rig, and materials are complete without the clips.
            message = f"{asset.name}: animations were skipped: {exc}"
            LOGGER.warning(message)
            warnings.append(message)
            clips = []
        if options.animation_clip_limit:
            clips = clips[: options.animation_clip_limit]
        _create_actions(
            context,
            armature,
            asset.skeleton,
            clips,
            created_actions=created_actions,
        )
        for clip_index, (action, clip) in enumerate(
            zip(created_actions, clips, strict=True)
        ):
            _tag_action(
                action,
                reader,
                asset,
                clip,
                clip_index,
            )
    _collect_reader_warnings(reader, warnings)
    return ImportResult(
        root=root,
        objects=(3 if armature else 2) + optional_object_count,
        meshes=1 + optional_object_count,
        materials=materials.material_count,
        images=len(materials.images),
        actions=len(created_actions),
        warnings=warnings,
    )


def import_moby_animation(
    context: bpy.types.Context,
    reader: Resistance2Reader,
    tuid: int,
    clip_index: int,
    options: AssetImportOptions,
    *,
    source_path: str,
) -> ImportResult:
    asset = reader.read_moby(tuid)
    if asset.skeleton is None or asset.animset_hash is None:
        raise InsomniacError(f"{asset.name} has no importable animations")
    clips = reader.read_animations(asset)
    if not 0 <= clip_index < len(clips):
        raise InsomniacError(
            f"{asset.name} animation index {clip_index} is unavailable"
        )
    clip = clips[clip_index]
    name = _safe_name(f"{asset.name}_{clip.name}")
    collection = _new_collection(context, name)
    root = _create_root(
        collection,
        name,
        options.convert_axes,
        source_path,
        reader,
    )
    root["insomniac_asset_kind"] = "ANIMATION"
    root["insomniac_source_moby_tuid"] = f"0x{asset.tuid:016X}"
    root["insomniac_animation_index"] = clip_index
    root["insomniac_animation_name"] = clip.name
    armature = _create_armature(
        context,
        f"{_safe_name(asset.name)}_Rig",
        asset.skeleton,
        collection,
    )
    armature.parent = root
    created_actions: list[bpy.types.Action] = []
    _create_actions(
        context,
        armature,
        asset.skeleton,
        [clip],
        created_actions=created_actions,
    )
    _tag_action(
        created_actions[0],
        reader,
        asset,
        clip,
        clip_index,
    )
    warnings: list[str] = []
    _collect_reader_warnings(reader, warnings)
    return ImportResult(
        root=root,
        objects=2,
        actions=1,
        warnings=warnings,
    )


def _bind_moby_mesh(
    mesh_object: bpy.types.Object,
    combined: _CombinedMesh,
    root: bpy.types.Object,
    armature: bpy.types.Object | None,
    skeleton: Skeleton | None,
    game_label: str,
) -> None:
    if armature is None or skeleton is None:
        mesh_object.parent = root
        return
    mesh_object.parent = armature
    modifier = mesh_object.modifiers.new(
        name=f"{game_label} Armature",
        type="ARMATURE",
    )
    modifier.object = armature
    _assign_skin(
        mesh_object,
        skeleton,
        combined.bone_indices,
        combined.bone_weights,
    )


def _import_collision_geometry(
    asset: MobyAsset,
    collection: bpy.types.Collection,
    root: bpy.types.Object,
    armature: bpy.types.Object | None,
    skeleton: Skeleton | None,
    warnings: list[str],
    game_label: str,
) -> int:
    object_count = 0
    kind_names = {4: "Box", 5: "Sphere", 6: "Capsule"}
    for index, primitive in enumerate(asset.collision_primitives):
        kind_name = kind_names.get(primitive.kind)
        if kind_name is None:
            warning = (
                f"Skipped unsupported collision primitive kind "
                f"{primitive.kind} at index {index}"
            )
            LOGGER.warning(warning)
            warnings.append(warning)
            continue
        name = f"Collision_{kind_name}_{index:03d}"
        mesh = _collision_primitive_mesh(name, primitive)
        collision_object = _new_collision_object(
            name,
            mesh,
            collection,
        )
        collision_object["insomniac_collision_kind"] = (
            kind_name.upper()
        )
        if primitive.bone_index is not None:
            collision_object["insomniac_bone_index"] = (
                primitive.bone_index
            )
        _bind_collision_object(
            collision_object,
            root,
            armature,
            skeleton,
            primitive.bone_index,
            game_label,
        )
        object_count += 1

    for index, collision in enumerate(asset.collision_meshes):
        name = f"Collision_Mesh_{index:03d}"
        mesh = _collision_triangle_mesh(name, collision)
        collision_object = _new_collision_object(
            name,
            mesh,
            collection,
        )
        collision_object["insomniac_collision_kind"] = "TRIANGLE_MESH"
        collision_object.parent = root
        object_count += 1
    return object_count


def _new_collision_object(
    name: str,
    mesh: bpy.types.Mesh,
    collection: bpy.types.Collection,
) -> bpy.types.Object:
    collision_object = bpy.data.objects.new(name, mesh)
    collection.objects.link(collision_object)
    collision_object["insomniac_collision_geometry"] = True
    collision_object.display_type = "SOLID"
    collision_object.show_wire = True
    collision_object.show_all_edges = True
    collision_object.show_in_front = True
    collision_object.hide_render = True
    collision_object.color = (1.0, 0.18, 0.02, 1.0)
    return collision_object


def _bind_collision_object(
    collision_object: bpy.types.Object,
    root: bpy.types.Object,
    armature: bpy.types.Object | None,
    skeleton: Skeleton | None,
    bone_index: int | None,
    game_label: str,
) -> None:
    if (
        bone_index is None
        or skeleton is None
        or not 0 <= bone_index < skeleton.bone_count
    ):
        collision_object.parent = root
        return
    vertex_count = len(collision_object.data.vertices)
    bone_indices = np.zeros((vertex_count, 4), dtype=np.uint16)
    bone_weights = np.zeros((vertex_count, 4), dtype=np.uint8)
    bone_indices[:, 0] = bone_index
    bone_weights[:, 0] = 255
    _bind_moby_mesh(
        collision_object,
        _CombinedMesh(
            collision_object.data,
            bone_indices,
            bone_weights,
        ),
        root,
        armature,
        skeleton,
        game_label,
    )


def _collision_primitive_mesh(
    name: str,
    primitive: CollisionPrimitive,
) -> bpy.types.Mesh:
    data = np.asarray(primitive.data, dtype=np.float32)
    if data.shape != (4, 4):
        raise InsomniacError(
            f"{name}: collision primitive payload must be a 4x4 matrix"
        )
    if primitive.kind == 4:
        signs = np.asarray(
            (
                (-1, -1, -1),
                (1, -1, -1),
                (1, 1, -1),
                (-1, 1, -1),
                (-1, -1, 1),
                (1, -1, 1),
                (1, 1, 1),
                (-1, 1, 1),
            ),
            dtype=np.float32,
        )
        positions = data[3, :3] + (
            signs * data[:3, 3]
        ) @ data[:3, :3]
        faces = (
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        )
    elif primitive.kind == 5:
        positions, faces = _sphere_collision_geometry(
            data[0, :3],
            abs(float(data[0, 3])),
        )
    elif primitive.kind == 6:
        positions, faces = _capsule_collision_geometry(
            data[0, :3],
            data[1, :3],
            abs(float(data[0, 3])),
        )
    else:
        raise InsomniacError(
            f"{name}: unsupported collision primitive kind "
            f"{primitive.kind}"
        )
    return _mesh_from_geometry(name, positions, faces)


def _sphere_collision_geometry(
    center: np.ndarray,
    radius: float,
    *,
    segments: int = 12,
    rings: int = 8,
) -> tuple[np.ndarray, list[tuple[int, ...]]]:
    vertices = [np.asarray(center) + (0.0, 0.0, -radius)]
    for ring in range(1, rings):
        latitude = -math.pi / 2.0 + math.pi * ring / rings
        ring_radius = radius * math.cos(latitude)
        z = radius * math.sin(latitude)
        for segment in range(segments):
            longitude = math.tau * segment / segments
            vertices.append(
                np.asarray(center)
                + (
                    ring_radius * math.cos(longitude),
                    ring_radius * math.sin(longitude),
                    z,
                )
            )
    vertices.append(np.asarray(center) + (0.0, 0.0, radius))
    faces = _ring_faces(segments, rings - 1, len(vertices) - 1)
    return np.asarray(vertices, dtype=np.float32), faces


def _capsule_collision_geometry(
    endpoint_a: np.ndarray,
    endpoint_b: np.ndarray,
    radius: float,
    *,
    segments: int = 12,
) -> tuple[np.ndarray, list[tuple[int, ...]]]:
    endpoint_a = np.asarray(endpoint_a, dtype=np.float32)
    endpoint_b = np.asarray(endpoint_b, dtype=np.float32)
    axis = endpoint_b - endpoint_a
    length = float(np.linalg.norm(axis))
    if length <= 1e-8:
        return _sphere_collision_geometry(
            (endpoint_a + endpoint_b) * 0.5,
            radius,
            segments=segments,
        )
    direction = axis / length
    reference = (
        np.asarray((1.0, 0.0, 0.0), dtype=np.float32)
        if abs(float(direction[0])) < 0.9
        else np.asarray((0.0, 1.0, 0.0), dtype=np.float32)
    )
    tangent = np.cross(direction, reference)
    tangent /= np.linalg.norm(tangent)
    bitangent = np.cross(direction, tangent)

    vertices = [endpoint_a - direction * radius]
    ring_specs = [
        (endpoint_a, angle)
        for angle in (-3 * math.pi / 8, -math.pi / 4, -math.pi / 8, 0.0)
    ] + [
        (endpoint_b, angle)
        for angle in (0.0, math.pi / 8, math.pi / 4, 3 * math.pi / 8)
    ]
    for center, latitude in ring_specs:
        axial = direction * (radius * math.sin(latitude))
        ring_radius = radius * math.cos(latitude)
        for segment in range(segments):
            longitude = math.tau * segment / segments
            radial = (
                tangent * math.cos(longitude)
                + bitangent * math.sin(longitude)
            )
            vertices.append(center + axial + radial * ring_radius)
    vertices.append(endpoint_b + direction * radius)
    faces = _ring_faces(
        segments,
        len(ring_specs),
        len(vertices) - 1,
    )
    return np.asarray(vertices, dtype=np.float32), faces


def _ring_faces(
    segments: int,
    ring_count: int,
    top_index: int,
) -> list[tuple[int, ...]]:
    faces: list[tuple[int, ...]] = []
    for segment in range(segments):
        next_segment = (segment + 1) % segments
        faces.append((0, 1 + next_segment, 1 + segment))
    for ring in range(ring_count - 1):
        first = 1 + ring * segments
        next_first = first + segments
        for segment in range(segments):
            next_segment = (segment + 1) % segments
            faces.append(
                (
                    first + segment,
                    first + next_segment,
                    next_first + next_segment,
                    next_first + segment,
                )
            )
    last_ring = 1 + (ring_count - 1) * segments
    for segment in range(segments):
        next_segment = (segment + 1) % segments
        faces.append(
            (
                last_ring + segment,
                last_ring + next_segment,
                top_index,
            )
        )
    return faces


def _collision_triangle_mesh(
    name: str,
    collision: CollisionMesh,
) -> bpy.types.Mesh:
    faces = np.asarray(collision.indices, dtype=np.int32).reshape((-1, 3))
    mesh = _mesh_from_geometry(name, collision.positions, faces)
    if len(collision.face_types):
        attribute = mesh.attributes.new(
            name="collision_type",
            type="INT",
            domain="FACE",
        )
        attribute.data.foreach_set(
            "value",
            np.asarray(collision.face_types, dtype=np.int32),
        )
    return mesh


def _mesh_from_geometry(
    name: str,
    positions: np.ndarray,
    faces: Iterable[Iterable[int]],
) -> bpy.types.Mesh:
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        np.asarray(positions, dtype=np.float32).tolist(),
        [],
        [tuple(int(index) for index in face) for face in faces],
    )
    mesh.update(calc_edges=True)
    mesh.validate(clean_customdata=False)
    return mesh


def _static_asset_geometry_and_materials(
    materials: _MaterialFactory,
    asset: TieAsset,
    *,
    variant_kind: str,
) -> tuple[list[MeshGeometry], list[bpy.types.Material]]:
    layout = (
        materials.tie_light_layouts.get(asset.tuid)
        if variant_kind == "TIE"
        else None
    )
    baked_light = layout is not None
    vertex_lit = any(mesh.colors is not None for mesh in asset.meshes)
    lightmappable = (
        variant_kind == "TIE"
        and materials.tie_lightmap_atlas is not None
        and any(mesh.secondary_uvs is not None for mesh in asset.meshes)
    )
    if (
        not (vertex_lit or lightmappable or baked_light)
        or not asset.shader_tuids
    ):
        return (
            asset.meshes,
            [
                materials.material(shader_tuid)
                for shader_tuid in asset.shader_tuids
            ],
        )

    blender_materials: list[bpy.types.Material] = []
    material_slots: dict[tuple[int, bool, bool], int] = {}
    geometries: list[MeshGeometry] = []
    for mesh_index, mesh in enumerate(asset.meshes):
        shader_index = (
            mesh.shader_index
            if 0 <= mesh.shader_index < len(asset.shader_tuids)
            else 0
        )
        lightmapped = (
            variant_kind == "TIE"
            and materials.tie_lightmap_atlas is not None
            and mesh.secondary_uvs is not None
        )
        vertex_colors = mesh.colors is not None
        key = (shader_index, lightmapped, vertex_colors)
        material_slot = material_slots.get(key)
        if material_slot is None:
            material_slot = len(blender_materials)
            material_slots[key] = material_slot
            blender_materials.append(
                materials.vertex_lit_material(
                    asset.shader_tuids[shader_index],
                    variant_kind=variant_kind,
                    lightmapped=lightmapped,
                    vertex_colors=vertex_colors,
                    baked_light=baked_light,
                )
            )
        geometries.append(
            replace(
                mesh,
                shader_index=material_slot,
                light_tile_uvs=(
                    layout.corner_uvs[mesh_index]
                    if layout is not None
                    else None
                ),
            )
        )
    return geometries, blender_materials


def import_static_asset(
    context: bpy.types.Context,
    reader: Resistance2Reader,
    tuid: int,
    options: AssetImportOptions,
    *,
    kind: AssetKind,
    source_path: str,
) -> ImportResult:
    kind_config = {
        AssetKind.TIE: ("Tie", "read_tie"),
        AssetKind.SHRUB: ("Shrub", "read_shrub"),
        AssetKind.FOLIAGE: ("Foliage", "read_foliage"),
    }
    config = kind_config.get(kind)
    if config is None:
        raise ValueError(f"{kind.name} is not a static geometry asset")
    label, reader_method = config
    read_asset = getattr(reader, reader_method, None)
    if not callable(read_asset):
        raise InsomniacError(
            f"{_reader_game_label(reader)} does not support standalone "
            f"{label.lower()} geometry"
        )
    asset = read_asset(tuid)
    name = f"{_reader_asset_prefix(reader)}_{label}_{tuid:016X}"
    collection = _new_collection(context, name)
    root = _create_root(
        collection,
        name,
        options.convert_axes,
        source_path,
        reader,
    )
    warnings: list[str] = []
    materials = _MaterialFactory(
        reader,
        options.materials,
        warnings,
        cycles_materials=options.cycles_materials,
    )
    geometries, blender_materials = _static_asset_geometry_and_materials(
        materials,
        asset,
        variant_kind=kind.name,
    )
    # All materials are built; see _MaterialFactory.release_decoded_textures.
    materials.release_decoded_textures()
    combined = _build_mesh(f"{name}_Mesh", geometries, blender_materials)
    obj = bpy.data.objects.new(name, combined.mesh)
    collection.objects.link(obj)
    obj.parent = root
    obj["insomniac_asset_tuid"] = f"0x{asset.tuid:016X}"
    obj["insomniac_asset_kind"] = kind.name
    _collect_reader_warnings(reader, warnings)
    return ImportResult(
        root=root,
        objects=2,
        meshes=1,
        materials=materials.material_count,
        images=len(materials.images),
        warnings=warnings,
    )


def import_tie(
    context: bpy.types.Context,
    reader: Resistance2Reader,
    tuid: int,
    options: AssetImportOptions,
    *,
    source_path: str,
) -> ImportResult:
    return import_static_asset(
        context,
        reader,
        tuid,
        options,
        kind=AssetKind.TIE,
        source_path=source_path,
    )


def _import_level_static_instances(
    collection: bpy.types.Collection,
    root: bpy.types.Object,
    materials: _MaterialFactory,
    result: ImportResult,
    warnings: list[str],
    instances: Iterable[PlacedInstance],
    *,
    collection_name: str,
    asset_label: str,
    asset_kind: str,
    read_asset: Callable[[int], TieAsset],
) -> None:
    instance_collection = _child_collection(collection, collection_name)
    meshes: dict[int, bpy.types.Mesh] = {}
    for instance in instances:
        mesh = meshes.get(instance.asset_tuid)
        if mesh is None:
            try:
                asset = read_asset(instance.asset_tuid)
                (
                    geometries,
                    asset_materials,
                ) = _static_asset_geometry_and_materials(
                    materials,
                    asset,
                    variant_kind=asset_kind,
                )
                mesh = _build_mesh(
                    f"{asset_label}_{instance.asset_tuid:016X}",
                    geometries,
                    asset_materials,
                ).mesh
                if asset_kind in AssetKind.__members__:
                    _store_mesh_source_name(
                        mesh,
                        materials.reader,
                        AssetKind[asset_kind],
                        instance.asset_tuid,
                    )
                meshes[instance.asset_tuid] = mesh
                result.meshes += 1
            except InsomniacError as exc:
                message = (
                    f"{asset_label} 0x{instance.asset_tuid:016X} "
                    f"skipped: {exc}"
                )
                LOGGER.warning(message)
                warnings.append(message)
                continue
        obj = _create_instance_object(
            instance_collection,
            instance,
            mesh,
            root,
            kind=asset_kind,
        )
        result.objects += 1
        obj["insomniac_zone_instance"] = True
        if asset_kind == "TIE":
            materials.apply_tie_lightmap_transform(obj, instance)
            materials.apply_tie_light_tile(obj, instance)


def _import_level_collision(
    collection: bpy.types.Collection,
    root: bpy.types.Object,
    scene: CollisionScene,
    result: ImportResult,
) -> None:
    validate_collision_scene(scene)
    if not scene.instances:
        return

    collision_collection = _child_collection(
        collection,
        "Collision Geometry",
    )
    collision_collection["insomniac_geometry_kind"] = "LEVEL_COLLISION"
    collision_collection.hide_render = True
    if scene.material_names:
        collision_collection["insomniac_collision_material_names"] = (
            json.dumps(
                {
                    str(material_id): name
                    for material_id, name in sorted(
                        scene.material_names.items()
                    )
                },
                separators=(",", ":"),
            )
        )

    meshes_by_id = {mesh.mesh_id: mesh for mesh in scene.meshes}
    blender_meshes: dict[str, bpy.types.Mesh] = {}
    collision_materials: dict[int, bpy.types.Material] = {}
    group_collections: dict[str, bpy.types.Collection] = {}
    instances = sorted(
        scene.instances,
        key=lambda instance: (
            instance.source_group.casefold(),
            instance.name.casefold(),
            instance.source_id or "",
            instance.mesh_id,
        ),
    )
    for instance in instances:
        group_collection = group_collections.get(instance.source_group)
        if group_collection is None:
            group_collection = _child_collection(
                collision_collection,
                _safe_name(instance.source_group),
            )
            group_collection["insomniac_collision_source_group"] = (
                instance.source_group
            )
            group_collection.hide_render = True
            group_collections[instance.source_group] = group_collection

        mesh = blender_meshes.get(instance.mesh_id)
        if mesh is None:
            source_mesh = meshes_by_id[instance.mesh_id]
            mesh = _level_collision_mesh(
                source_mesh,
                scene.material_names,
                collision_materials,
            )
            blender_meshes[instance.mesh_id] = mesh
            result.meshes += 1

        obj = _new_collision_object(
            _safe_name(instance.name),
            mesh,
            group_collection,
        )
        obj.parent = root
        _set_local_matrix(obj, instance.matrix)
        obj["insomniac_collision_kind"] = "LEVEL_MESH"
        obj["insomniac_collision_mesh_id"] = instance.mesh_id
        obj["insomniac_collision_source_group"] = instance.source_group
        if instance.source_id is not None:
            obj["insomniac_collision_source_id"] = instance.source_id
        _set_collision_metadata(obj, instance.metadata)
        result.objects += 1


def _level_collision_mesh(
    collision: LevelCollisionMesh,
    material_names: dict[int, str],
    materials: dict[int, bpy.types.Material],
) -> bpy.types.Mesh:
    digest = zlib.crc32(collision.mesh_id.encode("utf-8"))
    name = (
        f"Collision_{_safe_name(collision.name)[:42]}_{digest:08X}"
    )
    mesh = _mesh_from_geometry(
        name,
        collision.positions,
        collision.indices,
    )
    if len(mesh.polygons) != len(collision.indices):
        raise InsomniacError(
            f"{collision.name}: Blender retained {len(mesh.polygons)} of "
            f"{len(collision.indices)} collision faces"
        )
    mesh["insomniac_collision_geometry"] = True
    mesh["insomniac_collision_mesh_id"] = collision.mesh_id
    if collision.source_kind:
        mesh["insomniac_collision_source_kind"] = collision.source_kind
    if collision.source_id is not None:
        mesh["insomniac_collision_source_id"] = collision.source_id
    _set_collision_metadata(mesh, collision.metadata)
    _set_collision_face_attribute(
        mesh,
        "insomniac_surface_id",
        collision.surface_ids,
    )
    _set_collision_face_attribute(
        mesh,
        "insomniac_material_id",
        collision.material_ids,
    )
    for flag_name, flag_values in sorted(collision.face_flags.items()):
        attribute = mesh.attributes.new(
            name=flag_name,
            type="BOOLEAN",
            domain="FACE",
        )
        attribute.data.foreach_set(
            "value",
            np.asarray(flag_values, dtype=bool),
        )
    if collision.material_ids is not None and len(collision.material_ids):
        material_ids, slots = np.unique(
            np.asarray(collision.material_ids, dtype=np.int32),
            return_inverse=True,
        )
        for material_id in material_ids.tolist():
            mesh.materials.append(
                _collision_material(
                    material_id,
                    material_names.get(material_id),
                    materials,
                )
            )
        mesh.polygons.foreach_set(
            "material_index",
            slots.astype(np.int32).ravel(),
        )
    return mesh


def _collision_material(
    material_id: int,
    material_name: str | None,
    materials: dict[int, bpy.types.Material],
) -> bpy.types.Material:
    """Return the viewport material for one collision material ID.

    One material per ID and import, so Solid view colours faces by surface
    and the material slots carry the retail ``kMaterialID`` name.
    """

    material = materials.get(material_id)
    if material is not None:
        return material
    label = material_name or "Material"
    material = bpy.data.materials.new(
        _safe_name(f"Collision_{material_id:02d}_{label}")
    )
    # Golden-ratio hue steps keep neighbouring IDs visually distinct.
    hue = (material_id * 0.618033988749895) % 1.0
    material.diffuse_color = (*colorsys.hsv_to_rgb(hue, 0.6, 0.95), 1.0)
    material["insomniac_collision_material_id"] = material_id
    if material_name:
        material["insomniac_collision_material_name"] = material_name
    materials[material_id] = material
    return material


def _set_collision_face_attribute(
    mesh: bpy.types.Mesh,
    name: str,
    values: np.ndarray | None,
) -> None:
    if values is None:
        return
    attribute = mesh.attributes.new(
        name=name,
        type="INT",
        domain="FACE",
    )
    attribute.data.foreach_set(
        "value",
        np.asarray(values, dtype=np.int32),
    )


def _set_collision_metadata(
    owner: bpy.types.ID,
    metadata: dict[str, bool | int | float | str],
) -> None:
    if metadata:
        owner["insomniac_collision_metadata"] = json.dumps(
            metadata,
            sort_keys=True,
            separators=(",", ":"),
        )


def import_level(
    context: bpy.types.Context,
    reader: Resistance2Reader,
    options: LevelImportOptions,
    *,
    source_path: str,
) -> ImportResult:
    level_name = PureName(reader.resource_prefix.split("/")[-1] or "Level")
    collection = _new_collection(
        context,
        f"{_reader_asset_prefix(reader)}_{level_name}",
    )
    root = _create_root(
        collection,
        f"{_reader_asset_prefix(reader)}_{level_name}",
        options.convert_axes,
        source_path,
        reader,
    )
    root["insomniac_level_prefix"] = reader.resource_prefix
    warnings: list[str] = []
    materials = _MaterialFactory(
        reader,
        options.materials,
        warnings,
        cycles_materials=options.cycles_materials,
    )
    result = ImportResult(root=root, objects=1, warnings=warnings)

    zones = reader.read_zones()
    if options.ties or options.terrain:
        materials.prepare_lightmap_brightness(zones)
        if materials.lightmap_reference is not None:
            root["insomniac_lightmap_reference"] = (
                materials.lightmap_reference
            )
    if options.ties:
        materials.prepare_tie_light_atlas(zones)
        materials.prepare_tie_lightmap_atlas(zones)
    if options.terrain:
        terrain_collection = _child_collection(collection, "Terrain")
        imports_lightmaps = bool(getattr(reader, "terrain_lightmaps", False))
        for zone in zones:
            if not zone.terrain_meshes:
                continue
            geometries: list[MeshGeometry] = []
            zone_materials: list[bpy.types.Material] = []
            material_variants: dict[
                tuple[int, int | None, float | None, bool, bool],
                int,
            ] = {}
            use_material_variants = bool(zone.shader_tuids) and any(
                terrain.colors is not None
                or terrain.light_colors is not None
                or terrain.lightmap_index in zone.lightmaps
                for terrain in zone.terrain_meshes
            )
            for terrain in zone.terrain_meshes:
                shader_index = terrain.shader_index
                if not 0 <= shader_index < len(zone.shader_tuids):
                    shader_index = 0
                has_vertex_colors = terrain.colors is not None
                has_baked_light = terrain.light_colors is not None
                # Without lightmaps, the index must not split the materials.
                lightmap_index = (
                    terrain.lightmap_index if imports_lightmaps else None
                )
                lightmap = (
                    zone.lightmaps.get(lightmap_index)
                    if lightmap_index is not None
                    else None
                )
                directional_lightmap = (
                    zone.directional_lightmaps.get(lightmap_index)
                    if lightmap_index is not None
                    else None
                )
                if use_material_variants:
                    variant_key = (
                        shader_index,
                        lightmap_index,
                        terrain.lightmap_scale,
                        has_vertex_colors,
                        has_baked_light,
                    )
                    material_index = material_variants.get(variant_key)
                    if material_index is None:
                        material_index = len(zone_materials)
                        material_variants[variant_key] = material_index
                        zone_materials.append(
                            materials.terrain_material(
                                zone.shader_tuids[shader_index],
                                zone.tuid,
                                lightmap_index,
                                lightmap,
                                directional_lightmap,
                                vertex_colors=has_vertex_colors,
                                lightmap_scale=terrain.lightmap_scale,
                                baked_light=has_baked_light,
                            )
                        )
                else:
                    material_index = shader_index
                geometries.append(
                    MeshGeometry(
                        shader_index=material_index,
                        positions=terrain.positions,
                        uvs=terrain.uvs,
                        indices=terrain.indices,
                        secondary_uvs=terrain.secondary_uvs,
                        colors=terrain.colors,
                        light_colors=(
                            materials.relative_light(terrain.light_colors)
                            if has_baked_light
                            else None
                        ),
                        uv_animation=terrain.uv_animation,
                    )
                )
            if not zone_materials:
                zone_materials = [
                    materials.material(shader_tuid)
                    for shader_tuid in zone.shader_tuids
                ]
            combined = _build_mesh(
                f"Zone_{zone.tuid:016X}_Terrain",
                geometries,
                zone_materials,
            )
            obj = bpy.data.objects.new(
                f"Zone_{zone.tuid:016X}_Terrain",
                combined.mesh,
            )
            terrain_collection.objects.link(obj)
            obj.parent = root
            obj["insomniac_zone_tuid"] = f"0x{zone.tuid:016X}"
            result.objects += 1
            result.meshes += 1

    if options.ties:
        instances = [
            instance
            for zone in zones
            for instance in zone.tie_instances
        ]
        _import_level_static_instances(
            collection,
            root,
            materials,
            result,
            warnings,
            instances,
            collection_name="Static Props",
            asset_label="Tie",
            asset_kind="TIE",
            read_asset=reader.read_tie,
        )

    if options.vegetation:
        vegetation = (
            (
                "Shrubs",
                "Shrub",
                "SHRUB",
                "read_shrub",
                [
                    instance
                    for zone in zones
                    for instance in zone.shrub_instances
                ],
            ),
            (
                "Foliage",
                "Foliage",
                "FOLIAGE",
                "read_foliage",
                [
                    instance
                    for zone in zones
                    for instance in zone.foliage_instances
                ],
            ),
        )
        for (
            collection_name,
            asset_label,
            asset_kind,
            reader_method,
            instances,
        ) in vegetation:
            if not instances:
                continue
            read_asset = getattr(reader, reader_method, None)
            if not callable(read_asset):
                warnings.append(
                    f"Skipped {len(instances)} {asset_label.lower()} "
                    f"placements; {_reader_game_label(reader)} does not "
                    f"implement their geometry reader"
                )
                continue
            _import_level_static_instances(
                collection,
                root,
                materials,
                result,
                warnings,
                instances,
                collection_name=collection_name,
                asset_label=asset_label,
                asset_kind=asset_kind,
                read_asset=read_asset,
            )

        unsupported_shrubs = sum(
            zone.unsupported_shrub_instances for zone in zones
        )
        unsupported_foliage = sum(
            zone.unsupported_foliage_instances for zone in zones
        )
        if unsupported_shrubs or unsupported_foliage:
            skipped = []
            if unsupported_shrubs:
                skipped.append(f"{unsupported_shrubs} shrub")
            if unsupported_foliage:
                skipped.append(f"{unsupported_foliage} foliage")
            warnings.append(
                f"Skipped {' and '.join(skipped)} placements; their "
                f"{_reader_game_label(reader)} geometry chains are "
                "documented but not implemented yet"
            )

    if options.gameplay:
        gameplay_collection = _child_collection(
            collection, "Gameplay Instances"
        )
        moby_meshes: dict[int, bpy.types.Mesh] = {}
        for region in reader.read_gameplay_regions():
            region_collection = _child_collection(
                gameplay_collection, _safe_name(region.name)
            )
            for instance in region.moby_instances:
                mesh = moby_meshes.get(instance.asset_tuid)
                if mesh is None:
                    try:
                        moby = reader.read_moby(instance.asset_tuid)
                        moby_materials = [
                            materials.material(shader_tuid)
                            for shader_tuid in moby.shader_tuids
                        ]
                        mesh = _build_mesh(
                            f"Moby_{instance.asset_tuid:016X}",
                            _source_default_moby_meshes(
                                moby,
                                include_customizations=True,
                            ),
                            moby_materials,
                        ).mesh
                        if moby.default_draw_mask is not None:
                            mesh["insomniac_default_draw_mask"] = (
                                f"0x{moby.default_draw_mask:016X}"
                            )
                        mesh["insomniac_source_default_parts"] = True
                        _store_mesh_source_name(
                            mesh,
                            reader,
                            AssetKind.MOBY,
                            instance.asset_tuid,
                        )
                        moby_meshes[instance.asset_tuid] = mesh
                        result.meshes += 1
                    except InsomniacError as exc:
                        message = (
                            f"Gameplay Moby 0x{instance.asset_tuid:016X} "
                            f"skipped: {exc}"
                        )
                        LOGGER.warning(message)
                        warnings.append(message)
                        continue
                obj = _create_instance_object(
                    region_collection,
                    instance,
                    mesh,
                    root,
                    kind="MOBY",
                )
                obj["insomniac_gameplay_kind"] = "MOBY"
                obj["insomniac_source_group"] = "Mobys"
                obj["insomniac_source_default_parts"] = True
                default_draw_mask = mesh.get("insomniac_default_draw_mask")
                if default_draw_mask is not None:
                    obj["insomniac_default_draw_mask"] = default_draw_mask
                result.objects += 1
            result.objects += _import_gameplay_context(
                region_collection,
                region,
                root,
            )

    if options.collision_geometry:
        read_level_collision = getattr(
            reader,
            "read_level_collision",
            None,
        )
        if not callable(read_level_collision):
            warnings.append(
                f"{_reader_game_label(reader)} does not implement level "
                "collision geometry"
            )
        else:
            try:
                _import_level_collision(
                    collection,
                    root,
                    read_level_collision(),
                    result,
                )
            except InsomniacError as exc:
                warnings.append(f"Level collision skipped: {exc}")

    if options.environment:
        read_environment = getattr(reader, "read_level_environment", None)
        if callable(read_environment):
            try:
                environment = read_environment()
            except InsomniacError as exc:
                warnings.append(f"Level lighting and fog skipped: {exc}")
            else:
                cubemaps: list[EnvironmentCubemap] = []
                read_cubemaps = getattr(
                    reader,
                    "read_environment_cubemaps",
                    None,
                )
                if environment is not None and callable(read_cubemaps):
                    try:
                        cubemaps = read_cubemaps()
                    except InsomniacError as exc:
                        warnings.append(
                            f"Environment cubemaps skipped: {exc}"
                        )
                if environment is not None:
                    result.objects += _import_level_environment(
                        context,
                        collection,
                        root,
                        environment,
                        f"{_reader_asset_prefix(reader)}_{level_name}",
                        cubemaps=cubemaps,
                        axis_conversion_degrees=(
                            _reader_axis_conversion_x_degrees(reader)
                            if options.convert_axes
                            else 0.0
                        ),
                    )
                    result.images += len(cubemaps)
                read_sky = getattr(reader, "read_sky", None)
                if callable(read_sky):
                    try:
                        sky = read_sky()
                    except InsomniacError as exc:
                        warnings.append(f"Sky skipped: {exc}")
                        sky = None
                    if sky is not None and sky.shells:
                        result.objects += _import_level_sky(
                            collection,
                            root,
                            sky,
                            materials,
                            f"{_reader_asset_prefix(reader)}_{level_name}",
                        )

    # Level materials are built lazily while terrain, ties and mobys are
    # placed, so release only after the last one.
    # See _MaterialFactory.release_decoded_textures.
    materials.release_decoded_textures()
    warnings.extend(reader.warnings)
    result.materials = materials.material_count
    result.images = len(materials.images)
    return result


def _import_level_environment(
    context: bpy.types.Context,
    collection: bpy.types.Collection,
    root: bpy.types.Object,
    environment: LevelEnvironment,
    name: str,
    *,
    cubemaps: Iterable[EnvironmentCubemap] = (),
    axis_conversion_degrees: float = 0.0,
) -> int:
    """Create the level's directional lights and an ambient/fog World.

    Sun lamps take the authored colour, normalized, with its peak channel as
    the strength. The World background is the ambient colour, and the fog
    range drives the World mist settings. Bloom and the raw fog values are
    kept as custom properties: they are authored settings, not a verified
    visual match.
    """

    environment_collection = _child_collection(collection, "Environment")
    environment_collection["insomniac_geometry_kind"] = "ENVIRONMENT"
    for index, light in enumerate(environment.lights):
        peak = max(light.colour)
        lamp = bpy.data.lights.new(f"{name}_Light_{index}", "SUN")
        lamp.color = (
            tuple(channel / peak for channel in light.colour)
            if peak > 0.0
            else (1.0, 1.0, 1.0)
        )
        lamp.energy = max(peak, 0.0)
        obj = bpy.data.objects.new(lamp.name, lamp)
        environment_collection.objects.link(obj)
        obj.parent = root
        # The stored direction points towards the light; a Sun shines
        # along its local -Z, so its +Z axis follows the direction.
        obj.matrix_local = (
            Vector((0.0, 0.0, 1.0))
            .rotation_difference(Vector(light.direction))
            .to_matrix()
            .to_4x4()
        )
        obj["insomniac_light_index"] = index
        obj["insomniac_light_colour"] = light.colour
        obj["insomniac_light_direction"] = light.direction

    world = bpy.data.worlds.new(f"{name}_Environment")
    world.color = environment.ambient
    if world.node_tree is not None:
        background = world.node_tree.nodes.get("Background")
        if background is not None:
            background.inputs["Color"].default_value = (
                *environment.ambient,
                1.0,
            )
    world["insomniac_ambient_colour"] = environment.ambient
    world["insomniac_environment_source"] = environment.source
    world["insomniac_lighting_version"] = environment.version
    world["insomniac_light_volume_count"] = environment.light_volume_count
    if environment.fog is not None:
        fog = environment.fog
        world.mist_settings.start = fog.near
        world.mist_settings.depth = fog.far - fog.near
        world.mist_settings.falloff = "LINEAR"
        world["insomniac_fog_colour"] = fog.colour
        world["insomniac_fog_near"] = fog.near
        world["insomniac_fog_far"] = fog.far
        world["insomniac_fog_amount"] = fog.amount
    if environment.bloom is not None:
        bloom = environment.bloom
        world["insomniac_bloom"] = json.dumps(
            {
                "mip_weight": bloom.mip_weight,
                "history": bloom.history,
                "extract_scale": bloom.extract_scale,
                "extract_exponent": bloom.extract_exponent,
                "intensity": bloom.intensity,
                "colour_extract": bloom.colour_extract,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    for slot, cubemap in enumerate(cubemaps):
        image = _equirectangular_cubemap_image(
            f"{name}_Cubemap_{cubemap.index}",
            cubemap,
            axis_conversion_degrees,
        )
        if world.node_tree is not None:
            node = world.node_tree.nodes.new("ShaderNodeTexEnvironment")
            node.name = f"Insomniac_Cubemap_{cubemap.index}"
            node.label = f"Environment cubemap {cubemap.index} (unlinked)"
            node.image = image
            node.location = (-600.0, 300.0 - slot * 280.0)
    root["insomniac_world"] = world.name
    context.scene.world = world
    return len(environment.lights)


# The game draws the sky shells around the camera at infinity; Blender gets
# them around the level origin, scaled by one parent empty.
_SKY_DISPLAY_RADIUS = 1000.0


def _import_level_sky(
    collection: bpy.types.Collection,
    root: bpy.types.Object,
    sky: LevelSky,
    materials: "_MaterialFactory",
    name: str,
) -> int:
    sky_collection = _child_collection(collection, "Sky")
    sky_collection["insomniac_geometry_kind"] = "SKY"
    bloom_collection = _child_collection(sky_collection, "Bloom Shells")
    bloom_collection.hide_render = True
    anchor = bpy.data.objects.new(f"{name}_Sky", None)
    sky_collection.objects.link(anchor)
    anchor.parent = root
    anchor.empty_display_type = "SPHERE"
    anchor.scale = (_SKY_DISPLAY_RADIUS,) * 3
    anchor["insomniac_sky_display_radius"] = _SKY_DISPLAY_RADIUS
    anchor["insomniac_sky_time_scale"] = sky.time_scale
    anchor["insomniac_sky_cloud_textures"] = json.dumps(
        list(sky.cloud_texture_indices)
    )
    created = 1
    for shell in sky.shells:
        label = f"{name}_Sky_{shell.section_id:04X}_{shell.index:02d}"
        material = _sky_shell_material(materials, shell.texture_index, label)
        mesh = _build_mesh(
            label,
            [
                MeshGeometry(
                    shader_index=0,
                    positions=shell.positions,
                    uvs=shell.uvs,
                    indices=shell.indices.ravel(),
                    colors=shell.colors,
                )
            ],
            [material],
        ).mesh
        obj = bpy.data.objects.new(label, mesh)
        (bloom_collection if shell.bloom else sky_collection).objects.link(obj)
        obj.parent = anchor
        rotation = np.identity(4, dtype=np.float64)
        rotation[:3, :3] = shell_rotation(shell)
        obj.matrix_local = Matrix(rotation.tolist())
        # Only the camera sees the sky: it must not shadow or light the
        # level the way a real enclosing mesh would.
        for attribute in (
            "visible_shadow",
            "visible_diffuse",
            "visible_glossy",
            "visible_transmission",
            "visible_volume_scatter",
        ):
            setattr(obj, attribute, False)
        obj["insomniac_sky_section"] = f"0x{shell.section_id:04X}"
        obj["insomniac_sky_shell_index"] = shell.index
        obj["insomniac_sky_draw_order"] = shell.draw_order
        obj["insomniac_sky_bloom"] = shell.bloom
        obj["insomniac_sky_spin_rate"] = shell.spin_rate
        if shell.bloom:
            obj.hide_set(True)
        created += 1
    return created


def _sky_shell_material(
    materials: "_MaterialFactory",
    texture_index: int,
    name: str,
) -> bpy.types.Material:
    """Unlit sky: texture x vertex colour, alpha-blended."""

    material = bpy.data.materials.new(f"{name}_Material")
    material.use_nodes = True
    material["insomniac_sky_material"] = True
    if hasattr(material, "surface_render_method"):
        material.surface_render_method = "BLENDED"
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (600.0, 0.0)
    vertex = nodes.new("ShaderNodeVertexColor")
    vertex.layer_name = "InsomniacVertexColor"
    vertex.location = (-600.0, -200.0)
    emission = nodes.new("ShaderNodeEmission")
    emission.location = (200.0, 50.0)
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    transparent.location = (200.0, -100.0)
    mix = nodes.new("ShaderNodeMixShader")
    mix.location = (400.0, 0.0)
    color_out = vertex.outputs["Color"]
    alpha_out = vertex.outputs["Alpha"]
    texture_id = None
    sky_texture_id = getattr(materials.reader, "sky_texture_id", None)
    if texture_index is not None and texture_index != 0xFFFF_FFFF and callable(
        sky_texture_id
    ):
        texture_id = sky_texture_id(texture_index)
        try:
            image = materials.image(texture_id)
        except InsomniacError as exc:
            materials.warnings.append(f"{name}: sky texture skipped: {exc}")
        else:
            texture = nodes.new("ShaderNodeTexImage")
            texture.image = image
            texture.location = (-600.0, 150.0)
            color = nodes.new("ShaderNodeMixRGB")
            color.blend_type = "MULTIPLY"
            color.inputs[0].default_value = 1.0
            color.location = (-200.0, 100.0)
            links.new(texture.outputs["Color"], color.inputs[1])
            links.new(vertex.outputs["Color"], color.inputs[2])
            alpha = nodes.new("ShaderNodeMath")
            alpha.operation = "MULTIPLY"
            alpha.location = (-200.0, -100.0)
            links.new(texture.outputs["Alpha"], alpha.inputs[0])
            links.new(vertex.outputs["Alpha"], alpha.inputs[1])
            color_out = color.outputs["Color"]
            alpha_out = alpha.outputs["Value"]
            material["insomniac_sky_texture"] = f"0x{texture_id:08X}"
    links.new(color_out, emission.inputs["Color"])
    links.new(alpha_out, mix.inputs["Fac"])
    links.new(transparent.outputs["BSDF"], mix.inputs[1])
    links.new(emission.outputs["Emission"], mix.inputs[2])
    links.new(mix.outputs["Shader"], output.inputs["Surface"])
    return material


# TOD shader +0x10: the Tie renderer's use bits, which pick its fragment
# shader (ReLunacy, TodTieShaders.cs). On our disc 0x08 is set exactly when a
# normal texture is bound and 0x10 exactly when a detail texture is.
_TOD_TIE_USE_BITS = (
    (0x01, "PARALLAX"),
    (0x02, "BIT_02"),
    (0x04, "CUBE_REFLECTION"),
    (0x08, "NORMAL_MAP"),
    (0x10, "DETAIL_MAP"),
)


def _store_tod_tie_shader_metadata(
    material: bpy.types.Material,
    shader: ShaderInfo,
) -> None:
    """Name the TOD shader vectors the Tie fragment shaders consume.

    +0x30, +0x40 (reflection tint), and +0x50 (parallax scale, parallax
    bias, detail tiling) are the constant groups the game patches into its
    Tie shaders. They are recorded, not composited.
    """

    flags = shader.material_flags or 0
    material["insomniac_tod_use_bits"] = flags & 0x1F
    material["insomniac_tod_use_bit_names"] = [
        name for bit, name in _TOD_TIE_USE_BITS if flags & bit
    ]
    material["insomniac_tod_material_vector_30"] = list(
        shader.material_values[1]
    )
    material["insomniac_tod_reflection_tint"] = list(
        shader.material_values[2]
    )
    parallax_scale, parallax_bias, detail_tiling, _ = shader.material_values[3]
    material["insomniac_tod_parallax_scale"] = parallax_scale
    material["insomniac_tod_parallax_bias"] = parallax_bias
    material["insomniac_tod_detail_tiling"] = detail_tiling


def _equirectangular_cubemap_image(
    name: str,
    cubemap: EnvironmentCubemap,
    axis_conversion_degrees: float,
) -> bpy.types.Image:
    """Resample a source-space cube into a Blender equirectangular image.

    Pixels map through Blender's Environment Texture convention, then back
    through the level root's axis conversion into the cube's source space.
    """

    width = cubemap.size * 4
    height = cubemap.size * 2
    u = (np.arange(width) + 0.5) / width
    v = (np.arange(height) + 0.5) / height
    theta = (0.5 - u) * 2.0 * np.pi
    latitude = (v - 0.5) * np.pi
    lat, lon = np.meshgrid(latitude, theta, indexing="ij")
    blender = np.stack(
        (
            np.cos(lat) * np.cos(lon),
            np.cos(lat) * np.sin(lon),
            np.sin(lat),
        ),
        axis=-1,
    ).reshape(-1, 3)
    angle = math.radians(axis_conversion_degrees)
    cosine, sine = math.cos(angle), math.sin(angle)
    # Inverse of the root's rotation about X.
    source = np.column_stack(
        (
            blender[:, 0],
            cosine * blender[:, 1] + sine * blender[:, 2],
            -sine * blender[:, 1] + cosine * blender[:, 2],
        )
    )
    rgba = sample_directions(cubemap.faces, source)
    # Old-engine cubes are HDR: RGB is a tint and alpha a shared exponent
    # (colour ~ rgb * exp2(alpha * scale + bias), scale and bias unknown),
    # so alpha is kept as a packed data channel, not as transparency.
    image = bpy.data.images.new(name, width, height, alpha=True)
    image.alpha_mode = "CHANNEL_PACKED"
    pixels = rgba.astype(np.float32) / 255.0
    image.pixels.foreach_set(pixels.ravel())
    image.pack()
    image["insomniac_texture_role"] = "environment_cubemap"
    image["insomniac_cubemap_index"] = cubemap.index
    image["insomniac_cubemap_face_size"] = cubemap.size
    image["insomniac_texture_format"] = f"0x{cubemap.format_code:02X}"
    image["insomniac_cubemap_alpha"] = "HDR exponent (scale and bias unknown)"
    return image


def _new_collection(
    context: bpy.types.Context,
    name: str,
) -> bpy.types.Collection:
    collection = bpy.data.collections.new(name)
    context.scene.collection.children.link(collection)
    return collection


def _child_collection(
    parent: bpy.types.Collection,
    name: str,
) -> bpy.types.Collection:
    collection = bpy.data.collections.new(name)
    parent.children.link(collection)
    return collection


def _create_root(
    collection: bpy.types.Collection,
    name: str,
    convert_axes: bool,
    source_path: str,
    reader: Resistance2Reader,
) -> bpy.types.Object:
    root = bpy.data.objects.new(f"{name}_Root", None)
    collection.objects.link(root)
    if convert_axes:
        root.rotation_euler[0] = math.radians(
            _reader_axis_conversion_x_degrees(reader)
        )
    root["insomniac_game"] = _reader_game_id(reader)
    root["insomniac_engine"] = _reader_engine_id(reader)
    root["insomniac_source"] = source_path
    return root


def _route_uv_animations(
    geometries: list[MeshGeometry],
    materials: list[bpy.types.Material],
) -> tuple[list[MeshGeometry], list[bpy.types.Material]]:
    """Give animated-UV meshes their own driven material variant."""

    if not any(
        geometry.uv_animation is not None
        and 0 <= geometry.shader_index < len(materials)
        for geometry in geometries
    ):
        return geometries, materials
    routed_materials = list(materials)
    slots: dict[tuple[int, UvAnimation], int] = {}
    routed: list[MeshGeometry] = []
    for geometry in geometries:
        animation = geometry.uv_animation
        if animation is None or not (
            0 <= geometry.shader_index < len(materials)
        ):
            routed.append(geometry)
            continue
        key = (geometry.shader_index, animation)
        slot = slots.get(key)
        if slot is None:
            slot = len(routed_materials)
            slots[key] = slot
            routed_materials.append(
                _uv_animated_material(
                    materials[geometry.shader_index],
                    animation,
                )
            )
        routed.append(replace(geometry, shader_index=slot))
    return routed, routed_materials


def _uv_animated_material(
    material: bpy.types.Material,
    animation: UvAnimation,
) -> bpy.types.Material:
    """Copy a material and drive its primary UVs by the scene clock.

    The source transform is ``R(a) uv + scroll * t`` about UV (0, 0) with
    ``a = rotation * t``. Imported UVs have V flipped (``v' = 1 - v``), so
    in Blender's UV space the same motion is a rotation by ``-a`` plus the
    location ``(scroll_u t - sin a, 1 - cos a - scroll_v t)``.
    """

    signature = json.dumps(
        {
            "scroll_u": animation.scroll_u,
            "scroll_v": animation.scroll_v,
            "rotation": animation.rotation,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    name = f"{material.name}_UVAnim"
    for index in itertools.count():
        # Blender numbers further variants of the same material.
        variant = bpy.data.materials.get(
            (f"{name}.{index:03d}" if index else name, None)
        )
        if variant is None:
            break
        if (
            variant.get("insomniac_uv_animation") == signature
            and variant.get(_MATERIAL_BUILD_KEY)
            == material.get(_MATERIAL_BUILD_KEY)
        ):
            return variant
    variant = material.copy()
    variant.name = name
    variant["insomniac_uv_animation"] = signature
    if variant.node_tree is None:
        return variant
    nodes = variant.node_tree.nodes
    links = variant.node_tree.links
    coordinates = nodes.new("ShaderNodeTexCoord")
    coordinates.name = "Insomniac_UV_Animation_Coordinates"
    coordinates.location = (-1500.0, 600.0)
    mapping = nodes.new("ShaderNodeMapping")
    mapping.name = "Insomniac_UV_Animation"
    mapping.label = "Animated UV (scene time)"
    mapping.vector_type = "POINT"
    mapping.location = (-1300.0, 600.0)
    links.new(coordinates.outputs["UV"], mapping.inputs["Vector"])

    time = "(frame * fps_base / fps)"
    angle = f"(({animation.rotation!r}) * {time})"
    expressions = (
        ("Location", 0, f"({animation.scroll_u!r}) * {time} - sin({angle})"),
        (
            "Location",
            1,
            f"1.0 - cos({angle}) - ({animation.scroll_v!r}) * {time}",
        ),
        ("Rotation", 2, f"-{angle}"),
    )
    for socket_name, index, expression in expressions:
        curve = mapping.inputs[socket_name].driver_add("default_value", index)
        driver = curve.driver
        driver.type = "SCRIPTED"
        for variable_name, path in (
            ("fps", "render.fps"),
            ("fps_base", "render.fps_base"),
        ):
            variable = driver.variables.new()
            variable.name = variable_name
            # Follow whichever scene uses the material. A direct Scene
            # pointer would pull that whole Scene into every cached asset.
            variable.type = "CONTEXT_PROP"
            variable.targets[0].context_property = "ACTIVE_SCENE"
            variable.targets[0].data_path = path
        driver.expression = expression

    # Primary-UV image nodes: unlinked vectors use the active UV map, and
    # authored chains start at a Texture Coordinate UV output. Lightmap
    # nodes read the "LightmapUV" map through a UV Map node and are kept.
    for node in list(nodes):
        if node.bl_idname != "ShaderNodeTexImage":
            continue
        vector = node.inputs["Vector"]
        if not vector.is_linked:
            links.new(mapping.outputs["Vector"], vector)
    for link in list(links):
        if (
            link.from_node.bl_idname == "ShaderNodeTexCoord"
            # Not "is not": Blender wraps the same node anew on each access,
            # and the mapping would be linked to itself.
            and link.from_node != coordinates
            and link.from_socket.name == "UV"
        ):
            target = link.to_socket
            links.remove(link)
            links.new(mapping.outputs["Vector"], target)
    return variant


def _build_mesh(
    name: str,
    geometries: Iterable[MeshGeometry],
    materials: list[bpy.types.Material],
) -> _CombinedMesh:
    geometry_list, materials = _route_uv_animations(
        list(geometries),
        materials,
    )
    positions_parts: list[np.ndarray] = []
    uv_parts: list[np.ndarray] = []
    secondary_uv_parts: list[np.ndarray] = []
    color_parts: list[np.ndarray] = []
    light_color_parts: list[np.ndarray] = []
    light_tile_uv_parts: list[np.ndarray] = []
    foliage_card_center_parts: list[np.ndarray] = []
    foliage_card_offset_parts: list[np.ndarray] = []
    foliage_normal_parts: list[np.ndarray] = []
    foliage_runtime_word_parts: list[np.ndarray] = []
    shrub_position_w_parts: list[np.ndarray] = []
    shrub_height_weight_parts: list[np.ndarray] = []
    shrub_runtime_remap_parts: list[np.ndarray] = []
    face_parts: list[np.ndarray] = []
    material_parts: list[np.ndarray] = []
    bone_index_parts: list[np.ndarray] = []
    bone_weight_parts: list[np.ndarray] = []
    any_skin = any(
        item.bone_indices is not None or item.bone_weights is not None
        for item in geometry_list
    )
    any_secondary_uvs = any(
        item.secondary_uvs is not None for item in geometry_list
    )
    any_colors = any(item.colors is not None for item in geometry_list)
    any_light_colors = any(
        item.light_colors is not None for item in geometry_list
    )
    any_light_tile_uvs = any(
        item.light_tile_uvs is not None for item in geometry_list
    )
    any_foliage_card_centers = any(
        item.foliage_card_centers is not None for item in geometry_list
    )
    any_foliage_card_offsets = any(
        item.foliage_card_offsets is not None for item in geometry_list
    )
    any_foliage_normals = any(
        item.foliage_normals is not None for item in geometry_list
    )
    any_foliage_runtime_words = any(
        item.foliage_runtime_words is not None for item in geometry_list
    )
    any_shrub_position_w = any(
        item.shrub_position_w is not None for item in geometry_list
    )
    any_shrub_height_weights = any(
        item.shrub_height_weights is not None for item in geometry_list
    )
    any_shrub_runtime_remap = any(
        item.shrub_runtime_remap is not None for item in geometry_list
    )
    vertex_offset = 0

    for geometry in geometry_list:
        positions = np.asarray(geometry.positions, dtype=np.float32)
        if not len(positions):
            continue
        raw_indices = np.asarray(geometry.indices, dtype=np.int64)
        triangle_count = len(raw_indices) // 3
        if not triangle_count:
            continue
        triangles = raw_indices[: triangle_count * 3].reshape(-1, 3)
        valid = np.all(
            (triangles >= 0) & (triangles < len(positions)),
            axis=1,
        )
        triangles = triangles[valid]
        if not len(triangles):
            continue
        positions_parts.append(positions)
        geometry_uvs = np.asarray(geometry.uvs, dtype=np.float32)
        uv_parts.append(geometry_uvs)
        if any_secondary_uvs:
            secondary_uv_parts.append(
                np.asarray(
                    (
                        geometry.secondary_uvs
                        if geometry.secondary_uvs is not None
                        else geometry_uvs
                    ),
                    dtype=np.float32,
                )
            )
        if any_colors:
            color_parts.append(
                np.asarray(
                    (
                        geometry.colors
                        if geometry.colors is not None
                        else np.ones((len(positions), 4), dtype=np.float32)
                    ),
                    dtype=np.float32,
                )
            )
        if any_light_colors:
            light_color_parts.append(
                np.asarray(
                    (
                        geometry.light_colors
                        if geometry.light_colors is not None
                        else np.ones((len(positions), 3), dtype=np.float32)
                    ),
                    dtype=np.float32,
                )
            )
        if any_light_tile_uvs:
            light_tile_uv_parts.append(
                (
                    geometry.light_tile_uvs.reshape(-1, 3, 2)[valid]
                    if geometry.light_tile_uvs is not None
                    else np.zeros((len(triangles), 3, 2), dtype=np.float32)
                ).reshape(-1, 2)
            )
        if any_foliage_card_centers:
            foliage_card_center_parts.append(
                np.asarray(
                    (
                        geometry.foliage_card_centers
                        if geometry.foliage_card_centers is not None
                        else np.zeros((len(positions), 3), dtype=np.float32)
                    ),
                    dtype=np.float32,
                )
            )
        if any_foliage_card_offsets:
            foliage_card_offset_parts.append(
                np.asarray(
                    (
                        geometry.foliage_card_offsets
                        if geometry.foliage_card_offsets is not None
                        else np.zeros((len(positions), 3), dtype=np.float32)
                    ),
                    dtype=np.float32,
                )
            )
        if any_foliage_normals:
            foliage_normal_parts.append(
                np.asarray(
                    (
                        geometry.foliage_normals
                        if geometry.foliage_normals is not None
                        else np.zeros((len(positions), 3), dtype=np.float32)
                    ),
                    dtype=np.float32,
                )
            )
        if any_foliage_runtime_words:
            foliage_runtime_word_parts.append(
                np.asarray(
                    (
                        geometry.foliage_runtime_words
                        if geometry.foliage_runtime_words is not None
                        else np.zeros((len(positions), 2), dtype=np.uint16)
                    ),
                    dtype=np.uint16,
                )
            )
        if any_shrub_position_w:
            shrub_position_w_parts.append(
                np.asarray(
                    (
                        geometry.shrub_position_w
                        if geometry.shrub_position_w is not None
                        else np.zeros(len(positions), dtype=np.int32)
                    ),
                    dtype=np.int32,
                )
            )
        if any_shrub_height_weights:
            shrub_height_weight_parts.append(
                np.asarray(
                    (
                        geometry.shrub_height_weights
                        if geometry.shrub_height_weights is not None
                        else np.zeros(len(positions), dtype=np.float32)
                    ),
                    dtype=np.float32,
                )
            )
        if any_shrub_runtime_remap:
            shrub_runtime_remap_parts.append(
                np.asarray(
                    (
                        geometry.shrub_runtime_remap
                        if geometry.shrub_runtime_remap is not None
                        else np.zeros(len(positions), dtype=np.uint16)
                    ),
                    dtype=np.uint16,
                )
            )
        face_parts.append(triangles.astype(np.int32) + vertex_offset)
        material_index = (
            geometry.shader_index
            if 0 <= geometry.shader_index < len(materials)
            else 0
        )
        material_parts.append(
            np.full(len(triangles), material_index, dtype=np.int32)
        )
        if any_skin:
            if (
                geometry.bone_indices is None
                or geometry.bone_weights is None
            ):
                if (
                    geometry.bone_indices is not None
                    or geometry.bone_weights is not None
                ):
                    raise ValueError(
                        "Mesh skinning requires both bone indices and weights"
                    )
                bone_index_parts.append(
                    np.zeros((len(positions), 4), dtype=np.uint16)
                )
                bone_weight_parts.append(
                    np.zeros((len(positions), 4), dtype=np.float32)
                )
            else:
                bone_index_parts.append(
                    np.asarray(geometry.bone_indices, dtype=np.uint16)
                )
                raw_weights = np.asarray(geometry.bone_weights)
                if np.issubdtype(raw_weights.dtype, np.integer):
                    normalized_weights = raw_weights.astype(np.float32) / float(
                        np.iinfo(raw_weights.dtype).max
                    )
                else:
                    normalized_weights = np.asarray(
                        raw_weights,
                        dtype=np.float32,
                    )
                bone_weight_parts.append(
                    normalized_weights
                )
        vertex_offset += len(positions)

    mesh = bpy.data.meshes.new(name)
    if not positions_parts:
        return _CombinedMesh(mesh, None, None)
    positions = np.concatenate(positions_parts)
    uvs = np.concatenate(uv_parts)
    secondary_uvs = (
        np.concatenate(secondary_uv_parts)
        if secondary_uv_parts
        else None
    )
    colors = np.concatenate(color_parts) if color_parts else None
    foliage_card_centers = (
        np.concatenate(foliage_card_center_parts)
        if foliage_card_center_parts
        else None
    )
    foliage_card_offsets = (
        np.concatenate(foliage_card_offset_parts)
        if foliage_card_offset_parts
        else None
    )
    foliage_normals = (
        np.concatenate(foliage_normal_parts)
        if foliage_normal_parts
        else None
    )
    foliage_runtime_words = (
        np.concatenate(foliage_runtime_word_parts)
        if foliage_runtime_word_parts
        else None
    )
    shrub_position_w = (
        np.concatenate(shrub_position_w_parts)
        if shrub_position_w_parts
        else None
    )
    shrub_height_weights = (
        np.concatenate(shrub_height_weight_parts)
        if shrub_height_weight_parts
        else None
    )
    shrub_runtime_remap = (
        np.concatenate(shrub_runtime_remap_parts)
        if shrub_runtime_remap_parts
        else None
    )
    faces = np.concatenate(face_parts)
    material_indices = np.concatenate(material_parts)

    mesh.vertices.add(len(positions))
    mesh.vertices.foreach_set("co", positions.reshape(-1))
    mesh.loops.add(faces.size)
    mesh.loops.foreach_set("vertex_index", faces.reshape(-1))
    mesh.polygons.add(len(faces))
    mesh.polygons.foreach_set(
        "loop_start", np.arange(len(faces), dtype=np.int32) * 3
    )
    mesh.polygons.foreach_set(
        "loop_total", np.full(len(faces), 3, dtype=np.int32)
    )
    mesh.polygons.foreach_set("material_index", material_indices)
    mesh.polygons.foreach_set(
        "use_smooth", np.ones(len(faces), dtype=np.bool_)
    )
    uv_layer = mesh.uv_layers.new(name="UVMap")
    loop_uvs = uvs[faces.reshape(-1)].copy()
    loop_uvs[:, 1] = 1.0 - loop_uvs[:, 1]
    if hasattr(uv_layer, "uv"):
        uv_layer.uv.foreach_set("vector", loop_uvs.reshape(-1))
    else:
        uv_layer.data.foreach_set("uv", loop_uvs.reshape(-1))
    if secondary_uvs is not None:
        secondary_uv_layer = mesh.uv_layers.new(name="LightmapUV")
        loop_secondary_uvs = secondary_uvs[faces.reshape(-1)].copy()
        loop_secondary_uvs[:, 1] = 1.0 - loop_secondary_uvs[:, 1]
        if hasattr(secondary_uv_layer, "uv"):
            secondary_uv_layer.uv.foreach_set(
                "vector",
                loop_secondary_uvs.reshape(-1),
            )
        else:
            secondary_uv_layer.data.foreach_set(
                "uv",
                loop_secondary_uvs.reshape(-1),
            )
    if colors is not None:
        color_attribute = mesh.color_attributes.new(
            name="InsomniacVertexColor",
            # Byte colors stop at 1, but painted light can go higher.
            type="FLOAT_COLOR" if colors.max() > 1.0 else "BYTE_COLOR",
            domain="POINT",
        )
        color_attribute.data.foreach_set("color", colors.reshape(-1))
    if light_tile_uv_parts:
        light_tile_uv_layer = mesh.uv_layers.new(name=_LIGHT_TILE_UV_MAP)
        light_tile_uv_layer.uv.foreach_set(
            "vector",
            np.concatenate(light_tile_uv_parts).reshape(-1),
        )
    if light_color_parts:
        attribute = mesh.attributes.new(
            name=_BAKED_LIGHT_ATTRIBUTE,
            type="FLOAT_VECTOR",
            domain="POINT",
        )
        attribute.data.foreach_set(
            "vector",
            np.concatenate(light_color_parts).reshape(-1),
        )
    if foliage_card_centers is not None:
        attribute = mesh.attributes.new(
            name="insomniac_foliage_center",
            type="FLOAT_VECTOR",
            domain="POINT",
        )
        attribute.data.foreach_set(
            "vector",
            foliage_card_centers.reshape(-1),
        )
    if foliage_card_offsets is not None:
        attribute = mesh.attributes.new(
            name="insomniac_foliage_corner_offset",
            type="FLOAT_VECTOR",
            domain="POINT",
        )
        attribute.data.foreach_set(
            "vector",
            foliage_card_offsets.reshape(-1),
        )
    if foliage_normals is not None:
        attribute = mesh.attributes.new(
            name="insomniac_foliage_normal",
            type="FLOAT_VECTOR",
            domain="POINT",
        )
        attribute.data.foreach_set("vector", foliage_normals.reshape(-1))
    if foliage_runtime_words is not None:
        for index in range(2):
            attribute = mesh.attributes.new(
                name=f"insomniac_foliage_runtime_word_{index}",
                type="INT",
                domain="POINT",
            )
            attribute.data.foreach_set(
                "value",
                foliage_runtime_words[:, index].astype(np.int32),
            )
    if (
        foliage_card_centers is not None
        or foliage_card_offsets is not None
        or foliage_normals is not None
        or foliage_runtime_words is not None
    ):
        mesh["insomniac_foliage_metadata_layout"] = (
            "CENTER_XYZ_METERS,CORNER_OFFSET_XYZ_METERS,"
            "NORMAL_R11G11B10_SNORM,RUNTIME_U16X2"
        )
        mesh["insomniac_foliage_runtime_billboarding"] = False
    if shrub_position_w is not None:
        attribute = mesh.attributes.new(
            name="insomniac_shrub_position_w",
            type="INT",
            domain="POINT",
        )
        attribute.data.foreach_set("value", shrub_position_w)
    if shrub_height_weights is not None:
        attribute = mesh.attributes.new(
            name="insomniac_shrub_height_weight",
            type="FLOAT",
            domain="POINT",
        )
        attribute.data.foreach_set("value", shrub_height_weights)
    if shrub_runtime_remap is not None:
        attribute = mesh.attributes.new(
            name="insomniac_shrub_runtime_remap",
            type="INT",
            domain="POINT",
        )
        attribute.data.foreach_set(
            "value",
            shrub_runtime_remap.astype(np.int32),
        )
    if (
        shrub_position_w is not None
        or shrub_height_weights is not None
        or shrub_runtime_remap is not None
    ):
        mesh["insomniac_shrub_metadata_layout"] = (
            "POSITION_W_I16,HEIGHT_WEIGHT_F16,RUNTIME_REMAP_LE_U16"
        )
        mesh["insomniac_shrub_runtime_wind"] = False
    for material in materials:
        mesh.materials.append(material)
    mesh.update(calc_edges=True)
    mesh.validate(clean_customdata=False)
    if foliage_normals is not None:
        custom_normals = foliage_normals.copy()
        lengths = np.linalg.norm(custom_normals, axis=1)
        valid = lengths > np.finfo(np.float32).eps
        custom_normals[valid] /= lengths[valid, np.newaxis]
        mesh.normals_split_custom_set_from_vertices(custom_normals)
        mesh.update()

    bone_indices = (
        np.concatenate(bone_index_parts) if bone_index_parts else None
    )
    bone_weights = (
        np.concatenate(bone_weight_parts) if bone_weight_parts else None
    )
    return _CombinedMesh(mesh, bone_indices, bone_weights)


def _create_armature(
    context: bpy.types.Context,
    name: str,
    skeleton: Skeleton,
    collection: bpy.types.Collection,
) -> bpy.types.Object:
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    armature_data = bpy.data.armatures.new(name)
    armature = bpy.data.objects.new(name, armature_data)
    collection.objects.link(armature)
    context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones: list[bpy.types.EditBone] = []
    for index, world in enumerate(skeleton.bind_world):
        source_bone = skeleton.bones[index]
        bone = armature_data.edit_bones.new(_bone_name(index))
        matrix = Matrix(np.asarray(world, dtype=np.float64).tolist())
        head = matrix.translation
        direction = matrix.to_3x3().col[1].normalized()
        child_index = source_bone.child_index
        if source_bone.has_child(index, skeleton.bone_count):
            child_head = Vector(skeleton.bind_world[child_index, :3, 3])
            length = max((child_head - head).length, 0.01)
        else:
            length = 0.05
        bone.head = head
        bone.tail = head + direction * length
        bone.matrix = matrix
        bone.length = length
        bone.inherit_scale = (
            "FULL" if source_bone.inherits_scale else "NONE"
        )
        edit_bones.append(bone)
    for index, source_bone in enumerate(skeleton.bones):
        if source_bone.has_parent(index, skeleton.bone_count):
            edit_bones[index].parent = edit_bones[source_bone.parent_index]
            edit_bones[index].use_connect = False
    bpy.ops.object.mode_set(mode="OBJECT")
    for index, source_bone in enumerate(skeleton.bones):
        data_bone = armature_data.bones[_bone_name(index)]
        data_bone["insomniac_bone_index"] = index
        data_bone["insomniac_flags"] = source_bone.flags
    armature["insomniac_scale_shift"] = skeleton.scale_shift
    armature["insomniac_translation_shift"] = skeleton.translation_shift
    return armature


def _assign_skin(
    mesh_object: bpy.types.Object,
    skeleton: Skeleton,
    bone_indices: np.ndarray | None,
    bone_weights: np.ndarray | None,
) -> None:
    if bone_indices is None or bone_weights is None:
        return
    groups = [
        mesh_object.vertex_groups.new(name=_bone_name(index))
        for index in range(skeleton.bone_count)
    ]
    for bone_index, group in enumerate(groups):
        vertex_slots = np.argwhere(
            (bone_indices == bone_index) & (bone_weights > 0)
        )
        if not len(vertex_slots):
            continue
        vertices = vertex_slots[:, 0]
        weights = bone_weights[vertices, vertex_slots[:, 1]]
        for raw_weight in np.unique(weights):
            selected = np.unique(vertices[weights == raw_weight])
            group.add(
                selected.astype(int).tolist(),
                float(raw_weight),
                "REPLACE",
            )


def _create_actions(
    context: bpy.types.Context,
    armature: bpy.types.Object,
    skeleton: Skeleton,
    clips: list[DecodedClip],
    *,
    created_actions: list[bpy.types.Action] | None = None,
) -> int:
    if not clips:
        return 0
    armature.animation_data_create()
    order = _bone_order(skeleton)
    source_bind_inverses = [
        Matrix(np.asarray(world, dtype=np.float64).tolist())
        for world in skeleton.bind_world_inverse
    ]
    blender_rest = [
        armature.data.bones[_bone_name(index)].matrix_local.copy()
        for index in range(skeleton.bone_count)
    ]
    data_bones = [
        armature.data.bones[_bone_name(index)]
        for index in range(skeleton.bone_count)
    ]
    pose_bones = [
        armature.pose.bones[_bone_name(index)]
        for index in range(skeleton.bone_count)
    ]
    scene_fps = max(context.scene.render.fps, 1)
    original_frame = context.scene.frame_current
    armature.animation_data.action = None
    for clip in clips:
        action = bpy.data.actions.new(
            name=f"{armature.name}_{_safe_name(clip.name)}"
        )
        if created_actions is not None:
            created_actions.append(action)
        action.use_fake_user = True
        action["insomniac_frame_rate"] = clip.frame_rate
        action["insomniac_looping"] = clip.looping
        action["insomniac_additive_source"] = clip.additive
        if clip.overlay_base_name is not None:
            action["insomniac_overlay_baked"] = True
            action["insomniac_overlay_base"] = clip.overlay_base_name
        slot = action.slots.new("OBJECT", armature.name)
        action.slots.active = slot
        layer = action.layers.new("Animation")
        strip = layer.strips.new(type="KEYFRAME")
        channelbag = strip.channelbags.new(slot)
        for pose_bone in armature.pose.bones:
            pose_bone.rotation_mode = "QUATERNION"
            pose_bone.matrix_basis.identity()

        frame_count = clip.frame_count
        frames = (
            1.0
            + np.arange(frame_count, dtype=np.float64)
            * scene_fps
            / clip.frame_rate
        )
        locations = np.empty(
            (frame_count, skeleton.bone_count, 3),
            dtype=np.float32,
        )
        rotations = np.empty(
            (frame_count, skeleton.bone_count, 4),
            dtype=np.float32,
        )
        scales = np.empty(
            (frame_count, skeleton.bone_count, 3),
            dtype=np.float32,
        )
        animated_order = _required_bone_order(
            skeleton,
            order,
            clip.animated_bones,
        )
        absolute: list[Matrix] = [Matrix.Identity(4)] * skeleton.bone_count
        blender_pose: list[Matrix] = [Matrix.Identity(4)] * skeleton.bone_count
        for frame_index in range(frame_count):
            unscaled_absolute: list[Matrix | None] = (
                [None] * skeleton.bone_count
            )
            frame_order = order if frame_index == 0 else animated_order
            for bone_index in frame_order:
                translation = Vector(
                    clip.translations[frame_index, bone_index]
                )
                xyzw = clip.rotations_xyzw[frame_index, bone_index]
                rotation = Quaternion(
                    (
                        float(xyzw[3]),
                        float(xyzw[0]),
                        float(xyzw[1]),
                        float(xyzw[2]),
                    )
                )
                scale = Vector(clip.scales[frame_index, bone_index])
                local = Matrix.LocRotScale(translation, rotation, scale)
                source_bone = skeleton.bones[bone_index]
                if source_bone.has_parent(bone_index, skeleton.bone_count):
                    parent_index = source_bone.parent_index
                    parent_matrix = absolute[parent_index]
                    if not source_bone.inherits_scale:
                        parent_matrix = unscaled_absolute[parent_index]
                        if parent_matrix is None:
                            source_parent = absolute[parent_index]
                            parent_matrix = Matrix.LocRotScale(
                                source_parent.translation,
                                source_parent.to_quaternion(),
                                Vector((1.0, 1.0, 1.0)),
                            )
                            unscaled_absolute[parent_index] = parent_matrix
                    absolute[bone_index] = parent_matrix @ local
                else:
                    absolute[bone_index] = local
                blender_pose[bone_index] = (
                    absolute[bone_index]
                    @ source_bind_inverses[bone_index]
                    @ blender_rest[bone_index]
                )
                if (
                    frame_index > 0
                    and not clip.animated_bones[bone_index]
                ):
                    continue
                data_bone = data_bones[bone_index]
                pose_bone = pose_bones[bone_index]
                if source_bone.has_parent(
                    bone_index,
                    skeleton.bone_count,
                ):
                    parent_index = source_bone.parent_index
                    pose_bone.matrix_basis = (
                        data_bone.convert_local_to_pose(
                            matrix=blender_pose[bone_index],
                            matrix_local=blender_rest[bone_index],
                            parent_matrix=blender_pose[parent_index],
                            parent_matrix_local=blender_rest[parent_index],
                            invert=True,
                        )
                    )
                else:
                    pose_bone.matrix_basis = (
                        data_bone.convert_local_to_pose(
                            matrix=blender_pose[bone_index],
                            matrix_local=blender_rest[bone_index],
                            invert=True,
                        )
                    )
                locations[frame_index, bone_index] = pose_bone.location
                rotations[frame_index, bone_index] = (
                    pose_bone.rotation_quaternion
                )
                scales[frame_index, bone_index] = pose_bone.scale

        _align_quaternion_signs(rotations, clip.animated_bones)
        location_defaults, location_constants = _action_curve_masks(
            locations,
            (0.0, 0.0, 0.0),
            clip.animated_bones,
        )
        rotation_defaults, rotation_constants = _action_curve_masks(
            rotations,
            (1.0, 0.0, 0.0, 0.0),
            clip.animated_bones,
        )
        scale_defaults, scale_constants = _action_curve_masks(
            scales,
            (1.0, 1.0, 1.0),
            clip.animated_bones,
        )
        for bone_index, pose_bone in enumerate(pose_bones):
            sample_count = (
                frame_count if clip.animated_bones[bone_index] else 1
            )
            if not sample_count:
                continue
            group = _write_action_curves(
                channelbag,
                None,
                pose_bone.name,
                pose_bone.path_from_id("location"),
                frames[:sample_count],
                locations[:sample_count, bone_index],
                (0.0, 0.0, 0.0),
                location_defaults[bone_index],
                location_constants[bone_index],
            )
            group = _write_action_curves(
                channelbag,
                group,
                pose_bone.name,
                pose_bone.path_from_id("rotation_quaternion"),
                frames[:sample_count],
                rotations[:sample_count, bone_index],
                (1.0, 0.0, 0.0, 0.0),
                rotation_defaults[bone_index],
                rotation_constants[bone_index],
            )
            _write_action_curves(
                channelbag,
                group,
                pose_bone.name,
                pose_bone.path_from_id("scale"),
                frames[:sample_count],
                scales[:sample_count, bone_index],
                (1.0, 1.0, 1.0),
                scale_defaults[bone_index],
                scale_constants[bone_index],
            )
        action.frame_range = (float(frames[0]), float(frames[-1]))
    armature.animation_data.action = None
    for pose_bone in armature.pose.bones:
        pose_bone.matrix_basis.identity()
        pose_bone.select = True
    context.scene.frame_set(original_frame)
    context.view_layer.update()
    return len(clips)


def _align_quaternion_signs(
    rotations: np.ndarray,
    animated_bones: np.ndarray,
) -> None:
    """Keep each key in the same hemisphere as the one before, in place.

    ``q`` and ``-q`` are one rotation, and Blender picks the sign per key when
    it decomposes a pose matrix. Interpolating between opposite signs swings a
    bone through a wrong pose whenever a frame falls between two keys. Rows of
    bones that are not animated are uninitialized and stay untouched.
    """

    animated = np.flatnonzero(animated_bones)
    if len(rotations) < 2 or not len(animated):
        return
    keys = rotations[:, animated]
    dots = np.sum(keys[1:] * keys[:-1], axis=-1)
    signs = np.cumprod(np.where(dots < 0.0, -1.0, 1.0), axis=0)
    keys[1:] *= signs[..., None]
    rotations[:, animated] = keys


def _action_curve_masks(
    values: np.ndarray,
    defaults: tuple[float, ...],
    animated_bones: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    defaults_array = np.asarray(defaults, dtype=values.dtype)
    default_mask = (
        np.abs(values[0] - defaults_array) <= _ACTION_VALUE_EPSILON
    )
    constant_mask = np.ones_like(default_mask)
    if np.any(animated_bones):
        animated_values = values[:, animated_bones]
        default_mask[animated_bones] = np.all(
            np.abs(animated_values - defaults_array)
            <= _ACTION_VALUE_EPSILON,
            axis=0,
        )
        constant_mask[animated_bones] = np.all(
            np.abs(animated_values - animated_values[:1])
            <= _ACTION_VALUE_EPSILON,
            axis=0,
        )
    return default_mask, constant_mask


def _tag_action(
    action: bpy.types.Action,
    reader: Resistance2Reader,
    asset: MobyAsset,
    clip: DecodedClip,
    clip_index: int,
) -> None:
    action["insomniac_game"] = _reader_game_id(reader)
    action["insomniac_asset_kind"] = "ANIMATION"
    action["insomniac_source_moby_tuid"] = f"0x{asset.tuid:016X}"
    action["insomniac_source_moby_name"] = asset.name
    action["insomniac_animation_index"] = clip_index
    action["insomniac_animation_name"] = clip.name


def _write_action_curves(
    channelbag: bpy.types.ActionChannelbag,
    group: bpy.types.ActionGroup | None,
    group_name: str,
    data_path: str,
    frames: np.ndarray,
    values: np.ndarray,
    defaults: tuple[float, ...],
    default_mask: np.ndarray,
    constant_mask: np.ndarray,
) -> bpy.types.ActionGroup | None:
    for component, _default in enumerate(defaults):
        component_values = values[:, component]
        if default_mask[component]:
            continue
        if constant_mask[component]:
            component_frames = frames[:1]
            component_values = component_values[:1]
        else:
            component_frames = frames
        if group is None:
            group = channelbag.groups.new(group_name)
        coordinates = np.column_stack((component_frames, component_values))
        interpolation = np.full(
            len(component_frames),
            _LINEAR_INTERPOLATION,
            dtype=np.int32,
        )
        fcurve = channelbag.fcurves.new(data_path, index=component)
        fcurve.group = group
        fcurve.keyframe_points.add(len(component_frames))
        fcurve.keyframe_points.foreach_set("co", coordinates.reshape(-1))
        fcurve.keyframe_points.foreach_set(
            "interpolation",
            interpolation,
        )
        fcurve.update()
    return group


def _bone_order(skeleton: Skeleton) -> list[int]:
    order: list[int] = []
    visited: set[int] = set()

    def visit(index: int) -> None:
        if index in visited:
            return
        bone = skeleton.bones[index]
        if bone.has_parent(index, skeleton.bone_count):
            visit(bone.parent_index)
        visited.add(index)
        order.append(index)

    for index in range(skeleton.bone_count):
        visit(index)
    return order


def _required_bone_order(
    skeleton: Skeleton,
    order: list[int],
    animated_bones: np.ndarray,
) -> list[int]:
    required = set(np.flatnonzero(animated_bones).tolist())
    pending = list(required)
    while pending:
        index = pending.pop()
        bone = skeleton.bones[index]
        if (
            bone.has_parent(index, skeleton.bone_count)
            and bone.parent_index not in required
        ):
            required.add(bone.parent_index)
            pending.append(bone.parent_index)
    return [index for index in order if index in required]


def _set_local_matrix(obj: bpy.types.Object, matrix: np.ndarray) -> None:
    """Set a parent-relative matrix without losing shear.

    Blender stores an object transform as location, rotation, and scale, so
    assigning a sheared matrix drops the shear. Only then, the remainder goes
    into the parent inverse; the transform fields stay meaningful.
    """

    values = np.asarray(matrix, dtype=np.float64)
    obj.matrix_local = Matrix(values.tolist())
    lengths = np.linalg.norm(values[:3, :3], axis=0)
    if not np.all(lengths):
        return
    axes = values[:3, :3] / lengths
    shear = max(
        abs(axes[:, 0] @ axes[:, 1]),
        abs(axes[:, 0] @ axes[:, 2]),
        abs(axes[:, 1] @ axes[:, 2]),
    )
    if shear <= _SHEAR_EPSILON:
        return
    basis = np.asarray(obj.matrix_basis, dtype=np.float64)
    obj.matrix_parent_inverse = Matrix(
        (values @ np.linalg.inv(basis)).tolist()
    )


def _create_instance_object(
    collection: bpy.types.Collection,
    instance: PlacedInstance,
    mesh: bpy.types.Mesh,
    root: bpy.types.Object,
    *,
    kind: str,
) -> bpy.types.Object:
    name = _safe_name(instance.name) or f"{kind}_{instance.instance_tuid:016X}"
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj.parent = root
    _set_local_matrix(obj, instance.matrix)
    obj["insomniac_asset_tuid"] = f"0x{instance.asset_tuid:016X}"
    obj["insomniac_instance_tuid"] = f"0x{instance.instance_tuid:016X}"
    obj["insomniac_asset_kind"] = kind
    if instance.group:
        obj["insomniac_group"] = instance.group
    if instance.lightmap_index is not None:
        obj["insomniac_lightmap_index"] = instance.lightmap_index
    lightmap_scale = getattr(instance, "lightmap_scale", None)
    if lightmap_scale is not None:
        obj["insomniac_lightmap_scale"] = lightmap_scale
    source_guid = getattr(instance, "source_guid", None)
    if source_guid:
        obj["insomniac_source_guid"] = source_guid
    class_id = getattr(instance, "class_id", None)
    if class_id is not None:
        obj["insomniac_class_id"] = class_id
    class_name = getattr(instance, "class_name", None)
    if class_name:
        obj["insomniac_class_name"] = class_name
    return obj


def _store_mesh_source_name(
    mesh: bpy.types.Mesh,
    reader,
    kind: AssetKind,
    tuid: int,
) -> None:
    """Record a retail prototype path on a level mesh when one is proven."""

    if not getattr(reader, "provides_source_names", False):
        return
    try:
        name = reader.read_asset_name(kind, tuid)
    except InsomniacError:
        return
    if name and "/" in name:
        mesh["insomniac_source_name"] = name


def _import_gameplay_context(
    region_collection: bpy.types.Collection,
    region: GameplayRegion,
    root: bpy.types.Object,
) -> int:
    object_count = 0
    if region.paths:
        path_collection = _child_collection(region_collection, "Paths")
        path_collection.hide_render = True
        for path in region.paths:
            obj = _create_gameplay_path(path_collection, path, root)
            _apply_gameplay_source_name(obj, path)
            object_count += 1

    if region.triggers:
        trigger_collection = _child_collection(
            region_collection,
            "Trigger Volumes",
        )
        trigger_collection.hide_render = True
        display_types = {
            0: "CUBE",
            1: "SPHERE",
            2: "CIRCLE",
            3: "SPHERE",
        }
        shape_names = {
            0: "CUBOID",
            1: "SPHERE",
            2: "CYLINDER",
            3: "PILL",
        }
        for trigger in region.triggers:
            obj = _create_gameplay_empty(
                trigger_collection,
                f"Trigger_{trigger.index:04X}",
                root,
                trigger.matrix,
                kind="TRIGGER",
                source_group="Trigger Volumes",
                index=trigger.index,
                display_type=display_types[trigger.shape_kind],
                display_size=trigger.half_extent,
            )
            obj["insomniac_shape_kind"] = shape_names[trigger.shape_kind]
            obj["insomniac_shape_kind_id"] = trigger.shape_kind
            _apply_gameplay_source_name(obj, trigger)
            object_count += 1

    if region.clues:
        clue_collection = _child_collection(region_collection, "Clues")
        clue_collection.hide_render = True
        for clue in region.clues:
            obj = _create_gameplay_clue(clue_collection, clue, region, root)
            _apply_gameplay_source_name(obj, clue)
            object_count += 1

    if region.controllers:
        controller_collection = _child_collection(
            region_collection,
            "Controllers",
        )
        controller_collection.hide_render = True
        for controller in region.controllers:
            obj = _create_gameplay_marker(
                controller_collection,
                controller,
                root,
                kind="CONTROLLER",
                source_group="Controllers",
                prefix="Controller",
            )
            _apply_gameplay_source_name(obj, controller)
            object_count += 1

    if region.clue_groups:
        scent_collection = _child_collection(region_collection, "Scents")
        scent_collection.hide_render = True
        for group in region.clue_groups:
            obj = _create_gameplay_clue_group(
                scent_collection,
                group,
                region,
                root,
            )
            _apply_gameplay_source_name(obj, group)
            object_count += 1

    if region.effects:
        effect_collection = _child_collection(region_collection, "Effects")
        effect_collection.hide_render = True
        for effect in region.effects:
            obj = _create_gameplay_effect(
                effect_collection,
                effect,
                root,
            )
            _apply_gameplay_source_name(obj, effect)
            object_count += 1

    if region.markers:
        marker_collection = _child_collection(region_collection, "Markers")
        marker_collection.hide_render = True
        for marker in region.markers:
            obj = _create_gameplay_marker(
                marker_collection,
                marker,
                root,
            )
            _apply_gameplay_source_name(obj, marker)
            object_count += 1

    if region.moby_groups:
        group_collection = _child_collection(
            region_collection,
            "Moby Groups",
        )
        group_collection.hide_render = True
        for group in region.moby_groups:
            obj = _create_gameplay_moby_group(
                group_collection,
                group,
                region,
                root,
            )
            _apply_gameplay_source_name(obj, group)
            object_count += 1

    if region.areas:
        area_collection = _child_collection(region_collection, "Areas")
        area_collection.hide_render = True
        for area in region.areas:
            obj = _create_gameplay_area(
                area_collection,
                area,
                region,
                root,
            )
            _apply_gameplay_source_name(obj, area)
            object_count += 1
    return object_count


def _apply_gameplay_source_name(obj: bpy.types.Object, item) -> None:
    """Rename a gameplay context object to its proven retail name."""

    source_name = getattr(item, "source_name", None)
    if source_name:
        obj.name = _safe_name(source_name)
        if obj.data is not None:
            obj.data.name = obj.name
        obj["insomniac_source_name"] = source_name
    source_guid = getattr(item, "source_guid", None)
    if source_guid:
        obj["insomniac_source_guid"] = source_guid


def _tag_gameplay_object(
    obj: bpy.types.Object,
    *,
    kind: str,
    source_group: str,
    index: int,
) -> None:
    obj.hide_render = True
    obj.show_in_front = True
    obj["insomniac_gameplay_kind"] = kind
    obj["insomniac_source_group"] = source_group
    obj["insomniac_gameplay_index"] = index


def _create_gameplay_empty(
    collection: bpy.types.Collection,
    name: str,
    root: bpy.types.Object,
    matrix: np.ndarray,
    *,
    kind: str,
    source_group: str,
    index: int,
    display_type: str,
    display_size: float = 0.5,
) -> bpy.types.Object:
    obj = bpy.data.objects.new(_safe_name(name), None)
    collection.objects.link(obj)
    obj.parent = root
    _set_local_matrix(obj, matrix)
    obj.empty_display_type = display_type
    obj.empty_display_size = display_size
    _tag_gameplay_object(
        obj,
        kind=kind,
        source_group=source_group,
        index=index,
    )
    return obj


def _create_gameplay_path(
    collection: bpy.types.Collection,
    path: GameplayPath,
    root: bpy.types.Object,
) -> bpy.types.Object:
    name = f"Path_{path.index:04X}"
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    if len(path.points):
        spline = curve.splines.new("POLY")
        spline.points.add(len(path.points) - 1)
        coordinates = np.column_stack(
            (
                np.asarray(path.points, dtype=np.float32),
                np.ones(len(path.points), dtype=np.float32),
            )
        )
        spline.points.foreach_set("co", coordinates.ravel())
    obj = bpy.data.objects.new(name, curve)
    collection.objects.link(obj)
    obj.parent = root
    obj.display_type = "WIRE"
    _tag_gameplay_object(
        obj,
        kind="PATH",
        source_group="Paths",
        index=path.index,
    )
    obj["insomniac_point_count"] = len(path.points)
    if path.flags is not None:
        obj["insomniac_path_flags"] = path.flags
    if path.length is not None:
        obj["insomniac_path_length"] = path.length
    return obj


def _create_gameplay_effect(
    collection: bpy.types.Collection,
    effect: GameplayEffect,
    root: bpy.types.Object,
) -> bpy.types.Object:
    obj = _create_gameplay_empty(
        collection,
        f"Effect_{effect.index:04X}_{effect.effect_class:04X}",
        root,
        effect.matrix,
        kind="EFFECT",
        source_group="Effects",
        index=effect.index,
        display_type="SPHERE",
    )
    obj["insomniac_effect_class"] = effect.effect_class
    obj["insomniac_effect_flags"] = effect.flags
    obj["insomniac_payload_size"] = effect.payload_size
    return obj


def _create_gameplay_marker(
    collection: bpy.types.Collection,
    marker: GameplayMarker,
    root: bpy.types.Object,
    *,
    kind: str = "MARKER",
    source_group: str = "Markers",
    prefix: str = "Marker",
) -> bpy.types.Object:
    obj = _create_gameplay_empty(
        collection,
        f"{prefix}_{marker.index:04X}_{marker.marker_class:04X}",
        root,
        marker.matrix,
        kind=kind,
        source_group=source_group,
        index=marker.index,
        display_type="CUBE",
    )
    obj["insomniac_marker_class"] = marker.marker_class
    marker_class_name = getattr(marker, "class_name", None)
    if marker_class_name:
        obj["insomniac_class_name"] = marker_class_name
    obj["insomniac_payload_size"] = marker.payload_size
    obj["insomniac_source_scale"] = marker.scale
    return obj


def _create_gameplay_clue(
    collection: bpy.types.Collection,
    clue: GameplayClue,
    region: GameplayRegion,
    root: bpy.types.Object,
) -> bpy.types.Object:
    """A Clue sits on its volume; its axes span the volume's extents."""

    volume = region.triggers[clue.trigger_index]
    obj = _create_gameplay_empty(
        collection,
        f"Clue_{clue.index:04X}_{clue.class_id:04X}",
        root,
        volume.matrix,
        kind="CLUE",
        source_group="Clues",
        index=clue.index,
        display_type="PLAIN_AXES",
        display_size=volume.half_extent,
    )
    obj["insomniac_class_id"] = clue.class_id
    if clue.class_name:
        obj["insomniac_class_name"] = clue.class_name
    obj["insomniac_trigger_index"] = clue.trigger_index
    if volume.source_name:
        obj["insomniac_trigger_name"] = volume.source_name
    obj["insomniac_payload_size"] = clue.payload_size
    return obj


def _create_gameplay_clue_group(
    collection: bpy.types.Collection,
    group: GameplayClueGroup,
    region: GameplayRegion,
    root: bpy.types.Object,
) -> bpy.types.Object:
    matrix = np.identity(4, dtype=np.float32)
    if group.clue_indices:
        matrix[:3, 3] = np.mean(
            [
                region.triggers[
                    region.clues[index].trigger_index
                ].matrix[:3, 3]
                for index in group.clue_indices
            ],
            axis=0,
        )
    obj = _create_gameplay_empty(
        collection,
        f"Scent_{group.index:04X}",
        root,
        matrix,
        kind="CLUE_GROUP",
        source_group="Scents",
        index=group.index,
        display_type="PLAIN_AXES",
    )
    obj["insomniac_clue_indices"] = json.dumps(group.clue_indices)
    obj["insomniac_member_count"] = len(group.clue_indices)
    return obj


def _create_gameplay_moby_group(
    collection: bpy.types.Collection,
    group: GameplayMobyGroup,
    region: GameplayRegion,
    root: bpy.types.Object,
) -> bpy.types.Object:
    matrix = np.identity(4, dtype=np.float32)
    if group.moby_indices:
        positions = [
            region.moby_instances[index].matrix[:3, 3]
            for index in group.moby_indices
        ]
        matrix[:3, 3] = np.mean(positions, axis=0)
    obj = _create_gameplay_empty(
        collection,
        f"MobyGroup_{group.index:04X}",
        root,
        matrix,
        kind="MOBY_GROUP",
        source_group="Moby Groups",
        index=group.index,
        display_type="PLAIN_AXES",
    )
    obj["insomniac_moby_indices"] = json.dumps(group.moby_indices)
    obj["insomniac_member_count"] = len(group.moby_indices)
    return obj


def _create_gameplay_area(
    collection: bpy.types.Collection,
    area: GameplayArea,
    region: GameplayRegion,
    root: bpy.types.Object,
) -> bpy.types.Object:
    positions: list[np.ndarray] = []
    for path_index in area.path_indices:
        positions.extend(region.paths[path_index].points)
    positions.extend(
        region.triggers[trigger_index].matrix[:3, 3]
        for trigger_index in area.trigger_indices
    )
    matrix = np.identity(4, dtype=np.float32)
    if positions:
        matrix[:3, 3] = np.mean(positions, axis=0)
    obj = _create_gameplay_empty(
        collection,
        area.name or f"Area_{area.index:04X}",
        root,
        matrix,
        kind="AREA",
        source_group="Areas",
        index=area.index,
        display_type="CUBE",
        display_size=0.75,
    )
    obj["insomniac_area_name"] = area.name
    obj["insomniac_area_flags"] = area.flags
    obj["insomniac_path_indices"] = json.dumps(area.path_indices)
    obj["insomniac_trigger_indices"] = json.dumps(area.trigger_indices)
    return obj


def _bone_name(index: int) -> str:
    return f"bone_{index:03d}"


def _srgb_to_linear(values: np.ndarray) -> np.ndarray:
    return np.where(
        values <= 0.04045,
        values / 12.92,
        ((values + 0.055) / 1.055) ** 2.4,
    )


def _stable_color(value: int) -> tuple[float, float, float]:
    return (
        0.2 + ((value >> 0) & 0xFF) / 510.0,
        0.2 + ((value >> 8) & 0xFF) / 510.0,
        0.2 + ((value >> 16) & 0xFF) / 510.0,
    )


def _safe_name(value: str) -> str:
    leaf = value.replace("\\", "/").rstrip("/").split("/")[-1]
    cleaned = re.sub(r"[^A-Za-z0-9_. -]+", "_", leaf).strip(" .")
    return cleaned[:63] or "InsomniacAsset"


class PureName(str):
    def __new__(cls, value: str):
        return super().__new__(cls, _safe_name(value))
