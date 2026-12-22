# VEML Import/Export: user guide

A Blender add-on that writes a scene as a world (a VEML 4.0 document plus
glTF models), reads a `.veml` document back, and can optionally upload a
world to a publish address. VEML (Virtual Environment Markup Language) is an
XML format for the entities, scripts and attributes of a world.

Saving a world needs no account and no internet connection. The add-on is
Python only and installs nothing besides itself.

## Table of Contents

- [Installation](#installation)
- [Quick Start](#quick-start)
- [Export Options](#export-options)
- [Entity Types](#entity-types)
- [Transform Types](#transform-types)
- [Scene Properties](#scene-properties)
- [Object Properties](#object-properties)
- [Placement Sockets](#placement-sockets)
- [Examples](#examples)
- [Troubleshooting](#troubleshooting)

---

## Installation

1. Download `veml-blender-addon.zip`.
2. In Blender, go to **Edit → Preferences → Get Extensions**, open the menu
   at the top right, choose **Install from Disk...** and select the zip.
   Dragging the zip onto the Blender window does the same.

The add-on appears as **VEML Import/Export**. It needs Blender 4.5 or later.

If version 2 is installed (under Add-ons, as `veml_exporter`), remove it
first. This version installs as an extension under a new id; the two would
register the same buttons twice.

### Allow Online Access

Blender's **Preferences → System → Network → Allow Online Access** decides
whether the add-on may connect to anything. With it off, saving a world to
a folder and importing and exporting `.veml` work as usual; publishing,
signing in and Optimize in WebVerse are unavailable and say so.

---

## Quick Start

There are two ways out of Blender.

**A world folder** (the usual one): **Properties → Scene → VEML World → Save
as My World**. See [Save as My World](#save-as-my-world).

**A single VEML document**, entity by entity:

1. Create your scene in Blender with meshes, lights, and other objects
2. Go to **File → Export → VEML (.veml)**
3. Choose export options and destination
4. Click **Export VEML**

That exporter creates:
- A `.veml` XML file with your scene structure
- A `meshes/` folder with GLB files for custom meshes (if enabled)

---

## Export Options

When exporting, you'll see these options in the file browser sidebar:

| Option | Description | Default |
|--------|-------------|---------|
| **Selected Only** | Export only selected objects | Off |
| **Export Custom Meshes** | Export non-primitive meshes as GLB files | On |
| **Mesh Format** | GLB (binary) or GLTF (separate files) | GLB |
| **Apply Modifiers** | Apply modifiers before exporting meshes | On |

---

## Entity Types

The exporter automatically detects entity types from Blender objects, or you can manually override in the **VEML Entity** panel.

### Automatic Detection

| Blender Object | VEML Entity Type |
|----------------|------------------|
| Empty | `container` |
| Cube mesh | `cubemesh` |
| Sphere/Icosphere/UV Sphere | `spheremesh` |
| Cylinder | `cylindermesh` |
| Cone | `conemesh` |
| Plane/Grid/Circle | `planemesh` |
| Torus | `torusmesh` |
| Custom Mesh | `mesh` (exports GLB) |
| Light | `light` |
| Speaker | `audio` |
| Armature | `character` |
| Text (Font object) | `text` |
| Camera | *Skipped as geometry* — but can mark the world's **entry point** (see Camera Properties) |

### Manual Entity Types

Set **Entity Type** in the VEML Entity panel to override auto-detection:

#### Primitive Meshes
- `cubemesh`, `spheremesh`, `cylindermesh`, `conemesh`, `planemesh`, `torusmesh`
- `capsulemesh`, `prismmesh`, `archmesh`, `tetrahedronmesh`, `rectangularpyramidmesh`

#### Complex Entities
- `container` - Empty grouping entity
- `mesh` - Custom mesh with GLB export
- `light` - Light source
- `audio` - Audio/sound source
- `character` - Rigged character with mesh offset/rotation
- `canvas` - UI container
- `text` - Text display
- `button` - Clickable button
- `input` - Input field
- `image` - Image display
- `html` - Embedded HTML/web content
- `terrain` - Heightmap terrain
- `water` - Water surface with waves
- `waterblocker` - Water blocking volume
- `voxel` - Voxel entity
- `automobile` - Vehicle with wheels
- `airplane` - Aircraft

---

## Transform Types

Each entity can use one of three transform types:

### Scale Transform (Default)
Standard position, rotation, and scale.

```xml
<transform xsi:type="vem:scaletransform">
  <position x="0" y="0" z="0"/>
  <rotation x="0" y="0" z="0" w="1"/>
  <scale x="1" y="1" z="1"/>
</transform>
```

### Size Transform
Position, rotation, and size in meters. Enable by setting **Transform Type** to "Size Transform" in the VEML Entity panel.

```xml
<transform xsi:type="vem:sizetransform">
  <position x="0" y="0" z="0"/>
  <rotation x="0" y="0" z="0" w="1"/>
  <size x="2" y="1" z="3"/>
</transform>
```

### Canvas Transform
For UI elements - position and size as percentages (0-1). Enable by checking **Use Canvas Transform**.

```xml
<transform xsi:type="vem:canvastransform" align-horizontal="center" align-vertical="top">
  <position-percent x="0.5" y="0.1"/>
  <size-percent x="0.8" y="0.2"/>
</transform>
```

**Canvas Transform Options:**
- **Position X/Y**: Position as percentage (0-1) from top-left
- **Size X/Y**: Size as percentage (0-1) of parent
- **Horizontal Align**: none, center, left, right
- **Vertical Align**: none, center, top, bottom
- **Stretch to Parent**: Fill parent bounds

---

## Scene Properties

Access via **Properties Panel → Scene → VEML World**

### Metadata

| Property | Description |
|----------|-------------|
| **Title** | World title (appears in `<title>` element) |

### World settings

How the world behaves. Save as My World writes these into the world; a field
left at its default is not stored, so a world that sets nothing declares
nothing. They live in the scene's `veml_world` custom property, so they travel
with the .blend even where the add-on is not installed.

| Group | Settings |
|-------|----------|
| **Movement** | Allow Flying, Walking Speed, Gravity, Jump Height |
| **People** | Avatar (a .glb beside the .blend, copied into the world), Name Labels, Label Height, Colour Tint |
| **Chat** | Chat, Chat Starts Shown |
| **Phone Buttons and Menu** | Jump, Chat and Fly buttons; the Menu button |
| **VR** | Turning (snap, smooth, none), Stick Movement, Left and Right Pointer |
| **Sky** | Procedural Sky, with Sun Elevation and Sun Direction |
| **Scripts** | Comma-separated .js files beside the .blend, copied into the world |

A file that is not found is a warning when you save, never a failed save,
and the world does not reference it.

### Background (File > Export only)

File > Export writes this background. Save as My World does not use it: that
world takes its background from the scene's World (its colour, or its sky
picture when that is a PNG or JPEG file on disk).

| Type | Properties |
|------|------------|
| **Color** | Solid background color (RGBA) |
| **Panorama** | Path to panoramic image file |

### Synchronization Service

For multiplayer worlds:

| Property | Description |
|----------|-------------|
| **Enable Synchronization** | Enable sync service |
| **Type** | Service type (e.g., "vss") |
| **Address** | Server address |
| **Session ID** | UUID for the session |
| **Session Name** | Human-readable session name |

### Save as My World

One button from the open scene to a world folder. Nothing is installed or
downloaded for it, and it needs no account and no connection.

| Property | Description |
|----------|-------------|
| **World Folder** | Where the world is written. **Optional.** Left empty, the world goes beside the `.blend`, in a folder named for it (`room.blend` gives `room-world`); the panel shows the path. |
| **World Title** | Optional. Left empty, the `.blend` file's name is the title. |
| **Publish To** | Optional, and empty in every new scene. See [Publishing](#publishing-optional). |

The button is available once the file has been saved, or a World Folder is
chosen. It writes:

```
<world folder>/index.veml                 the document
<world folder>/assets/model.<hash>.glb    everything shown, as one model
<world folder>/assets/linked-object-N.<hash>.glb  each object marked as a portal
<world folder>/assets/sky.<hash>.png      the sky picture
<world folder>/assets/audio-<hash>.mp3    each speaker's sound
<world folder>/assets/lightmap-<hash>.png each picture of baked light
<world folder>/avatars/, scripts/         the files the World settings name
<world folder>/save-report.json           what was done (not uploaded)
```

**How it works.** The add-on saves a copy of the scene to a temporary
folder and starts Blender a second time, in the background, on that copy.
Your scene and your `.blend` are never changed. Blender stays usable
meanwhile; the status bar says where the work is, and **Esc** cancels it
with nothing written. From a script (`bpy.ops.veml.save_as_my_world()`) the
call waits until it is done.

On the copy, Blender converts curves, text and modifiers to meshes; bakes
materials driven by nodes to 1024-pixel textures; writes glass as glass and
marks window panes; gives a mesh with no material Blender's default grey;
applies the scene's unit so the world is in metres; replaces missing
textures with a placeholder; removes custom properties that are not the
world's own marks; and writes the model with Blender's glTF exporter, lights
included, the timeline as one looping animation. What is hidden in the
viewport or disabled for rendering stays out.

| Property | Description |
|----------|-------------|
| **Ignore Viewport Sky** | Ticked by default: the world's sky is the scene World's (its picture, converted to PNG whatever its format; a node-drawn sky rendered to one; or its colour). Untick to carry the Material Preview environment instead: it then lights the world, and is drawn as the sky only if the viewport draws it. The label names the file when a viewport is in Material Preview. |

On success the report names the folder and which rule chose the entry point:
a camera with **VEML Entry Point** ticked, else the scene camera when it
stands inside the model, else a view that frames the model. A marked camera
outside the model is kept, with a warning. Missing texture files, materials
that could not be baked and objects that could not be converted are each
reported as a warning.

`save-report.json` in the world folder records what was done: what was
baked, converted, left out and why. It names no folder of your computer. It
is for you and is not uploaded when you publish.

Saving again replaces the files the previous save wrote and leaves anything
else in the folder alone. To serve the world, put the folder on any web host
and share the address of its `index.veml`.

**What Save as My World does not do.** It does not merge duplicate vertices
or drop unused data, compress meshes (Draco, meshopt), make levels of
detail, page very large models, write KTX2 textures, resize textures, or
check the document against the VEML schema when saving. Compression, levels
of detail and paging are what Optimize in WebVerse, below, is for.

### Publishing (optional)

Type the address of a publish service into **Publish To** and the button,
now labelled **Save and Publish**, also uploads the world folder's files to
that address and gives back the world's address. The address can be your own
server. If the build you installed came with a publish address, a button
under the empty field fills it in; it is never filled in for you. The button
is called **Use This Build's Publish Address** unless the build gives it a
name of its own, with a line above it saying what publishing there means.
Pressing it sends nothing: it only fills the field in.

- What is sent: the files listed above, and your publish token, to the
  address in Publish To. Nothing else, and only when you press the button.
- It needs **Allow Online Access** on. With it off the press stops before
  anything is written or sent, and says so.
- It needs a token: press **Sign In (Opens Browser)**, which opens your web
  browser at the identity provider set in the add-on preferences, or paste a
  token into **Publish Token** there, or set `VEML_PUBLISH_TOKEN` in the
  environment. A stored sign-in is renewed as part of a publish you press,
  never in the background.
- **Only People I Allow** publishes the world so that only you and the
  people in **Allowed Viewers** (email addresses) can open it.
- The scene remembers the world it published, so the next press updates the
  same world. The X beside **World ID** makes the next press a new world.
- **Open When Published** opens the world's address in your web browser
  when the upload finishes.

### Optimize in WebVerse (Opens Browser)

Saves the `.blend`, serves it and the image files it uses from this computer
(`127.0.0.1`, under an address that cannot be guessed), and opens your web
browser on the WebVerse page set in the preferences (**WebVerse Address**).
The page reads the files from your computer and converts and optimizes the
scene in the browser tab, with the mesh clean-up, compression and checks
Save as My World leaves out.

Your browser will ask whether the page may **reach devices on your local
network**. That is this hand-over: a page from the internet asking to read
from the file server on your own machine. Allow it once. Nothing is uploaded
by this button; publishing from that page is a separate button there.

It needs Allow Online Access on, a saved file, and a WebVerse Address.

### Animation and sound

Nothing to set: Save as My World carries both.

- **Animation.** The scene's timeline is exported as one animation, looping,
  just as pressing Play in Blender shows it. A scene with no keyframes
  is still.
- **Sound.** Each Speaker object that is not muted plays in the world at the
  speaker's place, looping, with its Volume and its Distance settings. Its
  sound is converted to MP3 and written beside the model. Browsers only
  allow sound after the visitor's first click or tap, so it starts then. A
  speaker whose sound file is missing is skipped with a warning.
- **Speaker cones.** A speaker whose Cone angles (Inner or Outer) are below
  360° is directional in the world, facing the way it faces in Blender: full
  volume inside the inner cone, the Outer Cone Volume outside the outer cone,
  and a smooth change between them. A speaker with both angles at 360° spreads
  its sound in all directions.

Not yet carried: a speaker that follows a moving parent, and sounds that play
once or on a trigger.

### Baked light

Light you bake in Blender is carried too, so fixed lamps cost nothing to draw
and the materials stay sharp under it.

1. Give the model a second UV map with no overlapping faces. It must be
   second in the mesh's list of UV maps.
2. Make an image whose name starts with `lightmap`. Tick **32-bit Float** if
   any light is brighter than white.
3. Add an Image Texture node holding that image to each material, select it,
   and leave it unconnected. Bake with Bake Type **Diffuse**, **Direct** and
   **Indirect** on, **Color** off.
4. Pack the image (or save it beside the .blend) and save.

Save as My World then writes the picture beside the model. To use an image
with another name, set the custom property `veml_lightmap` on the material to
the image's name. A material whose mesh has no second UV map, or whose image
cannot be found, is written without baked light, with a warning that says
which.

---

## Object Properties

Access via **Properties Panel → Object → VEML Entity**

### Common Properties

| Property | Description |
|----------|-------------|
| **Tag** | Human-readable identifier (defaults to object name) |
| **ID** | UUID (auto-generated if empty) |
| **Entity Type** | Override auto-detection |
| **On Load Event** | Script to execute when entity loads |
| **Synchronizer** | Sync identifier for multiplayer |

### Camera Properties

| Property | Description |
|----------|-------------|
| **VEML Entry Point** | Marks this camera as the world's entry point. Writes the `veml_spawn` custom property on the camera object, so a scene marked here is identical to one marked by hand. Checking it on another camera moves the mark there; unchecking removes the property entirely. |

Where a visitor arrives is, in order: the camera with this mark; the scene
camera, when it stands inside the model; a view that frames the model. The
report after Save as My World names which one was used, and warns if a marked
camera lies outside the model.

### Portal (mesh objects)

Make any mesh a portal: the object you modelled is what visitors aim at and
activate, where it stands and as big as it is.

| Property | Description |
|----------|-------------|
| **Link** | Where the portal goes: another world's `index.veml`, a `/w/` page, or a relative path. Only `http(s)` addresses and paths are accepted. Clearing it makes the object ordinary scenery again. |
| **Label** | What a visitor sees when they aim at it (optional). |

These write the `veml_link_href` and `veml_link_label` custom properties on
the object, so an object marked by hand works the same. Save as My World
writes each portal as its own asset, carrying its link. A link with any
other scheme (`javascript:`, `file:`) makes no portal: the object stays
scenery and the save warns.

### Primitive Mesh Properties

| Property | Description |
|----------|-------------|
| **Use Custom Color** | Override material color |
| **Color** | RGBA color for the primitive |

### Light Properties

| Property | Description |
|----------|-------------|
| **Use Blender Settings** | Read from Blender light data |
| **Light Color** | Light color (when not using Blender settings) |
| **Intensity** | Light power/energy |
| **Range** | Maximum light distance |
| **Spot Angle** | Cone angle for spotlights |
| **Cast Shadows** | Enable shadow casting |

### Audio Properties

| Property | Description |
|----------|-------------|
| **Audio File** | Path to audio file |
| **Auto Play** | Play automatically on load |
| **Loop** | Loop playback |
| **Volume** | Playback volume (0-1) |

### Character Properties

| Property | Description |
|----------|-------------|
| **Mesh Name** | Character mesh identifier |
| **Mesh Resource** | Path to mesh file |
| **Mesh Offset** | Position offset for mesh (X, Y, Z) |
| **Mesh Rotation** | Rotation offset for mesh (quaternion) |
| **Label Offset** | Position for character label |

### Text Properties

| Property | Description |
|----------|-------------|
| **Text Content** | Display text |
| **Font Size** | Text size |
| **Font** | Font family name |
| **Color** | Text color |
| **Bold/Italic/Underline/Strikethrough** | Text styles |
| **Horizontal Align** | left, center, right |
| **Vertical Align** | top, center, bottom |
| **Text Wrap** | no-wrap, wrap |

### Button Properties

| Property | Description |
|----------|-------------|
| **On Click Event** | Script to execute on click |
| **Button Color** | Button background color |

### Image Properties

| Property | Description |
|----------|-------------|
| **Image File** | Path to image file |

### HTML Properties

| Property | Description |
|----------|-------------|
| **URL** | Web URL to load |
| **On Message** | Script for message handling |

### Terrain Properties

| Property | Description |
|----------|-------------|
| **Terrain Type** | heightmap, voxel, or hybrid |
| **Length/Width/Height** | Terrain dimensions in meters |
| **Heights** | 2D height array (e.g., "0,1,2;3,2,1") |
| **Layer Masks** | Layer blend masks |

### Water Properties

| Property | Description |
|----------|-------------|
| **Shallow/Deep Color** | Water colors by depth |
| **Specular/Scattering Color** | Light interaction colors |
| **Deep Start/End** | Depth transition range |
| **Distortion** | Surface distortion (0-128) |
| **Smoothness** | Surface smoothness (0-1) |
| **Num Waves** | Wave count (1-32) |
| **Wave Amplitude/Steepness/Speed/Length/Scale/Intensity** | Wave parameters |

### Automobile Properties

| Property | Description |
|----------|-------------|
| **Mesh Name** | Vehicle mesh identifier |
| **Mesh Resource** | Path to mesh file |
| **Automobile Type** | Vehicle type (car, truck, etc.) |
| **Mass** | Vehicle mass in kg |
| **Wheels** | Wheel definitions (format: "submesh:radius,submesh:radius") |

### Airplane Properties

| Property | Description |
|----------|-------------|
| **Mesh Name** | Aircraft mesh identifier |
| **Mesh Resource** | Path to mesh file |
| **Mass** | Aircraft mass in kg |

---

## Placement Sockets

Placement sockets define connection points on entities for modular assembly.

### Adding Sockets

1. Select an object
2. In **VEML Entity → Placement Sockets**, click **+** to add a socket
3. Configure socket properties:
   - **Name**: Socket identifier
   - **Position**: Relative position (X, Y, Z)
   - **Rotation**: Relative rotation (quaternion X, Y, Z, W)
   - **Connecting Offset**: Offset when connecting to another socket

### Socket List Controls

- **+** Add new socket
- **-** Remove selected socket
- **▲/▼** Reorder sockets

### Example Output

```xml
<entity xsi:type="vem:mesh" tag="WallSegment">
  <transform>...</transform>
  <mesh-name>Wall</mesh-name>
  <mesh-resource>meshes/wall.glb</mesh-resource>
  <placement-socket>
    <position x="2" y="0" z="0"/>
    <rotation x="0" y="0" z="0" w="1"/>
    <connecting-offset x="0.1" y="0" z="0"/>
  </placement-socket>
  <placement-socket>
    <position x="-2" y="0" z="0"/>
    <rotation x="0" y="1" z="0" w="0"/>
    <connecting-offset x="0.1" y="0" z="0"/>
  </placement-socket>
</entity>
```

---

## Examples

### Basic Scene

```xml
<?xml version="1.0" encoding="UTF-8"?>
<veml xmlns="http://www.fivesqd.com/schemas/veml/4.0">
  <metadata>
    <title>My Scene</title>
  </metadata>
  <environment>
    <background>
      <color>#87ceebff</color>
    </background>
    <entity xsi:type="vem:cubemesh" tag="Floor" id="...">
      <transform xsi:type="vem:scaletransform">
        <position x="0" y="-0.5" z="0"/>
        <rotation x="0" y="0" z="0" w="1"/>
        <scale x="10" y="0.1" z="10"/>
      </transform>
      <color>#808080ff</color>
    </entity>
    <entity xsi:type="vem:light" tag="Sun" id="...">
      <transform xsi:type="vem:scaletransform">
        <position x="0" y="10" z="0"/>
        <rotation x="-0.5" y="0" z="0" w="0.866"/>
        <scale x="1" y="1" z="1"/>
      </transform>
      <light-type>directional</light-type>
      <color>#ffffffff</color>
      <intensity>1.0</intensity>
      <range>100</range>
      <cast-shadows>true</cast-shadows>
    </entity>
  </environment>
</veml>
```

### UI Canvas Example

```xml
<entity xsi:type="vem:canvas" tag="MainMenu">
  <transform xsi:type="vem:scaletransform">
    <position x="0" y="1.5" z="2"/>
    <rotation x="0" y="0" z="0" w="1"/>
    <scale x="1" y="1" z="1"/>
  </transform>
  <entity xsi:type="vem:text" tag="Title" text="Welcome" font-size="48" 
          text-align-horizontal="center" bold="true" color="#ffffffff">
    <transform xsi:type="vem:canvastransform" align-horizontal="center">
      <position-percent x="0.5" y="0.1"/>
      <size-percent x="0.8" y="0.15"/>
    </transform>
  </entity>
  <entity xsi:type="vem:button" tag="StartBtn" on-click-event="StartGame();" 
          color="#4488ffff">
    <transform xsi:type="vem:canvastransform" align-horizontal="center">
      <position-percent x="0.5" y="0.5"/>
      <size-percent x="0.4" y="0.1"/>
    </transform>
  </entity>
</entity>
```

### Custom Mesh with Synchronization

```xml
<entity xsi:type="vem:mesh" tag="InteractiveObject" id="550e8400-e29b-41d4-a716-446655440000">
  <transform xsi:type="vem:scaletransform">
    <position x="5" y="0" z="3"/>
    <rotation x="0" y="0" z="0" w="1"/>
    <scale x="1" y="1" z="1"/>
  </transform>
  <mesh-name>SpecialObject</mesh-name>
  <mesh-resource>meshes/SpecialObject.glb</mesh-resource>
  <synchronizer>position-rotation-sync</synchronizer>
</entity>
```

---

## Troubleshooting

### The add-on does not appear after install

Install `veml-blender-addon.zip` itself through **Get Extensions → Install
from Disk**, not a ZIP of the source repository (GitHub's "Download ZIP"
gives a folder inside a folder, which Blender does not take as an
extension).

### Publishing or signing in is greyed out

Turn on **Preferences → System → Network → Allow Online Access**. Saving a
world to a folder does not need it.

### A material looks different in the world

Materials driven by nodes are baked to textures when you save. Read
`save-report.json` in the world folder: it lists what was baked and anything
that could not be, with the reason. A mesh needs faces and room for a UV
layout to be baked.

### Saving takes a long time

Baking is the slow part: one pass per channel for each node-driven
material. The status bar shows which material is being baked. Press Esc to
cancel; nothing is written.

---

## License

GPL-3.0-or-later.

## Contributing

Contributions welcome! Please submit issues and pull requests to the repository.
