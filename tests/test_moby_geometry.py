from __future__ import annotations

import struct
import unittest
from types import SimpleNamespace

import numpy as np

from insomniac_asset_io.core.binary import IghwFile
from insomniac_asset_io.core.errors import FormatError
from insomniac_asset_io.games.resistance_2.reader import Resistance2Reader


def _single_section_file(section_id: int, payload: bytes) -> IghwFile:
    offset = 0x40
    data = bytearray(offset + len(payload))
    struct.pack_into(">4sHHI", data, 0, b"IGHW", 1, 1, 1)
    struct.pack_into(
        ">IIII",
        data,
        0x20,
        section_id,
        offset,
        1,
        len(payload),
    )
    data[offset:] = payload
    return IghwFile(data, label="collision fixture")


def _bone_local_collision(
    marker: int,
    *,
    bones: tuple[int, int] = (1, 0),
    counts: tuple[int, int] = (2, 1),
) -> bytes:
    payload = bytearray(0xE0)
    struct.pack_into(
        ">8H",
        payload,
        0x80,
        3,
        16,
        marker,
        1,
        0x40,
        0x50,
        0x50,
        0,
    )
    vertices = ((2, 0, 0), (1, 1, 0), (1, 3, 0))
    for index, vertex in enumerate(vertices):
        struct.pack_into(
            ">3H",
            payload,
            0xA0 + index * 6,
            *(value * 1024 for value in vertex),
        )
    struct.pack_into(">I", payload, 0xC0, (5 << 27) | (1 << 9) | 2)
    struct.pack_into(">3H", payload, 0xD0, 2, 6, 10)
    struct.pack_into(">2H", payload, 0xD6, *bones)
    struct.pack_into(">2H", payload, 0xDA, *counts)
    return bytes(payload)


def _moby_fixture(
    *,
    bangle_count: int = 0,
    default_draw_mask: int = 1,
) -> IghwFile:
    data = bytearray(0x400)
    sections = (
        (0xD100, 0x100, 1, 0xC0),
        (0xD200, 0x1C0, 1, 0x10),
        (0xE100, 0x200, 6, 0x0C),
        (0xE200, 0x240, 6, 0x78),
    )
    struct.pack_into(">4sHHI", data, 0, b"IGHW", 1, 1, len(sections))
    for index, section in enumerate(sections):
        struct.pack_into(">IIII", data, 0x20 + index * 0x10, *section)

    header = 0x100
    struct.pack_into(">H", data, header + 0x18, 2)
    struct.pack_into(">I", data, header + 0x24, 0x300)
    struct.pack_into(">f", data, header + 0x70, 1.0)
    struct.pack_into(">I", data, header + 0x90, bangle_count)
    struct.pack_into(">Q", data, header + 0x98, default_draw_mask)
    struct.pack_into(">Q", data, header + 0xB0, 0x1234)
    data[0x1C0:0x1CC] = b"fixture.irb\0"
    struct.pack_into(">6H", data, 0x200, 0, 1, 2, 0, 1, 2)

    for segment_index in range(2):
        mesh_table = 0x320 + segment_index * 0x40
        struct.pack_into(
            ">II",
            data,
            0x300 + segment_index * 8,
            mesh_table,
            1,
        )
        struct.pack_into(
            ">IIHHBB",
            data,
            mesh_table,
            segment_index * 3,
            segment_index * 3 * 0x14,
            0,
            3,
            0,
            0,
        )
        struct.pack_into(">I", data, mesh_table + 0x10, 3)
        for vertex_index, position in enumerate(
            ((0, 0, 0), (1, 0, 0), (0, 1, 0))
        ):
            vertex = (
                0x240
                + segment_index * 3 * 0x14
                + vertex_index * 0x14
            )
            struct.pack_into(">3h", data, vertex, *position)
            struct.pack_into(">2e", data, vertex + 0x08, 0.0, 0.0)
    return IghwFile(data, label="moby fixture")


