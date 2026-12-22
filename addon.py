# Copyright (c) 2019-2026 Five Squared Interactive
# SPDX-License-Identifier: GPL-3.0-or-later

# The name Blender knows this add-on by. Installed as an extension that is
# a dotted name under the repository it came from, which only `__package__`
# of a module at the add-on's root can say; every lookup of the add-on's
# preferences uses this.

PACKAGE = __package__


def preferences(context):
    """This add-on's preferences, or None while it is not enabled."""
    entry = context.preferences.addons.get(PACKAGE)
    return None if entry is None else entry.preferences
