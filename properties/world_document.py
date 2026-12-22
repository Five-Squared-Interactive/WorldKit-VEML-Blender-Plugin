# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# The world document "Save as My World" writes: VEML 4.0, as plain data in
# and text out. No `bpy` here, so every rule is checked on plain Python; the
# exporter collects the scene and this module decides what the document says.
#
# The document has one model asset, an entry point, a background, the room
# declaration when there is one, objects marked as portals, and the World
# panel's settings (navigation, locomotion, the client-hints and sky
# profiles, scripts). Only what was set is declared.

import hashlib
import math
import os
import re

VEML_40_NAMESPACE = "http://www.fivesqd.com/schemas/veml/4.0"
ENVIRONMENT_NAMESPACE = "http://www.fivesqd.com/schemas/veml/4.0/profiles/environment"
CLIENT_HINTS_NAMESPACE = "http://www.fivesqd.com/schemas/veml/4.0/profiles/client-hints"
SKY_NAMESPACE = "http://www.fivesqd.com/schemas/veml/4.0/profiles/sky"

WORLD_DOCUMENT = "index.veml"
DEFAULT_BACKGROUND_COLOR = "#87ceebff"

#: Eye height in metres: an entry point is where the feet are.
EYE_HEIGHT_M = 1.75
_FRAME_FOV_RAD = 0.8
_FRAME_MIN_DISTANCE_M = 2.0

#: Hex characters of the sha256 kept in an asset's file name.
ASSET_HASH_LENGTH = 10


def asset_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()[:ASSET_HASH_LENGTH]


def model_asset_path(content_hash):
    """Named by content: changed bytes get a new address, unchanged ones keep theirs."""
    return "assets/model.%s.glb" % content_hash


def portal_asset_path(content_hash):
    return "assets/portal.%s.glb" % content_hash


def sky_asset_path(content_hash, extension):
    return "assets/sky.%s%s" % (content_hash, extension)


def number(value):
    """Six decimals at most, trailing zeros dropped, never an exponent."""
    text = ("%.6f" % float(value)).rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def escape(text):
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def linear_to_srgb(value):
    value = min(1.0, max(0.0, float(value)))
    return value * 12.92 if value <= 0.0031308 else 1.055 * (value ** (1 / 2.4)) - 0.055


def background_color(linear_rgb, strength=1.0):
    """A World's plain colour as the document writes it: sRGB hex, opaque."""
    channels = [round(linear_to_srgb(min(1.0, c * strength)) * 255) for c in linear_rgb[:3]]
    return "#%02x%02x%02xff" % tuple(channels)


# --- where a visitor arrives ---------------------------------------------
# Document space from Blender space: (x, y, z) -> (-x, z, -y). The model is
# exported Y-up, and a shell that loads it mirrors X.


def yaw_rotation(yaw):
    return (0.0, math.sin(yaw / 2), 0.0, math.cos(yaw / 2))


def camera_entry(eye, forward):
    """Feet and heading for a Blender camera at `eye` looking along `forward` (both Blender space)."""
    yaw = math.atan2(-forward[0], -forward[1])
    return {"position": (-eye[0], eye[2] - EYE_HEIGHT_M, -eye[1]), "rotation": yaw_rotation(yaw)}


def model_bounds(blender_min, blender_max):
    """The exported model's box (Y-up, as in the glb) from a Blender-space box."""
    return (
        (blender_min[0], blender_min[2], -blender_max[1]),
        (blender_max[0], blender_max[2], -blender_min[1]),
    )


def framing_entry(bounds):
    """Stand back from the model far enough to see all of it, facing its centre."""
    low, high = bounds
    centre = [(low[i] + high[i]) / 2 for i in range(3)]
    radius = 0.5 * math.sqrt(sum((high[i] - low[i]) ** 2 for i in range(3)))
    distance = max(radius / math.tan(_FRAME_FOV_RAD / 2), _FRAME_MIN_DISTANCE_M)
    return {
        "position": (centre[0], centre[1] - EYE_HEIGHT_M, centre[2] + distance),
        "rotation": yaw_rotation(math.pi),
    }


def eye_inside(entry, bounds):
    """Whether the entry's eye is within the model's footprint and above its floor."""
    low, high = bounds
    x, y, z = entry["position"]
    return -high[0] <= x <= -low[0] and y + EYE_HEIGHT_M >= low[1] and low[2] <= z <= high[2]


ENTRY_OUTSIDE = (
    "Visitors will start outside the model. Put a camera inside it and tick "
    "VEML Entry Point on it (Object tab, VEML Entity panel)."
)