class MobyGeometryTests(unittest.TestCase):
    def test_classifies_segments_outside_default_draw_as_damage(self):
        reader = Resistance2Reader.__new__(Resistance2Reader)
        asset = reader._parse_moby(_moby_fixture(), 0)

        self.assertEqual([mesh.segment_index for mesh in asset.meshes], [0, 1])
        self.assertEqual(
            [mesh.is_damage_permutation for mesh in asset.meshes],
            [False, True],
        )

    def test_classifies_non_base_segments_as_customizations(self):
        reader = Resistance2Reader.__new__(Resistance2Reader)
        asset = reader._parse_moby(
            _moby_fixture(bangle_count=1),
            0,
        )

        self.assertEqual(asset.customization_segments, (1,))
        self.assertEqual(asset.default_draw_mask, 1)
        self.assertEqual(
            [mesh.is_damage_permutation for mesh in asset.meshes],
            [False, False],
        )

    def test_decodes_collision_primitives(self):
        payload = bytearray(0x90 + 2 * 0x50)
        struct.pack_into(">HH", payload, 0x80, 0x10, 2)
        box = (
            (1.0, 0.0, 0.0, 1.0),
            (0.0, 1.0, 0.0, 2.0),
            (0.0, 0.0, 1.0, 3.0),
            (4.0, 5.0, 6.0, 1.0),
        )
        payload[0x90] = 4
        payload[0x93] = 3
        struct.pack_into(">16f", payload, 0xA0, *np.asarray(box).ravel())
        payload[0xE0] = 5
        payload[0xE3] = 0xFF
        struct.pack_into(
            ">16f",
            payload,
            0xF0,
            *np.eye(4, dtype=np.float32).ravel(),
        )
        parsed = _single_section_file(0xD900, payload)

        primitives = Resistance2Reader._read_collision_primitives(
            parsed,
            0x40,
        )

        self.assertEqual([primitive.kind for primitive in primitives], [4, 5])
        self.assertEqual(primitives[0].bone_index, 3)
        self.assertIsNone(primitives[1].bone_index)
        np.testing.assert_array_equal(primitives[0].data, box)

    def test_decodes_rigid_quantized_collision_mesh(self):
        payload = bytearray(0xE0)
        struct.pack_into(
            ">6H",
            payload,
            0x80,
            8,
            16,
            256,
            2,
            0x50,
            0,
        )
        struct.pack_into(">H", payload, 0x8C, 0x60)
        struct.pack_into(">3i", payload, 0x90, -1024, 2048, 0)
        struct.pack_into(">8H", payload, 0xA0, *range(8))
        struct.pack_into(">8H", payload, 0xB0, *(value * 2 for value in range(8)))
        struct.pack_into(">8H", payload, 0xC0, *(value * 3 for value in range(8)))
        struct.pack_into(
            ">2I",
            payload,
            0xD0,
            (4 << 27) | (0 << 18) | (1 << 9) | 2,
            (7 << 27) | (5 << 18) | (6 << 9) | 7,
        )
        parsed = _single_section_file(0xDA00, payload)
        collision = Resistance2Reader._read_collision_mesh(parsed, 0x40)

        np.testing.assert_allclose(
            collision.positions[7],
            (-1017 / 1024, 2062 / 1024, 21 / 1024),
        )
        np.testing.assert_array_equal(
            collision.indices,
            ((0, 1, 2), (5, 6, 7)),
        )
        np.testing.assert_array_equal(collision.face_types, (4, 7))

    def test_decodes_bone_local_collision_meshes(self):
        # Two vertices on bone 1, then one on bone 0. Bone 1 is a quarter turn
        # about Z followed by a move of 10 along X.
        turned = np.eye(4, dtype=np.float32)
        turned[:3, :3] = ((0, -1, 0), (1, 0, 0), (0, 0, 1))
        turned[0, 3] = 10.0
        skeleton = SimpleNamespace(
            bone_count=2,
            bind_world=np.stack((np.eye(4, dtype=np.float32), turned)),
        )
        for marker in (257, 258, 262):
            with self.subTest(marker=marker):
                parsed = _single_section_file(
                    0xDA00,
                    _bone_local_collision(marker),
                )
                collision = Resistance2Reader._read_collision_mesh(
                    parsed,
                    0x40,
                    skeleton,
                )

                np.testing.assert_allclose(
                    collision.positions,
                    ((10.0, 2.0, 0.0), (9.0, 1.0, 0.0), (1.0, 3.0, 0.0)),
                )
                np.testing.assert_array_equal(collision.indices, ((0, 1, 2),))
                np.testing.assert_array_equal(collision.face_types, (5,))

    def test_rejects_invalid_bone_local_collision_tables(self):
        skeleton = SimpleNamespace(
            bone_count=2,
            bind_world=np.stack((np.eye(4, dtype=np.float32),) * 2),
        )
        fixtures = {
            "missing bone": _bone_local_collision(257, bones=(1, 2)),
            "uncovered vertices": _bone_local_collision(257, counts=(1, 1)),
        }
        for label, payload in fixtures.items():
            with self.subTest(label), self.assertRaises(FormatError):
                Resistance2Reader._read_collision_mesh(
                    _single_section_file(0xDA00, payload),
                    0x40,
                    skeleton,
                )

    def test_unreadable_collision_keeps_the_moby(self):
        parsed = _moby_fixture()
        broken = bytearray(parsed.data)
        header = parsed.require_section(0xD100).offset
        # Point the collision mesh at the header itself, which is not one.
        struct.pack_into(">I", broken, header + 0x34, header)
        reader = Resistance2Reader.__new__(Resistance2Reader)
        reader.warnings = []

        asset = reader._parse_moby(
            IghwFile(bytes(broken), label="broken collision"),
            0,
        )

        self.assertEqual(len(asset.meshes), 2)
        self.assertEqual(asset.collision_meshes, ())
        self.assertEqual(len(reader.warnings), 1)
        self.assertIn("collision mesh skipped", reader.warnings[0])
        self.assertEqual(len(reader.consume_import_warnings()), 1)
        self.assertEqual(reader.warnings, [])

    def test_rejects_out_of_range_collision_face(self):
        payload = bytearray(0xE0)
        struct.pack_into(">5H", payload, 0x80, 8, 16, 256, 1, 0x50)
        struct.pack_into(">H", payload, 0x8C, 0x60)
        struct.pack_into(">I", payload, 0xD0, (0 << 18) | (1 << 9) | 8)
        parsed = _single_section_file(0xDA00, payload)

        with self.assertRaises(FormatError):
            Resistance2Reader._read_collision_mesh(parsed, 0x40)


if __name__ == "__main__":
    unittest.main()
