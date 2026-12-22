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
# * Both documents are tokenised with the standard library HTML parser into a plain tree. Markup whose tags,
#   attributes or characters that parser and a browser read differently is refused: by a check of the raw text
#   (_require_plain_markup: broken tags, unusual attribute names, ambiguous character references) and by the
#   tree builder (unbalanced or self-closed tags, end tags on void elements, duplicate attributes, comments,
#   declarations, raw-text elements, foreign content). A browser also moves some correctly closed tags (a list
#   inside a ``<p>``). That is not modelled here: the incoming HTML comes out of the sanitiser, which has
#   already moved them, and the stored HTML must have the same tags to match.
# * Every text node is compared exactly, whatever its kind. The only text that may differ is HTML
#   whitespace between block-level siblings inside a block container (``</p>\n<p>``).
# * The comparison is one-directional: the new document may only ADD what the editor adds, on the
#   exact tags it adds it to, and only where the stored document did not have it already:
#     - ``data-id`` on a block tag that had none;
#     - the editor's default ``class`` tokens for that tag (bound per tag below, with file:line);
#     - the editor's default attribute values (link target/rel, image size/alignment, inline-code
#       spellcheck), which are the values the editor renders anyway when the attribute is absent;
#     - a ``<p>`` around the leading inline content of a list item, table cell, quote or callout;
#     - the structural rewrites captured from the real editor on old-style HTML (see the fixtures in
#       plane/tests/unit/utils/editor_migration_captures.json): ``<b>``/``<i>``/``<del>``/``<strike>`` renamed,
#       a newline in running text shown as ``<br>``, one trailing newline of a code block dropped, the
#       checkbox wrapper of a task item, the ``div`` form of ``<hr>``, one ``<tbody>`` per table, and the
#       default cell, row, list, image and callout attributes.
#   Every attribute the stored document has must survive unchanged; nothing may be removed.
# Anything else, or any doubt, is a real edit and is saved the normal way (a harmless timestamp bump).
# The comparison runs inside the request on user-written HTML, so what it may cost is capped before and
# while it runs: the length of each document, the markup the parser is given (html.parser takes minutes on
# some broken markup), the number of elements and attributes, the depth, and the total work. Over any cap
# the save is a normal, recorded one.

import re
from html import unescape
from html.entities import html5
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


# Old tag -> the tag the editor writes for the same mark.
TAG_ALIASES = {"b": "strong", "i": "em", "del": "s", "strike": "s"}

# Tags whose bare inline content the editor wraps in a paragraph (callout ``div`` too, see _wraps_content).
WRAPPING_TAGS = frozenset({"li", "td", "th", "blockquote"})

CALLOUT_TYPE = "callout-component"

# extensions/callout/utils.ts DEFAULT_CALLOUT_BLOCK_ATTRIBUTES
CALLOUT_DEFAULT_ATTRIBUTES = {
    "data-emoji-unicode": "128161",
    "data-emoji-url": "https://cdn.jsdelivr.net/npm/emoji-datasource-apple/img/apple/64/1f4a1.png",
    "data-logo-in-use": "emoji",
}

# extensions/table/table-cell.ts: a cell with no width gets this width for each column it spans.
DEFAULT_COLUMN_WIDTH = "150"
# Far above any real table; keeps a hostile colspan from building a huge string.
MAX_COLSPAN = 100

# Far above any real description (a list nested 40 deep is about 80 elements deep).
MAX_DEPTH = 100
# A longer description is saved the normal way, unread. A 500x5 table or a 2,000 item list is about 0.4 MB
# once the editor has added its IDs, and images are stored as files, not in the text.
MAX_DESCRIPTION_LENGTH = 1_000_000
# Elements plus attributes in one document. That table is about 20,000 and reading costs a few
# microseconds each, so this bounds the parse where the length alone would not (a quarter of a million
# ``<br>`` fit in it).
MAX_NODES = 60_000
# The whole comparison gives up after this many units. A unit is one node or attribute looked at, or
# CHARACTERS_PER_UNIT characters of text. The first open of that table takes about 100,000.
MAX_WORK = 400_000
CHARACTERS_PER_UNIT = 16

