# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# From what the export stage left in its work folder to a world folder.
#
# exporters/blend_export.py, run by Blender on a copy of the scene, writes a
# model glb, a report, and files beside them: a sky picture, one glb per
# portal, one MP3 per speaker, one picture per baked light. This module reads
# the report and puts those files in the world under names made from their
# content, writes the names into the model where the model refers to them,
# and builds the data the document is written from. No `bpy` here, so it is
# checked on plain Python against a hand-made work folder.

import json
import os
import re
import shutil
import struct

from . import world_document

SAVE_REPORT = "save-report.json"

_GLB_MAGIC = 0x46546C67
_JSON_CHUNK = 0x4E4F534A
_BIN_CHUNK = 0x004E4942

#: The viewport's plain backdrop, shown where its environment only lights.
LOOKDEV_BACKDROP_COLOR = "#404040ff"

AUDIO_EXTENSION = "KHR_audio_emitter"
LIGHTMAP_KEY = "veml_lightmap"
LIGHTMAP_INTENSITY_KEY = "veml_lightmap_intensity"


class AssemblyError(Exception):
    """The export stage's output could not be made into a world."""


# --- a glb's two chunks ----------------------------------------------------


def split_glb(data):
    """(json dict, binary chunk bytes) of a glb."""
    if len(data) < 20 or struct.unpack_from("<I", data, 0)[0] != _GLB_MAGIC:
        raise AssemblyError("the model is not a glb file")
    length, kind = struct.unpack_from("<II", data, 12)
    if kind != _JSON_CHUNK:
        raise AssemblyError("the model's first chunk is not JSON")
    document = json.loads(data[20:20 + length].decode("utf-8"))
    rest = 20 + length
    binary = b""
    if rest + 8 <= len(data):
        bin_length, bin_kind = struct.unpack_from("<II", data, rest)
        if bin_kind == _BIN_CHUNK:
            binary = data[rest + 8:rest + 8 + bin_length]
    return document, binary


def join_glb(document, binary):
    text = json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    text += b" " * (-len(text) % 4)
    binary = binary + b"\0" * (-len(binary) % 4)
    chunks = struct.pack("<II", len(text), _JSON_CHUNK) + text
    if binary:
        chunks += struct.pack("<II", len(binary), _BIN_CHUNK) + binary
    return struct.pack("<III", _GLB_MAGIC, 2, 12 + len(chunks)) + chunks


def add_audio_emitters(document, emitters):
    """Give the model one positional sound node per speaker.

    Each emitter is {"name", "position", "uri", "gain", "refDistance",
    "maxDistance", "rolloffFactor"} and optionally "rotation" with "cone".
    The sound file stays beside the model, named by `uri`. The extension is
    declared as used and never as required: a viewer that does not know it
    loads the world, silent.
    """
    if not emitters:
        return
    nodes = document.setdefault("nodes", [])
    scenes = document.setdefault("scenes", [{"nodes": []}])
    scene = scenes[document.get("scene", 0)] if document.get("scene", 0) < len(scenes) else scenes[0]
    roots = scene.setdefault("nodes", [])
    audio, sources, shapes = [], [], []
    for index, spec in enumerate(emitters):
        audio.append({"uri": spec["uri"], "mimeType": "audio/mpeg"})
        sources.append({"audio": index, "gain": spec["gain"], "loop": True, "autoPlay": True})
        positional = {
            "refDistance": spec["refDistance"],
            "maxDistance": spec["maxDistance"],
            "rolloffFactor": spec["rolloffFactor"],
            "distanceModel": "inverse",
        }
        cone = spec.get("cone")
        if cone and spec.get("rotation"):
            positional.update({
                "shapeType": "cone",
                "coneInnerAngle": cone["innerAngle"],
                "coneOuterAngle": cone["outerAngle"],
                "coneOuterGain": cone["outerGain"],
            })
        shapes.append({"type": "positional", "gain": 1, "sources": [index], "positional": positional})
        node = {"name": spec["name"], "translation": list(spec["position"])}
        if cone and spec.get("rotation"):
            node["rotation"] = list(spec["rotation"])
        node["extensions"] = {AUDIO_EXTENSION: {"emitter": index}}
        roots.append(len(nodes))
        nodes.append(node)
    document.setdefault("extensions", {})[AUDIO_EXTENSION] = {"audio": audio, "sources": sources, "emitters": shapes}
    used = document.setdefault("extensionsUsed", [])
    if AUDIO_EXTENSION not in used:
        used.append(AUDIO_EXTENSION)


