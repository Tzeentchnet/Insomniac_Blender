from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

import numpy as np
from numpy.typing import NDArray

# Shared by TOD, RFoM, R2, and R3: glows, beams, energy shields, lenses, and
# the clear shells over character eyes.
BLEND_MODE_ADDITIVE = 2
# Overlay and Scunge: dirt, moss, decals, and roads that lie on an opaque
# surface, often on exactly the same triangles.
BLEND_MODES_OVERLAY = frozenset((1, 3))

FloatArray = NDArray[np.float32]
IntArray = NDArray[np.int32]
UInt16Array = NDArray[np.uint16]
UInt8Array = NDArray[np.uint8]


class AssetKind(Enum):
    SHADER = (0x1D100, "shaders.dat")
    TEXTURE = (0x1D180, "textures.dat")
    HIGH_MIP = (0x1D1C0, "highmips.dat")
    CUBEMAP = (0x1D200, "cubemaps.dat")
    TIE = (0x1D300, "ties.dat")
    FOLIAGE = (0x1D400, "foliages.dat")
    SHRUB = (0x1D500, "shrubs.dat")
    MOBY = (0x1D600, "mobys.dat")
    ANIMSET = (0x1D700, "animsets.dat")
    CINEMATIC = (0x1D800, "cinematics.dat")
    ZONE = (0x1DA00, "zones.dat")
    LIGHTING = (0x1DB00, "lighting.dat")
    HIGHLIGHT = (0x1DB80, "highlight.dat")

    @property
    def section_id(self) -> int:
        return self.value[0]

    @property
    def filename(self) -> str:
        return self.value[1]


@dataclass(frozen=True, slots=True)
class AssetPointer:
    tuid: int
    offset: int
    length: int


@dataclass(frozen=True, slots=True)
class SourceSummary:
    counts: dict[AssetKind, int]
    resource_prefix: str


@dataclass(frozen=True, slots=True)
class Bone:
    flags: int
    parent_index: int
    child_index: int
    sibling_index: int

    @property
    def inherits_scale(self) -> bool:
        return not bool(self.flags & 0x01)

    def has_parent(self, own_index: int, bone_count: int) -> bool:
        return (
            self.parent_index >= 0
            and self.parent_index != own_index
            and self.parent_index < bone_count
        )

    def has_child(self, own_index: int, bone_count: int) -> bool:
        return (
            self.child_index > 0
            and self.child_index != own_index
            and self.child_index < bone_count
        )


@dataclass(slots=True)
class Skeleton:
    root_bone: int
    bones: tuple[Bone, ...]
    bind_local: FloatArray
    bind_world: FloatArray
    bind_world_inverse: FloatArray
    scale_shift: int
    translation_shift: int

    @property
    def bone_count(self) -> int:
        return len(self.bones)


@dataclass(frozen=True, slots=True)
class UvAnimation:
    """Scrolling and rotating UVs, in source UV space.

    ``u' = R(angle) (u, v) + scroll * t`` with ``angle = rotation * t`` and
    ``t`` in seconds; the rotation is about UV (0, 0).
    """

    scroll_u: float
    scroll_v: float
    rotation: float


@dataclass(slots=True)
class MeshGeometry:
    shader_index: int
    positions: FloatArray
    uvs: FloatArray
    indices: IntArray
    secondary_uvs: FloatArray | None = None
    colors: FloatArray | None = None
    # Baked RGB light of each vertex, relative to the level's bright areas.
    light_colors: FloatArray | None = None
    # UV of each triangle corner in the light tile of a placement, V up.
    light_tile_uvs: FloatArray | None = None
    foliage_card_centers: FloatArray | None = None
    foliage_card_offsets: FloatArray | None = None
    foliage_normals: FloatArray | None = None
    foliage_runtime_words: UInt16Array | None = None
    shrub_position_w: IntArray | None = None
    shrub_height_weights: FloatArray | None = None
    shrub_runtime_remap: UInt16Array | None = None
    bone_indices: UInt16Array | None = None
    bone_weights: FloatArray | UInt8Array | None = None
    segment_index: int = 0
    is_damage_permutation: bool = False
    lod_level: int = 0
    uv_animation: UvAnimation | None = None


