# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# FORK: PSR-143 — recognise the editor's silent block-ID migration save.
#
# The first time someone opens a work item whose description was written through the API (for example by
# the MCP connector), the editor adds block IDs to the content and saves it back with ``skip_activity``.
# That save changes nothing a reader can see, so it must not move the item up the "Last updated" ordering.
#
# What the editor adds (packages/editor, unique-id extension and the extension configs):
#   * ``data-id="<uuid>"`` on every block node (paragraph, heading, list, list item, table, ...);
#   * its default styling ``class`` tokens (``editor-paragraph-block`` and so on);
#   * ``target`` / ``rel`` / link ``class`` on ``<a>``;
#   * a ``<p>`` inside a bare ``<li>``.
# The check below parses both documents and compares a canonical form that ignores exactly those, plus
# whitespace between blocks and entity spelling. Any other difference (a link ``href``, an image ``src``,
# a mention target, a new or removed element, any text change) is a real edit and is saved the normal way.

from bs4 import BeautifulSoup, NavigableString, Tag

from plane.utils.html_processor import strip_tags

# Only ``description_html`` is accepted: the editor sends nothing else with the flag. ``description_json``
# and ``description_binary`` are not checked by the comparison, so they must not ride along.
MIGRATION_ALLOWED_KEYS = frozenset({"description_html"})

# The block-ID attribute the editor adds (UniqueID extension, attributeName "id" rendered as ``data-id``).
BLOCK_ID_ATTRIBUTES = frozenset({"data-id"})

# Class tokens the editor adds by itself (starter-kit.ts, core-without-props.ts, extensions.ts,
# horizontal-rule.ts, custom-link/extension.tsx).
EDITOR_DEFAULT_CLASS_TOKENS = frozenset(
    {
        "editor-paragraph-block",
        "editor-heading-block",
        "list-disc",
        "list-decimal",
        "pl-7",
        "pl-2",
        "space-y-(--list-spacing-y)",
        "space-y-2",
        "not-prose",
        "flex",
        "relative",
        "py-4",
        "border-strong-1",
        "text-accent-secondary",
        "underline",
        "underline-offset-[3px]",
        "hover:text-accent-primary",
        "transition-colors",
        "cursor-pointer",
    }
)

# Attributes the editor adds to links. The link target (``href``) is still compared.
EDITOR_LINK_ATTRIBUTES = frozenset({"target", "rel"})

BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "blockquote",
        "pre",
        "hr",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "image-component",
        "issue-embed-component",
    }
)


def _is_truthy_flag(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _canonical_attrs(tag: Tag) -> tuple:
    attrs = []
    for name, value in tag.attrs.items():
        name = name.lower()
        if name in BLOCK_ID_ATTRIBUTES:
            continue
        if tag.name == "a" and name in EDITOR_LINK_ATTRIBUTES:
            continue
        if isinstance(value, (list, tuple)):
            value = " ".join(value)
        if name == "class":
            tokens = sorted(set(str(value).split()) - EDITOR_DEFAULT_CLASS_TOKENS)
            if not tokens:
                continue
            value = " ".join(tokens)
        attrs.append((name, str(value)))
    return tuple(sorted(attrs))


def _is_block(node) -> bool:
    return isinstance(node, Tag) and node.name in BLOCK_TAGS


def _is_layout_whitespace(node: NavigableString) -> bool:
    """A whitespace-only text node next to a block boundary (``</p>\\n<p>``) has no visible effect."""
    if str(node).strip() != "":
        return False
    prev, nxt = node.previous_sibling, node.next_sibling
    return prev is None or nxt is None or _is_block(prev) or _is_block(nxt)


def _canonical_children(parent) -> list:
    children = []
    for child in parent.children:
        if isinstance(child, Tag):
            children.append(_canonical_tag(child))
        elif isinstance(child, NavigableString):
            if type(child) is not NavigableString:  # comments, doctype and similar carry no content
                continue
            if _is_layout_whitespace(child):
                continue
            children.append(("#text", str(child)))
    return children


def _canonical_tag(tag: Tag) -> tuple:
    children = _canonical_children(tag)
    # The editor wraps the text of a bare list item in a paragraph: ``<li>a</li>`` becomes ``<li><p>a</p></li>``.
    if tag.name == "li" and len(children) == 1 and children[0][0] == "p" and not children[0][1]:
        children = children[0][2]
    return (tag.name, _canonical_attrs(tag), children)


def canonical_html(html) -> list:
    """The comparable form of an HTML fragment: parsed tags, attributes and decoded text."""
    soup = BeautifulSoup(html or "", "html.parser")
    return _canonical_children(soup)


def _same_description(old_html, new_html) -> bool:
    old, new = canonical_html(old_html), canonical_html(new_html)
    # An empty description (None, "" or no content) never matches: the first content is a real edit.
    return bool(old) and bool(new) and old == new


def is_description_migration_save(skip_activity, data, validated_data, issue) -> bool:
    """True only for a description block-ID migration save.

    All of these must hold, otherwise the save is a normal edit and bumps ``updated_at``:

    * the ``skip_activity`` flag is explicitly true;
    * the body carries ``description_html`` and nothing else (apart from the flag);
    * the new (validated) HTML equals the stored HTML once the editor's block IDs and default
      styling are set aside, so a real edit cannot ride on the flag to hide its timestamp.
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
    return _same_description(issue.description_html, new_html)


def migration_description_fields(validated_data) -> dict:
    """The model fields to write for a migration save (a queryset ``update`` skips ``auto_now``)."""
    html = validated_data["description_html"]
    return {"description_html": html, "description_stripped": strip_tags(html)}
