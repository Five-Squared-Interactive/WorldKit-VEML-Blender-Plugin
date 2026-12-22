# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# Headless .blend → glb exporter with realize + bake stages.
#
# Run by src/blend/blend.ts:
#   blender --background --factory-startup --python blend_export.py -- \
#       <scene.blend> <out.glb> <out.report.json> [bake_resolution] [bake_samples]
#
# Stages (each per-object/per-material failure is TOLERATED: skip + report,
# never die — a real, messy scene must still export):
#   0. dead image references → neutral generated placeholder + report entry
#   1. realize generators: convert every non-mesh renderable (curve/surface/
#      font/meta) and every modifier-carrying mesh to a plain mesh
#   2. bake procedural materials: any material whose Principled BSDF inputs
#      are driven by non-image node chains gets its Base Color / Roughness /
#      Normal / Emission baked to per-material textures (Cycles), then is
#      rewired to a plain Principled + image setup the glTF exporter maps
#   3. glTF export: GLB, punctual lights INCLUDED, export_tangents OFF
#      (tangent export aborts on ngons), Y-up
#   4. report JSON: realized/failed objects, baked materials, dead refs,
#      light count, camera pose converted to VEML space
import bpy
import json
import math
import os
import sys
import traceback

argv = sys.argv[sys.argv.index("--") + 1 :]
BLEND_PATH, OUT_GLB, OUT_REPORT = argv[0], argv[1], argv[2]
# Samples default LOW: every pass here is a DATA bake (diffuse is
# COLOR-filtered — no light transport), so sampling noise is negligible and
# high samples only multiply per-object render time on many-user materials.
BAKE_RES = int(argv[3]) if len(argv) > 3 else 1024
BAKE_SAMPLES = int(argv[4]) if len(argv) > 4 else 4
# Opt out of carrying the viewport's Material-Preview HDRI as the world sky.
NO_LOOKDEV_SKY = len(argv) > 5 and argv[5] == "1"
# The image format the glTF exporter writes textures in. AUTO keeps each
# image's own format; JPEG is for a Blender build that cannot write PNG.
IMAGE_FORMAT = argv[6] if len(argv) > 6 and argv[6] else "AUTO"
# Whether Cycles must be kept from computing tangents. Blender built for
# WebAssembly aborts inside Cycles' tangent code, and an abort ends the whole
# run with nothing exported. There, or when asked with a "1" (so the same path
# can be run on a desktop), the bake stage runs with every tangent-space
# Normal Map node unhooked: see detach_tangent_normals.
NO_CYCLES_TANGENTS = sys.platform == "emscripten" or (len(argv) > 7 and argv[7] == "1")

EYE_HEIGHT_M = 1.75

report = {
    "realizedObjects": [],
    "failedObjects": [],
    "excludedObjects": [],
    "bakedMaterials": [],
    "bakeFailures": [],
    "skippedMaterials": [],
    "deadReferences": [],
    "recoveredReferences": [],
    "magentaMaterials": [],
    "glassMaterials": [],
    "deadDrivenAdjusted": [],
    "warnings": [],
    "lightCount": 0,
    "camera": None,
    "worldBackground": None,
    "viewportHiddenObjects": [],
    "defaultMaterialAssigned": [],
    "leftOutKinds": {},
    "tiledImages": [],
    "emptyObjects": [],
    "volumeObjects": [],
    "emptyMaterials": [],
    "skinnedObjects": [],
    "shapeKeyObjects": [],
    "shapeKeysLost": [],
    "alphaLost": [],
}

PROGRESS_MARK = "[world] "


def say(text):
    """One line for whoever watches the run: where the work is now. A long
    stage (a few hundred bakes) is silent in Blender's own output, and a
    silent run reads as a stuck one."""
    print(PROGRESS_MARK + text, flush=True)


# The file's own Python never runs here, whatever this Blender's settings
# say: a .blend may come from a stranger. Scripted drivers and handlers a
# text block would register are left out, as Blender leaves them out of any
# file it does not trust.
say("Reading the file")
bpy.ops.wm.open_mainfile(filepath=BLEND_PATH, use_scripts=False)
scene = bpy.context.scene

# A file saved while editing, sculpting or posing opens in that mode, and
# nothing below works in it: selecting, converting and baking are Object
# Mode operators. Leaving the mode also writes the unfinished edit into the
# mesh, which is what the artist saw.
if bpy.context.mode != "OBJECT":
    report["modeLeft"] = bpy.context.mode
    try:
        bpy.ops.object.mode_set(mode="OBJECT")
    except Exception as e:  # noqa: BLE001 — said, and the stages below report what they could not do
        report["warnings"].append(f"the file was saved in {bpy.context.mode} and could not be taken out of it: {e}")

# Nothing here is saved, so what only guards the artist's own clicking is
# lifted: an object or a collection marked unselectable is still seen, and
# has to be converted and baked like any other.
for _o in bpy.data.objects:
    if _o.library is None and _o.hide_select:
        _o.hide_select = False
for _c in bpy.data.collections:
    if _c.library is None and _c.hide_select:
        _c.hide_select = False

# The scene's unit: a file modelled in feet or millimetres says how long one
# of its units is, and glTF is in metres. Everything at the top of the scene
# is put under one empty of that scale, so sizes, places and the entry point
# all come out in metres.
_unit = scene.unit_settings.scale_length if scene.unit_settings.system != "NONE" else 1.0
if _unit > 0 and abs(_unit - 1.0) > 1e-6:
    _unit_root = bpy.data.objects.new("veml_units", None)
    scene.collection.objects.link(_unit_root)
    _unit_root.scale = (_unit, _unit, _unit)
    for _o in scene.objects:
        if _o.parent is None and _o is not _unit_root:
            _o.parent = _unit_root
    bpy.context.view_layer.update()
    report["unitScale"] = _unit

# The libraries this file links that are not beside it, by file name. A
# browser upload never has them.
report["missingLibraries"] = []

# Missing LINKED LIBRARIES are silent in Blender (linked collections fall
# back to placeholder data and simply vanish from the render): a scene whose
# `//../ASSETS/…` library was left behind when the .blend moved exports
# missing-texture magenta with no explanation. Surface it LOUDLY in the
# report (basename only — never publish the author's filesystem).
for _lib in bpy.data.libraries:
    if not os.path.exists(bpy.path.abspath(_lib.filepath)):
        # Not os.path.basename: on Windows it reads "//library.blend", Blender's
        # way of writing "beside this file", as a network share with no file.
        _lib_name = _lib.filepath.replace("\\", "/").rstrip("/").split("/")[-1]
        if _lib_name not in report["missingLibraries"]:
            report["missingLibraries"].append(_lib_name)
        report["warnings"].append(
            "linked library missing: %s — its linked collections/objects are "
            "placeholders and silently disappear from the export. Keep the library "
            "at the relative path the scene expects (see the scene's File > External Data)."
            % _lib_name
        )

# ---------------------------------------------------------------- stage 0 ---
# Dead image references. RECOVERY first: a dead ABSOLUTE path (moved drives,
# e.g. G:\3d_Assets\...) often still exists next to the scene, so search
# the .blend's own directory tree by basename before giving up.
# Unrecoverable references become MAGENTA placeholders — the same
# missing-texture pink Blender itself shows, so a broken material looks
# identical in the shell and in Blender.
_blend_dir = os.path.dirname(os.path.abspath(BLEND_PATH))


def _find_by_basename(basename):
    lowered = basename.lower()
    for root, _dirs, files in os.walk(_blend_dir):
        for f in files:
            if f.lower() == lowered:
                return os.path.join(root, f)
    return None


_dead_image_names = set()
for img in bpy.data.images:
    if img.source in ("FILE", "MOVIE", "SEQUENCE") and img.filepath and not img.packed_file:
        abspath = bpy.path.abspath(img.filepath)
        if not os.path.exists(abspath):
            basename = os.path.basename(img.filepath.replace("\\", "/"))
            recovered = _find_by_basename(basename) if basename else None
            if recovered:
                report.setdefault("recoveredReferences", []).append(
                    {"from": img.filepath, "to": recovered}
                )
                img.filepath = recovered
                img.reload()
                continue
            report["deadReferences"].append(img.filepath)
            _dead_image_names.add(img.name)
            img.source = "GENERATED"
            img.generated_width = 64
            img.generated_height = 64
            img.generated_color = (1.0, 0.0, 1.0, 1.0)  # Blender missing-texture magenta