# The only markup the parser is given: every "<" starts a complete start or end tag. Whatever this matches,
# html.parser must read as that same one tag. So it is narrower than html.parser wherever the two could part:
# * Attribute names are ASCII. html.parser ends a name at any Unicode space (a browser does not), and
#   lowercases the Kelvin sign to "k" (a browser does not). The sanitiser's names are all of this form, so a
#   stored attribute with another name could not match anyway.
# * An unquoted value stops at \s, the class html.parser uses, not only at HTML whitespace.
# The quantifiers are possessive, so a match never backtracks.
_COMPLETE_TAG = re.compile(
    r"""<(?:
        /[a-zA-Z][a-zA-Z0-9:_-]*+[ \t\n\r\f]*+
      | [a-zA-Z][a-zA-Z0-9:_-]*+
        (?:[ \t\n\r\f]++[a-zA-Z0-9:._-]++
           (?:[ \t\n\r\f]*+=[ \t\n\r\f]*+(?:"[^"]*+"|'[^']*+'|[^\s"'=<>`]++))?+
        )*+
        [ \t\n\r\f]*+/?+
    )>""",
    re.VERBOSE,
)

# Raw characters a browser changes and html.parser does not: NUL, and a carriage return on its own (a browser
# reads it as a newline). "\r\n" is allowed: in text it only ever matches another "\r\n".
_CHANGED_CHARACTER = re.compile(r"\x00|\r(?!\n)")
_NUMERIC_REFERENCE = re.compile(r"&#(?:[0-9]++|[xX][0-9a-fA-F]++);?+")
_NAMED_REFERENCE = re.compile(r"&([a-zA-Z][a-zA-Z0-9]*+)([;=]?+)")

# The editor's block IDs are uuidv4() strings (packages/editor/src/extensions/unique-id/).
_BLOCK_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

_HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3}){1,2}")
_EDITOR_COLOR_VARIABLE = re.compile(r"var\(--editor-colors-[a-z-]+-(?:background|text)\)")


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
        self._nodes = 0

    def handle_starttag(self, tag, attrs):
        if tag in UNSUPPORTED_TAGS:
            raise UnsupportedHTML(f"unsupported tag <{tag}>")
        self._nodes += 1 + len(attrs)
        if self._nodes > MAX_NODES:
            raise UnsupportedHTML("too much markup")
        names = [name for name, _ in attrs]
        if len(set(names)) != len(names):
            # html.parser keeps the last duplicate, a browser keeps the first.
            raise UnsupportedHTML(f"duplicate attribute on <{tag}>")
        element = _Element(tag, {name: "" if value is None else value for name, value in attrs})
        self._stack[-1].children.append(element)
        if tag not in VOID_TAGS:
            if len(self._stack) > MAX_DEPTH:
                raise UnsupportedHTML("nested too deeply")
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
            # html.parser hands over text in pieces only where it gave up on a tag, so it does not agree with
            # _COMPLETE_TAG here. Joining the pieces would also take time that grows with the square of the length.
            raise UnsupportedHTML("text in pieces")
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


def _require_plain_markup(html: str) -> None:
    """Raise unless html.parser and a browser find the same tags, attributes and characters in ``html``."""
    if _CHANGED_CHARACTER.search(html):
        raise UnsupportedHTML("a character a browser changes")
    for reference in set(_NUMERIC_REFERENCE.findall(html)):
        # html.parser drops control characters written as a reference; a browser keeps them. A carriage return
        # written this way stays one in a browser, unlike a raw one.
        if unescape(reference) in ("", "\r"):
            raise UnsupportedHTML("a reference to a control character")
    position = html.find("<")
    while position >= 0:
        tag = _COMPLETE_TAG.match(html, position)
        if tag is None:
            raise UnsupportedHTML('a "<" that is not a complete tag')
        if html.find("&", position, tag.end()) >= 0:
            _require_plain_references(tag.group())
        position = html.find("<", tag.end())


def _require_plain_references(tag: str) -> None:
    """Raise for ``&copy=1`` or ``&copyx`` in an attribute: html.parser reads "©", a browser reads it as written."""
    for name, end in set(_NAMED_REFERENCE.findall(tag)):
        if name + end not in html5 and unescape("&" + name) != "&" + name:
            raise UnsupportedHTML("an ambiguous character reference")