def choose_entry(marked_camera, active_camera, bounds):
    """(entry, source, warning): a marked camera, else the scene camera when it stands inside the model, else a framing view.

    A camera is {"name", "eye", "forward"} or None. A marked camera is the
    author's word and is kept wherever it is, with a warning when it is
    outside; an unmarked scene camera outside the model is a picture of it,
    not a place to stand, and the framing view is used instead.
    """
    if marked_camera is not None:
        entry = camera_entry(marked_camera["eye"], marked_camera["forward"])
        warning = None if bounds is None or eye_inside(entry, bounds) else ENTRY_OUTSIDE
        return entry, "the camera marked as entry point (%s)" % marked_camera["name"], warning
    if active_camera is not None:
        entry = camera_entry(active_camera["eye"], active_camera["forward"])
        if bounds is None or eye_inside(entry, bounds):
            return entry, "the scene camera (%s)" % active_camera["name"], None
    if bounds is None:
        return {"position": (0.0, 0.0, 0.0), "rotation": yaw_rotation(0.0)}, "the origin", None
    return framing_entry(bounds), "a view framing the model", None


def choose_reported_entry(camera, bounds):
    """(entry, source, warning) from the camera the export stage reported.

    `camera` is the stage's own form, already in document space and metres:
    {"feet": {x, y, z}, "rotation": {x, y, z, w}, "source", "name"}, or
    None. The rule is choose_entry's: a marked camera is kept wherever it
    is, an unmarked one only when it stands inside the model.
    """
    if camera:
        feet, turn = camera["feet"], camera["rotation"]
        entry = {"position": (feet["x"], feet["y"], feet["z"]), "rotation": (turn["x"], turn["y"], turn["z"], turn["w"])}
        inside = bounds is None or eye_inside(entry, bounds)
        if camera.get("source") == "veml_spawn":
            return entry, "the camera marked as entry point (%s)" % camera.get("name"), None if inside else ENTRY_OUTSIDE
        if inside:
            return entry, "the scene camera (%s)" % camera.get("name"), None
    if bounds is None:
        return {"position": (0.0, 0.0, 0.0), "rotation": yaw_rotation(0.0)}, "the origin", None
    return framing_entry(bounds), "a view framing the model", None


# --- World settings ------------------------------------------------------
# The same names, defaults and ranges as world_settings.SCHEMA, read here to
# decide what the document declares.

_SETTINGS = {
    "fly": ("bool", True, None),
    "speed": ("num", 1.0, (0.1, 5.0)),
    "gravity": ("num", 9.81, (0.5, 40.0)),
    "jump_height": ("num", 1.1, (0.0, 5.0)),
    "avatar": ("str", "", None),
    "labels": ("bool", True, None),
    "label_height": ("num", 0.0, (0.0, 10.0)),
    "tint": ("bool", True, None),
    "chat": ("bool", True, None),
    "chat_panel": ("bool", True, None),
    "phone_jump": ("bool", True, None),
    "phone_chat": ("bool", True, None),
    "phone_fly": ("bool", True, None),
    "menu": ("bool", True, None),
    "vr_turn": ("choice", "snap", ("snap", "smooth", "none")),
    "vr_stick": ("bool", False, None),
    "vr_left": ("choice", "none", ("none", "ui", "teleport")),
    "vr_right": ("choice", "ui", ("none", "ui", "teleport")),
    "sky": ("bool", False, None),
    "sun_elevation": ("num", 45.0, (-90.0, 90.0)),
    "sun_azimuth": ("num", 180.0, (0.0, 360.0)),
    "scripts": ("str", "", None),
}


def _clean(raw, warn):
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        if key not in _SETTINGS:
            warn('world settings: unknown setting "%s" ignored' % key)
            continue
        kind, _default, extra = _SETTINGS[key]
        if kind == "bool":
            if isinstance(value, bool) or value in (0, 1):
                out[key] = bool(value)
            else:
                warn("world settings: %s must be true or false; ignored" % key)
        elif kind == "num":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                warn("world settings: %s must be a number; ignored" % key)
                continue
            clamped = min(extra[1], max(extra[0], float(value)))
            if clamped != value:
                warn("world settings: %s %s clamped to %s" % (key, number(value), number(clamped)))
            out[key] = clamped
        elif kind == "choice":
            if value in extra:
                out[key] = value
            else:
                warn("world settings: %s must be one of %s; ignored" % (key, ", ".join(extra)))
        elif isinstance(value, str):
            if value.strip():
                out[key] = value.strip()
        else:
            warn("world settings: %s must be text; ignored" % key)
    return out


