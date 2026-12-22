# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# "Save as My World": writes the open scene to a folder as a world, and,
# when a publish address is set, uploads that folder there.
#
# Saving needs no account and no connection. Publishing happens only on
# this press, only with an address in the panel, and only while Blender's
# online access is on; every reason it cannot proceed is found before
# anything is written or sent. The rules live in the bpy-free modules under
# properties/, so they are checked without Blender.
#
# The export is done by a second Blender on a copy of the scene
# (exporters/world_exporter.py). Pressed in the interface, the operator is
# modal: Blender stays usable while materials bake, the status bar says
# where the work is, and Esc cancels it. Called from a script it waits.

import os
import uuid
import webbrowser

import bpy

from .. import addon
from ..exporters import world_exporter
from ..properties import deploy_command, net, publish_client, sign_in_flow, site_defaults
from . import sign_in as sign_in_op
from .open_my_world import _viewer_url


def _resolve_token(context):
    """Which credential publishes, where it came from, and whether the two sources disagree.

    The environment variable wins over the stored preference, and when both
    are set and differ the panel says which one is used. Reads only what is
    stored: the panel calls this while drawing, and drawing never connects.
    """
    prefs = addon.preferences(context)
    return deploy_command.resolve_publish_token(
        os.environ.get(deploy_command.PUBLISH_TOKEN_VAR, ""),
        "" if prefs is None else getattr(prefs, "publish_token", ""),
    )


def _renew_before_publish(context):
    """On the press only: a stored token near its end is renewed before it goes out.

    One bounded request, made because the person has just asked to publish.
    Returns an error sentence when the token address could not be reached
    (the tokens are kept and the publish does not start), or None.
    """
    if os.environ.get(deploy_command.PUBLISH_TOKEN_VAR, ""):
        return None
    prefs = addon.preferences(context)
    if prefs is None:
        return None
    stored = {
        "access": getattr(prefs, "publish_token", ""),
        "refresh": getattr(prefs, "refresh_token", ""),
        "expires_at": getattr(prefs, "token_expires_at", 0) or None,
    }
    if not stored["refresh"] or not sign_in_flow.needs_refresh(stored["expires_at"]):
        return None
    session = sign_in_flow.resolve_session(
        stored, getattr(prefs, "oauth_token_url", ""), getattr(prefs, "oauth_client_id", "")
    )
    if session["state"] == "renewed":
        sign_in_op.store_tokens(prefs, session["access"], session["refresh"], session["expires_at"])
    elif session["state"] == "signed_out":
        sign_in_op.clear_tokens(prefs)
    elif session["state"] == "unreachable":
        return "Could not reach the token address (%s). Your sign-in is kept; try again in a moment." % session.get("reason", "")
    return None


def _room(veml):
    """The room the document declares, from the panel's Synchronization fields, or None.

    Only when synchronization is on, its type is `worldsync`, and there is
    an address: the panel's, else the one the build supplies. A scene with
    no session name gets one of its own, kept on the scene so every save
    meets in the same room.
    """
    if not veml.sync_enabled or veml.sync_type.strip() != "worldsync":
        return None
    address = veml.sync_address.strip() or site_defaults.default_sync_address()
    if not address:
        return None
    session = veml.sync_session.strip() or veml.sync_id.strip()
    if not session:
        session = f"room-{uuid.uuid4().hex[:16]}"
        veml.sync_id = session
    return {"type": "worldsync", "address": address, "id": "main", "session": session}


def _title(veml):
    if veml.deploy_title.strip():
        return veml.deploy_title.strip()
    if bpy.data.filepath:
        return os.path.splitext(os.path.basename(bpy.data.filepath))[0]
    return veml.title or "Untitled World"


