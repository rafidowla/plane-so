# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# FORK: PSR-143 — recognise the editor's silent block-ID migration save.
#
# The first time someone opens a work item whose description was written through the API (for example by
# the MCP connector), the editor adds block IDs to the content and saves it back with ``skip_activity``
# (packages/editor/src/extensions/unique-id/utils.ts:15-41 fills only blocks whose id is still null and
# tags the transaction ``uniqueIdOnlyChange``). That save changes nothing a reader can see, so it must not
# move the item up the "Last updated" ordering.
#
# The check is fail-closed by construction:
#
# * Both documents are tokenised with the standard library HTML parser into a plain tree. Anything whose
#   meaning could differ between that parser and a browser (unbalanced or self-closed tags, end tags on
#   void elements, duplicate attributes, comments, declarations, raw-text elements, foreign content) is
#   refused, so the rest of the code only sees documents both parsers read the same way.
# * Every text node is compared exactly, whatever its kind. The only text that may differ is HTML
#   whitespace between block-level siblings inside a block container (``</p>\n<p>``).
# * The comparison is one-directional: the new document may only ADD what the editor adds, on the
#   exact tags it adds it to, and only where the stored document did not have it already:
#     - ``data-id`` on a block tag that had none;
#     - the editor's default ``class`` tokens for that tag (bound per tag below, with file:line);
#     - the editor's default attribute values (link target/rel, image size/alignment, inline-code
#       spellcheck), which are the values the editor renders anyway when the attribute is absent;
#     - a ``<p>`` around the leading inline content of a ``<li>``.
#   Every attribute the stored document has must survive unchanged; nothing may be removed.
# Anything else, or any doubt, is a real edit and is saved the normal way (a harmless timestamp bump).

from html.parser import HTMLParser

from plane.utils.html_processor import strip_tags

# Only ``description_html`` is accepted: the editor sends nothing else with the flag. ``description_json``
# and ``description_binary`` are not checked by the comparison, so they must not ride along.
MIGRATION_ALLOWED_KEYS = frozenset({"description_html"})

# Elements with no end tag (HTML spec "void elements").
VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)

# Elements a browser tokenises differently from html.parser (raw text, RCDATA, plaintext, foreign
# content, inert templates, document-level tags). The editor never produces them: refuse.
UNSUPPORTED_TAGS = frozenset(
    {
        "script",
        "style",
        "textarea",
        "title",
        "xmp",
        "iframe",
        "noembed",
        "noframes",
        "noscript",
        "plaintext",
        "template",
        "svg",
        "math",
        "html",
        "head",
        "body",
        "frameset",
        "frame",
    }
)

# Block-level tags: whitespace next to these, inside a block container, has no visible effect.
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

# Tags whose children are blocks, not inline content. ``p``, headings and ``pre`` are deliberately absent:
# whitespace inside them is content.
BLOCK_CONTAINER_TAGS = frozenset(
    {"#root", "div", "ul", "ol", "li", "blockquote", "table", "thead", "tbody", "tfoot", "tr", "td", "th"}
)

# HTML whitespace (spec "ASCII whitespace"). Not str.isspace(): a no-break space is visible content.
HTML_WHITESPACE = " \t\n\r\f"

# Tags the editor puts ``data-id`` on (BLOCK_NODE_TYPES, packages/editor/src/constants/extension.ts:54-77,
# as rendered: paragraph, heading, blockquote, code block, horizontal rule / callout ``div``, lists, list
# and task items, table, image, custom image, work item embed).
DATA_ID_TAGS = frozenset(
    {
        "p",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
        "div",
        "ul",
        "ol",
        "li",
        "table",
        "img",
        "image-component",
        "issue-embed-component",
    }
)

_LIST_SPACING = "space-y-(--list-spacing-y)"
_HEADING_TOKENS = frozenset({"editor-heading-block"})

