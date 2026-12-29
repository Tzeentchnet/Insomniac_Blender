from __future__ import annotations

import logging

import bpy

from .action_range import (
    register_action_range_sync,
    unregister_action_range_sync,
)
from .asset_cache import ensure_asset_library_registered
from .operators import (
    CLASSES as OPERATOR_CLASSES,
    INSOMNIAC_OT_rebuild_asset_library,
)
from .panels import CLASSES as PANEL_CLASSES
from .preferences import (
    CLASSES as PREFERENCE_CLASSES,
    addon_preferences,
)
from .properties import (
    CLASSES as PROPERTY_CLASSES,
    InsomniacSceneSettings,
    register_scene_settings_persistence,
    unregister_scene_settings_persistence,
)


LOGGER = logging.getLogger(__name__)

CLASSES = (
    *PREFERENCE_CLASSES,
    *PROPERTY_CLASSES,
    *OPERATOR_CLASSES,
    *PANEL_CLASSES,
)


def _import_menu(self, _context) -> None:
    self.layout.operator(
        "insomniac.select_source",
        text="Insomniac Game Assets",
    )


def register() -> None:
    registered: list[type] = []
    scene_property_added = False
    persistence_registered = False
    action_range_registered = False
    menu_added = False
    try:
        for cls in CLASSES:
            bpy.utils.register_class(cls)
            registered.append(cls)
        bpy.types.Scene.insomniac_asset_io = bpy.props.PointerProperty(
            type=InsomniacSceneSettings
        )
        scene_property_added = True
        register_scene_settings_persistence()
        persistence_registered = True
        register_action_range_sync()
        action_range_registered = True
        bpy.types.TOPBAR_MT_file_import.append(_import_menu)
        menu_added = True
        preferences = addon_preferences(bpy.context)
        if preferences is not None:
            try:
                ensure_asset_library_registered(
                    bpy.context,
                    bpy.path.abspath(preferences.asset_cache_directory),
                )
            except OSError as exc:
                # The preference that fixes this is only reachable while the
                # extension is enabled.
                LOGGER.warning(
                    "The Asset Browser library was not registered because "
                    "the cache directory is unavailable: %s",
                    exc,
                )
    except Exception:
        if menu_added:
            bpy.types.TOPBAR_MT_file_import.remove(_import_menu)
        if action_range_registered:
            unregister_action_range_sync()
        if persistence_registered:
            unregister_scene_settings_persistence()
        if scene_property_added:
            del bpy.types.Scene.insomniac_asset_io
        for cls in reversed(registered):
            bpy.utils.unregister_class(cls)
        raise


def unregister() -> None:
    INSOMNIAC_OT_rebuild_asset_library.stop_active_job(bpy.context)
    bpy.types.TOPBAR_MT_file_import.remove(_import_menu)
    unregister_action_range_sync()
    unregister_scene_settings_persistence()
    del bpy.types.Scene.insomniac_asset_io
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
