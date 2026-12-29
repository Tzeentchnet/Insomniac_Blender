from __future__ import annotations

import unittest

import numpy as np

from insomniac_asset_io.core.light_tiles import build_light_tile_layout


def _sample(tile: np.ndarray, uvs: np.ndarray) -> np.ndarray:
    """Sample a tile with linear filtering, as Blender does."""

    height, width = tile.shape[:2]
    position = uvs * (width, height) - 0.5
    base = np.floor(position).astype(np.int64)
    fraction = position - base
    result = np.zeros((len(uvs), 3))
    for x_step in (0, 1):
        for y_step in (0, 1):
            x = np.clip(base[:, 0] + x_step, 0, width - 1)
            y = np.clip(base[:, 1] + y_step, 0, height - 1)
            weight = np.abs(1 - x_step - fraction[:, 0]) * np.abs(
                1 - y_step - fraction[:, 1]
            )
            result += tile[y, x] * weight[:, np.newaxis]
    return result


class LightTileTests(unittest.TestCase):
    def test_quad_uses_one_block(self) -> None:
        # The second triangle shares the edge between vertices 1 and 2.
        for second in ((2, 1, 3), (1, 3, 2), (3, 2, 1)):
            with self.subTest(second=second):
                indices = np.asarray((0, 1, 2, *second))
                layout = build_light_tile_layout([(indices, 4)])

                self.assertEqual((layout.width, layout.height), (2, 2))
                self.assertFalse(layout.single_blocks.any())
                colors = np.eye(4, 3, dtype=np.float32)
                tile, peak = layout.fill(colors)
                self.assertEqual(peak, 1.0)
                np.testing.assert_allclose(
                    _sample(tile, layout.corner_uvs[0]),
                    colors[indices] * 255.0,
                )

    def test_tiles_hold_the_light_of_every_part(self) -> None:
        rng = np.random.default_rng(1)
        # Strips, fans, loose triangles, a repeated one, and an empty part.
        parts = [
            (np.asarray((0, 1, 2, 2, 1, 3, 2, 3, 4, 4, 3, 5)), 6),
            (np.asarray((0, 1, 2, 0, 2, 3, 0, 3, 4)), 5),
            (np.zeros(0, dtype=np.int64), 0),
            (np.asarray((0, 1, 2, 3, 4, 5, 3, 4, 5, 1, 1, 2)), 6),
            (rng.integers(0, 40, 300), 40),
        ]
        count = sum(vertices for _indices, vertices in parts)
        colors = rng.uniform(0.0, 3.0, (count, 3)).astype(np.float32)
        layout = build_light_tile_layout(parts)
        tile, peak = layout.fill(colors)

        self.assertEqual(tile.dtype, np.uint8)
        self.assertEqual(tile.shape, (layout.height, layout.width, 3))
        self.assertAlmostEqual(peak, float(colors.max()), places=6)
        self.assertEqual(len(layout.corner_uvs), len(parts))
        first = 0
        for (indices, vertices), uvs in zip(parts, layout.corner_uvs):
            self.assertEqual(uvs.shape, (len(indices), 2))
            np.testing.assert_allclose(
                _sample(tile, uvs) * peak / 255.0,
                colors[first : first + vertices][indices],
                atol=0.51 * peak / 255.0,
            )
            first += vertices

    def test_light_is_linear_across_a_loose_triangle(self) -> None:
        layout = build_light_tile_layout([(np.asarray((0, 1, 2)), 3)])
        colors = np.asarray(
            ((0.4, 0.2, 0.6), (1.0, 0.4, 0.6), (0.4, 0.6, 0.8)),
            dtype=np.float32,
        )
        tile, peak = layout.fill(colors)

        self.assertTrue(layout.single_blocks.all())
        np.testing.assert_allclose(
            _sample(tile, layout.corner_uvs[0].mean(axis=0)[np.newaxis]),
            colors.mean(axis=0)[np.newaxis] * 255.0 / peak,
            atol=0.51,
        )

    def test_black_light_and_invalid_indices(self) -> None:
        indices = np.asarray((0, 1, 2, 0, 9, -1))
        layout = build_light_tile_layout([(indices, 3)])
        tile, peak = layout.fill(np.zeros((3, 3), dtype=np.float32))
        self.assertEqual(peak, 0.0)
        self.assertFalse(tile.any())
        self.assertTrue(np.isfinite(layout.corner_uvs[0]).all())

        self.assertIsNone(build_light_tile_layout([]))
        self.assertIsNone(
            build_light_tile_layout([(np.zeros(0, dtype=np.int64), 3)])
        )


if __name__ == "__main__":
    unittest.main()