# Default class tokens, keyed by (tag, data-type). Each entry cites where the editor sets it.
EDITOR_CLASS_TOKENS = {
    # starter-kit.ts:36-39 paragraph
    ("p", None): frozenset({"editor-paragraph-block"}),
    # starter-kit.ts:41-44 heading
    **{(f"h{level}", None): _HEADING_TOKENS for level in range(1, 7)},
    # starter-kit.ts:17-21 bullet list
    ("ul", None): frozenset({"list-disc", "pl-7", _LIST_SPACING}),
    # starter-kit.ts:22-26 ordered list
    ("ol", None): frozenset({"list-decimal", "pl-7", _LIST_SPACING}),
    # starter-kit.ts:27-31 list item
    ("li", None): frozenset({"not-prose", "space-y-2"}),
    # extensions.ts:95-99 task list (rendered with data-type="taskList")
    ("ul", "taskList"): frozenset({"not-prose", "pl-2", "space-y-2"}),
    # extensions.ts:100-104 task item (rendered with data-type="taskItem")
    ("li", "taskItem"): frozenset({"relative"}),
    # horizontal-rule.ts:31-36 and 48-56 (rendered as div data-type="horizontalRule")
    ("div", "horizontalRule"): frozenset({"py-4", "border-strong-1"}),
    # custom-link/extension.tsx:150-157 link
    ("a", None): frozenset(
        {
            "text-accent-secondary",
            "underline",
            "underline-offset-[3px]",
            "hover:text-accent-primary",
            "transition-colors",
            "cursor-pointer",
        }
    ),
    # code-inline/index.tsx:40-47 inline code
    ("code", None): frozenset(
        {
            "rounded-sm",
            "bg-layer-3",
            "px-[6px]",
            "py-[1.5px]",
            "font-code",
            "font-medium",
            "text-(--extended-color-orange-600)",
            "border-[0.5px]",
            "border-subtle",
        }
    ),
}

# Attributes the editor renders with its default value when the stored HTML has none. The value is what
# the editor uses for a missing attribute anyway, so adding it changes nothing a reader sees.
EDITOR_DEFAULT_ATTRIBUTES = {
    # custom-link/extension.tsx:150-154 target/rel defaults; "noopener noreferrer" is what the API's HTML
    # sanitiser (nh3 link_rel default, plane/utils/content_validator.py) sets on every link.
    ("a", "target"): frozenset({"_blank"}),
    ("a", "rel"): frozenset({"noopener noreferrer nofollow", "noopener noreferrer"}),
    # custom-image/utils.ts:14-22 DEFAULT_CUSTOM_IMAGE_ATTRIBUTES
    ("image-component", "width"): frozenset({"35%"}),
    ("image-component", "height"): frozenset({"auto"}),
    ("image-component", "alignment"): frozenset({"left"}),
    ("image-component", "status"): frozenset({"pending"}),
    # image/extension-config.tsx:17-31
    ("img", "width"): frozenset({"35%"}),
    ("img", "alignment"): frozenset({"left"}),
    # code-inline/index.tsx:42-46
    ("code", "spellcheck"): frozenset({"false"}),
}


class UnsupportedHTML(Exception):
    """The document uses markup the check does not reason about: take the normal save path."""


class _Element:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag, attrs):
        self.tag = tag
        self.attrs = attrs
        self.children = []


