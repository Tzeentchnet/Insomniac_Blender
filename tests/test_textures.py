from __future__ import annotations

import struct
import unittest

import numpy as np

from insomniac_asset_io.games.resistance_2.formats import (
    DecodedTexture,
    TextureInfo,
)
from insomniac_asset_io.games.resistance_2.materials import (
    can_reconstruct_normal_map,
    has_emissive_mask,
    reconstruct_normal_map,
)
from insomniac_asset_io.games.resistance_2.textures import decode_texture


class TextureTests(unittest.TestCase):
    def test_decodes_solid_red_dxt1_block(self):
        block = struct.pack("<HHI", 0xF800, 0x07E0, 0)
        info = TextureInfo(
            id=1,
            tuid=1,
            format_code=0x06,
            mip_count=1,
            width=4,
            height=4,
            offset=0,
            length=8,
        )
        rgba = decode_texture(info, block).rgba
        self.assertEqual(rgba.shape, (4, 4, 4))
        np.testing.assert_array_equal(rgba[0, 0], [255, 0, 0, 255])

    def test_interpolates_dxt_four_color_palette_without_byte_wrap(self):
        selectors = sum(3 << (2 * pixel) for pixel in range(16))
        block = struct.pack("<HHI", 0xF800, 0x07E0, selectors)
        info = TextureInfo(
            id=8,
            tuid=8,
            format_code=0x06,
            mip_count=1,
            width=4,
            height=4,
            offset=0,
            length=8,
        )

        rgba = decode_texture(info, block).rgba

        np.testing.assert_array_equal(
            rgba,
            np.full((4, 4, 4), (85, 170, 0, 255), dtype=np.uint8),
        )

    def test_decodes_dxt1_block_layout_and_transparency(self):
        selectors = sum(
            (pixel % 4) << (2 * pixel) for pixel in range(16)
        )
        transparent = struct.pack("<HHI", 0x001F, 0xF800, selectors)
        green = struct.pack("<HHI", 0x07E0, 0x001F, 0)
        info = TextureInfo(
            id=9,
            tuid=9,
            format_code=0x06,
            mip_count=1,
            width=5,
            height=4,
            offset=0,
            length=16,
        )

        rgba = decode_texture(info, transparent + green).rgba

        self.assertEqual(rgba.shape, (4, 5, 4))
        np.testing.assert_array_equal(rgba[0, 0], [0, 0, 255, 255])
        np.testing.assert_array_equal(rgba[0, 1], [255, 0, 0, 255])
        np.testing.assert_array_equal(rgba[0, 2], [127, 0, 127, 255])
        np.testing.assert_array_equal(rgba[0, 3], [0, 0, 0, 0])
        np.testing.assert_array_equal(
            rgba[:, 4],
            np.tile([0, 255, 0, 255], (4, 1)),
        )

    def test_decodes_dxt3_explicit_alpha(self):
        alpha = sum((pixel % 16) << (4 * pixel) for pixel in range(16))
        block = (
            alpha.to_bytes(8, "little")
            + struct.pack("<HHI", 0xF800, 0x07E0, 0)
        )
        info = TextureInfo(
            id=10,
            tuid=10,
            format_code=0x07,
            mip_count=1,
            width=4,
            height=4,
            offset=0,
            length=16,
        )

        rgba = decode_texture(info, block).rgba

        np.testing.assert_array_equal(
            rgba[..., 3].reshape(-1),
            np.arange(16, dtype=np.uint8) * 17,
        )

    def test_decodes_both_dxt5_alpha_modes(self):
        alpha_selectors = sum(
            (pixel % 8) << (3 * pixel) for pixel in range(16)
        )
        color = struct.pack("<HHI", 0xF800, 0x07E0, 0)
        seven_step = (
            bytes((255, 0))
            + alpha_selectors.to_bytes(6, "little")
            + color
        )
        five_step = (
            bytes((0, 255))
            + alpha_selectors.to_bytes(6, "little")
            + color
        )
        info = TextureInfo(
            id=11,
            tuid=11,
            format_code=0x08,
            mip_count=1,
            width=8,
            height=4,
            offset=0,
            length=32,
        )

        rgba = decode_texture(info, seven_step + five_step).rgba

        np.testing.assert_array_equal(
            rgba[0, :4, 3],
            [255, 0, 218, 182],
        )
        np.testing.assert_array_equal(
            rgba[1, :4, 3],
            [145, 109, 72, 36],
        )
        np.testing.assert_array_equal(
            rgba[0, 4:, 3],
            [0, 255, 51, 102],
        )
        np.testing.assert_array_equal(
            rgba[1, 4:, 3],
            [153, 204, 0, 255],
        )

    def test_decodes_morton_r8(self):
        info = TextureInfo(
            id=2,
            tuid=2,
            format_code=0x01,
            mip_count=1,
            width=2,
            height=2,
            offset=0,
            length=4,
        )
        rgba = decode_texture(info, bytes([10, 20, 30, 40])).rgba
        self.assertEqual(sorted(rgba[..., 0].reshape(-1).tolist()), [10, 20, 30, 40])
        self.assertTrue(np.all(rgba[..., 3] == 255))

    def test_decodes_r2_low_format_codes(self):
        a4r4g4b4 = TextureInfo(
            id=5,
            tuid=5,
            format_code=0x03,
            mip_count=1,
            width=1,
            height=1,
            offset=0,
            length=2,
        )
        rgba = decode_texture(a4r4g4b4, bytes([0xF1, 0x2A])).rgba
        np.testing.assert_array_equal(rgba[0, 0], [17, 34, 170, 255])
        # Retail TOD armorpadglass_c texel: translucent grey-blue glass.
        rgba = decode_texture(a4r4g4b4, bytes([0x69, 0x9B])).rgba
        np.testing.assert_array_equal(rgba[0, 0], [153, 153, 187, 102])

        r5g6b5 = TextureInfo(
            id=6,
            tuid=6,
            format_code=0x04,
            mip_count=1,
            width=1,
            height=1,
            offset=0,
            length=2,
        )
        rgba = decode_texture(r5g6b5, bytes([0xF8, 0x00])).rgba
        np.testing.assert_array_equal(rgba[0, 0], [255, 0, 0, 255])

        # Big-endian ARGB word: alpha 0x80, red 0xFF, green 0x40, blue 0x10.
        for format_code in (0x05, 0x85, 0xA5):
            with self.subTest(format_code=format_code):
                a8r8g8b8 = TextureInfo(
                    id=8,
                    tuid=8,
                    format_code=format_code,
                    mip_count=1,
                    width=1,
                    height=1,
                    offset=0,
                    length=4,
                )
                rgba = decode_texture(
                    a8r8g8b8,
                    bytes([0x80, 0xFF, 0x40, 0x10]),
                ).rgba
                np.testing.assert_array_equal(rgba[0, 0], [255, 64, 16, 128])

        rg8 = TextureInfo(
            id=7,
            tuid=7,
            format_code=0x0B,
            mip_count=1,
            width=1,
            height=1,
            offset=0,
            length=2,
        )
        rgba = decode_texture(rg8, bytes([64, 192])).rgba
        np.testing.assert_array_equal(rgba[0, 0], [64, 192, 0, 255])

    def test_detects_only_nonzero_blue_as_emission(self):
        info = TextureInfo(
            id=3,
            tuid=3,
            format_code=0x06,
            mip_count=1,
            width=2,
            height=2,
            offset=0,
            length=0,
        )
        rgba = np.zeros((2, 2, 4), dtype=np.uint8)
        rgba[..., 0] = 255
        texture = DecodedTexture(info=info, rgba=rgba)
        self.assertFalse(has_emissive_mask(texture))

        rgba[1, 0, 2] = 1
        self.assertTrue(has_emissive_mask(texture))

    def test_accepts_only_verified_normal_texture_formats(self):
        rgba = np.zeros((1, 1, 4), dtype=np.uint8)

        def texture(format_code: int) -> DecodedTexture:
            return DecodedTexture(
                info=TextureInfo(
                    id=format_code,
                    tuid=format_code,
                    format_code=format_code,
                    mip_count=1,
                    width=1,
                    height=1,
                    offset=0,
                    length=0,
                ),
                rgba=rgba,
            )

        for format_code in (0x08, 0x0B, 0x88, 0x8B, 0xA8):
            self.assertTrue(can_reconstruct_normal_map(texture(format_code)))
        for format_code in (0x05, 0x06, 0x86, 0xA6):
            self.assertFalse(can_reconstruct_normal_map(texture(format_code)))

    def test_reconstructs_normal_from_alpha_and_inverted_green(self):
        info = TextureInfo(
            id=4,
            tuid=4,
            format_code=0x08,
            mip_count=1,
            width=2,
            height=1,
            offset=0,
            length=0,
        )
        rgba = np.array(
            [[[0, 127, 200, 128], [0, 127, 200, 255]]],
            dtype=np.uint8,
        )
        texture = DecodedTexture(info=info, rgba=rgba)

        normal = reconstruct_normal_map(texture)

        np.testing.assert_array_equal(normal[0, 0], [128, 128, 255, 255])
        np.testing.assert_array_equal(normal[0, 1], [255, 128, 128, 255])
        np.testing.assert_array_equal(texture.rgba, rgba)

    def test_reconstructs_rg8_normal_from_red_and_inverted_green(self):
        info = TextureInfo(
            id=8,
            tuid=8,
            format_code=0x0B,
            mip_count=1,
            width=1,
            height=1,
            offset=0,
            length=2,
        )
        rgba = np.array([[[128, 127, 0, 255]]], dtype=np.uint8)
        texture = DecodedTexture(info=info, rgba=rgba)

        normal = reconstruct_normal_map(texture)

        np.testing.assert_array_equal(normal[0, 0], [128, 128, 255, 255])


if __name__ == "__main__":
    unittest.main()
