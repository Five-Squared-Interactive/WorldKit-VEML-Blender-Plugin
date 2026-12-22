# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# VEML Import/Export: write a Blender scene as a world (a VEML document
# plus glTF), read one back, and optionally upload a world to a publish
# address. `blender_manifest.toml` beside this file says what the add-on is.

import bpy

from . import operators
from . import panels
from . import properties
from .properties import net


def menu_func_export(self, context):
    self.layout.operator(operators.EXPORT_OT_veml.bl_idname, text="VEML (.veml)")


def menu_func_import(self, context):
    self.layout.operator(operators.IMPORT_OT_veml.bl_idname, text="VEML (.veml)")


def register():
    properties.register()
    operators.register()
    # Nothing connects unless Blender's Allow Online Access is on. The
    # modules that connect are free of bpy, so they are told how to ask.
    net.set_online_check(lambda: bool(bpy.app.online_access))
    panels.register()
    bpy.types.TOPBAR_MT_file_export.append(menu_func_export)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    bpy.types.TOPBAR_MT_file_export.remove(menu_func_export)
    panels.unregister()
    operators.unregister()
    properties.unregister()
    net.set_online_check(None)