class _StrictTreeBuilder(HTMLParser):
    """Builds a plain tree, refusing anything a browser could read differently."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Element("#root", {})
        self._stack = [self.root]

    def handle_starttag(self, tag, attrs):
        if tag in UNSUPPORTED_TAGS:
            raise UnsupportedHTML(f"unsupported tag <{tag}>")
        names = [name for name, _ in attrs]
        if len(set(names)) != len(names):
            # html.parser keeps the last duplicate, a browser keeps the first.
            raise UnsupportedHTML(f"duplicate attribute on <{tag}>")
        element = _Element(tag, {name: "" if value is None else value for name, value in attrs})
        self._stack[-1].children.append(element)
        if tag not in VOID_TAGS:
            self._stack.append(element)

    def handle_startendtag(self, tag, attrs):
        if tag not in VOID_TAGS:
            # A browser ignores "/>" on a normal element and leaves it open.
            raise UnsupportedHTML(f"self-closed <{tag}/>")
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in VOID_TAGS or len(self._stack) == 1 or self._stack[-1].tag != tag:
            raise UnsupportedHTML(f"unbalanced </{tag}>")
        self._stack.pop()

    def handle_data(self, data):
        children = self._stack[-1].children
        if children and isinstance(children[-1], str):
            children[-1] += data
        else:
            children.append(data)

    def handle_comment(self, data):
        raise UnsupportedHTML("comment")

    def handle_decl(self, decl):
        raise UnsupportedHTML("declaration")

    def handle_pi(self, data):
        raise UnsupportedHTML("processing instruction")

    def unknown_decl(self, data):
        raise UnsupportedHTML("marked section")

    def finish(self):
        self.close()
        if len(self._stack) != 1:
            raise UnsupportedHTML(f"unclosed <{self._stack[-1].tag}>")
        return self.root


def parse_description(html) -> _Element:
    """Parse ``html`` into a plain tree. Raises ``UnsupportedHTML`` for markup the check refuses."""
    builder = _StrictTreeBuilder()
    builder.feed(html or "")
    return builder.finish()


def _is_block(node) -> bool:
    return isinstance(node, _Element) and node.tag in BLOCK_TAGS


def _is_inline(node) -> bool:
    return isinstance(node, str) or node.tag not in BLOCK_TAGS


def _significant(parent: _Element) -> list:
    """The children of ``parent`` without whitespace that sits between blocks in a block container."""
    children = parent.children
    result = []
    for index, child in enumerate(children):
        if isinstance(child, str) and parent.tag in BLOCK_CONTAINER_TAGS and child.strip(HTML_WHITESPACE) == "":
            prev = children[index - 1] if index > 0 else None
            nxt = children[index + 1] if index + 1 < len(children) else None
            prev_ok = prev is None or _is_block(prev)
            next_ok = nxt is None or _is_block(nxt)
            if prev_ok and next_ok and (_is_block(prev) or _is_block(nxt)):
                continue
        result.append(child)
    return result


def _class_tokens(element: _Element) -> set:
    # Class tokens are split on HTML whitespace only (DOMTokenList); a no-break space is part of a token.
    value = element.attrs.get("class", "")
    for char in HTML_WHITESPACE[1:]:
        value = value.replace(char, " ")
    return {token for token in value.split(" ") if token}


def _editor_adds_attribute(element: _Element, name: str, value: str) -> bool:
    if name == "data-id":
        return element.tag in DATA_ID_TAGS and value != ""
    return value in EDITOR_DEFAULT_ATTRIBUTES.get((element.tag, name), ())


def _same_attrs(old: _Element, new: _Element) -> bool:
    """``new`` keeps every attribute of ``old`` unchanged and adds only what the editor adds to that tag."""
    for name, value in old.attrs.items():
        if name != "class" and new.attrs.get(name) != value:
            return False
    for name, value in new.attrs.items():
        if name != "class" and name not in old.attrs and not _editor_adds_attribute(new, name, value):
            return False
    old_tokens, new_tokens = _class_tokens(old), _class_tokens(new)
    allowed = EDITOR_CLASS_TOKENS.get((new.tag, new.attrs.get("data-type")), frozenset())
    return old_tokens <= new_tokens and (new_tokens - old_tokens) <= allowed


def _same_node(old, new) -> bool:
    if isinstance(old, str) or isinstance(new, str):
        return isinstance(old, str) and isinstance(new, str) and old == new
    if old.tag != new.tag or not _same_attrs(old, new):
        return False
    old_children, new_children = _significant(old), _significant(new)
    if _same_sequence(old_children, new_children):
        return True
    return old.tag == "li" and _same_wrapped_list_item(old_children, new_children)


def _same_sequence(old_children: list, new_children: list) -> bool:
    return len(old_children) == len(new_children) and all(map(_same_node, old_children, new_children))


def _same_wrapped_list_item(old_children: list, new_children: list) -> bool:
    """The editor wraps the leading inline content of a list item in a paragraph:
    ``<li>a<ul>..</ul></li>`` becomes ``<li><p>a</p><ul>..</ul></li>``."""
    run = 0
    while run < len(old_children) and _is_inline(old_children[run]):
        run += 1
    if run == 0 or not new_children:
        return False
    paragraph = new_children[0]
    if not isinstance(paragraph, _Element) or paragraph.tag != "p":
        return False
    if not _same_attrs(_Element("p", {}), paragraph):
        return False
    return _same_sequence(old_children[:run], _significant(paragraph)) and _same_sequence(
        old_children[run:], new_children[1:]
    )


def _same_description(old_html, new_html) -> bool:
    try:
        old_root, new_root = parse_description(old_html), parse_description(new_html)
        old_children, new_children = _significant(old_root), _significant(new_root)
        # An empty description (None, "" or only whitespace) never matches: the first content is a real edit.
        if not old_children or not new_children:
            return False
        return _same_sequence(old_children, new_children)
    except Exception:  # UnsupportedHTML, or anything unexpected (deep nesting, parser error): fail closed
        return False


def _is_truthy_flag(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def is_description_migration_save(skip_activity, data, validated_data, issue) -> bool:
    """True only for a description block-ID migration save.

    All of these must hold, otherwise the save is a normal edit and bumps ``updated_at``:

    * the ``skip_activity`` flag is explicitly true;
    * the body carries ``description_html`` and nothing else (apart from the flag);
    * the new (validated) HTML differs from the stored HTML only by what the editor adds on first open
      (see the module comment), so a real edit cannot ride on the flag to hide its timestamp.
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