@dataclass(slots=True)
class CollisionPrimitive:
    kind: int
    bone_index: int | None
    data: FloatArray


@dataclass(slots=True)
class CollisionMesh:
    positions: FloatArray
    indices: IntArray
    face_types: UInt8Array


@dataclass(slots=True)
class MobyAsset:
    tuid: int
    name: str
    meshes: list[MeshGeometry]
    bounding_sphere: tuple[float, float, float, float]
    shader_tuids: tuple[int, ...]
    skeleton: Skeleton | None
    animset_hash: int | None
    bind_pose_inverse_offset: int
    collision_primitives: tuple[CollisionPrimitive, ...] = ()
    collision_meshes: tuple[CollisionMesh, ...] = ()
    customization_segments: tuple[int, ...] = ()
    default_draw_mask: int | None = None


@dataclass(slots=True)
class TieAsset:
    tuid: int
    meshes: list[MeshGeometry]
    shader_tuids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ShaderInfo:
    tuid: int
    albedo_texture_id: int | None
    normal_texture_id: int | None
    specular_texture_id: int | None
    detail_texture_id: int | None
    lookup_path: str | None = None
    texture_lookup_paths: tuple[
        str | None,
        str | None,
        str | None,
        str | None,
    ] = (None, None, None, None)
    extra_texture_ids: tuple[int | None, ...] = ()
    extra_texture_lookup_paths: tuple[str | None, ...] = ()
    texture_map_indices: tuple[int, ...] = ()
    material_pre_control_values: tuple[int, ...] = ()
    material_program_tuid: int | None = None
    material_word: int | None = None
    material_values: tuple[tuple[float, float, float, float], ...] = ()
    material_tail_values: tuple[float, ...] = ()
    # (vector, component) of the detail-map UV tiling in material_values:
    # +0x68 on R2/R3; TOD keeps it at +0x58.
    detail_uv_scale_index: tuple[int, int] = (4, 2)
    effect_family: str | None = None
    normal_texture_encoding: str = "RECONSTRUCTED"
    specular_texture_semantics: str = "PACKED"
    emissive_texture_id: int | None = None
    emissive_texture_lookup_path: str | None = None
    alpha_texture_id: int | None = None
    alpha_texture_lookup_path: str | None = None
    emissive_color: tuple[float, float, float] = (1.0, 1.0, 1.0)
    emissive_strength: float = 1.0
    specular_power: float | None = None
    alpha_mode_override: str | None = None
    # Color factor of formats that keep it outside material_values.
    color_factor: tuple[float, float, float, float] | None = None
    emissive_enabled: bool = False
    use_emissive_texture: bool | None = None
    detail_sampler_address: int | None = None

    @property
    def expensive_texture_id(self) -> int | None:
        return self.specular_texture_id

    @property
    def texture_references(
        self,
    ) -> tuple[tuple[int, str | None], ...]:
        texture_ids = (
            self.albedo_texture_id,
            self.normal_texture_id,
            self.specular_texture_id,
            self.detail_texture_id,
            *self.extra_texture_ids,
        )
        lookup_paths = (
            *self.texture_lookup_paths,
            *self.extra_texture_lookup_paths,
        )
        return tuple(
            (texture_id, lookup_path)
            for texture_id, lookup_path in zip(texture_ids, lookup_paths)
            if texture_id is not None
        )

    def is_texture_slot_bound(self, index: int) -> bool:
        if not self.texture_map_indices:
            return True
        return (
            0 <= index < len(self.texture_map_indices)
            and self.texture_map_indices[index] >= 0
        )

    @property
    def material_flags(self) -> int | None:
        if self.material_word is None:
            return None
        return (self.material_word >> 24) & 0xFF

    @property
    def blend_mode(self) -> int | None:
        if self.material_word is None:
            return None
        return (self.material_word >> 16) & 0xFF

    @property
    def material_unknown_0(self) -> int | None:
        if self.material_word is None:
            return None
        return (self.material_word >> 8) & 0xFF

    @property
    def material_unknown_1(self) -> int | None:
        if self.material_word is None:
            return None
        return self.material_word & 0xFF

    @property
    def use_specular(self) -> bool:
        return bool((self.material_flags or 0) & 0x02)

    @property
    def use_glossiness(self) -> bool:
        return bool((self.material_flags or 0) & 0x04)

    @property
    def use_normal_map(self) -> bool:
        return bool((self.material_flags or 0) & 0x08)

    @property
    def use_detail_map(self) -> bool:
        return bool((self.material_flags or 0) & 0x10)

    @property
    def detail_uv_scale(self) -> float | None:
        vector, component = self.detail_uv_scale_index
        if len(self.material_values) <= vector:
            return None
        return self.material_values[vector][component]

    @property
    def detail_uses_signed_remap(self) -> bool:
        return bool((self.detail_sampler_address or 0) & 0x1000)

    @property
    def uses_implicit_albedo_alpha(self) -> bool:
        return self.tuid == 0x3B7E_8841_9D2A_C85A

    @property
    def alpha_mode(self) -> str:
        if self.alpha_mode_override is not None:
            return self.alpha_mode_override
        blend_mode = self.blend_mode or 0
        if blend_mode == 4:
            return "MASK"
        if blend_mode == BLEND_MODE_ADDITIVE:
            return "ADDITIVE"
        if blend_mode or self.uses_implicit_albedo_alpha:
            return "BLEND"
        return "OPAQUE"

    @property
    def is_overlay(self) -> bool:
        return (
            self.alpha_mode == "BLEND"
            and self.blend_mode in BLEND_MODES_OVERLAY
        )

    @property
    def source_placeholder_kind(self) -> str | None:
        path = (self.lookup_path or "").replace("\\", "/").strip("/").casefold()
        if path == "defaults/default_pink_shader/default_pink_shader":
            return "DEFAULT_PINK"
        return None

    @property
    def base_color_factor(self) -> tuple[float, float, float, float]:
        if self.color_factor is not None:
            return self.color_factor
        if not self.material_values:
            return (1.0, 1.0, 1.0, 1.0)
        return self.material_values[0]


