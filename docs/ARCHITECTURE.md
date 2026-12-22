# How the add-on is laid out

The add-on is a Blender extension written in Python only. It reads a Blender
scene and writes a world folder (a VEML 4.0 document plus glTF models made
by Blender's own exporter), reads a VEML document back, and can upload a
world folder to a publish address. It fetches no code, and the only program
it starts is Blender itself.

## Three rules worth knowing before you change anything

**1. Modules that decide rules are kept free of `bpy`.**
`properties/deploy_command.py`, `properties/world_document.py`,
`properties/world_assembly.py`, `properties/publish_client.py`,
`properties/sign_in_flow.py`,
`properties/net.py`, `properties/entry_point.py` and
`exporters/veml40_writer.py` import no Blender API at all. Those rules are
exercised by plain Python with no Blender installed. If you reach for `bpy`
inside one of them, you have moved a rule out of reach of its test: pass the
value in instead.

**2. Every connection goes through `properties/net.py`.** `net.request` is
the only place that opens a connection, and it refuses unless Blender's
Allow Online Access preference is on (`bpy.app.online_access`, which
`register()` tells it how to read). Until the add-on registers, and after it
unregisters, the answer is "offline". Do not import `urllib.request`,
`http.client` or `socket` anywhere else.

**3. Drawing never connects, and nothing is sent without a press.** Panels
read what is stored and nothing more. A stored sign-in is renewed inside the
publish a person pressed, not from a timer, a thread or a redraw.

## The tree

```
blender_manifest.toml  id, version, licence, permissions: the one place the version is written
addon.py               the add-on's own name (`__package__`), and its preferences
__init__.py            registration, and the menu entries
operators/             everything a press does
panels/                what you see: VEML in Scene and Object properties
properties/            the stored fields, and the bpy-free rules above
exporters/             scene -> world folder; scene -> a single VEML document
importers/             a VEML document back into Blender
utils/                 transforms and colour
```

The add-on never writes into its own directory, which may be read-only. It
keeps nothing on disk besides Blender's own preferences; a world goes to the
folder the person chose.

A built package may also carry `properties/site.py`: addresses the build was
given (a publish address, a sign-in provider, a WebVerse page). It is
generated at build time and never part of the source. `site_defaults.py`
reads it, and every value is empty without it.

## Operators, and which one is the button

| Module | What it is |
|---|---|
| `save_as_my_world.py` | **the button.** Writes the world folder; with a publish address, uploads it |
| `fill_publish_address.py` | puts the build's publish address into Publish To, which starts empty |
| `publish_as_new_world.py` | forget the published world, so the next publish makes a new one |
| `open_my_world.py` | open the world's address in the web browser |
| `open_in_webverse.py` | hand the saved file to a WebVerse page in the web browser |
| `sign_in.py` | the sign-in press; the flow itself is `properties/sign_in_flow.py` |
| `export_veml.py` / `import_veml.py` | File > Export / Import, document only |
| `socket_operators.py` | placement sockets on an object |

## Writing a world

A save never changes the scene. `exporters/world_exporter.py` saves a copy
of it to a temporary folder (`save_as_mainfile(copy=True)`, on the main
thread) and starts `bpy.app.binary_path` again, in the background with
factory settings, on `exporters/blend_export.py` and that copy. That script
does everything that rewrites a scene: converting to meshes, baking node
materials, the sky, the sound, stripping custom properties, the glTF export.
It writes a model, a report and files beside them into the temporary folder.

`exporters/blend_export.py` is the script the command-line world builder
runs, kept identical to it but for the licence line; a test compares the
two. Change it there first.

`properties/world_assembly.py` then makes the world folder from that output,
without `bpy`: each file named by its content, the sound nodes and the
baked-light names written into the model's JSON, the report with every
folder name removed. `properties/world_document.py` decides where a visitor
arrives and what the World settings declare, and writes the document's text.

Pressed in the interface the operator is modal: a window timer asks the job
whether the second Blender has exited and shows its latest progress line in
the status bar, events pass through to Blender, and Esc terminates the
process and removes the temporary folder. Called from a script, `execute`
waits. No thread is involved: the other Blender is a process, and its output
is files read after it exits.

`exporters/veml_exporter.py` is the older File > Export path: it collects
entities and hands every byte of XML to `exporters/veml40_writer.py`.

Keep that split when adding anything. Collect with `bpy`, decide and
serialise without it.

## Publishing

`properties/publish_client.py` uploads a world folder with the standard
library: every file is declared with its hash, only the files the address
asks for are sent, and a commit makes the world live. The address is the
panel's Publish To field; no host is named in this source, and a person's
own server is addressed exactly as any other.

## Sign-in, in one paragraph

The add-on is an OAuth 2.1 public client that names no identity service and
hardcodes no host: the authorize and token addresses, the client id and the
loopback ports are preferences, empty in a source build. A press mints a PKCE
verifier and a state, listens on `127.0.0.1:<port>/callback` (the first free
listed port, or any free one when none are listed), and opens the authorize
address in a browser, where the person signs in by any method the provider
offers. A timer picks up the single-use code that comes back with the same
state and redeems it outbound for a token. A code crosses the loopback, never
a token: a code is worthless without the verifier, which never leaves the
add-on. Ports are listed because many providers match redirect URIs exactly.

## Threads and processes

One process: the second Blender described above, started by a press and gone
when the save ends or is cancelled.

Two threads, both listeners on `127.0.0.1` and both started by a press: the sign-in
callback (closed when the code arrives or after five minutes) and the file
server behind Optimize in WebVerse (closed when the add-on is disabled).
Neither touches Blender's data; what they receive is picked up on the main
thread by a timer or by the next press.

## Adding a property the panel draws

Add it to the relevant group in `properties/`, then draw it in the panel. The
installed-package check asserts that every `prop(veml, "…")` a panel draws
exists on the installed property group, so a panel that draws a field nobody
defined fails before a person ever sees the error.
