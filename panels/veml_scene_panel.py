# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

#

import bpy

from ..operators.open_my_world import _viewer_url
from ..operators import sign_in as sign_in_op
from ..operators.save_as_my_world import _resolve_token
from ..properties import deploy_command, lookdev_sky, net, site_defaults
from ..operators.open_in_webverse import _import_viewer_url
from ..properties import open_in_webverse as open_in_webverse_share


# The World settings, as the panel groups them.
_WORLD_GROUPS = (
    ("Movement", 'MOD_DYNAMICPAINT', ("fly", "speed", "gravity", "jump_height")),
    ("People", 'COMMUNITY', ("avatar", "labels", "label_height", "tint")),
    ("Chat", 'OUTLINER_DATA_GP_LAYER', ("chat", "chat_panel")),
    ("Phone Buttons and Menu", 'MOD_SMOOTH', ("phone_jump", "phone_chat", "phone_fly", "menu")),
    ("VR", 'VIEW_CAMERA', ("vr_turn", "vr_stick", "vr_left", "vr_right")),
    ("Sky", 'LIGHT_SUN', ("sky", "sun_elevation", "sun_azimuth")),
    ("Scripts", 'FILE_SCRIPT', ("scripts",)),
)


class VEML_PT_scene_panel(bpy.types.Panel):
    """VEML properties panel for scene/world settings"""
    bl_label = "VEML World"
    bl_idname = "VEML_PT_scene_panel"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "scene"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        veml = scene.veml_scene_properties

        layout.use_property_split = True
        layout.use_property_decorate = False

        # Metadata
        layout.prop(veml, "title")

        # World settings: how the published world behaves. Every field
        # reads and writes the scene's veml_world, which Save as My World
        # writes into the world; a field left at its default is not stored.
        ws = scene.veml_world_settings
        for title, icon, names in _WORLD_GROUPS:
            layout.separator()
            box = layout.box()
            box.label(text=title, icon=icon)
            for name in names:
                if name in ("sun_elevation", "sun_azimuth") and not ws.sky:
                    continue
                if name == "chat_panel" and not ws.chat:
                    continue
                box.prop(ws, name)

        # Synchronization Service
        layout.separator()
        box = layout.box()
        box.label(text="Synchronization Service", icon='LINKED')
        box.prop(veml, "sync_enabled")
        if veml.sync_enabled:
            box.prop(veml, "sync_type")
            box.prop(veml, "sync_address")
            box.prop(veml, "sync_id")
            box.prop(veml, "sync_session")

        # File > Export writes this background. Save as My World does not use
        # it: that world takes its background from the scene's World.
        layout.separator()
        box = layout.box()
        box.label(text="Background (File > Export only)", icon='WORLD')
        box.prop(veml, "background_type")
        if veml.background_type == 'COLOR':
            box.prop(veml, "background_color")
        elif veml.background_type == 'PANORAMA':
            box.prop(veml, "background_panorama")

        # Save as My World: a folder first. Nothing here needs an account
        # or a connection until a publish address is filled in.
        layout.separator()
        box = layout.box()
        box.label(text="Save as My World", icon='EXPORT')
        box.prop(veml, "deploy_dir")
        if not veml.deploy_dir:
            world_dir = deploy_command.default_world_dir(bpy.data.filepath)
            if world_dir:
                box.label(text=f"Writes to {world_dir}", icon='FILE_FOLDER')
        box.prop(veml, "deploy_title")
        # Named for what the person sees: the label says which file lights
        # the viewport, when one does.
        sky = lookdev_sky.viewport_sky_name(getattr(context, "screen", None))
        box.prop(veml, "no_lookdev_sky", text=lookdev_sky.checkbox_text(sky))

        # Publishing is optional, and off until there is an address.
        box.prop(veml, "publish_endpoint")
        online = net.online()
        error = deploy_command.validate_deploy_inputs(bpy.data.filepath, veml.deploy_dir)
        if not veml.publish_endpoint:
            box.label(text="Empty: the world is written to the folder and nothing is uploaded.", icon='INFO')
            if site_defaults.default_publish_endpoint():
                # What using the build's address means, in the build's own
                # words when it gave any, shown before the button is pressed.
                for line in site_defaults.publish_button_lines():
                    box.label(text=line)
                box.operator("veml.fill_publish_address", text=site_defaults.publish_button_label())
        else:
            box.label(text="The world's files are uploaded to this address when you press the button.", icon='INFO')
            box.prop(veml, "restricted")
            if veml.restricted:
                box.prop(veml, "viewers")
            if veml.publish_world_id:
                # The id is the address's own, shown but not typed. The X
                # is how this scene stops updating that world.
                row = box.row(align=True)
                field = row.row()
                field.enabled = False
                field.prop(veml, "publish_world_id")
                row.operator("veml.publish_as_new_world", text="", icon='X')
            # Only what is stored is read here: drawing never connects.
            token, source, conflict = _resolve_token(context)
            if sign_in_op.notice():
                box.label(text=sign_in_op.notice(), icon='INFO')
            if not online:
                box.label(text="Online access is off in Blender, so publishing is unavailable.", icon='ERROR')
                box.label(text="Preferences > System > Network > Allow Online Access.")
            else:
                publish_error = deploy_command.validate_publish_inputs(veml.publish_endpoint, token)
                if error is None:
                    error = publish_error
                if publish_error and deploy_command.token_needs_sign_in(token):
                    box.operator("veml.sign_in", icon='URL')
                elif publish_error is None:
                    if conflict:
                        box.label(
                            text=deploy_command.PUBLISH_TOKEN_VAR + " is set and differs from the preference.",
                            icon='ERROR',
                        )
                    line = deploy_command.describe_publish_token(token, source)
                    if line:
                        box.label(text=line, icon='CHECKMARK')
            box.prop(veml, "open_after_publish")
        if error:
            box.label(text=error, icon='ERROR')

        row = box.row()
        row.enabled = error is None and (online or not veml.publish_endpoint)
        label = "Save and Publish" if veml.publish_endpoint else "Save as My World"
        row.operator("veml.save_as_my_world", icon='EXPORT', text=label)

        # Open in Browser: a publish fills the address in; a world on a
        # person's own server needs it pasted once.
        box.prop(veml, "world_url")
        view_error = deploy_command.validate_view_inputs(_viewer_url(context), veml.world_url)
        if view_error:
            box.label(text=view_error, icon='INFO')
        row = box.row()
        row.enabled = view_error is None
        row.operator("veml.open_my_world", icon='URL')

        # Optimize in WebVerse: the saved file goes to a page in the
        # browser, on this computer, which converts and optimizes it there.
        layout.separator()
        box = layout.box()
        box.label(text="Optimize in WebVerse", icon='URL')
        if not online:
            box.label(text="Needs Allow Online Access: the page is on the internet.", icon='INFO')
        else:
            open_error = open_in_webverse_share.validate_open_inputs(_import_viewer_url(context), bpy.data.filepath)
            if open_error:
                box.label(text=open_error, icon='INFO')
            else:
                box.label(text="Opens your browser. The page reads this file from this computer.", icon='INFO')
        row = box.row()
        row.enabled = online and open_in_webverse_share.validate_open_inputs(_import_viewer_url(context), bpy.data.filepath) is None
        row.operator("veml.open_in_webverse", icon='URL')