@dataclass(frozen=True, slots=True)
class TextureInfo:
    id: int
    tuid: int
    format_code: int
    mip_count: int
    width: int
    height: int
    offset: int
    length: int


@dataclass(slots=True)
class DecodedTexture:
    info: TextureInfo
    rgba: UInt8Array


@dataclass(slots=True)
class PlacedInstance:
    asset_tuid: int
    instance_tuid: int
    name: str
    matrix: FloatArray
    group: int = 0
    lightmap_index: int | None = None
    lightmap_zone_tuid: int | None = None
    # Brightness the game multiplies the lightmap by, where it stores one.
    lightmap_scale: float | None = None
    source_guid: str | None = None
    # Old-engine gameplay class number and its kVTGenEnums name.
    class_id: int | None = None
    class_name: str | None = None


@dataclass(slots=True)
class TerrainMesh:
    tuid: int
    shader_index: int
    positions: FloatArray
    uvs: FloatArray
    indices: IntArray
    secondary_uvs: FloatArray | None = None
    colors: FloatArray | None = None
    lightmap_index: int | None = None
    # Brightness the game multiplies the lightmap by, where it stores one.
    lightmap_scale: float | None = None
    # RGB light of each vertex, as the game applies it to stored textures.
    # A lightmap, if there is one, varies it further.
    light_colors: FloatArray | None = None
    uv_animation: UvAnimation | None = None


@dataclass(slots=True)
class Zone:
    tuid: int
    tie_instances: list[PlacedInstance]
    terrain_meshes: list[TerrainMesh]
    shader_tuids: tuple[int, ...]
    lightmaps: dict[int, DecodedTexture] = field(default_factory=dict)
    directional_lightmaps: dict[int, DecodedTexture] = field(
        default_factory=dict
    )
    shrub_instances: list[PlacedInstance] = field(default_factory=list)
    foliage_instances: list[PlacedInstance] = field(default_factory=list)
    unsupported_shrub_instances: int = 0
    unsupported_foliage_instances: int = 0


@dataclass(slots=True)
class GameplayPath:
    index: int
    points: FloatArray
    source_name: str | None = None
    source_guid: str | None = None
    # Raw record flags and stored total length, where the game keeps them.
    flags: int | None = None
    length: float | None = None


@dataclass(slots=True)
class GameplayTrigger:
    index: int
    shape_kind: int
    matrix: FloatArray
    source_name: str | None = None
    source_guid: str | None = None
    # Local half-size of the unit shape the matrix scales. TOD volumes span
    # -1..1 (proven); 0.5 is the unverified RFoM display convention.
    half_extent: float = 0.5


