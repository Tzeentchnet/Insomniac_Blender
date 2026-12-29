"""Baked light that RFoM stores for the vertices of Ties and terrain."""

from __future__ import annotations

import numpy as np

# A light color has a luma of 1. Two bytes hold the parts that red and green
# have in it, and blue has the rest.
_LUMA_WEIGHTS = np.array((0.299, 0.587, 0.114), dtype=np.float32)


def decode_light_colors(parts: np.ndarray) -> np.ndarray:
    """Return RGB light colors from an array of two bytes per vertex."""

    red_green = parts.astype(np.float32) / 255.0
    blue = np.maximum(1.0 - red_green.sum(axis=1), 0.0)
    return np.column_stack((red_green, blue)) / _LUMA_WEIGHTS


def decode_light_words(words: np.ndarray) -> np.ndarray:
    """Return the RGB light on a flat surface from four bytes per vertex.

    The first two bytes pack a tangent-space light vector as 5:5:6 bits. Its
    last part is the light on a surface without a normal map.
    """

    intensity = (words[:, 1] & 0x3F).astype(np.float32) / 64.0
    return decode_light_colors(words[:, 2:4]) * intensity[:, np.newaxis]
