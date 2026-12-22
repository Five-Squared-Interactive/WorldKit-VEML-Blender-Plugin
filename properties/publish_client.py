# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# Upload a world folder to a publish address, with the standard library.
#
# The address is configuration: no host is named here, and a person's own
# server is addressed exactly as any other. The conversation is ordinary
# HTTP, a bearer token on every call:
#
#   POST <address>/v1/publish/begin        every file, with its hash and size
#   PUT  <address>/v1/publish/<id>/file    only the files the reply asked for
#   POST <address>/v1/publish/<id>/commit
#   POST <address>/v1/worlds/<id>/access   who may view, when a list was given
#
# Every refusal becomes a sentence a person can act on. Nothing here imports
# `bpy`, and every request goes through `net.request`, which refuses while
# Blender's online access is off.

import hashlib
import json
import os
from urllib.parse import quote

from . import net

WORLD_DOCUMENT = "index.veml"

#: Sizes past which a folder is refused unread: beyond them it is almost
#: certainly not a world, and the reference service refuses it anyway.
MAX_FILES = 10_000
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024


class PublishError(Exception):
    """A publish that could not finish, with the sentence a person reads."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _human(count):
    value = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return "%d B" % count if unit == "B" else "%.1f %s" % (value, unit)
        value /= 1024
    return "%d B" % count


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def describe_files(world_dir, relative_paths):
    """Each file as the service needs it declared: path, hash, size, and where it is on disk.

    `relative_paths` are the files of this world and nothing else, with
    forward slashes: the folder may hold other things, which never travel.
    """
    if WORLD_DOCUMENT not in relative_paths:
        raise PublishError("There is no %s among the files, so this is not a world." % WORLD_DOCUMENT)
    if len(relative_paths) > MAX_FILES:
        raise PublishError("%d files is more than a world can have (at most %d). Nothing was sent." % (len(relative_paths), MAX_FILES))
    files = []
    total = 0
    for relative in relative_paths:
        absolute = os.path.join(world_dir, *relative.split("/"))
        if not os.path.isfile(absolute):
            raise PublishError("%s is missing from the world folder. Nothing was sent." % relative)
        size = os.path.getsize(absolute)
        if size > MAX_FILE_BYTES:
            raise PublishError(
                "%s is %s, larger than any one file of a world can be (%s). Nothing was sent."
                % (relative, _human(size), _human(MAX_FILE_BYTES))
            )
        total += size
        files.append({"path": relative, "absolute": absolute, "bytes": size})
    if total > MAX_TOTAL_BYTES:
        raise PublishError(
            "The world is %s in all, more than a world can be (%s). Nothing was sent." % (_human(total), _human(MAX_TOTAL_BYTES))
        )
    for entry in files:
        entry["sha256"] = _sha256(entry["absolute"])
    return files


def viewer_ids(viewers):
    """An email becomes `email:<address>`; anything with a `#` is an issuer-qualified id, passed as given."""
    return [v if "#" in v else "email:" + v.strip().lower() for v in viewers]


def _detail(body):
    try:
        return body.decode("utf-8", "replace").strip()[:300]
    except Exception:
        return ""


def _begin_refused(status, detail, world_id):
    tail = ": " + detail if detail else ""
    if status == 401:
        return PublishError("The publish token was rejected. Sign in again, or check the token in the add-on preferences.", status)
    if status == 403:
        return PublishError("The world %s belongs to someone else at this address, so it cannot be replaced from here." % (world_id or ""), status)
    if status == 404:
        return PublishError(
            "The world %s is not at this address. Press the X beside World ID to publish a new one." % (world_id or ""), status
        )
    if status == 409:
        return PublishError("The address cannot publish over this world as it stands%s. Nothing there has changed." % tail, status)
    if status == 413:
        return PublishError("The address refused this world as too large.", status)
    if status == 503:
        return PublishError("The address could not check the sign-in just now, so nothing was published. Try again shortly.", status)
    return PublishError("The address refused to start the publish (HTTP %d)%s" % (status, tail), status)


def publish(endpoint, token, files, world_id="", visibility="", viewers=(), request=None):
    """Publish `files` (from describe_files) and return what the address answered.

    Returns {"url", "world_id", "visibility", "sent_files", "sent_bytes",
    "skipped_files"}. `request` is `net.request` unless a check stands in.
    Raises PublishError with a sentence, or net.Offline when online access
    is off, before anything is sent, whoever carries the requests.
    """
    net.require_online()
    send = net.request if request is None else request
    if not token:
        raise PublishError("No publish token. Sign in, or add a token in the add-on preferences.")
    base = endpoint.strip().rstrip("/")
    auth = {"Authorization": "Bearer " + token}

    def call(method, url, **kwargs):
        try:
            return send(method, url, **kwargs)
        except net.Unreachable as err:
            raise PublishError("Could not reach the publish address %s (%s). Is it right, and is it running?" % (base, err)) from err

    declared = {"files": [{"path": f["path"], "sha256": f["sha256"], "bytes": f["bytes"]} for f in files]}
    if world_id:
        declared["worldId"] = world_id
    if visibility in ("public", "restricted"):
        declared["visibility"] = visibility
    status, body = call(
        "POST",
        base + "/v1/publish/begin",
        headers=dict(auth, **{"Content-Type": "application/json"}),
        body=json.dumps(declared).encode("utf-8"),
    )
    if not 200 <= status < 300:
        raise _begin_refused(status, _detail(body), world_id)
    try:
        begun = json.loads(body.decode("utf-8"))
        publish_id = begun["publishId"]
        wanted = set(begun.get("need") or [])
    except (ValueError, KeyError, TypeError) as err:
        raise PublishError("The address answered, but not as a publish service does. Is the Publish To address right?") from err

    sent_files = 0
    sent_bytes = 0
    for entry in files:
        if entry["path"] not in wanted:
            continue
        status, body = call(
            "PUT",
            "%s/v1/publish/%s/file?path=%s" % (base, quote(publish_id, safe=""), quote(entry["path"], safe="")),
            headers=dict(auth),
            body_path=entry["absolute"],
            timeout=600,
        )
        if status != 204:
            detail = _detail(body)
            raise PublishError("The address refused %s (HTTP %d)%s" % (entry["path"], status, ": " + detail if detail else ""), status)
        sent_files += 1
        sent_bytes += entry["bytes"]

    status, body = call("POST", "%s/v1/publish/%s/commit" % (base, quote(publish_id, safe="")), headers=dict(auth))
    if not 200 <= status < 300:
        detail = _detail(body)
        raise PublishError(
            "The world was uploaded but the address would not publish it (HTTP %d)%s. Nothing there has changed."
            % (status, ": " + detail if detail else ""),
            status,
        )
    try:
        done = json.loads(body.decode("utf-8"))
        result = {
            "url": str(done["url"]),
            "world_id": str(done["worldId"]),
            "visibility": "restricted" if done.get("visibility") == "restricted" else "public",
            "sent_files": sent_files,
            "sent_bytes": sent_bytes,
            "skipped_files": len(files) - sent_files,
        }
    except (ValueError, KeyError, TypeError) as err:
        raise PublishError("The world was uploaded, but the address did not say where it is.") from err

    if viewers:
        status, body = call(
            "POST",
            "%s/v1/worlds/%s/access" % (base, quote(result["world_id"], safe="")),
            headers=dict(auth, **{"Content-Type": "application/json"}),
            body=json.dumps({"viewers": {"add": viewer_ids(viewers)}}).encode("utf-8"),
        )
        if not 200 <= status < 300:
            detail = _detail(body)
            raise PublishError(
                "The world is published, but the address would not allow the viewers (HTTP %d)%s." % (status, ": " + detail if detail else ""),
                status,
            )
    return result
