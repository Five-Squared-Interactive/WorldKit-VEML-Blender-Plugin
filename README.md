# VEML Import/Export

A Blender add-on that writes the open scene as a world: a folder holding a
VEML 4.0 document and glTF models, which any web host can serve and a
browser can walk into. It also reads a `.veml` file back into Blender.

Saving a world needs no account and no internet connection. The add-on is
Python only and downloads nothing. The one program it starts is Blender
itself, a second time, to do the export on a copy of your scene.

![Blender](https://img.shields.io/badge/Blender-4.5%2B-orange)
![License](https://img.shields.io/badge/License-GPL--3.0--or--later-blue)

## What it does, all of it

- **Save as My World** writes the scene to a folder on your computer:
  `index.veml`, the scene as one `.glb` with its node materials baked to
  textures, its sky, sound and baked light beside it, and the files the
  world settings name. No account, no connection.
- **File > Import / Export > VEML (.veml)** reads and writes a single VEML
  document, entity by entity.
- **Optional: publish.** If you type a publish address into **Publish To**,
  the same button also uploads the world's files to that address. This
  happens only when you press the button, only with an address filled in,
  and only while Blender's **Allow Online Access** preference is on. The
  address can be your own server or any service that speaks the same small
  HTTP protocol. **Publish To is empty in every new scene.**
- **Optional: sign in.** A publish address asks for a token. You can paste
  one into the preferences, or press **Sign In**, which opens your web
  browser at the identity provider set in the preferences.
- **Optional: Optimize in WebVerse (Opens Browser).** Opens your web browser
  on a WebVerse page and lets that page read the saved `.blend` from this
  computer, where it converts and optimizes the scene. See below for what the
  browser asks.

## What needs an account, and what does not

| | Account | Internet |
|---|---|---|
| Save as My World to a folder | no | no |
| Import and export `.veml` | no | no |
| Serve the folder from your own web host | no | yours |
| Publish to your own publish server | whatever your server asks | yes |
| Publish to a hosted publish service | that service's account | yes |
| Optimize in WebVerse | no | yes (it is a web page) |

A build of this add-on may come with the addresses of a publish service and
its sign-in already in the preferences. Even then **Publish To** starts
empty: a button under it fills it in if you want it, and sends nothing. It
is called **Use This Build's Publish Address** unless the build names it. Publishing sends the files of the world folder (the document,
the models, the sky picture, avatars and scripts the settings name) and your
token to the address in **Publish To**, and nothing else.

## Blender's Allow Online Access

The add-on connects to nothing unless **Preferences > System > Network >
Allow Online Access** is on. With it off:

- Save as My World still writes the folder.
- A press with a publish address set stops before anything is written or
  sent and says which setting to change.
- Sign In and Optimize in WebVerse are greyed out, with the same reason.

No request is ever made while a panel is drawn: a stored sign-in is renewed
only as part of a publish you pressed.

## Install

1. Download `veml-blender-addon.zip`.
2. In Blender: **Edit > Preferences > Get Extensions**, the arrow at the top
   right, **Install from Disk**, and pick the zip. (Dragging the zip onto the
   Blender window does the same.)

That is all. There is nothing else to install.

If you used version 2 of this add-on (listed under Add-ons as `veml_exporter`),
remove it first: this version installs as an extension under a new id, and
the two would both register the same buttons. Its preferences do not carry
over; sign in again if you publish.

## Save a world

1. Open your scene. Save the `.blend`, or choose a **World Folder**.
2. **Properties editor > Scene tab > VEML World > Save as My World** (the
   VEML World box is closed until you click it).
3. The report names the folder and where a visitor arrives, for example
   `Saved to C:\worlds\lobby-world (entry point: the camera marked as entry point (Arrival))`.

Put the folder on any web host and share the address of its `index.veml`.

What is exported is what the viewport shows and a render would include.
Objects hidden in the viewport or disabled for rendering stay out.

### What a save does

The add-on saves a copy of your scene to a temporary folder and starts
Blender a second time, in the background, on that copy. Your scene and your
`.blend` are never changed. On the copy, Blender:

- turns curves, text and objects with modifiers into plain meshes;
- **bakes materials driven by nodes** (noise, gradients, mixes) to image
  textures, 1024 pixels square, so they look in the world as they do in
  Blender. Materials that already use plain image textures are left alone;
- writes glass as glass, and marks upright sheets of it as window panes;
- gives a mesh with no material Blender's default grey surface;
- applies the scene's unit, so a scene modelled in centimetres or feet comes
  out in metres;
- carries **baked light**: an image named `lightmap...` held in an unwired
  Image Texture node, laid on the mesh's second UV layout;
- carries the **sky**: the World's picture, converted to PNG whatever its
  format (HDR, EXR, packed), or a node-drawn sky rendered to one, or the
  World's colour. Untick **Ignore Viewport Sky** to carry the Material
  Preview environment instead, which then lights the world as it lights your
  viewport;
- converts each **Speaker**'s sound to MP3, to play in the world where the
  speaker stands;
- replaces a missing texture with a placeholder and tells you which;
- removes every custom property that is not one of the world's own marks, so
  notes left on objects never leave with the world;
- writes the model with Blender's glTF exporter.

The add-on then names each file by its content, writes `index.veml`, and
leaves `save-report.json` in the folder: what was baked, converted, left out
and why. The report is for you and is not uploaded when you publish.

**While it works** Blender stays usable. The status bar says where the work
is ("Baking material 3 of 12"), and **Esc** cancels it with nothing written.
A scene with many node materials can take minutes.

## What this version does not do

Version 2 finished a world with a separate program written in JavaScript,
which needed Node.js. That program is gone from the add-on. What only it did:

- **Mesh clean-up**: merging duplicate vertices and meshes and dropping
  unused data. The model is written as Blender's exporter writes it.
- **Mesh compression** (Draco, meshopt), **levels of detail**, and **paged
  geometry** for very large models. Version 2's button did not turn these on
  either.
- **KTX2 textures**, which version 2 also refused.
- **A check against the VEML schema** when saving. (The documents the add-on
  writes are checked against the schema by the add-on's own tests.)
- **A second repair pass** over the finished model's materials.

Textures are not resized, and meshes are not simplified. Version 2 did
neither.

For compression, levels of detail and paging, press **Optimize in WebVerse
(Opens Browser)**, which runs the full conversion in a browser tab on your
own computer.

## Optimize in WebVerse (Opens Browser)

The button saves the `.blend`, starts a small file server on this computer
(`127.0.0.1`, a random port, under an address that cannot be guessed) that
serves the saved file and the image files it uses, and opens your web
browser on the WebVerse page set in the preferences (**WebVerse Address**).
That page fetches the files from your computer and converts them in the
browser tab.

**Your browser will ask whether the page may reach devices on your local
network.** That question is this hand-over: the page is on the internet, and
it is asking to read from the file server on your own machine. Allow it once
for the import to run. Nothing is uploaded by this button; the files go from
Blender to the browser tab on the same computer. The page has its own
Publish button, which is a separate, explicit step.

The button is off while Allow Online Access is off, and while **WebVerse
Address** is empty.

## Tested on

- **Windows 11, Blender 4.5 LTS**: every automated check, including
  installing the built package into a clean profile, saving a world with
  baked materials, sky, sound and baked light, and publishing to a stand-in
  server on the same machine.
- **Linux**: the checks that need no Blender (the document, the publish
  client, the online-access gate, the package rules).

Not tested by us: macOS, Blender on Linux, and Blender versions newer than
4.5 for this version. Nothing in the add-on is specific to a platform, and
reports are welcome.

## Documentation

- **[User Guide](docs/USER_GUIDE.md)**: every panel and option
- **[Architecture](docs/ARCHITECTURE.md)**: how the add-on is laid out
- **[VEML](docs/VEML.md)**: the format this writes, and where it is specified

## Project structure

```
blender_manifest.toml   what the add-on is: id, version, licence, permissions
addon.py                the add-on's own name, and its preferences
operators/              the buttons: save, sign in, open in browser, import, export
panels/                 the VEML panels in the scene and object properties
properties/             scene and object properties, and every rule that needs no Blender
exporters/              scene to world folder (and the script the second Blender runs), scene to a single VEML document
importers/              reading a VEML document back into Blender
utils/                  transforms and colour
```

## Requirements

Blender 4.5 or later. Nothing else.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).

**Bundled components: none.** Everything in the package is this add-on's own
Python, copyright Five Squared Interactive, under the licence above. It
carries no third-party module, no wheel, no binary and no asset file. The
model is written by the glTF exporter that ships with Blender, and the only
program the add-on starts is the Blender it is running in.

## Contributing

Contributions welcome. [ARCHITECTURE.md](docs/ARCHITECTURE.md) describes how
the add-on is laid out. The format itself is specified separately: see
[the VEML 4.0 spec](docs/VEML.md).