def parse_description(html) -> _Element:
    """Parse ``html`` into a plain tree. Raises ``UnsupportedHTML`` for markup the check refuses."""
    html = html or ""
    _require_plain_markup(html)
    builder = _StrictTreeBuilder()
    builder.feed(html)
    return builder.finish()


def _is_block(node) -> bool:
    return isinstance(node, _Element) and node.tag in BLOCK_TAGS


def _is_inline(node) -> bool:
    return isinstance(node, str) or node.tag not in BLOCK_TAGS


def _without_layout_whitespace(tag: str, children: list) -> list:
    """``children`` of a ``tag`` without whitespace that sits between blocks in a block container."""
    result = []
    for index, child in enumerate(children):
        if isinstance(child, str) and tag in BLOCK_CONTAINER_TAGS and child.strip(HTML_WHITESPACE) == "":
            prev = children[index - 1] if index > 0 else None
            nxt = children[index + 1] if index + 1 < len(children) else None
            prev_ok = prev is None or _is_block(prev)
            next_ok = nxt is None or _is_block(nxt)
            if prev_ok and next_ok and (_is_block(prev) or _is_block(nxt)):
                continue
        result.append(child)
    return result


class _WorkBudget:
    """One comparison: what it may still cost, and what it has already worked out.

    The helpers below look into an element's children and attributes only through this object, so each look
    is paid for where it happens (tag, one attribute by name and "is it empty" are free). Running out raises,
    which ends the whole comparison.

    Several rewrites are tried one after another at the same element and reach the same nodes again, so the
    answer for a pair of elements is kept: without it the work multiplies with each level of nesting. The
    caches are keyed by the elements themselves (never by ``id()``), which keeps them alive, so an answer
    cannot be handed to a newer element.
    """

    def __init__(self, limit: int):
        self.left = limit
        self.verdicts = {}  # (stored element, new element) -> bool
        self._significant = {}  # element -> its significant children
        self._tight = {}  # element -> bool
        self._shown = {}  # (element, how many of its significant children) -> those with newlines shown

    def spend(self, amount: int) -> None:
        self.left -= amount
        if self.left < 0:
            raise UnsupportedHTML("too much work to compare")

    def read(self, nodes: list) -> list:
        """Pay for one pass over sibling nodes and their text."""
        characters = sum(len(node) for node in nodes if isinstance(node, str))
        self.spend(1 + len(nodes) + characters // CHARACTERS_PER_UNIT)
        return nodes

    def children(self, element: _Element) -> list:
        return self.read(element.children)

    def attrs(self, element: _Element) -> dict:
        characters = len(element.tag) + sum(len(name) + len(value) for name, value in element.attrs.items())
        self.spend(1 + len(element.attrs) + characters // CHARACTERS_PER_UNIT)
        return element.attrs

    def significant(self, element: _Element) -> list:
        """The children that count (see ``_without_layout_whitespace``)."""
        result = self._significant.get(element)
        if result is None:
            result = self._significant[element] = _without_layout_whitespace(element.tag, self.children(element))
        return self.read(result)

    def becomes_tight_list(self, old: _Element) -> bool:
        """A list whose items hold no paragraph of their own is a "tight" list to the editor."""
        if old.tag not in ("ul", "ol") or "data-type" in old.attrs:
            return False
        if old not in self._tight:
            items = [child for child in self.children(old) if isinstance(child, _Element) and child.tag == "li"]
            self._tight[old] = bool(items) and not any(
                isinstance(node, _Element) and node.tag == "p" for item in items for node in self.children(item)
            )
        return self._tight[old]

    def shown_newlines(self, old: _Element, leading: list) -> list:
        """``_show_newlines`` of ``leading``, which is the start of ``old``'s significant children."""
        key = (old, len(leading))
        if key not in self._shown:
            # Each newline becomes an element: pay before making them.
            self.spend(sum(child.count("\n") for child in self.read(leading) if isinstance(child, str)))
            self._shown[key] = _show_newlines(leading)
        return self.read(self._shown[key])


def _class_tokens(element: _Element) -> set:
    # Class tokens are split on HTML whitespace only (DOMTokenList); a no-break space is part of a token.
    value = element.attrs.get("class", "")
    for char in HTML_WHITESPACE[1:]:
        value = value.replace(char, " ")
    return {token for token in value.split(" ") if token}


def _is_task_item(element: _Element) -> bool:
    return element.tag == "li" and element.attrs.get("data-type") == "taskItem"


def _is_callout(element: _Element) -> bool:
    return element.tag == "div" and element.attrs.get("data-block-type") == CALLOUT_TYPE


def _css_color(value):
    """The colour as the browser writes it into ``style``, or None when this check does not know it."""
    if value is None:
        return None
    if _EDITOR_COLOR_VARIABLE.fullmatch(value):
        return value
    if not _HEX_COLOR.fullmatch(value):
        return None
    digits = value[1:] if len(value) == 7 else "".join(char * 2 for char in value[1:])
    red, green, blue = (int(digits[index : index + 2], 16) for index in (0, 2, 4))
    return f"rgb({red}, {green}, {blue})"


def _style_declarations(value: str) -> list:
    """``style`` without its spacing, so "a: b;" and "a:b" (the sanitiser's form) compare equal."""
    return [
        tuple(part.strip(HTML_WHITESPACE) for part in declaration.split(":", 1))
        for declaration in value.split(";")
        if declaration.strip(HTML_WHITESPACE)
    ]


def _table_style(old: _Element) -> list:
    """The ``style`` the editor renders for a stored row or cell (table-row.ts, table-cell.ts)."""
    background = _css_color(old.attrs.get("background"))
    text = _css_color(old.attrs.get("textcolor"))
    declarations = []
    if background:
        declarations.append(("background-color", background))
    # A row only takes its text colour together with a background; a cell takes each on its own.
    if text and (background or old.tag != "tr"):
        declarations.append(("color", text))
    return declarations


def _editor_adds_attribute(old: _Element, new: _Element, name: str, value: str, work: _WorkBudget) -> bool:
    tag = new.tag
    if name == "data-id":
        return tag in DATA_ID_TAGS and _BLOCK_ID.fullmatch(value) is not None
    if name == "data-tight":
        return value == "true" and work.becomes_tight_list(old)
    if name == "data-checked":
        return value == "false" and _is_task_item(new)
    if name == "id":
        # The custom image and the callout repeat their new block id in ``id``.
        return (tag == "image-component" or _is_callout(old)) and value == new.attrs.get("data-id")
    if name in CALLOUT_DEFAULT_ATTRIBUTES:
        return _is_callout(old) and value == CALLOUT_DEFAULT_ATTRIBUTES[name]
    if name == "style" and tag in ("tr", "td", "th"):
        expected = _table_style(old)
        # Only a row is written with an empty style; a cell with no colour has no style at all.
        return (bool(expected) or tag == "tr") and _style_declarations(value) == expected
    if tag in ("td", "th"):
        if name in ("colspan", "rowspan"):
            return value == "1"
        if name == "colwidth":
            span = new.attrs.get("colspan", "1")
            if not (span.isascii() and span.isdigit() and 0 < int(span) <= MAX_COLSPAN):
                return False
            return value == ",".join([DEFAULT_COLUMN_WIDTH] * int(span))
        if name == "background":
            return tag == "th" and value == "none"
    return value in EDITOR_DEFAULT_ATTRIBUTES.get((tag, name), ())


def _same_attrs(old: _Element, new: _Element, work: _WorkBudget) -> bool:
    """``new`` keeps every attribute of ``old`` unchanged and adds only what the editor adds to that tag."""
    old_attrs, new_attrs = work.attrs(old), work.attrs(new)
    for name, value in old_attrs.items():
        if name == "class":
            continue
        if name not in new_attrs:
            return False
        if name == "style":
            if _style_declarations(new_attrs[name]) != _style_declarations(value):
                return False
        elif new_attrs[name] != value:
            return False
    for name, value in new_attrs.items():
        if name != "class" and name not in old_attrs and not _editor_adds_attribute(old, new, name, value, work):
            return False
    old_tokens, new_tokens = _class_tokens(old), _class_tokens(new)
    allowed = EDITOR_CLASS_TOKENS.get((new.tag, new_attrs.get("data-type")), frozenset())
    if work.becomes_tight_list(old):
        allowed = allowed | {"tight"}
    return old_tokens <= new_tokens and (new_tokens - old_tokens) <= allowed


def _same_node(old, new, work: _WorkBudget) -> bool:
    if isinstance(old, str) or isinstance(new, str):
        return isinstance(old, str) and isinstance(new, str) and old == new
    pair = (old, new)
    verdict = work.verdicts.get(pair)
    if verdict is None:
        verdict = work.verdicts[pair] = _same_element(old, new, work)
    return verdict


def _same_element(old: _Element, new: _Element, work: _WorkBudget) -> bool:
    if old.tag == "hr" and new.tag == "div":
        return _same_horizontal_rule(old, new, work)
    if TAG_ALIASES.get(old.tag, old.tag) != new.tag or not _same_attrs(old, new, work):
        return False
    old_children, new_children = work.significant(old), work.significant(new)
    if _same_sequence(old_children, new_children, work):
        return True
    if new.tag in ("pre", "code"):
        # Text in code is exact, apart from the last newline of a code block.
        return new.tag == "pre" and _same_code_block(old_children, new_children, work)
    if _same_with_shown_newlines(old, old_children, new_children, work):
        return True
    if _is_task_item(new) and _same_task_item(old, new, old_children, new_children, work):
        return True
    if new.tag == "table":
        return _same_table(old_children, new_children, work)
    if new.tag == "div" and new.attrs.get("data-type") == "horizontalRule":
        return not old_children and _is_rule_body(new_children)
    return _wraps_content(old) and _same_wrapped_content(old, old_children, new_children, work)


def _same_sequence(old_children: list, new_children: list, work: _WorkBudget) -> bool:
    if len(old_children) != len(new_children):
        return False
    work.read(old_children)
    work.read(new_children)
    # Text is cheap to compare: settle it first, before descending into any element.
    for old, new in zip(old_children, new_children):
        if (isinstance(old, str) or isinstance(new, str)) and old != new:
            return False
    return all(_same_node(old, new, work) for old, new in zip(old_children, new_children))


def _same_with_shown_newlines(old: _Element, leading: list, new_children: list, work: _WorkBudget) -> bool:
    # Without a newline the two readings are identical, and that one was already compared.
    if not any(isinstance(child, str) and "\n" in child for child in work.read(leading)):
        return False
    return _same_sequence(work.shown_newlines(old, leading), new_children, work)


def _show_newlines(children: list) -> list:
    """The editor shows a newline in running text as ``<br>``, and drops one that directly follows a ``<br>``."""
    result = []
    for child in children:
        if not isinstance(child, str):
            result.append(child)
            continue
        if result and isinstance(result[-1], _Element) and result[-1].tag == "br":
            child = child.removeprefix("\n")
        for index, line in enumerate(child.split("\n")):
            if index:
                result.append(_Element("br", {}))
            if line:
                result.append(line)
    return result


def _same_code_block(old_children: list, new_children: list, work: _WorkBudget) -> bool:
    """``<pre><code>x\n</code></pre>`` is written back as ``<pre><code>x</code></pre>``."""
    if len(old_children) != 1 or len(new_children) != 1:
        return False
    old, new = old_children[0], new_children[0]
    if not (isinstance(old, _Element) and isinstance(new, _Element) and old.tag == new.tag == "code"):
        return False
    text = work.children(old)
    if len(text) != 1 or not isinstance(text[0], str) or not text[0].endswith("\n"):
        return False
    return _same_attrs(old, new, work) and work.children(new) == [text[0][:-1]]


def _wraps_content(old: _Element) -> bool:
    return old.tag in WRAPPING_TAGS or _is_callout(old)


def _same_wrapped_content(old: _Element, old_children: list, new_children: list, work: _WorkBudget) -> bool:
    """The editor wraps leading inline content in a paragraph:
    ``<li>a<ul>..</ul></li>`` becomes ``<li><p>a</p><ul>..</ul></li>``."""
    work.read(old_children)
    work.read(new_children)
    run = 0
    while run < len(old_children) and _is_inline(old_children[run]):
        run += 1
    if not new_children:
        return False
    # An empty table cell gets an empty paragraph.
    if run == 0 and (old_children or old.tag not in ("td", "th")):
        return False
    paragraph = new_children[0]
    if not isinstance(paragraph, _Element) or paragraph.tag != "p":
        return False
    if not _same_attrs(_BARE_PARAGRAPH, paragraph, work):
        return False
    content = work.significant(paragraph)
    leading = old_children[:run]
    return (
        _same_sequence(leading, content, work) or _same_with_shown_newlines(old, leading, content, work)
    ) and _same_sequence(old_children[run:], new_children[1:], work)


def _is_bare(node, tag: str) -> bool:
    return isinstance(node, _Element) and node.tag == tag and not node.attrs


def _same_task_item(old: _Element, new: _Element, old_children: list, new_children: list, work: _WorkBudget) -> bool:
    """``<li data-type="taskItem">x</li>`` gets the checkbox ``<label>`` and a ``<div>`` around its content."""
    if len(new_children) != 2 or not (_is_bare(new_children[0], "label") and _is_bare(new_children[1], "div")):
        return False
    label, body = new_children
    parts = work.children(label)
    if len(parts) != 2 or not _is_bare(parts[1], "span") or parts[1].children:
        return False
    checkbox = parts[0]
    if not isinstance(checkbox, _Element) or checkbox.tag != "input":
        return False
    attrs = dict(work.attrs(checkbox))
    # The box must show exactly the state the item stores.
    ticked = attrs.pop("checked", None)
    if (ticked is not None) != (new.attrs.get("data-checked") == "true") or ticked not in (None, "", "checked"):
        return False
    if attrs != {"type": "checkbox"}:
        return False
    content = work.significant(body)
    return _same_sequence(old_children, content, work) or _same_wrapped_content(old, old_children, content, work)


def _table_rows(children: list, work: _WorkBudget):
    rows = []
    for child in work.read(children):
        if not isinstance(child, _Element):
            return None
        if child.tag == "tr":
            rows.append(child)
        elif child.tag in ("thead", "tbody") and not child.attrs:
            section = work.significant(child)
            if not all(isinstance(row, _Element) and row.tag == "tr" for row in section):
                return None
            rows.extend(section)
        else:
            return None
    return rows


def _same_table(old_children: list, new_children: list, work: _WorkBudget) -> bool:
    """The editor keeps every row, in order, inside a single ``<tbody>``."""
    if len(new_children) != 1 or not _is_bare(new_children[0], "tbody"):
        return False
    rows = _table_rows(old_children, work)
    return rows is not None and _same_sequence(rows, work.significant(new_children[0]), work)


def _is_rule_body(children: list) -> bool:
    return len(children) == 1 and _is_bare(children[0], "div") and not children[0].children


def _same_horizontal_rule(old: _Element, new: _Element, work: _WorkBudget) -> bool:
    """``<hr>`` is written back as ``<div data-type="horizontalRule"><div></div></div>``."""
    if old.attrs or new.attrs.get("data-type") != "horizontalRule":
        return False
    return _same_attrs(_BARE_RULE, new, work) and _is_rule_body(work.significant(new))


# What the editor's additions are measured against where the stored document has no element of its own.
_BARE_PARAGRAPH = _Element("p", {})
_BARE_RULE = _Element("div", {"data-type": "horizontalRule"})


def _same_description(old_html, new_html) -> bool:
    try:
        # Checked on the raw text, so a huge description costs nothing.
        if max(len(old_html or ""), len(new_html or "")) > MAX_DESCRIPTION_LENGTH:
            return False
        old_root, new_root = parse_description(old_html), parse_description(new_html)
        work = _WorkBudget(MAX_WORK)
        old_children, new_children = work.significant(old_root), work.significant(new_root)
        # An empty description (None, "" or only whitespace) never matches: the first content is a real edit.
        if not old_children or not new_children:
            return False
        return _same_sequence(old_children, new_children, work)
    except Exception:  # UnsupportedHTML (including a cap reached), or a parser error: fail closed
        return False


def _is_truthy_flag(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip(HTML_WHITESPACE).lower() == "true")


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