@dataclass(slots=True)
class GameplayEffect:
    index: int
    effect_class: int
    flags: int
    matrix: FloatArray
    payload_size: int
    source_name: str | None = None
    source_guid: str | None = None


@dataclass(slots=True)
class GameplayMarker:
    index: int
    marker_class: int
    matrix: FloatArray
    scale: tuple[float, float, float]
    payload_size: int
    source_name: str | None = None
    source_guid: str | None = None
    class_name: str | None = None


@dataclass(slots=True)
class GameplayClue:
    """A typed gameplay hint attached to one trigger volume (TOD)."""

    index: int
    class_id: int
    trigger_index: int
    payload_size: int
    class_name: str | None = None
    source_name: str | None = None
    source_guid: str | None = None


@dataclass(slots=True)
class GameplayClueGroup:
    """A TOD scent: a list of Clue indices."""

    index: int
    clue_indices: tuple[int, ...]
    source_name: str | None = None
    source_guid: str | None = None


@dataclass(slots=True)
class GameplayMobyGroup:
    index: int
    moby_indices: tuple[int, ...]
    source_name: str | None = None
    source_guid: str | None = None


@dataclass(slots=True)
class GameplayArea:
    index: int
    name: str
    path_indices: tuple[int, ...]
    trigger_indices: tuple[int, ...]
    flags: int
    source_name: str | None = None
    source_guid: str | None = None


@dataclass(slots=True)
class GameplayRegion:
    name: str
    moby_instances: list[PlacedInstance]
    paths: list[GameplayPath] = field(default_factory=list)
    triggers: list[GameplayTrigger] = field(default_factory=list)
    effects: list[GameplayEffect] = field(default_factory=list)
    markers: list[GameplayMarker] = field(default_factory=list)
    moby_groups: list[GameplayMobyGroup] = field(default_factory=list)
    areas: list[GameplayArea] = field(default_factory=list)
    clues: list[GameplayClue] = field(default_factory=list)
    controllers: list[GameplayMarker] = field(default_factory=list)
    clue_groups: list[GameplayClueGroup] = field(default_factory=list)


class TrackKind(Enum):
    ROTATION = 0
    SCALE = 1
    POSITION = 2
    UNKNOWN = 3


@dataclass(frozen=True, slots=True)
class TrackMask:
    bone_index: int
    component: int
    kind: TrackKind
    marker: int

    @classmethod
    def unpack(cls, raw: int) -> "TrackMask":
        kind_bits = (raw >> 4) & 0b11
        return cls(
            bone_index=(raw >> 6) & 0x3FF,
            component=(raw >> 2) & 0b11,
            kind=TrackKind(kind_bits),
            marker=raw & 0b11,
        )


@dataclass(frozen=True, slots=True)
class AnimationHeader:
    index: int
    flags: int
    bone_count: int
    frame_count: int
    name: str
    frame_rate: float
    linear_speed: float
    frame_stride: int
    reference_value_count: int
    track16_count: int
    track8_count: int
    control_offset: int
    frames_offset: int
    frame_map_offset: int = 0

    @property
    def looping(self) -> bool:
        return bool(self.flags & 0x01)

    @property
    def additive(self) -> bool:
        return bool(self.flags & 0x02)

    @property
    def packed_frames(self) -> bool:
        return bool(self.flags & 0x04)


@dataclass(slots=True)
class DecodedClip:
    name: str
    frame_rate: float
    looping: bool
    additive: bool
    translations: FloatArray
    rotations_xyzw: FloatArray
    scales: FloatArray
    animated_bones: NDArray[np.bool_]
    source_flags: int = 0
    blend_weights: UInt8Array | None = None
    reference_rotations_xyzw: FloatArray | None = None
    rotation_animated_bones: NDArray[np.bool_] | None = None
    translation_components: NDArray[np.bool_] | None = None
    scale_components: NDArray[np.bool_] | None = None
    overlay_base_name: str | None = None

    @property
    def frame_count(self) -> int:
        return int(self.translations.shape[0])

    @property
    def bone_count(self) -> int:
        return int(self.translations.shape[1])