# ------------------------------------------------------------- stage 0.5 ---
# Blender renders a material WHOLLY missing-texture magenta when any linked
# image file is dead — wherever the image feeds (an image wired into
# Metallic/Normal is lost entirely by glTF export, leaving gray where
# Blender shows pink). Faithful carry: any material whose ACTIVE surface
# chain contains a still-dead image is rewired to a solid-magenta Principled,
# exactly the look the artist sees until they fix the file.
def _surface_chain_nodes(mat):
    outs = [n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"]
    out = next((n for n in outs if getattr(n, "is_active_output", False)), outs[0] if outs else None)
    if out is None:
        return []
    seen, stack, nodes = set(), [out], []
    while stack:
        n = stack.pop()
        if n.name in seen:
            continue
        seen.add(n.name)
        nodes.append(n)
        for inp in n.inputs:
            for link in inp.links:
                stack.append(link.from_node)
    return nodes


if _dead_image_names:
    for mat in bpy.data.materials:
        if not mat.use_nodes or mat.users == 0:
            continue
        chain = _surface_chain_nodes(mat)
        has_dead = any(
            n.type in ("TEX_IMAGE", "TEX_ENVIRONMENT") and n.image is not None and n.image.name in _dead_image_names
            for n in chain
        )
        if not has_dead:
            continue
        nt = mat.node_tree
        # Eevee ground truth (checked A/B against Eevee renders): a dead image
        # paints the surface PINK only when it influences BASE COLOR (or the
        # surface is a non-Principled tree we can't dissect); a dead map
        # feeding Metallic/Roughness/Normal evaluates as the implicit
        # color→scalar of magenta = (1+0+1)/3 = 2/3 over the AUTHORED base —
        # surfaces such as an appliance or a fake-reflection window render as
        # GRAY REFLECTIVE metal in Eevee, not pink. Base-affected → pink rewrite;
        # otherwise → surgical: unlink the dead-driven inputs, convert
        # scalars, keep the rest of the tree for the normal export/bake flow.
        # (Local surface resolve — the stage-2 helpers are defined later.)
        _outs = [n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"]
        _out0 = next((n for n in _outs if getattr(n, "is_active_output", False)), _outs[0] if _outs else None)
        prior = None
        if _out0 is not None and _out0.inputs["Surface"].is_linked:
            prior = _out0.inputs["Surface"].links[0].from_node
            while prior is not None and prior.type == "REROUTE":
                prior = prior.inputs[0].links[0].from_node if prior.inputs[0].is_linked else None
        constants = {}
        dead_driven = set()
        if prior is not None and prior.type == "BSDF_PRINCIPLED":
            for inp in prior.inputs:
                if inp.name in ("Metallic", "Roughness", "IOR", "Alpha") and not inp.is_linked:
                    constants[inp.name] = inp.default_value
                if inp.is_linked:
                    seen, stack = set(), [inp.links[0].from_node]
                    while stack:
                        n = stack.pop()
                        if n.name in seen:
                            continue
                        seen.add(n.name)
                        if n.type in ("TEX_IMAGE", "TEX_ENVIRONMENT") and n.image is not None and n.image.name in _dead_image_names:
                            dead_driven.add(inp.name)
                        for i2 in n.inputs:
                            for l2 in i2.links:
                                stack.append(l2.from_node)
        base_affected = prior is None or prior.type != "BSDF_PRINCIPLED" or "Base Color" in dead_driven
        if base_affected:
            for n in list(nt.nodes):
                if n.type != "OUTPUT_MATERIAL":
                    nt.nodes.remove(n)
            out_node = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
            pink = nt.nodes.new("ShaderNodeBsdfPrincipled")
            pink.inputs["Base Color"].default_value = (1.0, 0.0, 1.0, 1.0)
            for name, val in constants.items():
                if name in pink.inputs:
                    pink.inputs[name].default_value = val
            for name in ("Metallic", "Roughness"):
                if name in dead_driven and name in pink.inputs:
                    pink.inputs[name].default_value = 2.0 / 3.0
            if pink.inputs.get("Roughness") is not None and "Roughness" not in constants and "Roughness" not in dead_driven:
                pink.inputs["Roughness"].default_value = 0.9
            nt.links.new(pink.outputs["BSDF"], out_node.inputs["Surface"])
            report.setdefault("magentaMaterials", []).append(mat.name)
        else:
            # Non-base channels only: Eevee keeps the authored base color.
            for name in dead_driven:
                inp = prior.inputs.get(name)
                if inp is None:
                    continue
                for link in list(inp.links):
                    nt.links.remove(link)
                if name in ("Metallic", "Roughness"):
                    inp.default_value = 2.0 / 3.0
            report.setdefault("deadDrivenAdjusted", []).append(
                {"name": mat.name, "inputs": sorted(dead_driven)}
            )

# Image datablock names with URL-hostile characters ('#', '?', …) can break
# the glTF exporter's image serialization SILENTLY — 3ds-Max-style names
# like 'Map #N' never reach the glb while identically-generated images with
# plain names do. Sanitize names before export (materials link
# images by pointer; renaming is free).
import re as _re

for img in bpy.data.images:
    safe = _re.sub(r"[^\w. -]", "_", img.name)
    if safe and safe != img.name:
        img.name = safe

# ------------------------------------------------------------ baked light ---
# Light the author baked into an image on the model's second UV layout is
# carried as a picture beside the glb. The client lays it on the second UV
# set and multiplies it by the surface's own colour, so the image must hold
# light only (a Diffuse bake with Direct and Indirect, without Color).
#
# An image is found two ways. By the material's own mark: `veml_lightmap`
# names an image in this file. Or by convention: an image whose name starts
# with "lightmap", in an Image Texture node of the material that is not wired
# into the surface, which is what Blender's Bake leaves behind.
#
# This runs before the stages below, which rebuild node trees and would
# discard an unwired node. Each image is written once, as 8 bits: one whose
# values go above 1 is divided by the smallest power of two that holds its
# brightest value, and that number goes on the material as
# `veml_lightmap_intensity` so the client multiplies it back. The picture's
# final name is the assembly's to give (a world's files are named by their
# content), so the material carries a key in its place.
LIGHTMAP_KEY = "veml_lightmap"
LIGHTMAP_INTENSITY_KEY = "veml_lightmap_intensity"
LIGHTMAP_NAME_PREFIX = "lightmap"
# Past this the brightest values clip: 16 times white in 8 bits already
# leaves the dim end coarse.
LIGHTMAP_MAX_DIVISOR = 16


def _lightmap_image_named(value):
    """The image a material's mark names: by its name, or by its file's name."""
    wanted = str(value).strip()
    if not wanted:
        return None
    for name in (wanted, _re.sub(r"[^\w. -]", "_", wanted)):
        img = bpy.data.images.get(name)
        if img is not None:
            return img
    lowered = wanted.lower()
    for img in bpy.data.images:
        base = os.path.basename(img.filepath.replace("\\", "/")).lower() if img.filepath else ""
        if img.name.lower() == lowered or base == lowered:
            return img
    return None


def _lightmap_node_by_name(mat):
    """The unwired Image Texture node holding an image named for baked light."""
    if not mat.use_nodes or mat.node_tree is None:
        return None
    wired = {n.name for n in _surface_chain_nodes(mat)}
    found = [
        n
        for n in mat.node_tree.nodes
        if n.type == "TEX_IMAGE"
        and n.image is not None
        and n.name not in wired
        and n.image.name.lower().startswith(LIGHTMAP_NAME_PREFIX)
    ]
    if not found:
        return None
    active = mat.node_tree.nodes.active
    return active if active in found else sorted(found, key=lambda n: n.name)[0]


def _lightmap_layout_problem(mat, node):
    """Why the objects using this material cannot take a picture on their
    second UV layout, or None when they all can."""
    named = None
    if node is not None and node.inputs["Vector"].is_linked:
        source = node.inputs["Vector"].links[0].from_node
        if source.type == "UVMAP" and source.uv_map:
            named = source.uv_map
    for o in scene.objects:
        if not any(slot.material is mat for slot in o.material_slots):
            continue
        if o.type != "MESH":
            return 'it is used by "%s", which is not a mesh and has no second UV layout' % o.name
        layouts = o.data.uv_layers
        if len(layouts) < 2:
            count = "one UV layout" if len(layouts) == 1 else "no UV layout"
            return 'the mesh "%s" has %s; baked light is laid on the second' % (o.name, count)
        if named is not None and layouts[1].name != named:
            return (
                'its image is laid on the UV layout "%s", which is not the second layout of the mesh "%s"'
                % (named, o.name)
            )
    return None


def _lightmap_peak(img):
    """The brightest colour value in a float image."""
    from array import array

    count = img.size[0] * img.size[1] * img.channels
    if count == 0:
        return 0.0
    values = array("f", bytes(4 * count))
    img.pixels.foreach_get(values)
    colours = min(3, img.channels)
    peak = max(max(values[c :: img.channels]) for c in range(colours))
    return peak if math.isfinite(peak) else 0.0


def _write_lightmap(img, path):
    """Write the image as an 8-bit picture and return what it was divided by."""
    divisor = 1
    if img.is_float:
        peak = _lightmap_peak(img)
        while divisor < peak and divisor < LIGHTMAP_MAX_DIVISOR:
            divisor *= 2
        if peak > divisor:
            report["warnings"].append(
                'the baked light "%s" goes up to %.1f times white; above %d it is clipped'
                % (img.name, peak, LIGHTMAP_MAX_DIVISOR)
            )
    view, settings = scene.view_settings, scene.render.image_settings
    before = (view.view_transform, view.look, view.exposure, view.gamma, settings.file_format, settings.color_mode)
    try:
        view.view_transform = "Standard"
        view.look = "None"
        view.exposure = -math.log2(divisor)
        view.gamma = 1.0
        settings.file_format = "JPEG" if IMAGE_FORMAT == "JPEG" else "PNG"
        settings.color_mode = "RGB"
        if settings.file_format == "JPEG":
            settings.quality = 92
        img.save_render(path)
    finally:
        view.view_transform, view.look, view.exposure, view.gamma = before[0], before[1], before[2], before[3]
        settings.file_format = before[4]
        settings.color_mode = before[5]
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise RuntimeError("Blender wrote no picture")
    return divisor


def _carry_lightmaps():
    dead = {_re.sub(r"[^\w. -]", "_", name) for name in _dead_image_names}
    written = {}  # image name -> its entry in the report
    skipped = []
    extension = "jpg" if IMAGE_FORMAT == "JPEG" else "png"
    for mat in sorted(bpy.data.materials, key=lambda m: m.name):
        if mat.users == 0 or mat.library is not None:
            continue
        marked = LIGHTMAP_KEY in mat.keys()
        authored = mat.get(LIGHTMAP_INTENSITY_KEY) if marked else None
        node, img, reason = None, None, None
        if marked:
            img = _lightmap_image_named(mat[LIGHTMAP_KEY])
            if img is None:
                reason = 'no image named "%s" is in the file' % str(mat[LIGHTMAP_KEY]).strip()
            elif mat.use_nodes and mat.node_tree is not None:
                node = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image is img), None)
        else:
            node = _lightmap_node_by_name(mat)
            img = node.image if node is not None else None
        # Whatever happens below, the material leaves with the key this
        # stage gives it or with none: an author's own value names an image
        # in this file, never a file of the world.
        for key in (LIGHTMAP_KEY, LIGHTMAP_INTENSITY_KEY):
            if key in mat.keys():
                del mat[key]
        if img is None and reason is None:
            continue
        if reason is None and (img.name in dead or img.name in _dead_image_names):
            reason = "its image's file is missing"
        if reason is None and (img.size[0] == 0 or img.size[1] == 0 or not img.has_data and img.source != "GENERATED"):
            # has_data is false until an image is first read; ask for it once.
            try:
                img.pixels[0]
            except Exception:  # noqa: BLE001
                pass
            if img.size[0] == 0 or img.size[1] == 0:
                reason = "its image could not be read"
        if reason is None:
            reason = _lightmap_layout_problem(mat, node)
        entry = None
        if reason is None:
            entry = written.get(img.name)
            if entry is None:
                index = len(written)
                path = "%s.lightmap-%d.%s" % (OUT_GLB, index, extension)
                try:
                    divisor = _write_lightmap(img, path)
                    entry = {
                        "name": img.name,
                        "key": "lightmap:%d" % index,
                        "format": extension,
                        "intensity": divisor,
                        "materials": [],
                        "path": path,
                    }
                    written[img.name] = entry
                except Exception as e:  # noqa: BLE001 — the model ships without it
                    reason = "its picture could not be written (%s)" % e
        if entry is None:
            skipped.append({"material": mat.name, "reason": reason})
            continue
        strength = 1.0
        if isinstance(authored, (int, float)) and not isinstance(authored, bool) and math.isfinite(authored) and authored > 0:
            strength = float(authored)
        mat[LIGHTMAP_KEY] = entry["key"]
        mat[LIGHTMAP_INTENSITY_KEY] = float(entry["intensity"]) * strength
        entry["materials"].append(mat.name)
    if written:
        report["lightmaps"] = list(written.values())
    if skipped:
        report["lightmapsSkipped"] = skipped


try:
    _carry_lightmaps()
except Exception as e:  # noqa: BLE001 — baked light is never worth the export
    report["warnings"].append(f"baked light could not be carried: {e}")
    for _m in bpy.data.materials:
        for _k in (LIGHTMAP_KEY, LIGHTMAP_INTENSITY_KEY):
            if _k in _m.keys():
                del _m[_k]

# VIEWPORT VISIBILITY SNAPSHOT (BEFORE stage 1 mutates hide flags for
# realization): the fidelity reference is the artist's Material-Preview
# VIEWPORT, which draws by visible_get() — collection/eye-icon state — while
# glTF export filters by hide_render only (use_renderable). Without this,
# meshes the artist never saw (viewport-hidden but render-visible) ship and
# the shell renders geometry Eevee never draws. Snapshot now; applied as
# hide_render before stage-3 export. hide_render=True helpers (boolean
# cutters) stay excluded.
_viewport_hidden = {
    o.name
    for o in scene.objects
    if not o.visible_get()
}

# How much of the scene that is: the things with a shape (and the empties
# that place a collection) that are shown, and those that are hidden or in
# a collection switched off for this view layer. An asset file often keeps
# nearly everything switched off, and its world then opens nearly empty;
# these two numbers are how anyone is told why.
_SHAPED = {"MESH", "CURVE", "SURFACE", "FONT", "META"}


def _has_shape(o):
    return o.type in _SHAPED or (o.type == "EMPTY" and o.instance_type == "COLLECTION" and o.instance_collection is not None)


# Shown, and of a kind glTF has no place for: counted by kind, so the card
# can name what is missing from the world.
_NO_PLACE = {"GREASEPENCIL": "grease pencil", "GPENCIL": "grease pencil", "VOLUME": "volume", "POINTCLOUD": "point cloud", "CURVES": "hair curves"}
for _o in scene.objects:
    if _o.name in _viewport_hidden or _o.hide_render:
        continue
    _kinds = [_NO_PLACE[_o.type]] if _o.type in _NO_PLACE else []
    if any(ps.settings is not None and ps.settings.type == "HAIR" for ps in getattr(_o, "particle_systems", [])):
        _kinds.append("particle hair")
    for _kind in _kinds:
        report["leftOutKinds"][_kind] = report["leftOutKinds"].get(_kind, 0) + 1
report["tiledImages"] = sorted(i.name for i in bpy.data.images if i.source == "TILED" and i.users > 0)

_shaped = [o for o in scene.objects if _has_shape(o)]
_shown = sum(1 for o in _shaped if o.name not in _viewport_hidden and not o.hide_render)
report["visibility"] = {"shown": _shown, "leftOut": len(_shaped) - _shown}

