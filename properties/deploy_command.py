# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# "Save as My World" and "Open in Browser": the rules that need no Blender.
#
# Where a world folder goes, when a publish may start, which token it
# uses, what the press reports, and the address a world opens at. No `bpy`
# here, so every rule is checked on plain Python.

import base64
import json
import os
import re
import time
from urllib.parse import quote, urlsplit, urlunsplit

#: A viewer to open worlds in, for someone running a local shell. Empty by
#: default: a published world opens at its OWN address, which the
#: service that serves it answers with the shell, so the add-on points a
#: first press at nobody's server and no shared link names a viewer.
DEFAULT_VIEWER_URL = ""

#: An environment variable that supplies the publish token instead of the preferences.
PUBLISH_TOKEN_VAR = "VEML_PUBLISH_TOKEN"

#: Where a token came from, as the panel says it. These are shown to a
#: person, not compared by machines, so they read like English.
TOKEN_FROM_ENV = PUBLISH_TOKEN_VAR + " in the environment"
TOKEN_FROM_PREFS = "the add-on preferences"

def validate_view_inputs(viewer_url, world_url):
    """Return an error string, or None when the world can actually be opened.

    Two independent causes, two sentences — the panel shows whichever
    applies, and the operator's poll() rejects on it too (the
    validate_deploy_inputs precedent).

    The `http`/`https` requirement is not fussiness. The viewer FETCHES the
    world document, so a `file://` path, a bare Windows path or a relative
    one all produce a tab onto a blank screen with nothing in the console
    worth reading. Refusing here, with a sentence naming what is needed,
    beats opening a browser that cannot succeed.
    """
    # No viewer is not a fault: the world's own address opens it.
    world = (world_url or "").strip()
    if not world:
        return "No world address yet — publish the world, or paste the address it is served at."
    if not (world.startswith("http://") or world.startswith("https://")):
        return "The world address must be an http:// or https:// URL — the viewer fetches it over the network."
    return None


def viewer_world_url(viewer_url, world_url):
    """The address that opens `world_url` in the viewer at `viewer_url`.

    `<viewer>/#world-url=<percent-encoded world address>`.

    The encoding is the whole job, and it is why this is a function rather
    than a format string in the operator. A world address contains `:` and
    `/` and may contain `?` or `#`; concatenated raw into a fragment it
    silently TRUNCATES at the first `?`, and the viewer then fetches a
    shortened address — an empty world with no error anywhere. `safe=""`
    encodes every reserved character, including the ones that look harmless.

    Returns None when the inputs are unusable, so a caller cannot build a
    doomed address by skipping the validation.

    With no viewer configured the address is the world's own: the
    document's folder, without the file name, the query or a trailing
    slash - `https://worlds.example/w/abc/index.veml` opens at
    `https://worlds.example/w/abc`. The service serving the world answers
    that with the shell; a configured viewer still wins.
    """
    if validate_view_inputs(viewer_url, world_url) is not None:
        return None
    if not (viewer_url or "").strip():
        return world_own_address(world_url)
    # One slash, however the viewer was typed — a bare origin, a trailing
    # slash, or a path the viewer is served under, which is kept.
    base = viewer_url.strip().rstrip("/")
    return f"{base}/#world-url={quote(world_url.strip(), safe='')}"


def world_own_address(world_url):
    """The folder a world document lives in, as an address: no file, no query, no trailing slash."""
    parts = urlsplit(world_url.strip())
    path = parts.path.rstrip("/")
    last = path.rsplit("/", 1)[-1]
    if "." in last:  # a document name: index.veml, or whatever the world's is
        path = path[: -len(last)].rstrip("/")
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def default_world_dir(blend_path):
    """Where a world is written when no folder was chosen: beside the .blend, named for it.

    An unsaved file returns "" rather than a relative path: a path relative
    to wherever Blender was launched from can point a save at a folder
    like C:/Program Files.
    """
    if not blend_path:
        return ""
    stem = os.path.splitext(os.path.basename(blend_path))[0]
    if not stem:
        return ""
    return os.path.join(os.path.dirname(blend_path), f"{stem}-world")


def effective_world_dir(deploy_dir, blend_path):
    """The directory the world will actually end up in.

    A directory the user typed always wins. The default is a fallback, never
    an override - someone who chose where their world goes keeps it there.
    """
    if deploy_dir:
        return deploy_dir
    return default_world_dir(blend_path)


def should_open_after_publish(enabled, viewer_url, world_url):
    """Whether the press should end in the world rather than with a link.

    A status bar holding an address someone then selects and pastes is an
    extra step between pressing the button and being in the world. So a
    successful publish opens the viewer, unless:

      - the person unticked it, or
      - nothing was published (a local deploy has no address), or
      - `validate_view_inputs` refuses - no viewer configured, or a world
        address the viewer could not fetch. A browser onto a blank screen is
        worse than no browser, and the Open in Browser button already
        declines for exactly these reasons. Auto-open does not get to route
        around a rule the manual press obeys.
    """
    if not enabled:
        return False
    return validate_view_inputs(viewer_url, world_url) is None


def deploy_message(world_dir, entry_line, url):
    """The one sentence the press leaves behind.

    A status bar shows one report, so this carries the address when there
    is one, the folder when there is not, and where a visitor arrives
    either way. `entry_line` reads "entry point: ...", or is None.
    """
    message = f"Published: {url}" if url else f"Saved to {world_dir}"
    if entry_line:
        message += f" ({entry_line})"
    return message


