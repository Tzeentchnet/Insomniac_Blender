from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import bpy


LOGGER = logging.getLogger(__name__)

# Every datablock type an import can create.
_DATABLOCK_COLLECTIONS = (
    "actions",
    "armatures",
    "collections",
    "curves",
    "images",
    "lights",
    "materials",
    "meshes",
    "objects",
    "worlds",
)


def snapshot_datablocks() -> dict[str, set[bpy.types.ID]]:
    return {
        name: set(getattr(bpy.data, name))
        for name in _DATABLOCK_COLLECTIONS
    }


def remove_new_datablocks(
    snapshot: dict[str, set[bpy.types.ID]],
) -> None:
    created: set[bpy.types.ID] = set()
    for name in _DATABLOCK_COLLECTIONS:
        created.update(set(getattr(bpy.data, name)) - snapshot[name])
    if created:
        bpy.data.batch_remove(created)


@contextmanager
def discard_failed_import(context: bpy.types.Context) -> Iterator[None]:
    """Leave the open file as it was if the enclosed import raises.

    A cancelled operator pushes no undo step, so a partial import would
    otherwise stay in the file with no way to undo it.
    """

    snapshot = snapshot_datablocks()
    scene = context.scene
    world = scene.world
    frame = scene.frame_current
    view_layer = context.view_layer
    active = view_layer.objects.active
    selected = tuple(view_layer.objects.selected)
    try:
        yield
    except Exception:
        try:
            # An armature may still be in Edit Mode.
            if (
                view_layer.objects.active is not None
                and view_layer.objects.active.mode != "OBJECT"
            ):
                bpy.ops.object.mode_set(mode="OBJECT")
            scene.world = world
            remove_new_datablocks(snapshot)
            if scene.frame_current != frame:
                scene.frame_set(frame)
            # The layer lists removed objects as empty entries until updated.
            view_layer.update()
            for obj in tuple(view_layer.objects.selected):
                obj.select_set(False)
            for obj in selected:
                obj.select_set(True)
            view_layer.objects.active = active
        except Exception:
            # Report the import failure, not a failure to clean up after it.
            LOGGER.exception("Could not remove a partial import")
        raise