def parse_world_settings(raw, base_dir, warn, exists=os.path.isfile):
    """What the document declares for the scene's `veml_world`, and the files to copy beside it.

    Returns {"world", "copies", "profiles"}: `copies` are (absolute source,
    world-relative path) pairs. Relative paths resolve against `base_dir`,
    the folder of the .blend. Nothing unknown or out of range stops a save:
    it is dropped or clamped, with a warning.
    """
    s = _clean(raw, warn)
    world = {}
    copies = []
    profiles = []

    def value(key):
        return s.get(key, _SETTINGS[key][1])

    if "fly" in s or "speed" in s:
        world["navigation"] = {"modes": ["walk", "fly"] if value("fly") else ["walk"]}
        if "speed" in s:
            world["navigation"]["speed"] = s["speed"]
    if "gravity" in s or "jump_height" in s:
        world["locomotion"] = {}
        if "gravity" in s:
            world["locomotion"]["gravity"] = s["gravity"]
        if "jump_height" in s:
            world["locomotion"]["jump-height"] = s["jump_height"]

    hints = []
    if "avatar" in s:
        source = os.path.normpath(os.path.join(base_dir, s["avatar"]))
        if not s["avatar"].lower().endswith(".glb"):
            warn('world settings: the avatar must be a .glb file; "%s" ignored' % s["avatar"])
        elif not exists(source):
            warn('world settings: the avatar "%s" was not found beside the .blend; the default avatar is used' % s["avatar"])
        else:
            target = "avatars/" + os.path.basename(source)
            copies.append((source, target))
            hints.append(("people", "avatar", target))
    if "labels" in s and not s["labels"]:
        hints.append(("people", "labels", "hide"))
    if s.get("label_height", 0) > 0:
        hints.append(("people", "label-height", number(s["label_height"])))
    if "tint" in s and not s["tint"]:
        hints.append(("people", "tint", "none"))
    if "chat" in s and not s["chat"]:
        hints.append(("chat", "enabled", "false"))
    if "chat_panel" in s and not s["chat_panel"]:
        hints.append(("chat", "panel", "hide"))
    if any(k in s for k in ("phone_jump", "phone_chat", "phone_fly")):
        buttons = [b for b in ("jump", "chat", "fly") if value("phone_" + b)]
        hints.append(("controls", "touch-buttons", " ".join(buttons) if buttons else "none"))
    if "menu" in s and not s["menu"]:
        hints.append(("controls", "menu", "hide"))
    if "vr_turn" in s:
        hints.append(("vr", "turn", s["vr_turn"]))
    if "vr_stick" in s:
        hints.append(("vr", "stick-motion", "true" if s["vr_stick"] else "false"))
    if "vr_left" in s:
        hints.append(("vr", "left-pointer", s["vr_left"]))
    if "vr_right" in s:
        hints.append(("vr", "right-pointer", s["vr_right"]))
    if hints:
        world["hints"] = hints
        profiles.append("client-hints")

    if value("sky"):
        world["sky"] = {}
        if "sun_elevation" in s:
            world["sky"]["elevation"] = s["sun_elevation"]
        if "sun_azimuth" in s:
            world["sky"]["azimuth"] = s["sun_azimuth"]
        profiles.append("sky")

    if "scripts" in s:
        scripts = []
        for name in [part.strip() for part in s["scripts"].split(",") if part.strip()]:
            source = os.path.normpath(os.path.join(base_dir, name))
            if not re.search(r"\.m?js$", name, re.IGNORECASE):
                warn('world settings: "%s" is not a .js script; ignored' % name)
            elif not exists(source):
                warn('world settings: the script "%s" was not found beside the .blend; ignored' % name)
            else:
                target = "scripts/" + os.path.basename(source)
                copies.append((source, target))
                scripts.append(target)
        if scripts:
            world["scripts"] = scripts
    return {"world": world, "copies": copies, "profiles": profiles}


# --- the document --------------------------------------------------------


def _vector(indent, name, xyz):
    return '%s<%s x="%s" y="%s" z="%s"/>' % (indent, name, number(xyz[0]), number(xyz[1]), number(xyz[2]))


def _rotation(indent, xyzw):
    return '%s<rotation x="%s" y="%s" z="%s" w="%s"/>' % (indent, *[number(v) for v in xyzw])


_IDENTITY_TRANSFORM = [
    "      <transform>",
    '        <position x="0" y="0" z="0"/>',
    '        <rotation x="0" y="0" z="0" w="1"/>',
    '        <scale x="1" y="1" z="1"/>',
    "      </transform>",
]


