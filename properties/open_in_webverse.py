# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

#
# "Open in WebVerse": the saved .blend, handed to the browser.
#
# WebVerse converts a .blend itself, so Blender's part is to save the file
# and get it to the page. A page cannot read a file on disk, but it can
# fetch one from this machine: this serves the saved file and the images it
# uses from 127.0.0.1, under a path nobody can guess, and opens the browser
# on WebVerse with a link to a listing of them (`?import=<listing>`). The
# browser asks the person once whether the page may reach this computer;
# allowed, it fetches the files and the import runs as if they had been
# dropped on the page. The listing's shape (`{"files": [{"name", "url"}]}`)
# and the parameter are WebVerse's own (apps/webverse/src/import/
# importLink.ts), shared with this add-on and nothing else; they change
# together.
#
# Everything here is bpy-free and tested without Blender: the server, the
# listing, the files chosen, the address built. The operator adds only the
# save, the images Blender knows, and the browser open.

import json
import os
import secrets
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import quote, unquote, urlsplit, urlunsplit

LISTING_NAME = "import.json"

#: What the press tells the person, since the browser's question is unexpected the first time.
BROWSER_ASKS = "The browser may ask whether the page may reach devices on your local network: that is this computer handing it the file. Allow it once."


def validate_open_inputs(viewer_url, blend_path):
    """Why the button is off, or None when WebVerse can open this file."""
    viewer = (viewer_url or "").strip()
    if not viewer:
        return "Set the WebVerse Address in the add-on preferences: where WebVerse runs."
    if not viewer.lower().startswith(("http://", "https://")):
        return "The WebVerse Address must start with http:// or https://."
    if not (blend_path or "").strip():
        return "Save the .blend first: WebVerse opens the saved file."
    return None


def viewer_import_url(viewer_url, listing_url):
    """The app address that imports the listing: `<viewer>/?import=<percent-encoded listing>`.

    A viewer written with a query of its own keeps it, and `import` joins it
    with `&`; a fragment is dropped, since the shell reads a world address
    from the fragment and this press opens no world.
    """
    viewer = (viewer_url or "").strip()
    if not viewer:
        return None
    param = "import=%s" % quote(listing_url, safe="")
    parts = urlsplit(viewer)
    if parts.query:
        return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query + "&" + param, ""))
    return "%s/?%s" % (urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")).rstrip("/"), param)


def share_files(blend_path, image_paths):
    """The files to hand over: the .blend first, then each image file that exists, by its name.

    Names are what the import sees beside the model, so two images with one
    name cannot both go: the first keeps the name and the rest are returned
    as skipped, for the person to hear about. The .blend's own name wins
    over any image called the same.
    """
    files = {}
    skipped = []
    blend_name = os.path.basename(blend_path)
    files[blend_name] = blend_path
    for path in image_paths:
        if not path or not os.path.isfile(path):
            continue
        name = os.path.basename(path)
        if name in files:
            if os.path.abspath(files[name]) != os.path.abspath(path):
                skipped.append(path)
            continue
        files[name] = path
    return files, skipped


def listing_json(names, base_url):
    """The listing WebVerse reads: `{"files": [{"name", "url"}]}`, each address under `base_url`."""
    base = base_url.rstrip("/")
    return json.dumps({"files": [{"name": n, "url": "%s/%s" % (base, quote(n, safe=""))} for n in names]})


class _Share:
    """One press's files, under one token; replaced by the next press."""

    def __init__(self, token, files, listing):
        self.token = token
        self.files = files
        self.listing = listing


class _Handler(BaseHTTPRequestHandler):
    server_version = "veml-share"
    sys_version = ""

    def log_message(self, *args):  # the terminal is Blender's; nothing to say there
        pass

    def _headers(self, status, length, content_type=None):
        self.send_response(status)
        # Any page may ask; the token in the path is what keeps the files to
        # the page that was given it, and the browser's own permission is
        # what lets a public page reach this address at all.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.end_headers()

    def _resolve(self):
        """(kind, payload): ("listing", bytes), ("file", path) or (None, None)."""
        share = getattr(self.server, "share", None)
        if share is None:
            return None, None
        parts = urlsplit(self.path).path.split("/")
        if len(parts) != 3 or parts[0] != "" or parts[1] != share.token:
            return None, None
        name = unquote(parts[2])
        if name == LISTING_NAME:
            return "listing", share.listing
        path = share.files.get(name)
        if path is None or not os.path.isfile(path):
            return None, None
        return "file", path

    def do_OPTIONS(self):
        self._headers(204, 0)

    def _answer(self, send_body):
        kind, payload = self._resolve()
        if kind is None:
            body = b"not found"
            self._headers(404, len(body), "text/plain; charset=utf-8")
            if send_body:
                self.wfile.write(body)
            return
        if kind == "listing":
            self._headers(200, len(payload), "application/json")
            if send_body:
                self.wfile.write(payload)
            return
        size = os.path.getsize(payload)
        self._headers(200, size, "application/octet-stream")
        if send_body:
            with open(payload, "rb") as f:
                shutil.copyfileobj(f, self.wfile)

    def do_HEAD(self):
        self._answer(False)

    def do_GET(self):
        self._answer(True)


class ShareServer:
    """Serves one press's files on 127.0.0.1, on a free port, from a daemon thread."""

    def __init__(self):
        self._server = HTTPServer(("127.0.0.1", 0), _Handler)
        self._server.share = None
        self._thread = threading.Thread(target=self._server.serve_forever, name="veml-share", daemon=True)
        self._thread.start()

    @property
    def port(self):
        return self._server.server_address[1]

    def publish(self, files):
        """Hand over `files` ({name: path}) under a fresh token; returns the listing's address."""
        token = secrets.token_urlsafe(16)
        base = "http://127.0.0.1:%d/%s" % (self.port, token)
        listing = listing_json(list(files.keys()), base).encode("utf-8")
        self._server.share = _Share(token, dict(files), listing)
        return "%s/%s" % (base, LISTING_NAME)

    def close(self):
        self._server.shutdown()
        self._server.server_close()