class VEML_OT_save_as_my_world(bpy.types.Operator):
    """Write this scene to a folder as a world. With a Publish To address, also upload it there"""
    bl_idname = "veml.save_as_my_world"
    bl_label = "Save as My World"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        veml = context.scene.veml_scene_properties
        error = deploy_command.validate_deploy_inputs(bpy.data.filepath, veml.deploy_dir)
        if error:
            cls.poll_message_set(error)
            return False
        if _active is not None:
            cls.poll_message_set("A world is already being saved. Press Esc to cancel it.")
            return False
        return True

    def _ready(self, context):
        """None when the save may start; otherwise the set to return, everything already reported."""
        veml = context.scene.veml_scene_properties
        error = deploy_command.validate_deploy_inputs(bpy.data.filepath, veml.deploy_dir)
        if error:
            self.report({'ERROR'}, error)
            return {'CANCELLED'}
        if not veml.publish_endpoint:
            return None
        if not net.online():
            self.report({'ERROR'}, net.OFFLINE_MESSAGE + " To save the world to a folder only, clear Publish To.")
            return {'CANCELLED'}
        sign_in_op.clear_notice()
        unreachable = _renew_before_publish(context)
        if unreachable:
            self.report({'ERROR'}, unreachable)
            return {'CANCELLED'}
        token, source, conflict = _resolve_token(context)
        error = deploy_command.validate_publish_inputs(veml.publish_endpoint, token)
        if error:
            # A missing or expired token starts the sign-in here and
            # finishes this publish when the token arrives.
            if deploy_command.token_needs_sign_in(token):
                started = sign_in_op.start_sign_in(
                    addon.preferences(context),
                    then="publish",
                    run_publish=lambda: _publish_later(context),
                    open_browser=webbrowser.open,
                )
                if started:
                    self.report({'ERROR'}, error + " " + started)
                    return {'CANCELLED'}
                self.report({'INFO'}, "Sign in in your browser; the world publishes on its own once you have.")
                return {'FINISHED'}
            self.report({'ERROR'}, error)
            return {'CANCELLED'}
        if conflict:
            self.report(
                {'WARNING'},
                f"publishing with the token from {source}; the add-on preferences hold a different one",
            )
        return None

    def execute(self, context):
        """From a script: start the export, wait for it, and finish."""
        refused = self._ready(context)
        if refused is not None:
            return refused
        if _run_publish_for_test is not None:
            return _run_publish_for_test(context)
        job, error = _start(context)
        if job is None:
            self.report({'ERROR'}, error)
            return {'CANCELLED'}
        job.wait()
        return _finish(context, job, self)

    def invoke(self, context, event):
        """From the interface: start the export and stay out of the way until it is done."""
        global _active
        refused = self._ready(context)
        if refused is not None:
            return refused
        if _run_publish_for_test is not None:
            return _run_publish_for_test(context)
        job, error = _start(context)
        if job is None:
            self.report({'ERROR'}, error)
            return {'CANCELLED'}
        self._job = job
        _active = job
        self._timer = context.window_manager.event_timer_add(0.25, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _leave(self, context):
        global _active
        _active = None
        context.window_manager.event_timer_remove(self._timer)
        context.workspace.status_text_set(None)

    def modal(self, context, event):
        if event.type == 'ESC':
            self._job.cancel()
            self._leave(context)
            self.report({'INFO'}, "Save as My World was cancelled. Nothing was written.")
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}
        if self._job.running():
            context.workspace.status_text_set("Save as My World: %s. Esc cancels" % self._job.progress())
            return {'PASS_THROUGH'}
        self._leave(context)
        return _finish(context, self._job, self)

    def cancel(self, context):
        # Blender is closing, or the window went away, with the export running.
        self._job.cancel()
        self._leave(context)


#: The export the interface is waiting on, or None. One at a time.
_active = None

#: A check replaces this to see that a sign-in's continuation runs.
_run_publish_for_test = None


def _start(context):
    """(job, None), or (None, why the export could not start)."""
    veml = context.scene.veml_scene_properties
    world_dir = bpy.path.abspath(deploy_command.effective_world_dir(veml.deploy_dir, bpy.data.filepath))
    try:
        return world_exporter.ExportJob(
            context, world_dir, _title(veml), _room(veml), ship_viewport_sky=not veml.no_lookdev_sky
        ), None
    except Exception as err:
        return None, "The export could not be started: %s" % err


def _publish_later(context):
    """After a sign-in the publish button started: export without blocking Blender, then publish."""
    if _run_publish_for_test is not None:
        return _run_publish_for_test(context)
    job, error = _start(context)
    if job is None:
        print("[veml] error: " + error)
        return

    def poll():
        if job.running():
            return 0.5
        _finish(context, job, None)
        return None

    bpy.app.timers.register(poll, first_interval=0.5)


def _finish(context, job, op=None):
    """Write the world from a finished export, then publish it when an address is set.

    `op` reports for the operator; the sign-in continuation has none.
    """
    def report(kind, text):
        if op is not None:
            op.report({kind}, text)
        else:
            print("[veml] %s: %s" % (kind.lower(), text))

    veml = context.scene.veml_scene_properties
    world_dir = job.world_dir
    try:
        saved = job.finish()
    except Exception as err:
        report('ERROR', "The world could not be written to %s: %s" % (world_dir, err))
        return {'CANCELLED'}
    for warning in saved["warnings"]:
        report('WARNING', warning)

    published = ""
    if veml.publish_endpoint:
        try:
            files = publish_client.describe_files(world_dir, saved["files"])
            result = publish_client.publish(
                veml.publish_endpoint,
                _resolve_token(context)[0],
                files,
                world_id=veml.publish_world_id,
                visibility="restricted" if veml.restricted else "public",
                viewers=deploy_command.parse_viewers(veml.viewers) if veml.restricted else (),
            )
        except (publish_client.PublishError, net.Offline) as err:
            report('ERROR', "%s The world is saved in %s." % (err, world_dir))
            return {'CANCELLED'}
        published = result["url"]
        # Remembered on the scene, so the next press updates this world at
        # the same address, and "Open in Browser" has an address to open.
        veml.publish_world_id = result["world_id"]
        veml.world_url = published
        # Saved into the file when there is one, so the scene still knows
        # its world after Blender is closed.
        if bpy.data.filepath:
            try:
                bpy.ops.wm.save_mainfile()
            except RuntimeError as err:
                report('WARNING', "the world's address could not be saved into the file (%s); save the scene before closing it" % err)

    # The status bar shows only the last report, so it carries the address
    # or folder, where a visitor arrives, and the first thing to fix.
    kind, text = deploy_command.final_report(
        world_dir, "entry point: " + saved["entry_source"], published, saved["warnings"]
    )
    report(kind, text)

    if published and deploy_command.should_open_after_publish(veml.open_after_publish, _viewer_url(context), published):
        bpy.ops.veml.open_my_world()
        if kind == "WARNING":
            report(kind, text)
    return {'FINISHED'}