def name_lightmaps(document, names):
    """Replace each material's baked-light placeholder with its picture's file name.

    A material whose placeholder has no picture behind it loses the mark: a
    world never asks for a file it does not have. Returns those materials.
    """
    unnamed = []
    for index, material in enumerate(document.get("materials") or []):
        marks = material.get("extras")
        if not isinstance(marks, dict) or (LIGHTMAP_KEY not in marks and LIGHTMAP_INTENSITY_KEY not in marks):
            continue
        mark = marks.get(LIGHTMAP_KEY)
        if isinstance(mark, str) and mark in names:
            marks[LIGHTMAP_KEY] = names[mark]
            continue
        marks.pop(LIGHTMAP_KEY, None)
        marks.pop(LIGHTMAP_INTENSITY_KEY, None)
        if not marks:
            del material["extras"]
        if mark is not None:
            unnamed.append(material.get("name") or "material %d" % index)
    return unnamed


# --- the viewport's environment as the world's light ------------------------

_REFERENCE_EXPOSURE_RATIO = 1.478257


def environment_attributes(exposure_ratio=None, exposure=None):
    """How strongly a carried environment lights the world.

    The stage divides the environment by an exposure before writing an
    8-bit picture and says what it divided by; `intensity` multiplies it
    back. A report without one carries only the measured ratio of the
    environment's mean to the picture's, scaled from the values that match
    Blender's default preview environment.
    """
    def rounded(value):
        return round(value * 100) / 100

    if isinstance(exposure, (int, float)) and exposure >= 1:
        return {"intensity": rounded(exposure), "diffuse": rounded(exposure / 2), "specular": 0.15,
                "glazing-boost": 10.7, "glazing-f0": 0.6, "punctual-lights": "exclude"}
    ratio = exposure_ratio if isinstance(exposure_ratio, (int, float)) and exposure_ratio > 0 else _REFERENCE_EXPOSURE_RATIO
    return {"intensity": rounded(3 / _REFERENCE_EXPOSURE_RATIO * ratio), "diffuse": rounded(1.5 / _REFERENCE_EXPOSURE_RATIO * ratio),
            "specular": 0.15, "glazing-boost": 6.7, "glazing-f0": 0.6, "punctual-lights": "exclude"}


# --- the report a person can read ------------------------------------------


_ROOTED = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/])")


def _without_paths(value):
    """The stage's report without places on this disk: a file keeps its name and loses its folder."""
    if isinstance(value, dict):
        return {k: _without_paths(v) for k, v in value.items() if k != "path"}
    if isinstance(value, list):
        return [_without_paths(v) for v in value]
    if isinstance(value, str) and _ROOTED.match(value):
        return re.split(r"[\\/]", value.rstrip("\\/"))[-1]
    return value


def what_to_fix(report):
    """The stage's findings a person should act on, as sentences, most important first."""
    out = []
    missing = [d for d in report.get("deadReferences") or []]
    if missing:
        noun = "texture file is" if len(missing) == 1 else "texture files are"
        out.append("%d %s missing, so some materials show pink. In Blender: File > External Data > Find Missing Files." % (len(missing), noun))
    for failure in report.get("bakeFailures") or []:
        out.append('The material "%s" could not be baked and keeps its plain colour: %s' % (failure.get("name"), failure.get("error")))
    for failure in report.get("failedObjects") or []:
        out.append('"%s" could not be converted to a mesh and is left out: %s' % (failure.get("name"), failure.get("error")))
    libraries = report.get("missingLibraries") or []
    if libraries:
        out.append("Linked files were not found, so what they hold is missing: %s." % ", ".join(str(n) for n in libraries))
    out.extend(str(w) for w in report.get("warnings") or [])
    return out


# --- the world folder -------------------------------------------------------