def serialize_world(model):
    """The VEML 4.0 text for a world.

    model: {"title", "entry" {"position", "rotation"}, "model" (asset path),
    and optionally "background" ({"color"} or {"panorama"}), "environment"
    ({"src"} and its strengths: a picture that lights and is not seen), "room" ({"type",
    "address", "id", "session"}), "portals" ([{"src", "href", "label"}]),
    "world" and "profiles" (from parse_world_settings)}.
    """
    world = model.get("world") or {}
    namespaces = ' xmlns="%s"' % VEML_40_NAMESPACE
    environment = model.get("environment")
    if environment:
        namespaces += ' xmlns:env="%s"' % ENVIRONMENT_NAMESPACE
    if world.get("hints"):
        namespaces += ' xmlns:hints="%s"' % CLIENT_HINTS_NAMESPACE
    if "sky" in world:
        namespaces += ' xmlns:sky="%s"' % SKY_NAMESPACE
    lines = ['<?xml version="1.0" encoding="utf-8"?>', '<veml%s version="4.0">' % namespaces, "  <metadata>"]
    lines.append("    <title>%s</title>" % escape(model.get("title") or "Untitled World"))
    for src in world.get("scripts") or []:
        lines.append('    <script src="%s"/>' % escape(src))
    room = model.get("room")
    if room:
        lines.append(
            '    <synchronization-service type="%s" address="%s" id="%s" session="%s"/>'
            % tuple(escape(room[k]) for k in ("type", "address", "id", "session"))
        )
    for profile in model.get("profiles") or []:
        lines.append("    <profile>%s</profile>" % escape(profile))
    lines += ["  </metadata>", "  <environment>"]

    background = model.get("background") or {}
    if background.get("panorama"):
        lines.append('    <background panorama="%s"/>' % escape(background["panorama"]))
    else:
        lines.append('    <background color="%s"/>' % escape(background.get("color") or DEFAULT_BACKGROUND_COLOR))
    navigation = world.get("navigation")
    if navigation:
        speed = ' speed="%s"' % number(navigation["speed"]) if "speed" in navigation else ""
        lines.append('    <navigation modes="%s"%s/>' % (" ".join(navigation["modes"]), speed))
    locomotion = world.get("locomotion")
    if locomotion:
        lines.append("    <locomotion %s/>" % " ".join('%s="%s"' % (k, number(locomotion[k])) for k in ("gravity", "jump-height") if k in locomotion))

    entry = model["entry"]
    lines.append('    <entry-point id="default">')
    lines.append(_vector("      ", "position", entry["position"]))
    lines.append(_rotation("      ", entry["rotation"]))
    lines.append("    </entry-point>")

    if environment:
        attributes = ['src="%s"' % escape(environment["src"])]
        for name in ("intensity", "diffuse", "specular", "glazing-boost", "glazing-f0"):
            if name in environment:
                attributes.append('%s="%s"' % (name, number(environment[name])))
        if "punctual-lights" in environment:
            attributes.append('punctual-lights="%s"' % escape(environment["punctual-lights"]))
        lines.append("    <env:environment-map %s/>" % " ".join(attributes))

    if world.get("hints"):
        lines.append("    <hints:hints>")
        for group in ("people", "chat", "controls", "vr"):
            attributes = ['%s="%s"' % (name, escape(value)) for g, name, value in world["hints"] if g == group]
            if attributes:
                lines.append("      <hints:%s %s/>" % (group, " ".join(attributes)))
        lines.append("    </hints:hints>")
    if "sky" in world:
        sun = ['%s="%s"' % (k, number(world["sky"][k])) for k in ("elevation", "azimuth") if k in world["sky"]]
        if sun:
            lines += ["    <sky:sky>", "      <sky:sun %s/>" % " ".join(sun), "    </sky:sky>"]
        else:
            lines.append("    <sky:sky/>")

    lines.append('    <asset tag="model" src="%s">' % escape(model["model"]))
    lines += _IDENTITY_TRANSFORM
    lines.append("    </asset>")
    for index, portal in enumerate(model.get("portals") or []):
        lines.append('    <asset tag="linked-object-%d" src="%s">' % (index, escape(portal["src"])))
        lines += _IDENTITY_TRANSFORM
        label = ' label="%s"' % escape(portal["label"]) if portal.get("label") else ""
        lines.append('      <link href="%s"%s/>' % (escape(portal["href"]), label))
        lines.append("    </asset>")
    lines += ["  </environment>", "</veml>"]
    return "\n".join(lines) + "\n"


# --- the folder ----------------------------------------------------------

#: Kept in the world folder to remember which files a save wrote there, so
#: the next save can remove the ones it replaced and nothing else. Never
#: uploaded: a publish sends only the files of the world.
FILE_LIST = ".veml-world-files"


def read_file_list(world_dir):
    try:
        with open(os.path.join(world_dir, FILE_LIST), "r", encoding="utf-8") as handle:
            return [line.strip() for line in handle if line.strip()]
    except OSError:
        return []


def stale_files(previous, current):
    """Files an earlier save wrote that this one did not: safe to remove. Only plain relative paths count."""
    keep = set(current)
    return [
        p for p in previous
        if p not in keep and not p.startswith("/") and "\\" not in p and ":" not in p and ".." not in p.split("/")
    ]