# KNOWN LIMIT, surfaced honestly: a source object INSIDE
# an instanced collection is outside the view layer, so visible_get() cannot
# govern it. If its own viewport flag hides it (hide_viewport), Eevee hides
# it in EVERY instance — but the exporter still ships it. Detect and WARN so
# the divergence is auditable instead of silent.
_scene_names = {o.name for o in scene.objects}
for _o in bpy.data.objects:
    if (
        _o.name not in _scene_names
        and _o.type == "MESH"
        and _o.hide_viewport
        and not _o.hide_render
    ):
        report["warnings"].append(
            f"'{_o.name}' (inside an instanced collection) is viewport-hidden "
            "but render-visible: Eevee hides it in every instance, the export "
            "still includes it. Set hide_render on it (or unhide) to align."
        )

# ---------------------------------------------------------------- stage 1 ---
# Realize generators. object.convert(target='MESH') evaluates the full
# modifier stack (geometry nodes included) and converts curves/etc. Objects
# that fail (linked libraries, zero-geometry evaluations) are skipped+reported.
CONVERTIBLE = {"CURVE", "SURFACE", "FONT", "META"}
view_layer_names = {o.name for o in bpy.context.view_layer.objects}
def _realize_instances_group():
    """A Geometry Nodes group that only realizes instances: put last on an
    object's modifiers, it makes what the object scatters real geometry,
    which converting to a mesh otherwise leaves out."""
    group = bpy.data.node_groups.get("veml_realize_instances")
    if group is None:
        group = bpy.data.node_groups.new("veml_realize_instances", "GeometryNodeTree")
        group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        enter, realize, leave = (group.nodes.new(t) for t in ("NodeGroupInput", "GeometryNodeRealizeInstances", "NodeGroupOutput"))
        group.links.new(enter.outputs[0], realize.inputs[0])
        group.links.new(realize.outputs[0], leave.inputs[0])
        if hasattr(group, "is_modifier"):
            group.is_modifier = True
    return group


def _mesh_of(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    return bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph), preserve_all_data_layers=True, depsgraph=depsgraph)


def _has_keys(obj):
    return obj.type == "MESH" and obj.data.shape_keys is not None and len(obj.data.shape_keys.key_blocks) > 1


def _is_skinned(obj):
    return obj.type == "MESH" and any(m.type == "ARMATURE" and m.object is not None for m in obj.modifiers)


def _apply_keeping_keys(obj):
    """Apply a mesh's modifiers (all but its armatures) and keep its shape
    keys. Blender cannot apply a modifier to a mesh that has shape keys, so
    the mesh is evaluated once at rest and once with each key fully on, and
    a new mesh is given the rest shape and each of those as a key. That only
    holds while the modifiers give every key the same number of points;
    where they do not, RuntimeError says so and the object is left alone."""
    old = obj.data
    keys = old.shape_keys
    blocks = list(keys.key_blocks)
    values = [(b.value, b.mute) for b in blocks]
    armatures = [(m, m.show_viewport) for m in obj.modifiers if m.type == "ARMATURE"]
    solo = obj.show_only_shape_key
    try:
        for m, _shown in armatures:
            m.show_viewport = False
        obj.show_only_shape_key = False
        for b in blocks:
            b.mute = False
            b.value = 0.0
        rest = _mesh_of(obj)
        count = len(rest.vertices)
        shapes = []
        for b in blocks[1:]:
            b.value = 1.0
            depsgraph = bpy.context.evaluated_depsgraph_get()
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            try:
                if len(mesh.vertices) != count:
                    bpy.data.meshes.remove(rest)
                    raise RuntimeError('its modifiers give the shape key "%s" a different number of points' % b.name)
                co = [0.0] * (count * 3)
                mesh.vertices.foreach_get("co", co)
                shapes.append(co)
            finally:
                evaluated.to_mesh_clear()
            b.value = 0.0
    finally:
        for b, (value, mute) in zip(blocks, values):
            b.value, b.mute = value, mute
        obj.show_only_shape_key = solo
        for m, shown in armatures:
            m.show_viewport = shown
    action = keys.animation_data.action if keys.animation_data is not None else None
    slot = getattr(keys.animation_data, "action_slot", None) if keys.animation_data is not None else None
    for m in [m for m in obj.modifiers if m.type != "ARMATURE"]:
        obj.modifiers.remove(m)
    rest.name = old.name
    obj.data = rest
    obj.shape_key_add(name=blocks[0].name, from_mix=False)
    for b, co, (value, mute) in zip(blocks[1:], shapes, values[1:]):
        made = obj.shape_key_add(name=b.name, from_mix=False)
        made.data.foreach_set("co", co)
        made.slider_min, made.slider_max = b.slider_min, b.slider_max
        made.value, made.mute = value, mute
    if action is not None:
        data = obj.data.shape_keys.animation_data_create()
        data.action = action
        if slot is not None:
            try:
                data.action_slot = slot
            except Exception:  # noqa: BLE001 — an action without slots plays as it is
                pass


def _apply_around_armature(obj):
    """Apply a rigged mesh's other modifiers and leave its armature, so the
    mesh keeps its skin: converting it would freeze it in its rest pose."""
    bpy.ops.object.select_all(action="DESELECT")
    obj.hide_set(False)
    obj.hide_viewport = False
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    for name in [m.name for m in obj.modifiers if m.type != "ARMATURE"]:
        bpy.ops.object.modifier_apply(modifier=name)


# By name, looked up again each time round: converting one metaball makes one
# mesh of its whole family and removes the other balls, and an object held
# from before the loop would by then be gone.
_to_realize = [
    o.name for o in scene.objects if o.type in CONVERTIBLE or (o.type == "MESH" and len(o.modifiers) > 0)
]
_realize_shown = sum(1 for n in _to_realize if n in view_layer_names)
if _realize_shown:
    say("Applying modifiers and curves: %d objects" % _realize_shown)
for name in _to_realize:
    obj = scene.objects.get(name)
    if obj is None:
        continue  # converted with an earlier one of its family
    if name not in view_layer_names:
        # Excluded collection — Blender cannot select/convert it, and it is
        # not part of the authored view anyway. Report, don't fail.
        report["excludedObjects"].append(name)
        continue
    try:
        if obj.type in ("MESH", "CURVE") and any(m.type == "NODES" for m in obj.modifiers):
            _last = obj.modifiers.new("veml_realize_instances", "NODES")
            _last.node_group = _realize_instances_group()
        # A mesh with shape keys keeps them, and one on an armature keeps its
        # skin: neither survives being converted, so their modifiers are
        # applied round what has to stay.
        if _has_keys(obj):
            try:
                _apply_keeping_keys(obj)
                report["shapeKeyObjects"].append(name)
                if _is_skinned(obj):
                    report["skinnedObjects"].append(name)
                else:
                    report["realizedObjects"].append(name)
                continue
            except Exception as e:  # noqa: BLE001 — said; a rig keeps its keys and skin, anything else its shape
                report["shapeKeysLost"].append({"name": name, "error": str(e)})
                if _is_skinned(obj):
                    report["skinnedObjects"].append(name)
                    continue
        if _is_skinned(obj):
            _apply_around_armature(obj)
            report["skinnedObjects"].append(name)
            continue
        # convert needs the object selectable/visible and active.
        obj.hide_set(False)
        obj.hide_viewport = False
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.convert(target="MESH")
        report["realizedObjects"].append(name)
    except Exception as e:  # noqa: BLE001 — per-object tolerance is the contract
        report["failedObjects"].append({"name": name, "error": str(e)})

# What was converted and came out with no shape at all: Geometry Nodes that
# end in a volume or a point cloud leave a mesh with nothing in it.
for name in report["realizedObjects"]:
    _o = scene.objects.get(name)
    if _o is not None and _o.type == "MESH" and len(_o.data.vertices) == 0:
        report["emptyObjects"].append(name)

# A curve, surface or text inside an instanced collection is not in the
# scene, so nothing above can select it. It is made a mesh here, by hand: a
# mesh object takes its place in the collection, at the same place, with
# its children. Left as it was, the glTF exporter would convert it itself,
# and the exporter of Blender 5 fails the whole export on the first one that
# has a material.
_INSTANCED_CONVERTIBLE = {"CURVE", "SURFACE", "FONT"}


def _instanced_collections(shown_only=False):
    """Every collection some empty places, and the ones those hold. With
    `shown_only`, only what an empty that is shown in the scene places."""
    placers = [o for o in scene.objects if o.name not in _viewport_hidden and not o.hide_render] if shown_only else bpy.data.objects
    seen, stack = set(), [o.instance_collection for o in placers if o.instance_type == "COLLECTION" and o.instance_collection is not None]
    while stack:
        c = stack.pop()
        if c.name in seen:
            continue
        seen.add(c.name)
        yield c
        for o in c.all_objects:
            if o.instance_type == "COLLECTION" and o.instance_collection is not None:
                stack.append(o.instance_collection)


def _replace_with_mesh(obj, mesh):
    name = obj.name
    twin = bpy.data.objects.new(name + ".realized", mesh)
    twin.parent, twin.parent_type, twin.parent_bone = obj.parent, obj.parent_type, obj.parent_bone
    twin.matrix_parent_inverse = obj.matrix_parent_inverse.copy()
    twin.matrix_basis = obj.matrix_basis.copy()
    twin.hide_render, twin.hide_viewport = obj.hide_render, obj.hide_viewport
    for c in obj.users_collection:
        c.objects.link(twin)
    for child in list(obj.children):
        inverse = child.matrix_parent_inverse.copy()
        child.parent = twin
        child.matrix_parent_inverse = inverse
    bpy.data.objects.remove(obj, do_unlink=True)
    twin.name = name


_instanced_names = []
for _c in _instanced_collections():
    if _c.library is not None:
        continue
    for _o in _c.all_objects:
        # One in the view layer was converted above. The rest are outside the scene, or in a collection of it
        # that is switched off and instanced, which is how an asset file is usually laid out.
        if _o.library is not None or _o.name in view_layer_names or _o.name in _instanced_names:
            continue
        if _o.type in _INSTANCED_CONVERTIBLE:
            _instanced_names.append(_o.name)
# Every shape is taken before any object is replaced: one curve is often
# the profile another is swept along, and replacing the profile first would
# leave the other with no shape to take.
_instanced_meshes = {}
for name in _instanced_names:
    try:
        _instanced_meshes[name] = _mesh_of(bpy.data.objects[name])
    except Exception as e:  # noqa: BLE001 — said below, with the object left out
        _instanced_meshes[name] = e
for name in _instanced_names:
    obj = bpy.data.objects.get(name)
    if obj is None:
        continue
    try:
        if isinstance(_instanced_meshes[name], Exception):
            raise _instanced_meshes[name]
        _replace_with_mesh(obj, _instanced_meshes[name])
        report["realizedObjects"].append(name)
    except Exception as e:  # noqa: BLE001 — per-object tolerance is the contract
        report["failedObjects"].append({"name": name, "error": str(e)})
        try:
            obj.hide_render = True  # out of the export, so the exporter is not left to convert it
        except Exception:  # noqa: BLE001
            pass

# ---------------------------------------------------------------- stage 2 ---
# Bake materials the glTF exporter cannot map. The decision is
# EXPORTER-MAPPABILITY of the chain feeding the OUTPUT surface — not "is
# anything procedural": a material can hold an orphaned Principled while the
# real shading feeds the output another way, so a Principled-inputs-only
# probe sees nothing to do and the exporter emits flat white. Baking renders exactly what Cycles renders, so whatever
# the artist sees is what ships.


def find_principled(mat):
    if not mat.use_nodes:
        return None
    for n in mat.node_tree.nodes:
        if n.type == "BSDF_PRINCIPLED":
            return n
    return None


