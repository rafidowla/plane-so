# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# FORK: PSR-143 — recognise the editor's silent block-ID migration save.
#
# The first time someone opens a work item whose description was written through the API (for example by
# the MCP connector), the editor adds block IDs to the content and saves it back with ``skip_activity``.
# That save changes no text, so it must not move the item up the "Last updated" ordering.

from django.utils.html import strip_tags

# Description fields the migration save may carry. Anything else in the body means it is a real edit.
MIGRATION_ALLOWED_KEYS = frozenset({"description_html", "description_json", "description_binary"})


def _is_truthy_flag(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def is_description_migration_save(skip_activity, data, validated_data, issue) -> bool:
    """True only for a description block-ID migration save.

    All of these must hold, otherwise the save is a normal edit and bumps ``updated_at``:

    * the ``skip_activity`` flag is explicitly true;
    * the body carries ``description_html`` and nothing but description fields;
    * the visible text is unchanged (only tags and attributes differ), so a real edit
      cannot ride on the flag to hide its timestamp.
    """
    if not _is_truthy_flag(skip_activity):
        return False
    if not hasattr(data, "keys"):
        return False
    keys = set(data.keys())
    if "description_html" not in keys or not keys <= MIGRATION_ALLOWED_KEYS:
        return False
    new_html = validated_data.get("description_html")
    if not new_html:
        return False
    return strip_tags(new_html) == (issue.description_stripped or "")


def migration_description_fields(validated_data) -> dict:
    """The model fields to write for a migration save (a queryset ``update`` skips ``auto_now``)."""
    fields = {key: validated_data[key] for key in MIGRATION_ALLOWED_KEYS if key in validated_data}
    fields["description_stripped"] = strip_tags(fields["description_html"])
    return fields
