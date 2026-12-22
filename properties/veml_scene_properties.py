# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

#

import bpy
from . import site_defaults
from bpy.props import (
    StringProperty,
    EnumProperty,
    BoolProperty,
    FloatProperty,
    FloatVectorProperty,
)


class VEMLSceneProperties(bpy.types.PropertyGroup):
    """VEML-specific properties for the scene/world"""

    # Metadata
    title: StringProperty(
        name="Title",
        description="Title for the VEML world",
        default="Untitled World",
    )

    scripts: StringProperty(
        name="Scripts",
        description="Comma-separated list of script files to include",
        default="",
    )

    # Background
    background_type: EnumProperty(
        name="Background Type",
        description="Type of background for the world",
        items=[
            ('COLOR', "Color", "Solid color background"),
            ('PANORAMA', "Panorama", "Panoramic image background"),
            ('PROCEDURAL', "Procedural Sky", "Lite procedural sky"),
        ],
        default='COLOR',
    )

    background_color: FloatVectorProperty(
        name="Background Color",
        description="Background color",
        subtype='COLOR',
        size=4,
        min=0.0,
        max=1.0,
        default=(0.5, 0.7, 1.0, 1.0),
    )

    background_panorama: StringProperty(
        name="Panorama",
        description="Path to panorama image file",
        default="",
        subtype='FILE_PATH',
    )

    # Procedural sky settings
    procedural_day_night_cycle: BoolProperty(
        name="Day/Night Cycle",
        description="Enable day/night cycle",
        default=True,
    )

    procedural_sun_enabled: BoolProperty(
        name="Sun Enabled",
        description="Enable procedural sun",
        default=True,
    )

    procedural_moon_enabled: BoolProperty(
        name="Moon Enabled",
        description="Enable procedural moon",
        default=True,
    )

    procedural_stars_enabled: BoolProperty(
        name="Stars Enabled",
        description="Enable stars",
        default=True,
    )

    procedural_clouds_enabled: BoolProperty(
        name="Clouds Enabled",
        description="Enable procedural clouds",
        default=True,
    )

    # Effects - Fog
    fog_enabled: BoolProperty(
        name="Fog Enabled",
        description="Enable lite fog effect",
        default=False,
    )

    fog_color: FloatVectorProperty(
        name="Fog Color",
        description="Color of the fog",
        subtype='COLOR',
        size=4,
        min=0.0,
        max=1.0,
        default=(0.5, 0.5, 0.5, 1.0),
    )

    fog_density: FloatProperty(
        name="Fog Density",
        description="Density of the fog",
        default=0.5,
        min=0.0,
        max=1.0,
    )

    # Synchronization Service
    sync_enabled: BoolProperty(
        name="Enable Synchronization",
        description=(
            "Make this world a room people can meet in. On by default: "
            "an empty Address uses the rendezvous this build names"
        ),
        # A world is a room by default. A .blend
        # that stored False keeps it (stored values win); unticking is the
        # way to say no room.
        default=True,
    )

    sync_type: StringProperty(
        name="Type",
        description=(
            "Type of synchronization service. worldsync is the serverless "
            "protocol the shell speaks; vss is the legacy server path "
            "the direct exporter still writes"
        ),
        # New scenes default to what the shell implements;
        # a .blend that stored "vss" keeps it (stored values win).
        default="worldsync",
    )

    sync_address: StringProperty(
        name="Address",
        description="Address of the synchronization service",
        default="",
    )

    sync_id: StringProperty(
        name="Session ID",
        description="UUID-encoded session identifier",
        default="",
    )

    sync_session: StringProperty(
        name="Session Name",
        description="Human-readable name for the session",
        default="",
    )

    # Save as My World
    deploy_dir: StringProperty(
        name="World Folder",
        description=(
            "Folder the world is written to: index.veml and its assets. Leave empty "
            "to write it beside the .blend, in a folder named for it"
        ),
        default="",
        subtype='DIR_PATH',
    )

    deploy_title: StringProperty(
        name="World Title",
        description="The world's title. Leave empty to use the .blend file's name",
        default="",
    )

    no_lookdev_sky: BoolProperty(
        name="Ignore Viewport Sky",
        description=(
            "Do not use Blender's Material Preview environment as this world's "
            "sky. That picture (forest.exr unless you changed it) is never saved in "
            "the .blend. Ticked by default: the world gets the sky you set in the "
            "scene's World, not the preview. Untick to carry the preview "
            "environment, which is what your glass and metal reflect while you work"
        ),
        default=True,
    )

    # Publishing is optional and per scene: a .blend may belong at a
    # different address than the last one did. The token is a credential and
    # lives in the add-on preferences, not here.
    publish_endpoint: StringProperty(
        name="Publish To",
        description=(
            "Optional. The address of a publish service the world's files are "
            "uploaded to when you press the button, e.g. https://worlds.example: "
            "your own server or any other. Leave empty to write the world to "
            "its folder and upload nothing"
        ),
        # Empty in every build: the first press writes a folder and contacts
        # nobody. A build's own address is offered by a button beside it.
        default="",
    )

    restricted: BoolProperty(
        name="Only People I Allow",
        description=(
            "Publish the world so only you and the people you list can open "
            "it. They sign in with the service's identity provider, and the "
            "service checks them against your list; the "
            "world is not listed. Untick to publish for anyone and list it"
        ),
        # Off: publishing lists the world unless the author asks otherwise.
        default=False,
    )

    viewers: StringProperty(
        name="Allowed Viewers",
        description=(
            "Who may open the world when it is restricted: email addresses, "
            "separated by commas or spaces. Applied when you press the button; "
            "the service keeps the list across re-publishes"
        ),
        default="",
    )

    open_after_publish: BoolProperty(
        name="Open When Published",
        description=(
            "Open the world's address in your web browser as soon as it "
            "publishes, instead of leaving the address in the status bar to "
            "copy. Untick to just get the link"
        ),
        # On, because "press the button and be in your world" is the point.
        # Nothing opens for a local deploy - there is no address -
        # and nothing opens when no viewer is configured.
        default=True,
    )

    world_url: StringProperty(
        name="World Address",
        description=(
            "Where this world is served. A successful publish fills this in; "
            "for a local deploy, paste the address your server exposes the "
            "world's index.veml at. The Open in Browser button opens it in "
            "the viewer"
        ),
        default="",
    )

    publish_world_id: StringProperty(
        name="World ID",
        description=(
            "Filled in by the first publish. Kept so the next press updates THIS world "
            "at the same address instead of creating a new one. Shown read-only because it is "
            "the service's id; use Publish as New World (the X beside it) to stop updating it"
        ),
        default="",
    )
