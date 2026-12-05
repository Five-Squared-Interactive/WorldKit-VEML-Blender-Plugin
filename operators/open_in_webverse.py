# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: MIT

#
# "Open in WebVerse": one press that saves the file and opens it in the
# browser, where WebVerse converts it. What is Blender's here is small on
# purpose: the save, the list of image files the scene uses, and the browser
# open. The serving and the address are properties/open_in_webverse.py,
# tested without Blender.

import bpy

from ..properties import open_in_webverse as share
from ..properties.addon_preferences import ADDON_PACKAGE

_server = None


def _share_server():
    global _server
    if _server is None:
        _server = share.ShareServer()
    return _server


def shutdown():
    """Stops the listener; the add-on's unregister calls it."""
    global _server
    if _server is not None:
        _server.close()
        _server = None


def _open_url(address):
    """Hand an address to the desktop's browser: a named seam, so a check can read the address instead of opening one."""
    bpy.ops.wm.url_open(url=address)


def _import_viewer_url(context):
    """Where the file opens: the Open in WebVerse address a packaged build fills, else the viewer a person set."""
    entry = context.preferences.addons.get(ADDON_PACKAGE)
    if entry is None:
        return ""
    prefs = entry.preferences
    return getattr(prefs, "import_viewer_url", "") or getattr(prefs, "viewer_url", "") or ""


def _image_paths():
    """The image files the scene reads from disk: what the import needs beside the .blend. Packed images travel inside it."""
    paths = []
    for image in bpy.data.images:
        if image.source != 'FILE' or image.packed_file is not None or not image.filepath:
            continue
        paths.append(bpy.path.abspath(image.filepath))
    return paths


class VEML_OT_open_in_webverse(bpy.types.Operator):
    """Save this file and open it in WebVerse, which converts it there"""
    bl_idname = "veml.open_in_webverse"
    bl_label = "Open in WebVerse"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        error = share.validate_open_inputs(_import_viewer_url(context), bpy.data.filepath)
        if error:
            cls.poll_message_set(error)
            return False
        return True

    def execute(self, context):
        viewer = _import_viewer_url(context)
        error = share.validate_open_inputs(viewer, bpy.data.filepath)
        if error:
            self.report({'ERROR'}, error)
            return {'CANCELLED'}
        # Always saved, not only when Blender thinks the file is dirty: the
        # press's promise is that what opens is what is on screen, and the
        # dirty flag misses some changes (a rename from a script, in 5.2).
        try:
            bpy.ops.wm.save_mainfile()
        except RuntimeError as err:
            self.report({'ERROR'}, "Could not save the file: %s" % err)
            return {'CANCELLED'}
        files, skipped = share.share_files(bpy.data.filepath, _image_paths())
        listing = _share_server().publish(files)
        address = share.viewer_import_url(viewer, listing)
        if address is None:
            self.report({'ERROR'}, "could not build the address to open")
            return {'CANCELLED'}
        _open_url(address)
        note = "Opening in WebVerse. " + share.BROWSER_ASKS
        if skipped:
            note += " %d image(s) share a name with another and were left out." % len(skipped)
        self.report({'INFO'}, note)
        return {'FINISHED'}