# Transparent/refractive shading the bake path MUST NOT touch: baking renders
# a material to an OPAQUE texture, so glass becomes a solid panel (a
# Light-Path/Transparent BSDF glass mix bakes into an opaque slab that shows
# nothing behind or reflected on it).
GLASSY_NODE_TYPES = {"BSDF_TRANSPARENT", "BSDF_GLASS", "BSDF_REFRACTION"}
# Emitted glazing: alpha low enough to see through AND to trip the shell's
# reflective-material rule, roughness low so the room probe reads as a
# reflection rather than a haze.
GLASS_ALPHA = 0.25
GLASS_ROUGHNESS = 0.05


def material_is_glassy(mat):
    """True when the surface chain refracts or is see-through by a shader:
    such a material is rewritten as glazing, never baked."""
    for n in _surface_chain_nodes(mat):
        if n.type in GLASSY_NODE_TYPES:
            return True
        if n.type == "BSDF_PRINCIPLED":
            trans = n.inputs.get("Transmission Weight") or n.inputs.get("Transmission")
            if trans is not None and not trans.is_linked and trans.default_value > 0.1:
                return True
    return False


def material_is_see_through(mat):
    """Glassy, or a surface with a constant alpha below one. The second kind
    is exported as it is, colour and alpha, and is glazing only by shape."""
    if material_is_glassy(mat):
        return True
    for n in _surface_chain_nodes(mat):
        if n.type == "BSDF_PRINCIPLED":
            alpha = n.inputs.get("Alpha")
            if alpha is not None and not alpha.is_linked and alpha.default_value < 0.95:
                return True
    return False


# A glass with a colour of its own keeps it; one left at a grey or white is
# given the faint blue of window glass, as before.
GLASS_TINT_FROM = 0.15


def glass_colour(mat):
    for n in _surface_chain_nodes(mat):
        if n.type in ("BSDF_PRINCIPLED", "BSDF_GLASS", "BSDF_REFRACTION", "BSDF_TRANSPARENT"):
            socket = n.inputs.get("Base Color") or n.inputs.get("Color")
            if socket is None or socket.is_linked:
                continue
            r, g, b = (socket.default_value[i] for i in range(3))
            top = max(r, g, b)
            if top > 0 and (top - min(r, g, b)) / top > GLASS_TINT_FROM:
                return (r, g, b, 1.0)
    return (0.92, 0.96, 1.0, 1.0)


def output_node(mat):
    outs = [n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"]
    return next((n for n in outs if getattr(n, "is_active_output", False)), outs[0] if outs else None)


def material_is_volume_only(mat):
    """Nothing on the surface and something in the volume: fog, smoke. glTF
    has no volumes, and exported as it stands the object is a solid box."""
    if not mat.use_nodes or mat.node_tree is None or surface_source(mat) is not None:
        return False
    out = output_node(mat)
    volume = out.inputs.get("Volume") if out is not None else None
    return volume is not None and volume.is_linked


def alpha_picture(mat):
    """The image a Principled surface takes its alpha from, when the glTF
    exporter can carry it: an Image Texture on plain UVs. None otherwise."""
    src = surface_source(mat)
    if src is None or src.type != "BSDF_PRINCIPLED":
        return None
    alpha = src.inputs.get("Alpha")
    if alpha is None or not alpha.is_linked:
        return None
    link = alpha.links[0]
    node = resolve_reroute(link.from_node)
    if node is None or node.type != "TEX_IMAGE" or not mappable_tex(node):
        return None
    uv = None
    vec = node.inputs.get("Vector")
    if vec is not None and vec.is_linked:
        uv_node = resolve_reroute(vec.links[0].from_node)
        uv = uv_node.uv_map if uv_node is not None and uv_node.type == "UVMAP" else None
    return {"image": node.image, "output": link.from_socket.name if link.from_node is node else "Alpha", "uv_map": uv}


def resolve_reroute(node):
    seen = set()
    while node is not None and node.type == "REROUTE" and node.name not in seen:
        seen.add(node.name)
        inp = node.inputs[0]
        node = inp.links[0].from_node if inp.is_linked else None
    return node


def surface_source(mat):
    """The node actually feeding the active material output's Surface."""
    outs = [n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"]
    out = next((n for n in outs if getattr(n, "is_active_output", False)), outs[0] if outs else None)
    if out is None:
        return None
    s = out.inputs.get("Surface")
    if s is None or not s.is_linked:
        return None
    return resolve_reroute(s.links[0].from_node)


def mappable_tex(node):
    """A TEX_IMAGE the glTF exporter can carry: valid image, FLAT projection,
    vector unlinked or a plain UV map (box/generated/mapping chains export as
    NOTHING — they must bake)."""
    if node is None or node.type != "TEX_IMAGE" or node.image is None:
        return False
    if node.projection != "FLAT":
        return False
    vec = node.inputs.get("Vector")
    if vec is not None and vec.is_linked:
        src = resolve_reroute(vec.links[0].from_node)
        if src is None or src.type != "UVMAP":
            return False
    return True


def input_is_unmappable(socket):
    """A BSDF input the exporter cannot carry as-is."""
    if not socket.is_linked:
        return False
    node = resolve_reroute(socket.links[0].from_node)
    if node is None:
        return False
    if node.type == "TEX_IMAGE":
        return not mappable_tex(node)
    if node.type == "NORMAL_MAP":
        color = node.inputs.get("Color")
        if color is None or not color.is_linked:
            return False
        return not mappable_tex(resolve_reroute(color.links[0].from_node))
    return True


# The Principled inputs the glTF exporter can carry image/producer links on.
# ANY other linked input (Specular, Alpha, Sheen, Clearcoat, Transmission, …)
# is invisible to the exporter — 3ds-Max-imported materials often wire
# their (dead → magenta) maps into exactly those channels, so Blender renders
# magenta while the export comes out flat. Linked-anything-else ⇒ bake, and
# the bake reproduces what Cycles/Eevee actually show.
_GLTF_MAPPABLE_INPUTS = {"Base Color", "Roughness", "Metallic", "Normal", "Emission Color", "Emission", "Emission Strength"}


def material_needs_bake(mat):
    src = surface_source(mat)
    if src is None:
        # Nothing feeds the output — the material renders flat; flat exports
        # faithfully, no bake needed.
        return False
    if src.type != "BSDF_PRINCIPLED":
        # Mix/Diffuse/Emission/group trees — the glTF-invisible class.
        return True
    checks = ["Base Color", "Roughness", "Metallic", "Normal"]
    emission = src.inputs.get("Emission Color") or src.inputs.get("Emission")
    if any(input_is_unmappable(src.inputs[name]) for name in checks if name in src.inputs) or (
        emission is not None and input_is_unmappable(emission)
    ):
        return True
    # Any OTHER linked input drives shading the exporter cannot see. An alpha
    # taken from a plain image is one it can.
    return any(
        inp.is_linked and inp.name not in _GLTF_MAPPABLE_INPUTS and not (inp.name == "Alpha" and alpha_picture(mat) is not None)
        for inp in src.inputs
    )


def objects_using(mat):
    """Bakeable users: view-layer meshes with actual faces (an excluded or
    zero-face user cannot be selected/baked)."""
    out = []
    for o in scene.objects:
        if o.type != "MESH" or not any(s.material == mat for s in o.material_slots):
            continue
        if o.name not in view_layer_names or o.name in _viewport_hidden:
            continue
        if len(o.data.polygons) == 0:
            continue
        out.append(o)
    return out


def borrow_users(mat):
    """Meshes that use `mat` and are only inside instanced collections: they
    are in no view layer, so nothing can select them to bake. Each is linked
    into the scene for the length of the bake (give_back unlinks them)."""
    borrowed = borrowable_users(mat)
    for o in borrowed:
        scene.collection.objects.link(o)
    if borrowed:
        bpy.context.view_layer.update()
        for o in borrowed:
            o.hide_set(False)
    return borrowed


def borrowable_users(mat):
    borrowed = []
    for c in _instanced_collections(shown_only=True):
        if c.library is not None:
            continue
        for o in c.all_objects:
            if o.type != "MESH" or o.library is not None or o.data.library is not None or o in borrowed:
                continue
            if o.name in view_layer_names or len(o.data.polygons) == 0:
                continue
            if any(slot.material == mat for slot in o.material_slots):
                borrowed.append(o)
    return borrowed


def give_back(borrowed):
    for o in borrowed:
        try:
            scene.collection.objects.unlink(o)
        except Exception:  # noqa: BLE001
            pass


def ensure_uvs(obj):
    if obj.data.uv_layers:
        return
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.02)
    bpy.ops.object.mode_set(mode="OBJECT")


# Cycles bakes into the ACTIVE image node of EVERY material on EVERY selected
# object — a co-baking slot without one aborts the bake ("no active image"),
# and a previously-baked material would get its images OVERWRITTEN. A shared
# scratch image parked as the active node of every non-target material solves
# both (the classic multi-slot bake pitfall).
_scratch_img = None


def scratch_image():
    global _scratch_img
    if _scratch_img is None:
        _scratch_img = bpy.data.images.new("bake_scratch", 64, 64, alpha=False)
    return _scratch_img


def park_scratch_nodes(users, target_mat):
    touched = []
    for o in users:
        for slot in o.material_slots:
            m = slot.material
            if m is None or m is target_mat or not m.use_nodes:
                continue
            node = m.node_tree.nodes.new("ShaderNodeTexImage")
            node.image = scratch_image()
            m.node_tree.nodes.active = node
            node.select = True
            touched.append((m, node))
    return touched


def unpark_scratch_nodes(touched):
    for m, node in touched:
        try:
            m.node_tree.nodes.remove(node)
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------- tangents Cycles must not need ---
# Cycles computes tangents for a mesh only when a material on it reads them,
# which a tangent-space Normal Map node does. With those nodes' outputs
# unhooked for the length of the bake stage it never asks. Nothing is lost
# that the export can carry: a material that is not baked gets its links back
# before the export, which writes its normal map as it always did; a baked
# material whose normal came from a plain image keeps that image as its
# normal map (carried_normal_map), where a desktop run would have baked it.
def _shader_trees():
    for m in bpy.data.materials:
        if m.use_nodes and m.node_tree is not None:
            yield ("material", m.name, m.node_tree)
    for g in bpy.data.node_groups:
        if g.bl_idname == "ShaderNodeTree":
            yield ("group", g.name, g)


def _tree_named(kind, name):
    if kind == "material":
        m = bpy.data.materials.get(name)
        return m.node_tree if m is not None else None
    return bpy.data.node_groups.get(name)


def carried_normal_map(mat):
    """The image, strength and UV map of a material's normal, when it is a
    plain image through a tangent-space Normal Map node into the shading
    BSDF; None otherwise."""
    src = surface_source(mat)
    if src is None or src.type != "BSDF_PRINCIPLED" or "Normal" not in src.inputs:
        return None
    socket = src.inputs["Normal"]
    if not socket.is_linked:
        return None
    node = resolve_reroute(socket.links[0].from_node)
    if node is None or node.type != "NORMAL_MAP" or node.space != "TANGENT":
        return None
    color = node.inputs.get("Color")
    if color is None or not color.is_linked:
        return None
    tex = resolve_reroute(color.links[0].from_node)
    if tex is None or tex.type != "TEX_IMAGE" or tex.image is None or not mappable_tex(tex):
        return None
    strength = node.inputs.get("Strength")
    return {
        "image": tex.image,
        "strength": strength.default_value if strength is not None and not strength.is_linked else 1.0,
        "uv_map": node.uv_map,
    }


def detach_tangent_normals():
    """Unhook every tangent-space Normal Map node's output. Returns what was
    unhooked, by name, for reattach_tangent_normals."""
    saved = []
    for kind, name, tree in _shader_trees():
        for node in tree.nodes:
            if node.type != "NORMAL_MAP" or node.space != "TANGENT":
                continue
            for link in list(node.outputs["Normal"].links):
                saved.append((kind, name, node.name, link.to_node.name, link.to_socket.identifier))
                tree.links.remove(link)
    return saved


def reattach_tangent_normals(saved, rebuilt):
    """Hook back what detach_tangent_normals unhooked, except in the materials
    named in `rebuilt`: a bake replaced their nodes."""
    for kind, name, from_name, to_name, to_identifier in saved:
        if kind == "material" and name in rebuilt:
            continue
        tree = _tree_named(kind, name)
        if tree is None:
            continue
        source, target = tree.nodes.get(from_name), tree.nodes.get(to_name)
        if source is None or target is None:
            continue
        socket = next((s for s in target.inputs if s.identifier == to_identifier), None)
        if socket is not None:
            tree.links.new(source.outputs["Normal"], socket)


def bake_material(mat, users, carried=None):
    """Bake mat's channels using its user objects; rewire to baked images.
    `carried`: a normal map to keep as it is (carried_normal_map), where the
    bake could not be asked for one."""
    nt = mat.node_tree
    # The BSDF that actually shades (surface chain first; any Principled as a
    # constants fallback for orphaned-Principled trees).
    src = surface_source(mat)
    bsdf = src if (src is not None and src.type == "BSDF_PRINCIPLED") else find_principled(mat)

    for o in users:
        ensure_uvs(o)

    # Cycles bakes the active image node of each material on what is selected.
    for o in users:
        o.hide_render = False

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = BAKE_SAMPLES
    scene.render.bake.use_selected_to_active = False
    scene.render.bake.margin = 4
    # The bake is this script's, not the file's: whatever the artist last
    # baked with (an object-space normal, vertex colours as the target, a
    # cage) is not carried into it.
    scene.render.bake.target = "IMAGE_TEXTURES"
    scene.render.bake.normal_space = "TANGENT"
    scene.render.bake.normal_r, scene.render.bake.normal_g, scene.render.bake.normal_b = "POS_X", "POS_Y", "POS_Z"
    scene.render.bake.use_cage = False
    scene.render.bake.use_split_materials = False

    baked = {}

    def bake_pass(pass_name, bake_type, colorspace, extra=None):
        img = bpy.data.images.new(f"bake_{mat.name}_{pass_name}", BAKE_RES, BAKE_RES, alpha=False)
        img.colorspace_settings.name = colorspace
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = img
        nt.nodes.active = node
        node.select = True
        # The image is new and empty, and nothing clears it between objects.
        kwargs = {
            "type": bake_type,
            "margin": 4,
            "use_clear": False,
            "target": "IMAGE_TEXTURES",
            "save_mode": "INTERNAL",
            "use_selected_to_active": False,
            "use_cage": False,
            "normal_space": "TANGENT",
            "normal_r": "POS_X",
            "normal_g": "POS_Y",
            "normal_b": "POS_Z",
        }
        if bake_type == "DIFFUSE":
            # Color only — no lighting in the albedo.
            kwargs["pass_filter"] = {"COLOR"}
        # One object at a time into the one image, which is what Blender does
        # with them all selected; asked for singly, each can be said as it is
        # done, and a material on hundreds of objects is minutes of work.
        done = 0
        for index, o in enumerate(users):
            bpy.ops.object.select_all(action="DESELECT")
            o.select_set(True)
            if not o.select_get():
                # Hidden in the view, so it cannot be selected. With them all
                # selected Blender bakes the ones it can; so does this.
                continue
            if len(users) > 1:
                say('Baking "%s" (%s): object %d of %d' % (mat.name, pass_name, index + 1, len(users)))
            bpy.context.view_layer.objects.active = o
            bpy.ops.object.bake(**kwargs)
            done += 1
        if done == 0:
            raise RuntimeError("No valid selected objects")
        img.pack()
        baked[pass_name] = (img, node)

    emission_input = None
    if bsdf is not None:
        emission_input = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
    # Light the surface gives off. An Emission shader on the output is
    # nothing but that; one mixed in further up the tree adds to the rest.
    emission_only = src is not None and src.type == "EMISSION"
    emits = emission_only or (bsdf is not src and any(n.type == "EMISSION" for n in _surface_chain_nodes(mat)))
    # A strength above one would be cut off at white in the baked picture:
    # it is baked at one and put back as the material's strength.
    strength_socket = src.inputs.get("Strength") if emission_only else (bsdf.inputs.get("Emission Strength") if bsdf is src and bsdf is not None else None)
    strength = 1.0
    if strength_socket is not None and not strength_socket.is_linked and strength_socket.default_value > 1.0:
        strength = strength_socket.default_value
        strength_socket.default_value = 1.0
    alpha_from = alpha_picture(mat)
    if bsdf is src and bsdf is not None and alpha_from is None and bsdf.inputs["Alpha"].is_linked:
        report["alphaLost"].append(mat.name)

    # Bake every LINKED channel: the rewire below tears the original tree
    # down, so even an exporter-mappable side-channel (a plain roughness map
    # next to an unmappable base color) must be baked or it would be lost.
    parked = park_scratch_nodes(users, mat)
    try:
        if not emission_only:
            bake_pass("diffuse", "DIFFUSE", "sRGB")
        if emits:
            bake_pass("emit", "EMIT", "sRGB")
        if bsdf is not None and bsdf.inputs["Roughness"].is_linked:
            bake_pass("roughness", "ROUGHNESS", "Non-Color")
        if bsdf is not None and "Normal" in bsdf.inputs and bsdf.inputs["Normal"].is_linked:
            bake_pass("normal", "NORMAL", "Non-Color")
        if "emit" not in baked and emission_input is not None and emission_input.is_linked:
            bake_pass("emit", "EMIT", "sRGB")
    finally:
        unpark_scratch_nodes(parked)

    # Capture unlinked constants BEFORE tearing the old tree down.
    constants = {}
    if bsdf is not None:
        for name in ("Metallic", "Roughness", "IOR", "Alpha"):
            s = bsdf.inputs.get(name)
            if s is not None and not s.is_linked:
                constants[name] = s.default_value

    # Rewire: fresh Principled fed by the baked images; constants carried over.
    baked_nodes = {entry[1] for entry in baked.values()}
    for n in list(nt.nodes):
        if n.type == "OUTPUT_MATERIAL" or n in baked_nodes:
            continue
        nt.nodes.remove(n)
    out_node = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
    new_bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    for name, val in constants.items():
        if name in new_bsdf.inputs:
            new_bsdf.inputs[name].default_value = val
    nt.links.new(new_bsdf.outputs["BSDF"], out_node.inputs["Surface"])
    if "diffuse" in baked:
        nt.links.new(baked["diffuse"][1].outputs["Color"], new_bsdf.inputs["Base Color"])
    else:
        new_bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    if alpha_from is not None:
        cutout = nt.nodes.new("ShaderNodeTexImage")
        cutout.image = alpha_from["image"]
        if alpha_from["uv_map"]:
            uv_node = nt.nodes.new("ShaderNodeUVMap")
            uv_node.uv_map = alpha_from["uv_map"]
            nt.links.new(uv_node.outputs["UV"], cutout.inputs["Vector"])
        nt.links.new(cutout.outputs[alpha_from["output"]], new_bsdf.inputs["Alpha"])
    if "roughness" in baked:
        nt.links.new(baked["roughness"][1].outputs["Color"], new_bsdf.inputs["Roughness"])
    if "normal" in baked:
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(baked["normal"][1].outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], new_bsdf.inputs["Normal"])
    elif carried is not None:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = carried["image"]
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = carried["strength"]
        nm.uv_map = carried["uv_map"]
        nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], new_bsdf.inputs["Normal"])
    if "emit" in baked:
        target = new_bsdf.inputs.get("Emission Color") or new_bsdf.inputs.get("Emission")
        if target is not None:
            nt.links.new(baked["emit"][1].outputs["Color"], target)
            new_strength = new_bsdf.inputs.get("Emission Strength")
            if new_strength is not None:
                new_strength.default_value = strength

    # Post-rewire verification: the surface output must be the new Principled
    # with the baked picture actually linked (the report carries the proof).
    base = new_bsdf.inputs["Base Color"]
    if emission_only:
        base = new_bsdf.inputs.get("Emission Color") or new_bsdf.inputs.get("Emission")
    linked = bool(
        base.is_linked
        and base.links[0].from_node.type == "TEX_IMAGE"
        and base.links[0].from_node.image is not None
    )
    return list(baked.keys()), linked


