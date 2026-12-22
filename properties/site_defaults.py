# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

#
#
# Addresses a BUILD supplies, not addresses this source knows.
#
# The goal is that someone installs the add-on and presses a button without
# typing a server address. The obstacle is the perimeter rule: nothing in
# this tree may name a Five Squared service, and CI greps every TRACKED file
# under `packages/blender-ingest` for it.
#
# Both hold at once if the address arrives at package time. `tools/
# build-addon-zip.mjs --publish <url> --viewer <url>` writes `site.py` into
# the zip; it is never committed, so the grep sees nothing, and the shipped
# add-on comes pointed somewhere real. A build with no flags produces no
# `site.py` and every field is empty, which is the open-source default and
# exactly what a self-hoster wants.
#
# The same goes for words. The button that fills in Publish To says what it
# does in the name of the service a build points at, and that name is the
# build's to give (`--publish-label`, `--publish-description`); without one
# the button has plain words that name nobody.
#
# So this file is the seam, and it names nothing.

try:  # pragma: no cover - present only in a packaged build
    from . import site as _site
except ImportError:  # running from a source checkout
    _site = None


def _value(name):
    raw = getattr(_site, name, "") if _site is not None else ""
    return raw.strip() if isinstance(raw, str) else ""


def default_publish_endpoint():
    """The publish service a packaged build points at, or ""."""
    return _value("PUBLISH_ENDPOINT")


#: What the button that fills in Publish To is called when a build gives it no name.
PUBLISH_BUTTON_LABEL = "Use This Build's Publish Address"
#: What that button's tooltip says when a build gives it no line of its own.
PUBLISH_BUTTON_DESCRIPTION = (
    "Put the publish address this build came with into Publish To. "
    "Publishing there uploads the world and needs a sign-in"
)
#: The most a build's label and its line may hold; longer is cut.
_LABEL_MAX = 48
_DESCRIPTION_MAX = 200
#: How wide a line of the description is drawn in the side panel.
_PANEL_LINE = 48


def _one_line(text, most):
    return " ".join(text.split())[:most].rstrip()


def publish_button_label():
    """What the button that fills in Publish To is called: the build's name for it, or a plain one."""
    return _one_line(_value("PUBLISH_LABEL"), _LABEL_MAX) or PUBLISH_BUTTON_LABEL


def publish_button_description():
    """The one line that says what using the build's publish address means: the build's, or a plain one."""
    return _one_line(_value("PUBLISH_DESCRIPTION"), _DESCRIPTION_MAX) or PUBLISH_BUTTON_DESCRIPTION


def publish_button_lines():
    """The build's own line, broken into lines a side panel shows whole; none when the build gave no line."""
    words = _one_line(_value("PUBLISH_DESCRIPTION"), _DESCRIPTION_MAX).split()
    lines = []
    for word in words:
        if lines and len(lines[-1]) + 1 + len(word) <= _PANEL_LINE:
            lines[-1] += " " + word
        else:
            lines.append(word[:_PANEL_LINE])
    return lines


def default_viewer_url():
    """The viewer a packaged build opens worlds in, or ""."""
    return _value("VIEWER_URL")


def default_import_viewer_url():
    """The page a packaged build's Open in WebVerse opens the saved file in, or ""."""
    return _value("IMPORT_VIEWER_URL")


def default_authorize_url():
    """The identity provider's OAuth authorize address a packaged build signs in at, or ""."""
    return _value("AUTHORIZE_URL")


def default_oauth_token_url():
    """The identity provider's OAuth token address a packaged build redeems codes at, or ""."""
    return _value("OAUTH_TOKEN_URL")


def default_oauth_client_id():
    """The client id the identity provider gave a packaged build, or ""."""
    return _value("OAUTH_CLIENT_ID")


def default_loopback_ports():
    """The loopback ports a packaged build's client is registered with, comma-separated, or ""."""
    return _value("LOOPBACK_PORTS")


def default_sync_address():
    """The rendezvous a packaged build makes worlds meet at, or ""."""
    return _value("SYNC_ADDRESS")
