# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# Publish To starts empty in every scene, so the first press of Save as My
# World writes a folder and contacts nobody. A build may carry a publish
# address; this puts it in the field for a person who wants to use it, and
# does nothing else: no save, no upload, no sign-in. What the button is
# called and what its tooltip says may come with the build, which knows the
# name of the service it points at; this file knows none.

import bpy

from ..properties import site_defaults


class VEML_OT_fill_publish_address(bpy.types.Operator):
    """Put the publish address this build came with into Publish To. Publishing there uploads the world and needs a sign-in"""
    bl_idname = "veml.fill_publish_address"
    bl_label = site_defaults.PUBLISH_BUTTON_LABEL
    bl_options = {'REGISTER', 'INTERNAL'}

    @classmethod
    def description(cls, context, properties):
        return site_defaults.publish_button_description()

    @classmethod
    def poll(cls, context):
        if not site_defaults.default_publish_endpoint():
            cls.poll_message_set("This build came with no publish address. Type the address of a publish service.")
            return False
        return True

    def execute(self, context):
        context.scene.veml_scene_properties.publish_endpoint = site_defaults.default_publish_endpoint()
        return {'FINISHED'}
