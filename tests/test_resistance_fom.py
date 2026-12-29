from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from insomniac_asset_io.core.errors import FormatError, MissingResourceError
from insomniac_asset_io.core.source import GameSource
from insomniac_asset_io.games.resistance_2.formats import AssetKind
from insomniac_asset_io.games.resistance_fom.baked_light import (
    decode_light_colors,
    decode_light_words,
)
from insomniac_asset_io.games.resistance_fom.reader import (
    FOLIAGE_SHADER_TUID_BASE,
    ResistanceFomReader,
)


def _track_mask(bone: int, component: int, kind: int = 0) -> int:
    return (bone << 6) | (kind << 4) | (component << 2) | 0b10


def _ighw(
    size: int,
    sections: tuple[tuple[int, int, int, int], ...],
    *,
    version: tuple[int, int] = (1, 1),
) -> bytearray:
    data = bytearray(size)
    struct.pack_into(
        ">4sHHI",
        data,
        0,
        b"IGHW",
        version[0],
        version[1],
        len(sections),
    )
    table_offset = 0x20 if version == (1, 1) else 0x10
    for index, section in enumerate(sections):
        struct.pack_into(
            ">4I",
            data,
            table_offset + index * 16,
            *section,
        )
    return data


def _matrix(
    data: bytearray,
    offset: int,
    translation: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> None:
    struct.pack_into(
        ">16f",
        data,
        offset,
        1,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        1,
        0,
        *translation,
        1,
    )


def _vertex(
    data: bytearray,
    offset: int,
    xyz: tuple[int, int, int],
    *,
    stride: int,
) -> None:
    struct.pack_into(">3hh2e", data, offset, *xyz, -1, 0.0, 0.0)
    data[offset + 12 : offset + stride] = bytes(stride - 12)


def _surface_words(vertices: bytearray, words: tuple[int, ...]) -> None:
    """Set the packed light and coverage of the Tie and the terrain region."""

    for index, word in enumerate(words):
        for start, stride in ((0x100, 0x14), (0x13C, 0x1A)):
            struct.pack_into(">h", vertices, start + index * stride + 6, word)


def _vegetation_vertex(
    data: bytearray,
    offset: int,
    xyz: tuple[float, float, float],
    uv: tuple[float, float],
    *,
    stride: int,
) -> None:
    struct.pack_into(">4e", data, offset, *xyz, 1.0)
    if stride == 0x10:
        struct.pack_into(">4B2e", data, offset + 8, 255, 255, 255, 255, *uv)
    else:
        struct.pack_into(">2e", data, offset + 8, *uv)
        data[offset + 12 : offset + stride] = bytes(stride - 12)


def _write_fixture(root: Path) -> None:
    main = _ighw(
        0xE00,
        (
            (0xD100, 0x200, 1, 0xC0),
            (0x3400, 0x2C0, 1, 0x40),
            (0x5001, 0x300, 2, 0x80),
            (0x5300, 0x400, 1, 0x20),
            (0x6200, 0x420, 1, 0x80),
            (0x9300, 0x4A0, 1, 0xC0),
            (0xC700, 0xA00, 1, 0x30),
            (0xC200, 0xA30, 1, 0x120),
            (0x9700, 0xB50, 1, 0xE0),
            (0xC650, 0xC30, 1, 0xF0),
        ),
    )

    struct.pack_into(">4f", main, 0x200, 0.0, 0.0, 0.0, 2.0)
    struct.pack_into(">3H", main, 0x216, 1, 1, 0x123)
    struct.pack_into(">3I", main, 0x220, 0x680, 0x730, 0x600)
    struct.pack_into(">2If", main, 0x234, 0, 0x20, 1.0)
    struct.pack_into(">2I", main, 0x600, 0x608, 1)
    struct.pack_into(
        ">HHHBBIII",
        main,
        0x608,
        1,
        3,
        3,
        1,
        0,
        0,
        0,
        0x640,
    )
    struct.pack_into(">H", main, 0x640, 0)

    struct.pack_into(
        ">HHIIIHH",
        main,
        0x680,
        1,
        0,
        0x6A0,
        0x6B0,
        0x6F0,
        0,
        0,
    )
    struct.pack_into(">HhHH", main, 0x6A0, 0, -1, 0xFFFF, 0xFFFF)
    _matrix(main, 0x6B0)
    _matrix(main, 0x6F0)

    struct.pack_into(">I", main, 0x730, 0x740)
    struct.pack_into(">HHHH", main, 0x740, 0, 4, 1, 1)
    struct.pack_into(">I", main, 0x748, 0x7E0)
    struct.pack_into(">ff", main, 0x754, 0.0, 30.0)
    struct.pack_into(">II", main, 0x760, 0x800, 0x880)
    struct.pack_into(">4H", main, 0x772, 0x10, 0, 4, 0)
    main[0x7E0 : 0x7E5] = b"idle\0"
    struct.pack_into(">4h", main, 0x800, 0, 0, 0, 32767)
    struct.pack_into(
        ">4H",
        main,
        0x810,
        *(_track_mask(0, component) for component in range(4)),
    )
    main[0x820] = 0xFF
    struct.pack_into(">4h", main, 0x880, 0, 0, 0, 32767)

    struct.pack_into(">I", main, 0x2C0, 0x900)
    struct.pack_into(">H", main, 0x2C8, 1)
    struct.pack_into(">I", main, 0x2D0, 0)
    struct.pack_into(">H", main, 0x2D8, 7)
    struct.pack_into(">3f", main, 0x2E0, 1.0, 1.0, 1.0)
    struct.pack_into(">HHIHHHH", main, 0x900, 0, 0, 0, 3, 3, 0, 0)

    material = 0x380
    struct.pack_into(">I", main, material + 0x1C, 0x1C040000)
    struct.pack_into(">4I", main, material + 0x20, *(0x400,) * 4)
    struct.pack_into(
        ">20f",
        main,
        material + 0x30,
        *(float(index) / 8.0 for index in range(20)),
    )
    struct.pack_into(">IHBB", main, 0x400, 0x80, 1, 0x86, 0)
    struct.pack_into(">HH", main, 0x418, 4, 4)

    struct.pack_into(">3f", main, 0x460, 256.0, 512.0, 768.0)
    struct.pack_into(">HH", main, 0x46C, 1, 0)
    struct.pack_into(">IIHH", main, 0x474, 3, 0x3C, 3, 3)

    _matrix(main, 0x4A0, (1.0, 2.0, 3.0))
    struct.pack_into(">I", main, 0x52C, 0x2C0)

    struct.pack_into(">3I", main, 0xA00, 0xA0, 6, 3)
    struct.pack_into(">H", main, 0xA20, 1)

    struct.pack_into(">H", main, 0xA34, 7)
    struct.pack_into(">I", main, 0xA38, 0)
    struct.pack_into(">I", main, 0xA40, 9)
    struct.pack_into(">I", main, 0xA48, 0xD0)
    struct.pack_into(">IHH", main, 0xA50, 0, 3, 0)
    struct.pack_into(">II", main, 0xA70, 0x10C, 1)
    struct.pack_into(">III f", main, 0xA78, 3, 9, 0, 0.0)
    struct.pack_into(">II", main, 0xAE8, 0xD20, 1)
    struct.pack_into(">4H", main, 0xAF0, 3, 9, 0, 1)

    _matrix(main, 0xB50, (4.0, 5.0, 6.0))
    struct.pack_into(">I", main, 0xC14, 0xA30)

    struct.pack_into(">4I", main, 0xC30, 1, 0xB0, 1, 0x60)
    main[0xCD0 : 0xCD8] = bytes((1, 0, 0, 0, 0, 0, 0, 0))
    struct.pack_into(">IH", main, 0xCD8, 0, 1)
    struct.pack_into(">4f", main, 0xCE0, 10.0, 20.0, 30.0, 2.0)
    struct.pack_into(">3f", main, 0xCF0, 1.0, 0.0, 0.0)
    struct.pack_into(">3f", main, 0xD00, 0.0, 1.0, 0.0)
    struct.pack_into(">4f", main, 0xD20, 7.0, 8.0, 9.0, 1.0)
    (root / "ps3levelmain.dat").write_bytes(main)

    vertices = _ighw(
        0x450,
        (
            (0x9000, 0x100, 1, 0x13C),
            (0x9100, 0x400, 1, 0x24),
        ),
    )
    for index, xyz in enumerate(((0, 0, 0), (1, 0, 0), (0, 1, 0))):
        _vertex(vertices, 0x100 + index * 0x14, xyz, stride=0x14)
    for index, xyz in enumerate(((0, 0, 0), (256, 0, 0), (0, 256, 0))):
        _vertex(vertices, 0x13C + index * 0x1A, xyz, stride=0x1A)
    _surface_words(vertices, (0x407F, -0x407F, 0x407F))
    for index, xyz in enumerate(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    ):
        _vegetation_vertex(
            vertices,
            0x1A0 + index * 0x10,
            xyz,
            (float(index == 1), float(index == 2)),
            stride=0x10,
        )
        _vegetation_vertex(
            vertices,
            0x1D0 + index * 0x14,
            xyz,
            (float(index == 1), float(index == 2)),
            stride=0x14,
        )
    for index, (size, uv) in enumerate(
        (
            ((-1.0, -1.0), (0.0, 0.0)),
            ((1.0, -1.0), (1.0, 0.0)),
            ((1.0, 1.0), (1.0, 1.0)),
            ((-1.0, 1.0), (0.0, 1.0)),
        )
    ):
        struct.pack_into(
            ">2e2eI",
            vertices,
            0x20C + index * 0x0C,
            *size,
            *uv,
            0,
        )
    struct.pack_into(
        ">18H",
        vertices,
        0x400,
        0,
        1,
        2,
        0,
        1,
        2,
        0,
        1,
        2,
        0,
        1,
        2,
        0,
        2,
        3,
        0,
        0,
        0,
    )
    (root / "ps3levelverts.dat").write_bytes(vertices)

    textures = bytearray(0x88)
    struct.pack_into(">3H", textures, 0, 0, 1, 2)
    for index, xyz in enumerate(((0, 0, 0), (1, 0, 0), (0, 1, 0))):
        _vertex(textures, 0x20 + index * 0x14, xyz, stride=0x14)
    (root / "ps3leveltexs.dat").write_bytes(textures)

    gameplay = _ighw(
        0x600,
        ((0x25000, 0x100, 1, 0x30),),
        version=(0, 2),
    )
    struct.pack_into(">I", gameplay, 0x120, 0x140)
    gameplay[0x140:0x148] = b"fixture\0"
    struct.pack_into(">II", gameplay, 0x180, 0x200, 1)
    struct.pack_into(">II", gameplay, 0x190, 0x240, 1)
    struct.pack_into(">II", gameplay, 0x1A0, 0x280, 1)
    struct.pack_into(">II", gameplay, 0x1B0, 0x320, 1)
    struct.pack_into(">II", gameplay, 0x1C0, 0x3C0, 1)
    struct.pack_into(">II", gameplay, 0x1D0, 0x3F0, 1)
    struct.pack_into(">II", gameplay, 0x1E0, 0x400, 1)
    struct.pack_into(">3f", gameplay, 0x210, 1.0, 2.0, 3.0)
    struct.pack_into(">3f", gameplay, 0x21C, 0.0, 0.0, 0.0)
    struct.pack_into(">H", gameplay, 0x23C, 0x123)

    struct.pack_into(">II", gameplay, 0x240, 0x460, 2)
    struct.pack_into(">4f", gameplay, 0x460, 1.0, 2.0, 3.0, -1.0)
    struct.pack_into(">4f", gameplay, 0x470, 4.0, 5.0, 6.0, -1.0)

    _matrix(gameplay, 0x280, (2.0, 3.0, 4.0))
    struct.pack_into(">I", gameplay, 0x300, 2)

    effect_payload = _ighw(
        0x50,
        ((0x25200, 0x40, 1, 4),),
        version=(0, 2),
    )
    struct.pack_into(">I", effect_payload, 0x40, 0x1234)
    gameplay[0x480:0x4D0] = effect_payload
    struct.pack_into(">I", gameplay, 0x320, 0x480)
    _matrix(gameplay, 0x324, (3.0, 4.0, 5.0))
    _matrix(gameplay, 0x364, (-3.0, -4.0, -5.0))
    struct.pack_into(">III", gameplay, 0x3B4, 7, 2, 0x50)

    marker_payload = _ighw(
        0x50,
        ((0x25200, 0x40, 1, 4),),
        version=(0, 2),
    )
    struct.pack_into(">I", marker_payload, 0x40, 0x43E)
    gameplay[0x4D0:0x520] = marker_payload
    struct.pack_into(">I", gameplay, 0x3C0, 0x4D0)
    struct.pack_into(">3f", gameplay, 0x3C4, 4.0, 5.0, 6.0)
    struct.pack_into(">3f", gameplay, 0x3D0, 0.0, 0.0, 0.0)
    struct.pack_into(">3f", gameplay, 0x3DC, 2.0, 3.0, 4.0)
    struct.pack_into(">I", gameplay, 0x3E8, 0x50)

    struct.pack_into(">II", gameplay, 0x3F0, 0x520, 1)
    struct.pack_into(">2H", gameplay, 0x520, 1, 0)

    struct.pack_into(">II", gameplay, 0x400, 0x524, 0x526)
    gameplay[0x408:0x414] = b"FixtureArea\0"
    struct.pack_into(">III", gameplay, 0x448, 1, 1, 14)
    struct.pack_into(">H", gameplay, 0x524, 0)
    struct.pack_into(">H", gameplay, 0x526, 0)
    (root / "ps3gameplay.dat").write_bytes(gameplay)


# Light parts of each vertex: red and green shares of a luma of 1, as bytes.
_LIGHT_PARTS = ((76, 150), (255, 0), (0, 255))
_LIGHT_COLORS = decode_light_colors(np.asarray(_LIGHT_PARTS, dtype=np.uint8))


def _add_baked_light(
    root: Path,
    *,
    region_lightmap: int = 0xFFFF,
    tie_lightmap: int = 0xFFFF,
) -> None:
    """Add two lightmaps, and vertex light to the Tie and the region.

    The Tie gets a second primitive that does not use the lightmap.
    """

    main = bytearray((root / "ps3levelmain.dat").read_bytes())
    struct.pack_into(">I", main, 0x08, 12)
    struct.pack_into(">4I", main, 0xC0, 0x5500, len(main), 2, 0x20)
    struct.pack_into(">4I", main, 0xD0, 0x9950, len(main) + 0x40, 1, 0x20)
    for offset, format_code, location in ((0x100, 0x85, 1), (0x10, 0x86, 2)):
        record = bytearray(0x20)
        struct.pack_into(">IHBB", record, 0, offset, 1, format_code, location)
        struct.pack_into(">3I", record, 0x08, 0x30303, 0, 0xAAB4)
        struct.pack_into(">2H", record, 0x18, 4, 4)
        main += record
    # The second lightmap is one DXT1 block of a single color.
    main += bytes(0x10) + struct.pack("<HHI", 0xF81F, 0xF81F, 0) + bytes(8)

    struct.pack_into(">H", main, 0x482, region_lightmap)
    struct.pack_into(">f", main, 0x494, 2.0)

    struct.pack_into(">H", main, 0x2C8, 2)
    struct.pack_into(">I", main, 0x2D4, 0x90)
    # 3 vertices from the first one, then 3 more behind the lightmapped ones.
    struct.pack_into(">HHIHHHHB", main, 0x900, 0, 0, 0, 3, 3, 0, 0, 1)
    struct.pack_into(">HHIHHHHB", main, 0x920, 0, 0, 0, 3, 3, 3, 3, 0)
    struct.pack_into(">H", main, 0x520, tie_lightmap)
    struct.pack_into(">2I", main, 0x524, 0x90, 0xA0)
    struct.pack_into(">2f", main, 0x538, 0.5, 4.0)
    (root / "ps3levelmain.dat").write_bytes(main)

    vertices = bytearray((root / "ps3levelverts.dat").read_bytes())
    for index, parts in enumerate(_LIGHT_PARTS):
        base = 0x13C + index * 0x1A
        vertices[base + 0x18 : base + 0x1A] = bytes(parts)
        if region_lightmap == 0xFFFF:
            vertices[base + 0x0C : base + 0x0F] = bytes((128, 128, 51))
        else:
            struct.pack_into(">2e", vertices, base + 0x0C, index, 0.25)
        struct.pack_into(">2e", vertices, 0x190 + index * 4, 0.5, index)
    (root / "ps3levelverts.dat").write_bytes(vertices)

    textures = bytearray((root / "ps3leveltexs.dat").read_bytes())
    textures += bytes(0x140 - len(textures))
    for index, parts in enumerate(_LIGHT_PARTS):
        textures[0x90 + index * 2 : 0x92 + index * 2] = bytes(parts)
        # Light words of the vertices, with an intensity of 16/64 and 48/64.
        for first, intensity in ((0, 16), (3, 48)):
            offset = 0xA0 + (first + index) * 4
            textures[offset : offset + 4] = bytes((0, intensity, *parts))
    textures[0x100:0x140] = bytes((255, 10, 20, 30)) * 16
    (root / "ps3leveltexs.dat").write_bytes(textures)


class ResistanceFomReaderTests(unittest.TestCase):
    def test_decodes_light_colors_and_words(self) -> None:
        colors = decode_light_colors(
            np.asarray(((76, 150), (255, 0), (200, 100)), dtype=np.uint8)
        )
        luma = np.asarray((0.299, 0.587, 0.114))
        np.testing.assert_allclose(colors[0], 1.0, atol=0.01)
        np.testing.assert_allclose(colors[1], (1 / 0.299, 0.0, 0.0))
        np.testing.assert_allclose(colors[:2] @ luma, 1.0, rtol=1e-5)
        # No light is negative, even where the shares exceed 1.
        self.assertEqual(colors[2, 2], 0.0)

        # Only the low 6 bits of the second byte are the intensity.
        words = np.asarray(((0xFF, 0xE0, 76, 150),), dtype=np.uint8)
        np.testing.assert_allclose(
            decode_light_words(words),
            colors[:1] * 0.5,
        )

    def test_reads_lightmaps_as_light_vectors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _write_fixture(root)
            _add_baked_light(root, region_lightmap=0, tie_lightmap=1)
            with GameSource.open(root) as source:
                reader = ResistanceFomReader(source)
                self.assertEqual(set(reader.zone_lightmap_infos(0)), {0, 1})
                # The records swap green and blue.
                local = reader.read_zone_lightmap(0, 0).rgba
                self.assertEqual(local.shape, (4, 4, 4))
                self.assertEqual(np.unique(local[..., 0]), 10)
                self.assertEqual(np.unique(local[..., 1]), 30)
                self.assertEqual(np.unique(local[..., 2]), 20)
                # The second one is in the resident pixels of the main file.
                resident = reader.read_zone_lightmap(0, 1).rgba
                np.testing.assert_array_equal(
                    np.unique(resident.reshape(-1, 4), axis=0),
                    ((255, 255, 0, 255),),
                )
                with self.assertRaises(MissingResourceError):
                    reader.read_zone_lightmap(0, 2)
                self.assertEqual(reader.warnings, [])

    def test_skips_lightmaps_with_unknown_records(self) -> None:
        cases = (
            (0x07, ">B", 0, "pixel location"),
            (0x10, ">I", 0xAAE4, "channel order"),
            (0x06, ">B", 0x99, "Lightmap 0 skipped"),
        )
        for offset, kind, value, message in cases:
            with (
                self.subTest(message=message),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                _write_fixture(root)
                records = (root / "ps3levelmain.dat").stat().st_size
                _add_baked_light(root, region_lightmap=0)
                main = bytearray((root / "ps3levelmain.dat").read_bytes())
                struct.pack_into(kind, main, records + offset, value)
                (root / "ps3levelmain.dat").write_bytes(main)
                with GameSource.open(root) as source:
                    reader = ResistanceFomReader(source)
                    zone = reader.read_zones()[0]
                    self.assertEqual(set(reader.zone_lightmap_infos(0)), {1})
                    self.assertIsNone(zone.terrain_meshes[0].lightmap_index)
                    self.assertIsNone(zone.terrain_meshes[0].light_colors)
                    self.assertEqual(len(reader.warnings), 1)
                    self.assertIn(message, reader.warnings[0])

    def test_reads_terrain_light(self) -> None:
        for lightmap in (0, 0xFFFF):
            with (
                self.subTest(lightmap=lightmap),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                _write_fixture(root)
                _add_baked_light(root, region_lightmap=lightmap)
                with GameSource.open(root) as source:
                    zone = ResistanceFomReader(source).read_zones()[0]
                terrain = zone.terrain_meshes[0]
                if lightmap == 0:
                    self.assertEqual(terrain.lightmap_index, 0)
                    self.assertEqual(terrain.lightmap_scale, 2.0)
                    self.assertEqual(set(zone.directional_lightmaps), {0})
                    self.assertEqual(zone.lightmaps, {})
                    np.testing.assert_allclose(
                        terrain.secondary_uvs,
                        ((0.0, 0.25), (1.0, 0.25), (2.0, 0.25)),
                    )
                    np.testing.assert_allclose(
                        terrain.light_colors,
                        _LIGHT_COLORS * 2.0,
                    )
                else:
                    # The light vector's last byte is the intensity: 51/255.
                    self.assertIsNone(terrain.lightmap_index)
                    self.assertIsNone(terrain.secondary_uvs)
                    self.assertEqual(zone.directional_lightmaps, {})
                    np.testing.assert_allclose(
                        terrain.light_colors,
                        _LIGHT_COLORS * 2.0 * 0.2,
                        rtol=1e-6,
                    )

    def test_reads_tie_light_of_each_placement(self) -> None:
        # Light of the two primitives: the first one's part of the lightmap
        # scale, then the vertex light's intensity and scale.
        cases = (
            (1, (0.5, 0.25 * 4.0)),
            # Without a lightmap, all vertices have light words.
            (0xFFFF, (0.25 * 0.5, 0.75 * 4.0)),
        )
        for lightmap, factors in cases:
            with (
                self.subTest(lightmap=lightmap),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                _write_fixture(root)
                _add_baked_light(root, tie_lightmap=lightmap)
                with GameSource.open(root) as source:
                    reader = ResistanceFomReader(source)
                    meshes = reader.read_tie(0x2C0).meshes
                    instance = reader.read_zones()[0].tie_instances[0]
                    lights = reader.read_tie_instance_light(instance)
                np.testing.assert_allclose(
                    meshes[0].secondary_uvs,
                    ((0.5, 0.0), (0.5, 1.0), (0.5, 2.0)),
                )
                self.assertIsNone(meshes[1].secondary_uvs)
                self.assertEqual(len(lights), 2)
                for light, factor in zip(lights, factors):
                    np.testing.assert_allclose(
                        light,
                        _LIGHT_COLORS * factor,
                        rtol=1e-6,
                    )
                if lightmap == 1:
                    self.assertEqual(instance.lightmap_index, 1)
                    self.assertEqual(instance.lightmap_zone_tuid, 0)
                    self.assertEqual(instance.lightmap_scale, 0.5)
                else:
                    self.assertIsNone(instance.lightmap_index)
                    self.assertIsNone(instance.lightmap_zone_tuid)
                    self.assertIsNone(instance.lightmap_scale)

    def test_rejects_malformed_tie_light(self) -> None:
        cases = (
            (0x524, ">I", 0, "outside the resource"),
            (0x528, ">I", 0x13C, "outside the resource"),
            (0x92E, ">H", 4, "outside the resource"),
            (0x538, ">f", float("nan"), "invalid light scale"),
            (0x53C, ">f", -1.0, "invalid light scale"),
        )
        for offset, kind, value, message in cases:
            with (
                self.subTest(offset=hex(offset)),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                _write_fixture(root)
                _add_baked_light(root, tie_lightmap=1)
                main = bytearray((root / "ps3levelmain.dat").read_bytes())
                struct.pack_into(kind, main, offset, value)
                (root / "ps3levelmain.dat").write_bytes(main)
                with GameSource.open(root) as source:
                    reader = ResistanceFomReader(source)
                    instance = reader.read_zones()[0].tie_instances[0]
                    with self.assertRaisesRegex(FormatError, message):
                        reader.read_tie_instance_light(instance)

    def test_decodes_v1_level_asset_chains(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _write_fixture(root)
            with GameSource.open(root) as source:
                reader = ResistanceFomReader(source)
                moby_pointers = reader.asset_pointers(AssetKind.MOBY)
                tie_pointers = reader.asset_pointers(AssetKind.TIE)
                shrub_pointers = reader.asset_pointers(AssetKind.SHRUB)
                foliage_pointers = reader.asset_pointers(
                    AssetKind.FOLIAGE
                )
                self.assertEqual(moby_pointers[0].tuid, 0x123)
                self.assertEqual(tie_pointers[0].tuid, 0x2C0)
                self.assertEqual(shrub_pointers[0].tuid, 0xA00)
                self.assertEqual(foliage_pointers[0].tuid, 0xA30)

                moby = reader.read_moby(0x123)
                self.assertEqual(len(moby.meshes), 1)
                self.assertEqual(moby.shader_tuids, (1,))
                self.assertIsNotNone(moby.skeleton)
                self.assertEqual(reader.read_animations(moby)[0].name, "idle")

                shader = reader.read_shader(1)
                self.assertEqual(shader.alpha_mode, "MASK")
                self.assertEqual(len(shader.material_values), 5)
                texture = reader.read_texture(shader.albedo_texture_id)
                self.assertEqual(texture.rgba.shape, (4, 4, 4))

                tie = reader.read_tie(0x2C0)
                self.assertEqual(len(tie.meshes), 1)
                self.assertEqual(tie.shader_tuids, (0,))
                np.testing.assert_allclose(
                    tie.meshes[0].positions,
                    ((0, 0, 0), (0.9144, 0, 0), (0, 0.9144, 0)),
                )
                self.assertIsNone(tie.meshes[0].colors)

                shrub = reader.read_shrub(0xA00)
                self.assertEqual(shrub.shader_tuids, (1,))
                np.testing.assert_allclose(
                    shrub.meshes[0].positions[1],
                    (0.9144, 0.0, 0.0),
                )

                foliage = reader.read_foliage(0xA30)
                self.assertEqual(
                    foliage.shader_tuids,
                    (FOLIAGE_SHADER_TUID_BASE,),
                )
                self.assertEqual(len(foliage.meshes), 2)
                self.assertEqual(len(foliage.meshes[1].positions), 6)
                foliage_shader = reader.read_shader(
                    foliage.shader_tuids[0]
                )
                self.assertEqual(foliage_shader.albedo_texture_id, 0x400)
                self.assertEqual(foliage_shader.alpha_mode, "MASK")
                np.testing.assert_allclose(
                    foliage.meshes[1].positions[0],
                    np.asarray((6.0, 7.0, 9.0)) * 0.9144,
                    rtol=0,
                    atol=1e-4,
                )

                zone = reader.read_zones()[0]
                self.assertEqual(zone.shader_tuids, (1,))
                self.assertEqual(len(zone.terrain_meshes), 1)
                self.assertEqual(len(zone.shrub_instances), 1)
                self.assertEqual(len(zone.foliage_instances), 1)
                np.testing.assert_allclose(
                    zone.terrain_meshes[0].positions[0],
                    (0.9144, 1.8288, 2.7432),
                )
                np.testing.assert_allclose(
                    zone.tie_instances[0].matrix[:3, 3],
                    np.asarray((1.0, 2.0, 3.0)) * 0.9144,
                )
                np.testing.assert_allclose(
                    zone.shrub_instances[0].matrix[:3, 3],
                    np.asarray((10.0, 20.0, 30.0)) * 0.9144,
                )
                np.testing.assert_allclose(
                    np.diag(zone.shrub_instances[0].matrix)[:3],
                    (2.0, 2.0, 2.0),
                )
                np.testing.assert_allclose(
                    zone.foliage_instances[0].matrix[:3, 3],
                    np.asarray((4.0, 5.0, 6.0)) * 0.9144,
                )

                gameplay = reader.read_gameplay_regions()[0]
                self.assertEqual(gameplay.name, "fixture")
                self.assertEqual(
                    gameplay.moby_instances[0].asset_tuid,
                    0x123,
                )
                np.testing.assert_allclose(
                    gameplay.moby_instances[0].matrix[:3, 3],
                    np.asarray((1.0, 2.0, 3.0)) * 0.9144,
                )
                self.assertEqual(len(gameplay.paths), 1)
                np.testing.assert_allclose(
                    gameplay.paths[0].points,
                    np.asarray(((1, 2, 3), (4, 5, 6))) * 0.9144,
                )
                self.assertEqual(gameplay.triggers[0].shape_kind, 2)
                np.testing.assert_allclose(
                    gameplay.triggers[0].matrix[:3, 3],
                    np.asarray((2.0, 3.0, 4.0)) * 0.9144,
                )
                self.assertEqual(gameplay.effects[0].effect_class, 2)
                self.assertEqual(gameplay.effects[0].flags, 7)
                self.assertEqual(gameplay.effects[0].payload_size, 0x50)
                np.testing.assert_allclose(
                    gameplay.effects[0].matrix[:3, 3],
                    np.asarray((3.0, 4.0, 5.0)) * 0.9144,
                )
                self.assertEqual(gameplay.markers[0].marker_class, 0x43E)
                self.assertEqual(gameplay.markers[0].scale, (2.0, 3.0, 4.0))
                self.assertEqual(gameplay.markers[0].payload_size, 0x50)
                np.testing.assert_allclose(
                    gameplay.markers[0].matrix[:3, 3],
                    np.asarray((4.0, 5.0, 6.0)) * 0.9144,
                )
                self.assertEqual(gameplay.moby_groups[0].moby_indices, (0,))
                self.assertEqual(gameplay.areas[0].name, "FixtureArea")
                self.assertEqual(gameplay.areas[0].path_indices, (0,))
                self.assertEqual(gameplay.areas[0].trigger_indices, (0,))
                self.assertEqual(gameplay.areas[0].flags, 14)

    def test_converts_moby_mesh_rig_and_clip_from_yards(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _write_fixture(root)
            main_path = root / "ps3levelmain.dat"
            main = bytearray(main_path.read_bytes())
            struct.pack_into(">4f", main, 0x200, 1.0, 2.0, 3.0, 4.0)
            _matrix(main, 0x6B0, (1.0, 2.0, 3.0))
            _matrix(main, 0x6F0, (-1.0, -2.0, -3.0))
            # Replace one rotation track with bone 0's X position.
            struct.pack_into(">H", main, 0x810, _track_mask(0, 0, kind=2))
            struct.pack_into(">h", main, 0x880, 0x4000)
            main_path.write_bytes(main)
            with GameSource.open(root) as source:
                reader = ResistanceFomReader(source)
                moby = reader.read_moby(0x123)
                clip = reader.read_animations(moby)[0]

        yard = 0.9144
        np.testing.assert_allclose(
            moby.bounding_sphere,
            np.asarray((1.0, 2.0, 3.0, 4.0)) * yard,
        )
        extent = moby.meshes[0].positions.max(axis=0)
        np.testing.assert_allclose(extent[:2], (yard, yard), rtol=1e-6)
        skeleton = moby.skeleton
        for matrices in (skeleton.bind_world, skeleton.bind_local):
            np.testing.assert_allclose(
                matrices[0, :3, 3],
                np.asarray((1.0, 2.0, 3.0)) * yard,
                rtol=1e-6,
            )
        np.testing.assert_allclose(
            skeleton.bind_world[0] @ skeleton.bind_world_inverse[0],
            np.identity(4),
            atol=1e-6,
        )
        # X is animated to half a yard; Y and Z keep the bind translation.
        np.testing.assert_allclose(
            clip.translations[0, 0],
            np.asarray((0.5, 2.0, 3.0)) * yard,
            rtol=1e-6,
        )

    def test_blend_mode_two_is_additive(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _write_fixture(root)
            main_path = root / "ps3levelmain.dat"
            main = bytearray(main_path.read_bytes())
            for mode, expected in (
                (0, "OPAQUE"),
                (2, "ADDITIVE"),
                (4, "MASK"),
                (5, "BLEND"),
                (6, "BLEND"),
            ):
                main[0x380 + 0x1D] = mode
                main_path.write_bytes(main)
                with (
                    self.subTest(mode=mode),
                    GameSource.open(root) as source,
                ):
                    shader = ResistanceFomReader(source).read_shader(1)
                    self.assertEqual(shader.blend_mode, mode)
                    self.assertEqual(shader.alpha_mode, expected)

    def test_surfaces_import_vertex_light_and_coverage(self) -> None:
        def read(mode: int, words: tuple[int, int, int]):
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                _write_fixture(root)
                main = bytearray((root / "ps3levelmain.dat").read_bytes())
                # The Tie uses the first shader, the terrain the second.
                main[0x300 + 0x1D] = main[0x380 + 0x1D] = mode
                (root / "ps3levelmain.dat").write_bytes(main)
                vertices = bytearray(
                    (root / "ps3levelverts.dat").read_bytes()
                )
                _surface_words(vertices, words)
                (root / "ps3levelverts.dat").write_bytes(vertices)
                with GameSource.open(root) as source:
                    reader = ResistanceFomReader(source)
                    tie = reader.read_tie(0x2C0)
                    terrain = reader.read_zones()[0].terrain_meshes
                    return tie.meshes[0].colors, terrain[0].colors

        # Light 1 with coverage 0, 83/128 (a soot overlay), and full.
        faded = (-0x4000, 0x4053, -0x407F)
        # Light 0.5, 1.5, and 0, as linear colors.
        painted = (0x2000, -0x607F, 0x007F)
        linear = (0.2140411, 2.5371499, 0.0)
        partial = (0.0, 127 / 0x80, 127 / 0x80)
        # Unlike TOD, cutouts fade as well.
        for mode in (1, 2, 3, 4, 5, 6):
            with self.subTest(mode=mode):
                for colors in read(mode, faded):
                    np.testing.assert_allclose(colors[:, :3], 1.0)
                    np.testing.assert_allclose(
                        colors[:, 3],
                        (0.0, 83 / 0x80, 127 / 0x80),
                    )
                for colors in read(mode, painted):
                    np.testing.assert_allclose(
                        colors,
                        np.column_stack((linear, linear, linear, partial)),
                        rtol=1e-5,
                    )
        with self.subTest("opaque"):
            self.assertTrue(
                all(colors is None for colors in read(0, faded))
            )
            for colors in read(0, painted):
                np.testing.assert_allclose(colors[:, 0], linear, rtol=1e-5)
                np.testing.assert_allclose(colors[:, 3], 1.0)

    def test_reads_color_factor_and_detail_tiling(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _write_fixture(root)
            main_path = root / "ps3levelmain.dat"
            main = bytearray(main_path.read_bytes())
            struct.pack_into(">4f", main, 0x380, 0.0, 0.25, 0.5, 1.0)
            struct.pack_into(">3f", main, 0x380 + 0x50, 0.05, -0.025, 6.0)
            main_path.write_bytes(main)
            with GameSource.open(root) as source:
                shader = ResistanceFomReader(source).read_shader(1)

        self.assertEqual(shader.base_color_factor, (0.0, 0.25, 0.5, 1.0))
        self.assertEqual(shader.detail_uv_scale, 6.0)
        self.assertEqual(len(shader.material_values), 5)

    def test_rejects_malformed_secondary_gameplay_groups(self) -> None:
        cases = (
            (0x520, ">H", 2, "invalid range"),
            (0x524, ">H", 1, "references path"),
            (0x490, ">I", 0x25100, "required section"),
        )
        for offset, kind, value, message in cases:
            with (
                self.subTest(message=message),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                _write_fixture(root)
                gameplay_path = root / "ps3gameplay.dat"
                gameplay = bytearray(gameplay_path.read_bytes())
                struct.pack_into(kind, gameplay, offset, value)
                gameplay_path.write_bytes(gameplay)
                with GameSource.open(root) as source:
                    reader = ResistanceFomReader(source)
                    with self.assertRaisesRegex(FormatError, message):
                        reader.read_gameplay_regions()


if __name__ == "__main__":
    unittest.main()