# ------------------------------------------------------------ glazing ---
# Which glass is architectural glazing is decided HERE, where the whole scene
# is visible, and written into the glb so the client never guesses from
# shape at load. Per object, by geometry,
# never by name: the world-space extents of the faces that use the material
# on that object (a window's glass, not the window with its frame), sorted a<=b<=c;
# a SHEET is a < SHEET_RATIO * b; a sheet whose thin axis is horizontal is a
# PANE (a window), one whose thin axis is vertical (Blender Z) is a SLAB (a
# table top); anything else is a SOLID (a bottle, a lamp shade). Only panes
# are glazing. A glassy material shared between panes and anything else is
# split: a copy named <name>__glazing is marked and assigned on the pane
# objects, the original stays on the rest. Each decision goes in the report.
GLAZING_KEY = "veml_glazing"
SHEET_RATIO = 0.12


def _world_extents(obj, mat=None):
    """World-space extents of the faces that use `mat` on `obj` (a window
    object carries its frame and its glass in one mesh: the glass faces are
    the sheet, the whole object is not). Without `mat`, or when no face uses
    it, the object's bounding box."""
    import mathutils
    if mat is not None:
        slots = {i for i, s in enumerate(obj.material_slots) if s.material == mat}
        if slots:
            try:
                dg = bpy.context.evaluated_depsgraph_get()
                ev = obj.evaluated_get(dg)
                me = ev.to_mesh()
                try:
                    verts = me.vertices
                    lo = [float("inf")] * 3
                    hi = [float("-inf")] * 3
                    seen = False
                    for poly in me.polygons:
                        if poly.material_index not in slots:
                            continue
                        for vi in poly.vertices:
                            w = obj.matrix_world @ verts[vi].co
                            seen = True
                            for i in range(3):
                                lo[i] = min(lo[i], w[i])
                                hi[i] = max(hi[i], w[i])
                    if seen:
                        return [hi[i] - lo[i] for i in range(3)]
                finally:
                    ev.to_mesh_clear()
            except Exception:
                pass
    corners = [obj.matrix_world @ mathutils.Vector(c) for c in obj.bound_box]
    lo = [min(c[i] for c in corners) for i in range(3)]
    hi = [max(c[i] for c in corners) for i in range(3)]
    return [hi[i] - lo[i] for i in range(3)]


def glazing_role(extents):
    """'pane' | 'slab' | 'solid' from world-space extents (x, y, z; Blender Z-up)."""
    order = sorted(range(3), key=lambda i: extents[i])
    a, b = extents[order[0]], extents[order[1]]
    if b <= 0 or a >= SHEET_RATIO * b:
        return "solid"
    return "slab" if order[0] == 2 else "pane"


def _glass_users(mat):
    out = []
    for o in scene.objects:
        if o.type != "MESH" or o.name not in view_layer_names or o.hide_render:
            continue
        if any(s.material == mat for s in o.material_slots):
            out.append(o)
    return out


_glazing_report = {"marked": [], "panes": [], "splits": [], "unmarked": []}
_glazing_marked = set()
for _mat in list(bpy.data.materials):
    if _mat.users == 0 or not _mat.use_nodes or not material_is_see_through(_mat):
        continue
    _users = _glass_users(_mat)
    _roles = []
    for _o in _users:
        _ext = _world_extents(_o, _mat)
        _roles.append({"object": _o.name, "role": glazing_role(_ext), "extents": [round(v, 4) for v in _ext]})
    _panes = [r for r in _roles if r["role"] == "pane"]
    _others = [r for r in _roles if r["role"] != "pane"]
    if not _panes:
        _why = "no users" if not _roles else (
            "no window-shaped user: " + ", ".join(f"{r['object']} is a {r['role']}" for r in _roles))
        _glazing_report["unmarked"].append({"material": _mat.name, "reason": _why, "objects": _roles})
        continue
    if not _others:
        _mat[GLAZING_KEY] = 1
        _glazing_marked.add(_mat.name)
        _glazing_report["marked"].append(_mat.name)
        _glazing_report["panes"].extend({**r, "material": _mat.name} for r in _panes)
        continue
    _copy = _mat.copy()
    _copy.name = _mat.name + "__glazing"
    _copy[GLAZING_KEY] = 1
    _pane_names = {r["object"] for r in _panes}
    for _o in _users:
        if _o.name not in _pane_names:
            continue
        for _slot in _o.material_slots:
            if _slot.material == _mat:
                _slot.material = _copy
    _glazing_marked.add(_copy.name)
    _glazing_report["marked"].append(_copy.name)
    _glazing_report["panes"].extend({**r, "material": _copy.name} for r in _panes)
    _glazing_report["splits"].append(
        {"material": _mat.name, "markedAs": _copy.name, "panes": _panes, "others": _others}
    )
