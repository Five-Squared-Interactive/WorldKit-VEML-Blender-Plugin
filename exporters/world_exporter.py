# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# "Save as My World": the open scene written as a world folder, by Blender
# and nothing else.
#
# The work that changes a scene (converting curves and modifiers to meshes,
# baking node materials to textures, turning the sky into a picture) is done
# on a COPY of the file by a second Blender, started in the background from
# Blender's own program file with the script beside this module. So the
# scene a person is working in is never changed, Blender stays usable while
# materials bake, and the work can be cancelled. No thread touches Blender's
# data: the copy is saved on the main thread before the second Blender
# starts, and its output is files, read when it has exited.
#
#   <world folder>/index.veml                        the document
#   <world folder>/assets/model.<hash>.glb           everything shown, as one model
#   <world folder>/assets/linked-object-N.<hash>.glb each object marked as a portal
#   <world folder>/assets/sky.<hash>.png|jpg         the sky, seen or only lighting
#   <world folder>/assets/audio-<hash>.mp3           each speaker's sound
#   <world folder>/assets/lightmap-<hash>.<ext>      each picture of baked light
#   <world folder>/avatars/, scripts/                files the World settings name
#   <world folder>/save-report.json                  what was done, for its author

import json
import os
import shutil
import subprocess
import tempfile
import time

import bpy
from mathutils import Vector

from ..properties import world_assembly, world_document

#: The script the second Blender runs. Read from here, never written.
_STAGE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blend_export.py")

#: What the stage prints before each step, for whoever is waiting.
PROGRESS_MARK = "[world] "

BAKE_RESOLUTION = 1024
BAKE_SAMPLES = 4


class ExportFailed(Exception):
    """The second Blender did not produce a model; the message says what it last said."""


def _bounds(context):
    """The Blender-space box, in scene units, around what is shown, or None."""
    names = {obj.name for obj in context.view_layer.objects}
    low = [float("inf")] * 3
    high = [float("-inf")] * 3
    found = False
    for obj in context.scene.objects:
        if obj.type not in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}:
            continue
        if obj.name not in names or obj.hide_render or not obj.visible_get() or "veml_link_href" in obj:
            continue
        for corner in obj.bound_box:
            point = obj.matrix_world @ Vector(corner)
            for axis in range(3):
                low[axis] = min(low[axis], point[axis])
                high[axis] = max(high[axis], point[axis])
            found = True
    return (tuple(low), tuple(high)) if found else None


class ExportJob:
    """One save in progress: a copy of the scene and the Blender working on it."""

    def __init__(self, context, world_dir, title, room, ship_viewport_sky):
        scene = context.scene
        self.world_dir = world_dir
        self.title = title
        self.room = room
        self.warnings = []
        # Read now, on the main thread, from the scene as it is at the press:
        # the person may go on editing while the copy is worked on.
        self.bounds = _bounds(context)
        raw = scene.get("veml_world")
        if raw is not None and hasattr(raw, "to_dict"):
            raw = raw.to_dict()
        self.settings = world_document.parse_world_settings(
            raw, os.path.dirname(bpy.data.filepath) if bpy.data.filepath else world_dir, self.warnings.append
        )

        self.work = tempfile.mkdtemp(prefix="veml-world-")
        self._log_path = os.path.join(self.work, "stage.log")
        self._model = os.path.join(self.work, "export.glb")
        self._report = os.path.join(self.work, "report.json")
        self._log_read = 0
        self._progress = "Starting"
        copy = os.path.join(self.work, "scene.blend")
        try:
            # A copy: the file on disk, its name and its unsaved state stay
            # as they are, and paths relative to it are rewritten to still
            # point at the same textures.
            bpy.ops.wm.save_as_mainfile(filepath=copy, copy=True, check_existing=False)
            self._log = open(self._log_path, "wb")
            options = {}
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NO_WINDOW
            self._process = subprocess.Popen(
                [
                    bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "47",
                    "--python", _STAGE_SCRIPT, "--",
                    copy, self._model, self._report, str(BAKE_RESOLUTION), str(BAKE_SAMPLES),
                    "0" if ship_viewport_sky else "1",
                ],
                stdout=self._log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **options,
            )
        except Exception:
            self.discard()
            raise

    def running(self):
        return self._process.poll() is None

    def progress(self):
        """The stage's latest line about where the work is."""
        try:
            with open(self._log_path, "rb") as handle:
                handle.seek(self._log_read)
                fresh = handle.read()
        except OSError:
            return self._progress
        self._log_read += len(fresh)
        for line in fresh.decode("utf-8", "replace").splitlines():
            if line.startswith(PROGRESS_MARK):
                self._progress = line[len(PROGRESS_MARK):].strip()
        return self._progress

    def wait(self):
        while self.running():
            time.sleep(0.2)

    def cancel(self):
        if self.running():
            self._process.terminate()
            try:
                self._process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self.discard()

    def discard(self):
        log = getattr(self, "_log", None)
        if log is not None and not log.closed:
            log.close()
        shutil.rmtree(self.work, ignore_errors=True)

    def _last_words(self):
        try:
            with open(self._log_path, "r", encoding="utf-8", errors="replace") as handle:
                lines = [line.rstrip() for line in handle if line.strip()]
        except OSError:
            return ""
        return "\n".join(lines[-8:])

    def finish(self):
        """Write the world folder from what the stage produced; the work folder is removed either way.

        Returns {"files", "entry_source", "warnings", "report"}.
        """
        try:
            self._log.close()
            code = self._process.returncode
            if code != 0 or not os.path.isfile(self._model) or not os.path.isfile(self._report):
                raise ExportFailed("Blender could not export the scene (exit %s).\n%s" % (code, self._last_words()))
            with open(self._report, "r", encoding="utf-8") as handle:
                report = json.load(handle)
            saved = world_assembly.assemble(
                self.world_dir, self._model, report, self.title,
                room=self.room, settings=self.settings, bounds=self.bounds,
            )
            saved["warnings"] = self.warnings + saved["warnings"]
            return saved
        finally:
            self.discard()