def final_report(world_dir, entry_line, url, warnings):
    """(kind, text) for the LAST report of a press - the one the status bar shows.

    Blender's status bar shows one report, the latest. A warning reported
    before a success line is covered by it, so a world that publishes with
    a problem ends on a WARNING carrying both the address and what to fix,
    and says how many more are in the Info log.
    """
    message = deploy_message(world_dir, entry_line, url)
    if not warnings:
        return "INFO", message
    first = warnings[0]
    text = f"{message} — but {first[:1].lower()}{first[1:]}"
    if len(warnings) > 1:
        more = len(warnings) - 1
        text += f" ({more} more in the Info log)"
    return "WARNING", text


def validate_deploy_inputs(blend_path, deploy_dir):
    """Return an error string, or None when a world can be saved.

    An empty folder field is fine: the world goes beside the .blend. With
    neither a saved file nor a folder there is nowhere to write.
    """
    if not blend_path and not (deploy_dir or "").strip():
        return "Save the .blend file, or choose a World Folder, before using Save as My World."
    return None


def validate_publish_inputs(publish_endpoint, publish_token, now=None):
    """Return an error string, or None when publishing can proceed.

    Publishing is OPTIONAL: no address is not an error, it just means the
    world is written locally and goes no further. Every other refusal
    happens here, before anything is written or sent, and each cause
    reads differently so the panel can say which one it is.

    now is injected so the expiry refusal is testable; it defaults to the
    real clock, which is what the panel and the operator both pass.
    """
    if not publish_endpoint:
        return None
    endpoint = publish_endpoint.strip()
    if not endpoint.lower().startswith(("http://", "https://")):
        return (
            "The publish address must start with http:// or https:// — "
            "a world is published to a web address, not a local path."
        )
    if not publish_token:
        return (
            "No publish token. Add one in the add-on preferences, or set "
            f"{PUBLISH_TOKEN_VAR} in the environment, before publishing."
        )
    # A 24-hour credential that ran out. Say so here rather than fifteen
    # seconds into an upload, and only when the token actually claims an
    # expiry - an opaque token is never refused for one it never made.
    expires = token_expiry(publish_token)
    if expires is not None and expires <= (time.time() if now is None else now):
        return (
            "The publish token has expired. Sign in again, or paste a current one "
            "into the add-on preferences."
        )
    return None


def resolve_publish_token(env_token, pref_token):
    """Which token publishes, where it came from, and whether that is a trap.

    Returns (token, source, conflict).

    The environment variable WINS: someone who keeps credentials out of config files
    should not also have to remember to blank a preference field, and a
    scripted or CI-driven Blender depends on it.

    But the rule plus a "Sign in" button is a lie waiting to happen. The
    button writes the preference; the stale variable still publishes. So
    when both are set and they DIFFER, conflict is True and the interface
    says so. Both set and identical is not a conflict - that is just having
    signed in twice.
    """
    env_token = (env_token or "").strip()
    pref_token = (pref_token or "").strip()
    if env_token:
        return (env_token, TOKEN_FROM_ENV, bool(pref_token) and pref_token != env_token)
    if pref_token:
        return (pref_token, TOKEN_FROM_PREFS, False)
    return ("", "", False)


def token_needs_sign_in(publish_token, now=None):
    """True when there is no token, or the token says it has expired.

    The panel offers Sign In on exactly these; an opaque token that claims
    no expiry is never refused for one it never made.
    """
    if not (publish_token or "").strip():
        return True
    expires = token_expiry(publish_token)
    return expires is not None and expires <= (time.time() if now is None else now)


def token_expiry(publish_token):
    """When this token expires, in seconds since the epoch, or None.

    Reads the exp claim out of a JWT payload WITHOUT verifying the
    signature. That is a presentation decision, not a security one - the
    publish service verifies, and nothing here is trusted by anything.

    A token that is not a JWT simply does not say, and None means exactly
    that: unknown. The add-on must work against an issuer that mints opaque
    tokens, or none at all, so a guess here would be worse than silence.
    Every malformed input returns None rather than raising: the panel calls
    this on every redraw.
    """
    if not publish_token:
        return None
    parts = publish_token.split(".")
    if len(parts) != 3:
        return None
    payload = parts[1]
    try:
        padded = payload + "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(claims, dict):
        return None
    exp = claims.get("exp")
    # True is an int in Python, and a token claiming "exp": true is not
    # claiming a time. Numbers only, and real ones.
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return None
    return exp


def _plain_duration(seconds):
    """A rough duration a person reads at a glance, never a countdown."""
    seconds = int(abs(seconds))
    if seconds >= 7200:
        return str(seconds // 3600) + " hours"
    if seconds >= 3600:
        return "1 hour"
    if seconds >= 120:
        return str(seconds // 60) + " minutes"
    return "under a minute"


def describe_publish_token(publish_token, source, now=None):
    """The one line the panel shows about the credential it would use.

    Names the source always, and the time left only when the token actually
    says. Empty string when there is no token - the panel has a separate,
    louder line for that.
    """
    if not publish_token:
        return ""
    expires = token_expiry(publish_token)
    if expires is None:
        return "Publishing as the token from " + source + "."
    remaining = expires - (time.time() if now is None else now)
    if remaining <= 0:
        return "The token from " + source + " expired " + _plain_duration(remaining) + " ago."
    return (
        "Publishing as the token from " + source
        + ", good for another " + _plain_duration(remaining) + "."
    )


def parse_viewers(text):
    """The panel's free-text viewers field as a list: commas, spaces and
    newlines separate entries, blanks drop, order kept."""
    out = []
    for raw in re.split(r"[,\s]+", text or ""):
        entry = raw.strip()
        if entry:
            out.append(entry)
    return out