report["glazing"] = _glazing_report

# An object whose every material is a volume is fog or smoke: left in, it
# would be a solid box round whatever it holds. It is taken out and said.
for _o in scene.objects:
    if _o.type != "MESH" or _o.hide_render or _o.name in _viewport_hidden:
        continue
    _mats = [slot.material for slot in _o.material_slots if slot.material is not None]
    if _mats and all(material_is_volume_only(m) for m in _mats):
        _o.hide_render = True
        report["volumeObjects"].append(_o.name)

# A material that does not use nodes is a colour, a metallic and a roughness.
# The exporter writes the colour and leaves the other two out, which every
# viewer reads as bare metal; given nodes that say the same, it writes all three.
for _mat in bpy.data.materials:
    if _mat.users == 0 or _mat.use_nodes or _mat.library is not None or getattr(_mat, "is_grease_pencil", False):
        continue
    _colour, _metallic, _roughness = tuple(_mat.diffuse_color), _mat.metallic, _mat.roughness
    _mat.use_nodes = True
    _p = find_principled(_mat)
    if _p is not None:
        _p.inputs["Base Color"].default_value = _colour
        _p.inputs["Metallic"].default_value = _metallic
        _p.inputs["Roughness"].default_value = _roughness
        if _colour[3] < 1.0:
            _p.inputs["Alpha"].default_value = _colour[3]

# A material with nothing on its surface draws black in Blender. The
# exporter would write it with no values at all, which every viewer reads as
# bare metal; it is written as the black it is.
for _mat in bpy.data.materials:
    if _mat.users == 0 or not _mat.use_nodes or _mat.node_tree is None or _mat.library is not None:
        continue
    if surface_source(_mat) is not None or material_is_volume_only(_mat):
        continue
    _nt = _mat.node_tree
    for _n in list(_nt.nodes):
        _nt.nodes.remove(_n)
    _out = _nt.nodes.new("ShaderNodeOutputMaterial")
    _black = _nt.nodes.new("ShaderNodeBsdfPrincipled")
    _black.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    _black.inputs["Metallic"].default_value = 0.0
    _black.inputs["Roughness"].default_value = 1.0
    _nt.links.new(_black.outputs["BSDF"], _out.inputs["Surface"])
    report["emptyMaterials"].append(_mat.name)

# A collection switched off for rendering stops its objects being baked,
# though the view shows them. The switches are lifted for the bakes and put
# back after.
_render_off = [c for c in bpy.data.collections if c.library is None and c.hide_render]
for _c in _render_off:
    _c.hide_render = False

_carried_normals = {}
_detached_normals = []
if NO_CYCLES_TANGENTS:
    for mat in bpy.data.materials:
        if mat.users == 0 or not mat.use_nodes:
            continue
        try:
            _kept = carried_normal_map(mat)
        except Exception:  # noqa: BLE001 — tolerance contract
            _kept = None
        if _kept is not None:
            _carried_normals[mat.name] = _kept
    _detached_normals = detach_tangent_normals()
    report["tangentNormalsDetached"] = len(_detached_normals)

def _will_bake(mat):
    try:
        return not material_is_glassy(mat) and material_needs_bake(mat) and bool(objects_using(mat) or borrowable_users(mat))
    except Exception:  # noqa: BLE001 — a count for the progress line only
        return False


_bake_total = sum(1 for m in bpy.data.materials if m.users > 0 and m.use_nodes and _will_bake(m))
_bake_index = 0
for mat in list(bpy.data.materials):
    if mat.users == 0 or not mat.use_nodes:
        continue
    try:
        # Glazing FIRST: a transparent/refractive material must never bake
        # (the bake is opaque by construction — glass would become a solid
        # panel). Rewire to a plain transparent Principled the
        # glTF exporter maps to alphaMode BLEND, so the shell sees through it
        # and its reflective-material rule attaches the room probe.
        if material_is_glassy(mat):
            nt = mat.node_tree
            _glass_colour = glass_colour(mat)
            for n in list(nt.nodes):
                if n.type != "OUTPUT_MATERIAL":
                    nt.nodes.remove(n)
            out_node = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
            glass = nt.nodes.new("ShaderNodeBsdfPrincipled")
            glass.inputs["Base Color"].default_value = _glass_colour
            if glass.inputs.get("Alpha") is not None:
                glass.inputs["Alpha"].default_value = GLASS_ALPHA
            if glass.inputs.get("Roughness") is not None:
                glass.inputs["Roughness"].default_value = GLASS_ROUGHNESS
            if glass.inputs.get("Metallic") is not None:
                glass.inputs["Metallic"].default_value = 0.0
            nt.links.new(glass.outputs["BSDF"], out_node.inputs["Surface"])
            # BLEND (not the authored HASHED) so glTF carries alphaMode BLEND.
            try:
                mat.blend_method = "BLEND"
            except (AttributeError, TypeError):
                pass
            report.setdefault("glassMaterials", []).append(mat.name)
            continue
        if not material_needs_bake(mat):
            continue
        users = objects_using(mat)
        _borrowed = []
        if not users:
            _borrowed = users = borrow_users(mat)
        if not users:
            report["skippedMaterials"].append(
                {"name": mat.name, "reason": "no bakeable users (excluded or faceless)"}
            )
            continue
        _carried = _carried_normals.get(mat.name)
        _bake_index += 1
        say('Baking material %d of %d: "%s"' % (_bake_index, max(_bake_total, _bake_index), mat.name))
        try:
            passes, linked = bake_material(mat, users, _carried)
        finally:
            give_back(_borrowed)
        _baked_entry = {"name": mat.name, "passes": passes, "linked": linked, "users": [o.name for o in users]}
        if _carried is not None and "normal" not in passes:
            _baked_entry["normalMapCarried"] = True
        report["bakedMaterials"].append(_baked_entry)
    except Exception as e:  # noqa: BLE001 — tolerance contract
        report["bakeFailures"].append({"name": mat.name, "error": str(e)})

for _c in _render_off:
    _c.hide_render = True

if _detached_normals:
    # A glass material and a baked one had their nodes replaced; the rest get their normal maps back for the export.
    _rebuilt = set(report.get("glassMaterials", [])) | {
        entry["name"] for entry in report["bakedMaterials"]
    }
    reattach_tangent_normals(_detached_normals, _rebuilt)

# ---------------------------------------------------------------- stage 4 ---
# Camera pose → VEML space BEFORE export (matrices unaffected by export).
# Empirically derived against the shell (glTF Y-up export + Babylon's RH→LH
# root): shell/VEML (x, y, z) = blender (−x, z, −y). The naive (x, z, −y)
# mapping mirrors X and yaw, putting a pose on the wrong side of the room.
# The veml_spawn spawn-camera custom property: a camera carrying a
# truthy `veml_spawn` beats the ACTIVE scene camera as the entry point.
# Structural authoring data, not a name convention — a Blender plugin can one
# day set it with a checkbox, and the name is format-scoped (veml_spawn).
# Multiple carriers: first by object name (deterministic) + a warning.
spawn_cams = sorted(
    (o for o in scene.objects if o.type == "CAMERA" and bool(o.get("veml_spawn"))),
    key=lambda o: o.name,
)
if len(spawn_cams) > 1:
    report["warnings"].append(
        "multiple cameras carry the veml_spawn custom property (%s); using \"%s\" (first by object name)"
        % (", ".join(o.name for o in spawn_cams), spawn_cams[0].name)
    )
cam = spawn_cams[0] if spawn_cams else scene.camera
if cam is not None:
    m = cam.matrix_world
    eye = m.translation
    # Camera forward is local -Z.
    fwd = m.to_quaternion() @ __import__("mathutils").Vector((0, 0, -1))
    fx, fz = -fwd.x, -fwd.y  # forward in shell (x, z) plane
    yaw = math.atan2(fx, fz)
    report["camera"] = {
        "feet": {"x": -eye.x, "y": eye.z - EYE_HEIGHT_M, "z": -eye.y},
        "rotation": {"x": 0.0, "y": math.sin(yaw / 2), "z": 0.0, "w": math.cos(yaw / 2)},
        "source": "veml_spawn" if spawn_cams else "active",
        "name": cam.name,
    }

report["lightCount"] = sum(1 for o in scene.objects if o.type == "LIGHT")

# World settings: the raw `veml_world` scene dict the add-on's World
# panel writes (Blender-VEML/properties/world_settings.py), passed through as
# authored. The ingest validates it; this stage only reads it.
_world_settings = scene.get("veml_world")
if _world_settings is not None:
    if hasattr(_world_settings, "to_dict"):
        report["worldSettings"] = _world_settings.to_dict()
    elif isinstance(_world_settings, dict):
        report["worldSettings"] = dict(_world_settings)
    else:
        report["warnings"].append("the scene's veml_world is not a set of settings, and is left out")


