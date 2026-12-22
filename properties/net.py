# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# Every connection this add-on makes leaves through `request`, and `request`
# refuses unless Blender's Allow Online Access preference is on.
#
# The module has no `bpy` import so its rule is checked on plain Python. The
# add-on tells it how to read the preference when it registers; until then,
# and after it unregisters, the answer is "offline" and nothing connects.

import http.client
import os
from urllib.parse import urlsplit

OFFLINE_MESSAGE = (
    "Online access is off in Blender, so nothing was sent. To publish or sign in, "
    "turn on Allow Online Access (Preferences > System > Network)."
)


class Offline(Exception):
    """A connection was asked for while online access is off."""

    def __init__(self):
        super().__init__(OFFLINE_MESSAGE)


class Unreachable(Exception):
    """The other end could not be reached at all."""


_online_check = None


def set_online_check(check):
    """How to read Blender's preference: a callable returning a bool, or None for "offline"."""
    global _online_check
    _online_check = check


def online():
    """Whether a connection may be made now. Any doubt is "no"."""
    if _online_check is None:
        return False
    try:
        return bool(_online_check())
    except Exception:
        return False


def require_online():
    if not online():
        raise Offline()


def request(method, url, headers=None, body=None, body_path=None, timeout=60):
    """One HTTP request: returns (status, body bytes).

    `body` is bytes; `body_path` names a file streamed from disk instead, so
    a large model is never held in memory. Raises Offline before anything is
    resolved or connected when online access is off, and Unreachable when the
    address could not be reached.
    """
    require_online()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Unreachable("not an http:// or https:// address: %s" % url)
    connection_type = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    send_headers = dict(headers or {})
    connection = None
    try:
        connection = connection_type(parts.hostname, parts.port, timeout=timeout)
        if body_path is not None:
            send_headers["Content-Length"] = str(os.path.getsize(body_path))
            with open(body_path, "rb") as handle:
                connection.request(method, path, body=handle, headers=send_headers)
                response = connection.getresponse()
                return response.status, response.read()
        connection.request(method, path, body=body, headers=send_headers)
        response = connection.getresponse()
        return response.status, response.read()
    except (OSError, http.client.HTTPException) as err:
        raise Unreachable(str(err) or err.__class__.__name__) from err
    finally:
        if connection is not None:
            connection.close()
