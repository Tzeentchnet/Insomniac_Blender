"""Tiles for vertex light that differs between placements of one mesh.

Placements share their mesh, so a light color per placement and vertex cannot
be a mesh attribute. Each placement gets a tile of an image instead. A tile
has a block of 2x2 texels for every one or two triangles, with a vertex at the
center of each texel. Linear filtering then interpolates between the vertices.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

# Texel of a block, as (x, y), for its vertices A, B, C, and D.
_BLOCK_TEXELS = np.array(((0, 0), (1, 0), (0, 1), (1, 1)), dtype=np.int64)


@dataclass(frozen=True, slots=True)
class LightTileLayout:
    """Where the vertices of a mesh are in its tiles, the same for them all."""

    width: int
    height: int
    # One array per part: the tile UV of every triangle corner, with V up.
    corner_uvs: tuple[np.ndarray, ...]
    # Vertices A, B, C, and D of each block, counted across all parts.
    block_vertices: np.ndarray
    # Blocks with one triangle, which have no vertex D.
    single_blocks: np.ndarray

    def fill(self, colors: np.ndarray) -> tuple[np.ndarray, float]:
        """Return a tile, bottom row first, and the light that 255 stands for.

        ``colors`` has a row for every vertex, counted across all parts.
        """

        peak = float(colors.max(initial=0.0))
        blocks = np.zeros(
            (self.height * self.width // 4, 4, 3),
            dtype=np.float32,
        )
        used = blocks[: len(self.block_vertices)]
        used[:] = colors[self.block_vertices]
        single = self.single_blocks
        # This value keeps the filtering linear across the whole triangle.
        used[single, 3] = np.clip(
            used[single, 1] + used[single, 2] - used[single, 0],
            0.0,
            peak,
        )
        if peak > 0.0:
            blocks *= 255.0 / peak
        tile = (
            np.rint(blocks)
            .astype(np.uint8)
            .reshape(self.height // 2, self.width // 2, 2, 2, 3)
            .transpose(0, 2, 1, 3, 4)
            .reshape(self.height, self.width, 3)
        )
        return tile, peak


def build_light_tile_layout(
    parts: Sequence[tuple[np.ndarray, int]],
) -> LightTileLayout | None:
    """Lay out the triangles of a mesh, given indices and vertex counts."""

    corners: list[np.ndarray] = []
    blocks: list[np.ndarray] = []
    singles: list[np.ndarray] = []
    first_vertex = 0
    first_block = 0
    for indices, vertex_count in parts:
        count = len(indices) // 3
        triangles = np.asarray(indices, dtype=np.int64)[: count * 3]
        # The mesh builder drops triangles with invalid indices.
        triangles = np.where(
            (triangles >= 0) & (triangles < vertex_count),
            triangles,
            0,
        ).reshape(-1, 3)
        if vertex_count and count:
            block, slot, vertices, single = _pair_triangles(triangles)
            corners.append(
                np.stack((block + first_block, slot), axis=2).reshape(-1, 2)
            )
            blocks.append(vertices + first_vertex)
            singles.append(single)
            first_block += len(vertices)
        else:
            corners.append(np.zeros((0, 2), dtype=np.int64))
        first_vertex += vertex_count
    if not first_block:
        return None

    columns = math.ceil(math.sqrt(first_block))
    width = columns * 2
    height = math.ceil(first_block / columns) * 2
    corner_uvs = []
    for corner in corners:
        block, slot = corner[:, 0], corner[:, 1]
        texel = _BLOCK_TEXELS[slot] + 2 * np.column_stack(
            (block % columns, block // columns)
        )
        corner_uvs.append(
            ((texel + 0.5) / (width, height)).astype(np.float32)
        )
    return LightTileLayout(
        width=width,
        height=height,
        corner_uvs=tuple(corner_uvs),
        block_vertices=np.concatenate(blocks),
        single_blocks=np.concatenate(singles),
    )


def _pair_triangles(
    triangles: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Put every two consecutive triangles that share an edge in one block.

    Returns the block and the texel of each triangle corner, the vertices of
    each block, and which blocks have one triangle.
    """

    count = len(triangles)
    order = np.arange(count)
    same = triangles[:-1, :, np.newaxis] == triangles[1:, np.newaxis, :]
    shared = same.any(axis=2)
    shared_next = same.any(axis=1)
    pairable = (shared.sum(axis=1) == 2) & (shared_next.sum(axis=1) == 2)
    # A triangle can only be in one block: take every other pair of a run.
    run_start = np.maximum.accumulate(
        np.where(pairable, -1, order[:-1]),
    ) if count > 1 else order[:0]
    paired = np.flatnonzero(
        pairable & ((order[:-1] - run_start - 1) % 2 == 0)
    )

    # The first triangle is ABC, with A outside the shared edge.
    lead = np.zeros(count, dtype=np.int64)
    lead[paired] = np.argmin(shared[paired], axis=1)
    rotated = (lead[:, np.newaxis] + np.arange(3)) % 3
    ordered = np.take_along_axis(triangles, rotated, axis=1)
    slots = np.empty((count, 3), dtype=np.int64)
    np.put_along_axis(
        slots,
        rotated,
        np.broadcast_to(np.arange(3), (count, 3)),
        axis=1,
    )
    # The second one is DCB, with D outside the shared edge.
    second = paired + 1
    slots[second] = np.where(
        triangles[second] == ordered[paired, 1:2],
        1,
        np.where(triangles[second] == ordered[paired, 2:3], 2, 3),
    )

    starts_block = np.ones(count, dtype=bool)
    starts_block[second] = False
    block = np.cumsum(starts_block) - 1
    vertices = np.column_stack((ordered, ordered[:, 0]))
    vertices[paired, 3] = triangles[
        second,
        np.argmin(shared_next[paired], axis=1),
    ]
    single = np.ones(count, dtype=bool)
    single[paired] = False
    return (
        np.broadcast_to(block[:, np.newaxis], (count, 3)),
        slots,
        vertices[starts_block],
        single[starts_block],
    )