def _place(source, world_dir, relative, written):
    target = os.path.join(world_dir, *relative.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copyfile(source, target)
    if relative not in written:
        written.append(relative)


def assemble(world_dir, model_path, report, title, room=None, settings=None, bounds=None):
    """Write the world folder from the export stage's output.

    `report` is the stage's report as loaded; `settings` is what
    world_document.parse_world_settings returned; `bounds` is the model's
    box in Blender space, in scene units, or None. Returns {"files",
    "entry_source", "warnings", "report"}; the files are relative paths,
    index.veml among them. Files an earlier save wrote and this one did not
    are removed, and nothing else in the folder is touched.
    """
    warnings = []
    warn = warnings.append
    settings = settings or {"world": {}, "copies": [], "profiles": []}
    written = []
    os.makedirs(os.path.join(world_dir, "assets"), exist_ok=True)
    previous = world_document.read_file_list(world_dir)

    with open(model_path, "rb") as handle:
        document, binary = split_glb(handle.read())

    # Sound: each MP3 beside the model, named by its content, and a node in
    # the model that plays it where the speaker stands.
    emitters = []
    for speaker in report.get("speakers") or []:
        path = speaker.get("path") or ""
        if not os.path.isfile(path):
            continue
        name = "audio-%s.mp3" % world_document.asset_hash(path)
        _place(path, world_dir, "assets/" + name, written)
        emitters.append(dict(speaker, name="audio:%s" % speaker.get("name"), uri=name))
    add_audio_emitters(document, emitters)

    # Baked light: each picture beside the model, and its name in the
    # material that carried the placeholder.
    names = {}
    for lightmap in report.get("lightmaps") or []:
        path = lightmap.get("path") or ""
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            continue
        name = "lightmap-%s.%s" % (world_document.asset_hash(path), lightmap.get("format") or "png")
        names[lightmap.get("key")] = name
        _place(path, world_dir, "assets/" + name, written)
    for material in name_lightmaps(document, names):
        warn('The baked light on the material "%s" was left out: no picture was written for it.' % material)
    for skipped in report.get("lightmapsSkipped") or []:
        warn('The baked light on the material "%s" was left out: %s.' % (skipped.get("material"), skipped.get("reason")))

    # The model, named by the bytes it ends up with.
    final_model = os.path.join(world_dir, "assets", ".model-being-written.glb")
    with open(final_model, "wb") as handle:
        handle.write(join_glb(document, binary))
    model = world_document.model_asset_path(world_document.asset_hash(final_model))
    os.replace(final_model, os.path.join(world_dir, *model.split("/")))
    written.append(model)

    # Objects marked as portals, each its own asset.
    portals = []
    for portal in report.get("portals") or []:
        path = portal.get("path") or ""
        if not os.path.isfile(path):
            continue
        relative = "assets/linked-object-%d.%s.glb" % (len(portals), world_document.asset_hash(path))
        _place(path, world_dir, relative, written)
        portals.append({"src": relative, "href": portal.get("href"), "label": portal.get("label") or ""})

    # The background: a picture that is seen, a picture that only lights, or a colour.
    background = None
    environment = None
    sky = report.get("worldBackground") or {}
    sky_path = sky.get("path") or ""
    if sky.get("kind") in ("panorama", "environment") and os.path.isfile(sky_path):
        extension = os.path.splitext(sky_path)[1].lower() or ".png"
        relative = world_document.sky_asset_path(world_document.asset_hash(sky_path), extension)
        _place(sky_path, world_dir, relative, written)
        if sky["kind"] == "panorama":
            background = {"panorama": relative}
        else:
            background = {"color": LOOKDEV_BACKDROP_COLOR}
            environment = dict(environment_attributes(sky.get("exposureRatio"), sky.get("exposure")), src=relative)
    elif sky.get("kind") == "color" and sky.get("color"):
        background = {"color": sky["color"]}

    # Where a visitor arrives. The stage reports the camera in document
    # space and in metres; the bounds are scaled to match.
    unit = report.get("unitScale") or 1.0
    box = None
    if bounds is not None:
        box = world_document.model_bounds(tuple(v * unit for v in bounds[0]), tuple(v * unit for v in bounds[1]))
    camera = report.get("camera")
    entry, entry_source, entry_warning = world_document.choose_reported_entry(camera, box)
    if entry_warning:
        warn(entry_warning)

    for source, relative in settings["copies"]:
        _place(source, world_dir, relative, written)

    profiles = (["lighting"] if (report.get("lightCount") or 0) > 0 else []) + (["environment"] if environment else []) + list(settings["profiles"])
    text = world_document.serialize_world({
        "title": title,
        "entry": entry,
        "model": model,
        "background": background,
        "environment": environment,
        "room": room,
        "portals": portals,
        "world": settings["world"],
        "profiles": profiles,
    })
    with open(os.path.join(world_dir, world_document.WORLD_DOCUMENT), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    written.append(world_document.WORLD_DOCUMENT)

    for line in what_to_fix(report):
        warn(line)
    saved_report = {
        "title": title,
        "entryPoint": entry_source,
        "files": list(written),
        "warnings": list(warnings),
        "export": _without_paths(report),
    }
    # Kept in the folder for the person who made the world; never uploaded.
    with open(os.path.join(world_dir, SAVE_REPORT), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(saved_report, handle, indent=2)
        handle.write("\n")

    for relative in world_document.stale_files(previous, written):
        stale = os.path.join(world_dir, *relative.split("/"))
        if os.path.isfile(stale):
            os.remove(stale)
    with open(os.path.join(world_dir, world_document.FILE_LIST), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(written) + "\n")
    return {"files": written, "entry_source": entry_source, "warnings": warnings, "report": saved_report}