# --------------------------------------------------------------- stage 4b ---
# World background carry: glTF never exports the Blender World, so the sky/
# environment the artist sees behind the scene vanishes. Two cases:
#   - an Environment Texture (equirect image) world → saved beside the glb;
#     the ingest emits it as the VEML `<background panorama=…>`;
#   - a plain background color world → carried as the VEML background color
#     (linear → sRGB) instead of the CLI's sky-blue default.
def _linear_to_srgb(c):
    c = max(0.0, min(1.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055


def _lookdev_hdri():
    """The Material-Preview (lookdev) HDRI the artist was authoring against.

    Blender's Material Preview lights the viewport with a STUDIO LIGHT
    (default forest.exr) that is NEVER saved into the .blend — so glass and
    metal reflect an outdoor environment that does not exist anywhere in the
    file, and a faithful conversion of the file alone can never reproduce it.
    The SETTING is saved (screen → 3D-viewport space → shading), so resolve
    the studio light to a real image path and ship what the artist saw.
    Returns (name, path) or (None, None). `use_scene_world` means the artist
    deliberately chose the scene's own world — respected, never overridden.
    """
    active_screen = getattr(getattr(bpy.context, "window", None), "screen", None)

    def _screen_lookdev(screen):
        found = None
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            for space in area.spaces:
                shading = getattr(space, "shading", None)
                if shading is None or getattr(shading, "type", None) != "MATERIAL":
                    continue
                if getattr(shading, "use_scene_world", False):
                    continue
                if getattr(shading, "studio_light", None):
                    # WORLD OPACITY (studiolight_background_alpha): 0 means
                    # the HDRI lights and REFLECTS but is never DRAWN — the
                    # artist sees a plain backdrop with environment
                    # reflections.
                    drawn_here = (
                        float(getattr(shading, "studiolight_background_alpha", 0.0) or 0.0) > 0.0
                    )
                    found = (shading.studio_light, drawn_here)
        return found

    # The ACTIVE workspace is the artist's working view and DECIDES the
    # drawn/undrawn question; other workspaces (e.g. an untouched Shading
    # tab at opacity 1.0) are only a fallback for the HDRI name.
    name = None
    drawn = False
    active = _screen_lookdev(active_screen) if active_screen is not None else None
    if active is not None:
        name, drawn = active
    else:
        # No Material Preview viewport on the workspace the file was saved in:
        # another workspace's studio light still says what the materials were
        # made under, so it lights and reflects, but it is never DRAWN. The
        # artist was not looking at it (Blender's own startup file has such a
        # workspace, with the forest shown), and a sky nobody chose is the
        # worse error.
        for screen in bpy.data.screens:
            found = _screen_lookdev(screen)
            if found is not None:
                name = found[0]
        drawn = False
    if not name:
        return None, None, False
    try:
        for sl in bpy.context.preferences.studio_lights:
            if sl.name == name and sl.type == "WORLD" and sl.path:
                return name, sl.path, drawn
    except Exception:  # noqa: BLE001 — preferences unavailable is not fatal
        pass
    return name, None, drawn


def _srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _mean_luminance(image, raw=False, linear=False):
    """Sampled mean Rec.709 luminance of an image datablock. `raw=True` reads
    the file's stored values (display-space for a PNG) by suspending color
    management on the datablock; `linear=True` then decodes them from sRGB,
    which is what a client does before it lights anything."""
    prev = None
    if raw:
        prev = image.colorspace_settings.name
        image.colorspace_settings.name = "Non-Color"
    try:
        px = image.pixels[:]
        n = len(px) // 4
        if n == 0:
            return None
        stride = max(1, n // 200000)
        total = 0.0
        cnt = 0
        for i in range(0, n, stride):
            j = i * 4
            r, g, b = px[j], px[j + 1], px[j + 2]
            if linear:
                r, g, b = _srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b)
            total += 0.2126 * r + 0.7152 * g + 0.0722 * b
            cnt += 1
        return total / cnt
    finally:
        if prev is not None:
            image.colorspace_settings.name = prev


# The exposure model. An HDRI's radiance
# runs far past 1.0; a PNG stops at 1.0. Baking it with the Standard view
# as it is clips the bright sky to white and keeps the dim ground, so a
# single multiplier on the client can restore the average but not the
# balance: the parts that clipped stay, the parts that did not get the whole
# boost, and lit surfaces come out warm. The bake therefore DIVIDES the
# image by an exposure E first, chosen so that only the brightest sliver
# clips (the sun), and declares E; the client multiplies back by E, which
# is exact wherever nothing clipped. E is the luminance under which
# EXPOSURE_KEEP of the pixels fall, never below 1 (an image that fits needs
# no division).
EXPOSURE_KEEP = 0.995


def _luminance_percentile(image, q):
    """Luminance below which the fraction q of sampled pixels fall (linear)."""
    px = image.pixels[:]
    n = len(px) // 4
    if n == 0:
        return None
    stride = max(1, n // 200000)
    lum = [0.2126 * px[i * 4] + 0.7152 * px[i * 4 + 1] + 0.0722 * px[i * 4 + 2] for i in range(0, n, stride)]
    lum.sort()
    return lum[min(len(lum) - 1, int(q * len(lum)))]


def _picture_formats():
    """The picture formats to try for a sky, the one asked for first. A
    Blender that cannot write one (the build that runs in a browser has no
    PNG for some images) may still write the other."""
    return [("JPEG", ".jpg"), ("PNG", ".png")] if IMAGE_FORMAT == "JPEG" else [("PNG", ".png"), ("JPEG", ".jpg")]


def _save_picture(image, stem):
    """Write `image` as `stem` plus an extension, through the scene's view
    settings. Returns the path written."""
    settings = scene.render.image_settings
    problem = None
    for file_format, extension in _picture_formats():
        path = stem + extension
        try:
            settings.file_format = file_format
            settings.color_mode = "RGB"
            if file_format == "JPEG":
                settings.quality = 92
            image.save_render(path)
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                return path
            problem = RuntimeError("Blender wrote no picture")
        except Exception as e:  # noqa: BLE001 — the other format is tried
            problem = e
    raise problem


def _save_equirect_png(image, out_stem):
    """Write an image datablock out as a picture (`out_stem` plus the
    extension of the format it could be written in) with the Standard view
    transform, divided by the exposure the model chooses (see EXPOSURE_KEEP).

    Returns the path and the exposure E the client must multiply back by,
    measured rather than assumed: mean HDR luminance over the mean LINEAR
    luminance of the saved PNG (decoded from sRGB). With nothing clipped that
    is E to within rounding; what clipped shows as the difference, and the
    report carries both so a reader can see how much the sun cost.
    """
    scene.view_settings.view_transform = "Standard"
    prev_exposure = scene.view_settings.exposure
    exposure = 1.0
    try:
        p = _luminance_percentile(image, EXPOSURE_KEEP)
        if p is not None and p > 1.0:
            exposure = p
    except Exception as e:  # noqa: BLE001 — the measurement is best-effort
        report["warnings"].append(f"exposure measurement failed: {e}")
    scene.view_settings.exposure = -math.log2(exposure)
    try:
        out_path = _save_picture(image, out_stem)
    finally:
        scene.view_settings.exposure = prev_exposure
    ratio = None
    try:
        hdr_mean = _mean_luminance(image)
        ldr_img = bpy.data.images.load(out_path)
        try:
            ldr_mean = _mean_luminance(ldr_img, raw=True, linear=True)
        finally:
            bpy.data.images.remove(ldr_img)
        if hdr_mean and ldr_mean:
            ratio = hdr_mean / ldr_mean
    except Exception as e:  # noqa: BLE001 — measurement is best-effort
        report["warnings"].append(f"exposure-ratio measurement failed: {e}")
    report.setdefault("exposure", {})[os.path.basename(out_path)] = {
        "exposure": exposure,
        "measuredRatio": ratio,
        "keep": EXPOSURE_KEEP,
    }
    return out_path, ratio, exposure


def _lookdev_background():
    """Carry the Material-Preview HDRI as the world's panorama background.

    This is the Blender path ONLY, by construction: a viewport setting has no
    meaning for a .glb/.dae/.fbx input, so nothing outside this exporter ever
    inherits it. `--no-lookdev-sky` opts out (or set a real World in Blender).
    """
    if NO_LOOKDEV_SKY:
        return None
    name, path, drawn = _lookdev_hdri()
    if not path or not os.path.exists(path):
        if name:
            report["warnings"].append(f"lookdev HDRI '{name}' could not be resolved to a file")
        return None
    try:
        sky_path, exposure_ratio, exposure = _save_equirect_png(bpy.data.images.load(path), OUT_GLB + ".sky")
        base = {"path": sky_path, "source": "lookdev", "name": name, "exposure": exposure}
        if exposure_ratio is not None:
            base["exposureRatio"] = exposure_ratio
        if drawn:
            return {"kind": "panorama", **base}
        # WORLD OPACITY 0: the HDRI lights and REFLECTS but is never
        # DRAWN — the artist sees a plain backdrop. Ship it as an IBL-only
        # ENVIRONMENT (the environment profile), never as a visible sky.
        return {"kind": "environment", **base}
    except Exception as e:  # noqa: BLE001 — degrade to the world color, report
        report["warnings"].append(f"lookdev HDRI '{name}' could not be saved: {e}")
        return None


def _world_is_drawn_by_nodes(w):
    """A world whose colour comes from nodes other than a picture: a Sky
    Texture, a gradient. Only rendering it says what it looks like."""
    out = next((n for n in w.node_tree.nodes if n.type == "OUTPUT_WORLD" and getattr(n, "is_active_output", True)), None)
    if out is None or not out.inputs["Surface"].is_linked:
        return False
    seen, stack = set(), [out.inputs["Surface"].links[0].from_node]
    while stack:
        n = stack.pop()
        if n.name in seen:
            continue
        seen.add(n.name)
        if n.type == "TEX_SKY":
            return True
        if n.type in ("BACKGROUND", "EMISSION") and n.inputs["Color"].is_linked:
            return True
        for inp in n.inputs:
            for link in inp.links:
                stack.append(link.from_node)
    return False


SKY_RENDER_WIDTH = 2048


def _render_world_panorama(w):
    """Render the world alone, all the way round, and save it as the sky."""
    sky_scene = bpy.data.scenes.new("veml_sky")
    camera_data = bpy.data.cameras.new("veml_sky")
    camera = bpy.data.objects.new("veml_sky", camera_data)
    raw = OUT_GLB + ".sky-render.exr"
    try:
        sky_scene.world = w
        sky_scene.collection.objects.link(camera)
        sky_scene.camera = camera
        sky_scene.render.engine = "CYCLES"
        sky_scene.cycles.device = "CPU"
        sky_scene.cycles.samples = 4
        camera_data.type = "PANO"
        if hasattr(camera_data, "panorama_type"):
            camera_data.panorama_type = "EQUIRECTANGULAR"
        else:
            camera_data.cycles.panorama_type = "EQUIRECTANGULAR"
        # The way an Environment Texture is laid out: the picture's middle is the world's -Y.
        camera.rotation_euler = (math.pi / 2, 0.0, -math.pi / 2)
        sky_scene.render.resolution_x = SKY_RENDER_WIDTH
        sky_scene.render.resolution_y = SKY_RENDER_WIDTH // 2
        sky_scene.render.resolution_percentage = 100
        sky_scene.render.image_settings.file_format = "OPEN_EXR"
        sky_scene.render.filepath = raw
        bpy.ops.render.render(write_still=True, scene=sky_scene.name)
        image = bpy.data.images.load(raw)
        sky_path, exposure_ratio, exposure = _save_equirect_png(image, OUT_GLB + ".sky")
        found = {"kind": "panorama", "path": sky_path, "source": "world", "exposure": exposure}
        if exposure_ratio is not None:
            found["exposureRatio"] = exposure_ratio
        return found
    finally:
        bpy.data.objects.remove(camera)
        bpy.data.cameras.remove(camera_data)
        bpy.data.scenes.remove(sky_scene)
        if os.path.isfile(raw):
            os.remove(raw)


def _world_background():
    w = scene.world
    if w is None:
        return _lookdev_background()
    if w.use_nodes and _world_is_drawn_by_nodes(w) and not any(n.type == "TEX_ENVIRONMENT" and n.image is not None for n in w.node_tree.nodes):
        try:
            return _render_world_panorama(w)
        except Exception as e:  # noqa: BLE001 — said, and the world's plain colour or the studio light is used
            report["warnings"].append(f"the sky could not be rendered: {e}")
    if w.use_nodes:
        env = next(
            (n for n in w.node_tree.nodes if n.type == "TEX_ENVIRONMENT" and n.image is not None),
            None,
        )
        if env is not None and (env.image.packed_file or os.path.exists(bpy.path.abspath(env.image.filepath))):
            try:
                src = bpy.path.abspath(env.image.filepath) if env.image.filepath else ""
                ext = os.path.splitext(src)[1].lower()
                if src and os.path.exists(src) and ext in (".png", ".jpg", ".jpeg") and not env.image.packed_file:
                    # Web-ready file on disk — copy the bytes untouched.
                    sky_path = OUT_GLB + ".sky" + ext
                    import shutil

                    shutil.copyfile(src, sky_path)
                else:
                    # Packed, or a format the shell can't texture (HDR/EXR/TGA)
                    # — write the pixel data out as a picture.
                    sky_path = _save_picture(env.image, OUT_GLB + ".sky")
                return {"kind": "panorama", "path": sky_path}
            except Exception as e:  # noqa: BLE001 — degrade to color, report
                report.setdefault("warnings", []).append(f"world env texture save failed: {e}")
        # No environment texture on the scene's World: what the artist was
        # ACTUALLY looking at is the Material-Preview studio light, so carry
        # that before falling back to the flat world color.
        lookdev = _lookdev_background()
        if lookdev is not None:
            return lookdev
        bg = next((n for n in w.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg is not None:
            r, g, b = (bg.inputs["Color"].default_value[i] for i in range(3))
            strength = bg.inputs["Strength"].default_value
            r, g, b = (min(1.0, v * strength) for v in (r, g, b))
            hexed = "#%02x%02x%02xff" % tuple(round(_linear_to_srgb(v) * 255) for v in (r, g, b))
            return {"kind": "color", "color": hexed}
    return _lookdev_background()


report["worldBackground"] = _world_background()

# Apply the viewport-visibility snapshot: what the artist's viewport
# hides, the export excludes — use_renderable below then drops them.
for _name in sorted(_viewport_hidden):
    _o = scene.objects.get(_name)
    if _o is not None and not _o.hide_render:
        _o.hide_render = True
        report["viewportHiddenObjects"].append(_name)

# UNASSIGNED MATERIAL SLOTS: a mesh with no material exports
# with none, and the glTF SPEC default every viewer then applies is
# metallic 1 / roughness 1 — dark environment-tinted metal. Blender renders
# an unassigned slot as its DEFAULT SURFACE: diffuse 0.8 gray, metallic 0,
# roughness 0.5 (which is why unmaterialed meshes look white in Eevee).
# Assign that surface EXPLICITLY so every
# viewer — not just ones carrying a compensating remap — renders what the
# authoring tool shows.
_default_mat = None


def _blender_default_material():
    global _default_mat
    if _default_mat is None:
        _default_mat = bpy.data.materials.new("BlenderDefaultSurface")
        _default_mat.use_nodes = True
        _p = find_principled(_default_mat)
        if _p is not None:
            _p.inputs["Base Color"].default_value = (0.8, 0.8, 0.8, 1.0)
            _p.inputs["Metallic"].default_value = 0.0
            _p.inputs["Roughness"].default_value = 0.5
    return _default_mat


for _o in bpy.data.objects:
    if _o.type != "MESH" or _o.hide_render:
        continue
    _slots = list(_o.material_slots)
    _touched = False
    # A mesh linked from a library cannot be written to: its slot is given
    # the material on the object instead, and where that cannot be done
    # either (no slot at all on a linked mesh) the object goes as it is.
    try:
        if not _slots:
            _o.data.materials.append(_blender_default_material())
            _touched = True
        else:
            for _slot in _slots:
                if _slot.material is None:
                    if _o.data.library is not None:
                        _slot.link = "OBJECT"
                    _slot.material = _blender_default_material()
                    _touched = True
    except Exception as e:  # noqa: BLE001 — per-object tolerance is the contract
        report["warnings"].append(f"'{_o.name}' has no material and could not be given Blender's default one: {e}")
    if _touched:
        report["defaultMaterialAssigned"].append(_o.name)

# Portals from marked objects: a render-visible mesh carrying
# a non-empty `veml_link_href` (the add-on's Portal box, or set by hand)
# leaves the model glb and is exported ALONE below, world transform kept, so
# the ingest can emit it as an asset of its own carrying the link. Sorted by
# name: the emitted order (and tags) are deterministic.
_view_layer_names = {o.name for o in bpy.context.view_layer.objects}
_portal_objects = sorted(
    (
        o
        for o in scene.objects
        if o.type == "MESH"
        and not o.hide_render
        and o.name in _view_layer_names
        and str(o.get("veml_link_href", "")).strip()
    ),
    key=lambda o: o.name,
)
# --- portal link rule (begin) ---
# Only http(s) URLs and paths may become a portal: a visitor activating one
# must only ever navigate. A browser removes tabs and newlines anywhere in a
# URL, and control characters at its ends, before it reads the scheme, so a
# value holding any control character is refused outright rather than
# guessed at. This block is identical in the Blender add-on
# (Blender-VEML/properties/portal_link.py) and the ingest exporter
# (src/blend/blend_export.py); a test compares the two.
import re as _portal_re

_PORTAL_SCHEME = _portal_re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*):")


def valid_href(value):
    value = str(value)
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return False
    m = _PORTAL_SCHEME.match(value.strip(" "))
    return m is None or m.group(1).lower() in ("http", "https")
# --- portal link rule (end) ---


# A property set by hand gets no other check than this one. An unsafe link
# makes no portal: the object stays scenery.
for _o in list(_portal_objects):
    _href = str(_o["veml_link_href"])
    if not valid_href(_href):
        report["warnings"].append(
            f"'{_o.name}' has an unsafe link ({_href!r}); only http(s) and paths make a portal, so it stays ordinary scenery"
        )
        _portal_objects.remove(_o)
for _o in _portal_objects:
    _o.hide_render = True  # out of the model glb (use_renderable below)

# ---------------------------------------------------------------- stage 3 ---
# Custom properties become glTF extras (export_extras below), which is how
# the world's own marks travel: veml_glazing on a pane's material. A .blend
# also carries what a modeller left on things: file paths, reminders,
# project codes, on materials, objects, meshes, lights and the scene. A
# published world is public and its files are hash-addressed, so none of
# that may leave with it. Every custom property that is not the world's
# (named veml_*) goes, from everything the exporter can write extras for:
# Blender's exporter reads them off objects, meshes, materials, lights,
# cameras, collections, actions, the scene and each bone.
# The file on disk is never saved from here, so nothing is lost to the
# author; the marks the exporter reads later (veml_link_href on a portal)
# are veml_* and stay.
VEML_PREFIX = "veml_"


def _strip_foreign_extras():
    pools = (
        bpy.data.scenes, bpy.data.collections, bpy.data.objects, bpy.data.meshes,
        bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.curves,
        bpy.data.armatures, bpy.data.actions,
    )
    # A bone's properties are written on its joint node; they live on the
    # bone, not on the armature block that holds it.
    bones = (bone for arm in bpy.data.armatures for bone in arm.bones)
    dropped = 0
    for holder in (block for pool in pools for block in pool), bones:
        for block in holder:
            for key in list(block.keys()):
                if key.startswith(VEML_PREFIX) or key.startswith("_"):
                    continue
                try:
                    del block[key]
                    dropped += 1
                except (KeyError, TypeError, AttributeError):
                    pass  # a library-linked block, or an RNA-defined key: not an extra of ours to drop
    return dropped


_dropped_extras = _strip_foreign_extras()
if _dropped_extras:
    report["extrasDropped"] = _dropped_extras

say("Writing the model")
bpy.ops.export_scene.gltf(
    filepath=OUT_GLB,
    export_format="GLB",
    # The exporter applies what modifiers are left (a mesh inside an instanced
    # collection still has its own). It drops the shape keys of any mesh it
    # applies one on, an armature included, so a rig that has shape keys is
    # exported as it stands.
    export_apply=not (set(report["skinnedObjects"]) & set(report["shapeKeyObjects"])),
    # Only RENDER-VISIBLE objects: hide_render helpers (boolean cutters — a
    # window-cutter would otherwise plug the very hole it cuts) are authored
    # as invisible; Eevee never draws them.
    use_renderable=True,
    export_lights=True,      # KHR_lights_punctual (the lighting profile)
    export_cameras=False,    # the entry point carries the view
    export_tangents=False,   # tangent export aborts on ngons — never re-enable
    export_yup=True,
    # Custom properties ride as glTF extras: the glazing mark on a pane's
    # material (veml_glazing) is how the world says which glass is a window.
    # Only veml_* properties are left by now (_strip_foreign_extras above).
    export_extras=True,
    # The scene's timeline as ONE animation, what Play shows in Blender;
    # the shell loops a glb's first animation on load. A still scene exports none.
    export_animations=True,
    export_animation_mode="SCENE",
    export_image_format=IMAGE_FORMAT,
)

# Each marked object on its own, at its world place and size.
# A failure is a warning, never a failed export: the rest of the world ships.
if _portal_objects:
    report["portals"] = []
for _i, _o in enumerate(_portal_objects):
    _path = os.path.join(os.path.dirname(OUT_GLB), "portal-%d.glb" % _i)
    try:
        _o.hide_render = False
        _o.hide_set(False)
        bpy.ops.object.select_all(action="DESELECT")
        _o.select_set(True)
        bpy.context.view_layer.objects.active = _o
        bpy.ops.export_scene.gltf(
            filepath=_path,
            export_format="GLB",
            use_selection=True,
            export_apply=True,
            export_lights=False,
            export_cameras=False,
            export_tangents=False,   # aborts on ngons, as above
            export_yup=True,
            export_extras=False,
            export_animations=True,   # an animated door keeps moving
            export_animation_mode="SCENE",
        )
        _entry = {"name": _o.name, "href": str(_o["veml_link_href"]).strip(), "path": _path}
        _label = str(_o.get("veml_link_label", "")).strip()
        if _label:
            _entry["label"] = _label
        report["portals"].append(_entry)
    except Exception as e:  # noqa: BLE001 — per-object tolerance is the contract
        report["warnings"].append(f"portal '{_o.name}' could not be exported on its own, and is left out of the world: {e}")

# Speakers. glTF export ignores Speaker objects, so each unmuted one
# is reported here with its place (glTF space: Blender (x, y, z) -> (x, z, -y),
# the Y-up export's own mapping) and settings, and its sound converted to MP3
# (the KHR_audio_emitter draft's one format) with Blender's own `aud`. The
# ingest adds the emitter nodes to the glb and writes the MP3 beside it. A
# missing or unreadable sound is a warning: the world ships without it.
_speakers = sorted(
    (
        o
        for o in scene.objects
        if o.type == "SPEAKER" and not o.hide_render and o.name in _view_layer_names and not o.data.muted
    ),
    key=lambda o: o.name,
)
aud = None
if _speakers:
    import mathutils

    # Blender's sound library is not in every build of it: the one that runs
    # in a browser has none, and its speakers are then said to be silent.
    try:
        import aud
    except ImportError:
        aud = None
    report["speakers"] = []
for _i, _o in enumerate(_speakers):
    _spk = _o.data
    _snd = _spk.sound
    try:
        if _snd is None:
            raise RuntimeError("it has no sound")
        if aud is None:
            raise RuntimeError("this Blender cannot convert sound")
        _src = os.path.join(os.path.dirname(OUT_GLB), "speaker-src-%d" % _i)
        if _snd.packed_file is not None:
            with open(_src, "wb") as _f:
                _f.write(_snd.packed_file.data)
        else:
            _src = bpy.path.abspath(_snd.filepath)
            if not os.path.isfile(_src):
                raise RuntimeError(f"its sound file was not found: {os.path.basename(_src)}")
        _mp3 = os.path.join(os.path.dirname(OUT_GLB), "speaker-%d.mp3" % _i)
        # Mono: a positional sound is placed by the shell, not by its channels.
        aud.Sound(_src).write(_mp3, 44100, aud.CHANNELS_MONO, aud.FORMAT_S16, aud.CONTAINER_MP3, aud.CODEC_MP3, 128000, 16384)
        if not os.path.isfile(_mp3) or os.path.getsize(_mp3) == 0:
            raise RuntimeError("its sound could not be converted to MP3")
        _t = _o.matrix_world.translation
        _entry = {
            "name": _o.name,
            "position": [_t.x, _t.z, -_t.y],
            # Blender stores these as 32-bit floats (0.8 reads 0.800000011...):
            # six decimals keep what the artist typed.
            "gain": round(_spk.volume, 6),
            "refDistance": round(_spk.distance_reference, 6),
            "maxDistance": round(_spk.distance_max, 6),
            "rolloffFactor": round(_spk.attenuation, 6),
            "path": _mp3,
        }
        # A cone (either angle under 360). Blender's cone faces the speaker's
        # local -Z, and so does a KHR_audio_emitter cone on its node. The node
        # gets the turn glTF export gives cameras and lights (-90 degrees
        # about X) so that its -Z is the speaker's -Z, then the Y-up swizzle:
        # Blender (w, x, y, z) -> glTF [x, z, -y, w]. Both sides use full
        # angles: Blender in degrees, the draft in radians.
        if _spk.cone_angle_inner < 360 or _spk.cone_angle_outer < 360:
            _q = _o.matrix_world.to_quaternion() @ mathutils.Quaternion((math.sqrt(0.5), -math.sqrt(0.5), 0.0, 0.0))
            _q.normalize()
            _entry["rotation"] = [_q.x, _q.z, -_q.y, _q.w]
            _entry["cone"] = {
                "innerAngle": round(math.radians(_spk.cone_angle_inner), 6),
                "outerAngle": round(math.radians(_spk.cone_angle_outer), 6),
                "outerGain": round(_spk.cone_volume_outer, 6),
            }
        report["speakers"].append(_entry)
    except Exception as e:  # noqa: BLE001 — per-object tolerance is the contract
        report["warnings"].append(f"speaker '{_o.name}' makes no sound in the world: {e}")

with open(OUT_REPORT, "w", encoding="utf-8") as f:
    json.dump(report, f, indent=2)
print("BLEND_EXPORT_OK", OUT_GLB)
