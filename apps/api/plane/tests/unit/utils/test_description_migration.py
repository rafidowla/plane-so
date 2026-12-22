# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""PSR-143: the migration check accepts only what the editor adds on first open, and fails closed."""

import time
import uuid
from types import SimpleNamespace

import pytest

from plane.utils.description_migration import is_description_migration_save


def is_migration(old_html, new_html, **extra):
    data = {"description_html": new_html, **extra}
    return is_description_migration_save("true", data, dict(data), SimpleNamespace(description_html=old_html))


EDITOR_LIST = (
    '<h2 class="editor-heading-block" data-id="00000000-0000-4000-8000-000000000061">Plan</h2>'
    '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000062">First</p>'
    '<ul class="list-disc pl-7 space-y-(--list-spacing-y)" data-id="00000000-0000-4000-8000-000000000064">'
    '<li class="not-prose space-y-2" data-id="00000000-0000-4000-8000-000000000065">'
    '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000066">one</p></li>'
    "</ul>"
)


@pytest.mark.unit
class TestRealMigrationsPass:
    @pytest.mark.parametrize(
        "old, new",
        [
            ("<h2>Plan</h2>\n<p>First</p>\n<ul>\n  <li>one</li>\n</ul>\n", EDITOR_LIST),
            (
                "<p>Tom &amp; Jerry&nbsp;&lt;3</p>",
                '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000078">Tom &amp; '
                "Jerry&#160;&lt;3</p>",
            ),
            (
                '<p>See <a href="https://example.com/a" rel="noopener noreferrer">doc</a></p>',
                '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000078">See <a '
                'target="_blank" rel="noopener noreferrer" '
                'class="text-accent-secondary underline" href="https://example.com/a">doc</a></p>',
            ),
            (
                "<ol><li>one<ul><li>two</li></ul></li></ol>",
                '<ol class="list-decimal pl-7 space-y-(--list-spacing-y)" '
                'data-id="00000000-0000-4000-8000-000000000001">'
                '<li data-id="00000000-0000-4000-8000-000000000002">'
                '<p data-id="00000000-0000-4000-8000-000000000003">one</p>'
                '<ul data-id="00000000-0000-4000-8000-000000000004">'
                '<li data-id="00000000-0000-4000-8000-000000000005">'
                '<p data-id="00000000-0000-4000-8000-000000000006">two</p></li></ul></li></ol>',
            ),
            (
                '<p>Hi <mention-component entity_identifier="u1" entity_name="user_mention"></mention-component></p>',
                '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000078">Hi '
                '<mention-component entity_identifier="u1" entity_name="user_mention"></mention-component></p>',
            ),
            (
                '<image-component src="asset-1"></image-component>',
                '<image-component src="asset-1" width="35%" height="auto" alignment="left" status="pending" '
                'data-id="00000000-0000-4000-8000-000000000078"></image-component>',
            ),
            (
                '<p>x</p><img src="https://example.com/a.png">',
                '<p>x</p><img src="https://example.com/a.png" width="35%" alignment="left" '
                'data-id="00000000-0000-4000-8000-000000000069">',
            ),
            (
                "<p>Use <code>make</code></p>",
                '<p>Use <code class="rounded-sm bg-layer-3" spellcheck="false">make</code></p>',
            ),
            # Partial migration: blocks that already had an ID keep it, new blocks get one.
            (
                '<p data-id="00000000-0000-4000-8000-000000000061">kept</p><p>new</p>',
                '<p data-id="00000000-0000-4000-8000-000000000061">kept</p>'
                '<p data-id="00000000-0000-4000-8000-000000000062">new</p>',
            ),
        ],
    )
    def test_editor_migration_is_silent(self, old, new):
        assert is_migration(old, new) is True


@pytest.mark.unit
class TestRealEditsTakeTheNormalPath:
    @pytest.mark.parametrize(
        "old, new",
        [
            # Round 3 re-check finding 1: ruby text (<rt>/<rp>) is content.
            ("<p><ruby>漢<rt>kan</rt></ruby></p>", "<p><ruby>漢<rt>evil</rt></ruby></p>"),
            (
                "<p><ruby>漢<rp>(</rp><rt>kan</rt><rp>)</rp></ruby></p>",
                "<p><ruby>漢<rp>[</rp><rt>kan</rt><rp>)</rp></ruby></p>",
            ),
            # Finding 2: whitespace inside an inline element is content.
            ("<p>a<b> </b>b</p>", "<p>a<b></b>b</p>"),
            ("<p>a<b></b>b</p>", "<p>a<b> </b>b</p>"),
            # Finding 3: class tokens are accepted only on the tag the editor adds them to.
            ("<p>Click</p>", '<p class="text-accent-secondary underline cursor-pointer">Click</p>'),
            ("<ul><li>a</li></ul>", '<ul class="list-decimal"><li>a</li></ul>'),
            ("<p>x</p>", '<p class="editor-heading-block">x</p>'),
            # Finding 4: duplicate attributes (browsers keep the first, html.parser the last).
            (
                '<p><a href="https://a.example">x</a></p>',
                '<p><a href="https://a.example" href="https://b.example">x</a></p>',
            ),
            (
                '<p><a href="https://b.example" href="https://a.example">x</a></p>',
                '<p><a href="https://a.example">x</a></p>',
            ),
            # Sweep: a no-break space between blocks is a visible line.
            ("<p>a</p><p>b</p>", "<p>a</p>\xa0<p>b</p>"),
            ("<p>a</p><p>b</p>", "<p>a</p>&nbsp;<p>b</p>"),
            # Sweep: what the editor adds is one-way; existing values may not change or disappear.
            (
                '<p data-id="00000000-0000-4000-8000-000000000061">x</p>',
                '<p data-id="00000000-0000-4000-8000-000000000062">x</p>',
            ),
            ('<p class="editor-paragraph-block">x</p>', "<p>x</p>"),
            ('<p><a href="h" target="_self">x</a></p>', '<p><a href="h" target="_blank">x</a></p>'),
            ('<p><a href="h">x</a></p>', '<p><a href="h" target="_top">x</a></p>'),
            ('<image-component src="a"></image-component>', '<image-component src="a" width="100%"></image-component>'),
            ('<p><span data-id="00000000-0000-4000-8000-000000000078">a</span></p>', "<p><span>a</span></p>"),
            ("<p><span>a</span></p>", '<p><span data-id="00000000-0000-4000-8000-000000000078">a</span></p>'),
            # Sweep: markup a browser reads differently from html.parser is refused.
            ("<p>x</p>", "<p>x</p><!-- note -->"),
            ("<p>x</p>", "<p>x</p><p/>"),
            ("<p>x</p>", "<p>x</br></p>"),
            ("<p>x</p>", "<p>x</p></p>"),
            ("<p>x</p>", "<p>x"),
            ("<textarea><p>x</p></textarea>", '<textarea><p class="editor-paragraph-block">x</p></textarea>'),
            # Sweep: wrapping a list item's text in <p> must not carry other attributes or text.
            ("<ul><li>a</li></ul>", '<ul><li><p class="x">a</p></li></ul>'),
            ("<ul><li>a</li></ul>", "<ul><li><p>a</p><p>b</p></li></ul>"),
            # Empty stored description: the first content is a real edit.
            ("", '<image-component src="a"></image-component>'),
            (None, "<p>x</p>"),
            ("\n  ", "<p>x</p>"),
        ],
    )
    def test_real_edit_is_not_silent(self, old, new):
        assert is_migration(old, new) is False

    def test_description_binary_rider_takes_the_normal_path(self):
        assert (
            is_migration(
                "<p>x</p>", '<p data-id="00000000-0000-4000-8000-000000000061">x</p>', description_binary="AA=="
            )
            is False
        )

    def test_description_json_rider_takes_the_normal_path(self):
        assert (
            is_migration("<p>x</p>", '<p data-id="00000000-0000-4000-8000-000000000061">x</p>', description_json={})
            is False
        )


def _nested(tag, depth, leaf):
    return ("<%s>" % tag) * depth + leaf + ("</%s>" % tag) * depth


def _nested_list(depth, leaf):
    return "<ul><li>a" * depth + leaf + "</li></ul>" * depth


def _nested_tables(depth, leaf):
    return "<table><tbody><tr><td>" * depth + leaf + "</td></tr></tbody></table>" * depth


def _nested_newlines(depth, leaf):
    html = leaf
    for _ in range(depth):
        html = "<div>%s</div><br>\nfoo" % html
    return html


@pytest.mark.unit
class TestComparisonWorkIsBounded:
    """A changed leaf under many levels must be answered quickly, not once per possible reading of each level."""

    @pytest.mark.parametrize(
        "build",
        [
            lambda leaf: _nested("div", 40, leaf),
            lambda leaf: _nested("span", 40, leaf),
            lambda leaf: _nested_list(40, leaf),
            lambda leaf: _nested_newlines(40, leaf),
            lambda leaf: _nested_tables(24, leaf),
        ],
        ids=["div", "span", "list", "br-newline", "table"],
    )
    def test_deeply_nested_change_is_refused_quickly(self, build):
        old, new = build("x"), build("y")
        started = time.monotonic()
        assert is_migration(old, new) is False
        assert time.monotonic() - started < 1

    def test_markup_nested_past_the_depth_limit_takes_the_normal_path(self):
        old, new = _nested("div", 150, "x"), '<div data-id="%s">' % uuid.uuid4() + _nested("div", 149, "x") + "</div>"
        assert is_migration(old, new) is False

    def test_large_table_first_open_is_recognised(self):
        rows, columns = 500, 5
        old = "<table><tbody>%s</tbody></table>" % "".join(
            "<tr>%s</tr>" % "".join('<td colwidth="150"><p>r%d c%d</p></td>' % (r, c) for c in range(columns))
            for r in range(rows)
        )
        cell = (
            '<td colspan="1" rowspan="1" colwidth="150"><p class="editor-paragraph-block" data-id="%s">r%d c%d</p></td>'
        )
        new = '<table data-id="%s"><tbody>%s</tbody></table>' % (
            uuid.uuid4(),
            "".join(
                '<tr style="">%s</tr>' % "".join(cell % (uuid.uuid4(), r, c) for c in range(columns))
                for r in range(rows)
            ),
        )
        assert is_migration(old, new) is True

    def test_large_list_first_open_is_recognised(self):
        items = 2000
        old = "<ul>\n%s</ul>\n" % "".join("  <li>item %d\nnext line</li>\n" % i for i in range(items))
        new = '<ul class="list-disc pl-7 space-y-(--list-spacing-y)" data-id="%s">%s</ul>' % (
            uuid.uuid4(),
            "".join(
                '<li class="not-prose space-y-2" data-id="%s"><p class="editor-paragraph-block" data-id="%s">'
                "item %d<br>next line</p></li>" % (uuid.uuid4(), uuid.uuid4(), i)
                for i in range(items)
            ),
        )
        assert is_migration(old, new) is True

    def test_nested_first_open_with_newlines_is_recognised(self):
        old = "<ul><li>a\nb" * 12 + "</li></ul>" * 12
        item = '<ul data-id="%s"><li data-id="%s"><p data-id="%s">a<br>b</p>'
        new = item % (uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
        for _ in range(11):
            new += item % (uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
        new += "</li></ul>" * 12
        assert is_migration(old, new) is True


@pytest.mark.unit
class TestOnlyHtmlWhitespaceIsTrimmedFromStyles:
    """A no-break or other Unicode space is part of a style value, not padding."""

    @pytest.mark.parametrize("space", ["\xa0", "\u2003", "\u3000"])
    @pytest.mark.parametrize("template", ["color:{}red", "color:red{}", "{}color:red", "color{}:red", "color:red;{}"])
    def test_unicode_space_in_a_style_is_a_change(self, space, template):
        styled = '<p><span style="%s">a</span></p>' % template.format(space)
        plain = '<p><span style="color:red">a</span></p>'
        assert is_migration(styled, plain) is False
        assert is_migration(plain, styled) is False

    def test_html_whitespace_in_a_style_is_still_padding(self):
        old = '<p><span style="  color :\tred ;\n">a</span></p>'
        new = '<p class="editor-paragraph-block"><span style="color: red">a</span></p>'
        assert is_migration(old, new) is True

    @pytest.mark.parametrize("flag", ["\xa0true", "true\xa0", "\u3000true"])
    def test_unicode_space_around_the_skip_flag_does_not_count(self, flag):
        data = {"description_html": '<p data-id="%s">x</p>' % uuid.uuid4()}
        issue = SimpleNamespace(description_html="<p>x</p>")
        assert is_description_migration_save(flag, data, dict(data), issue) is False


@pytest.mark.unit
class TestAddedBlockIdsHaveTheEditorsShape:
    """The editor writes uuidv4 block IDs; anything else is somebody's own text."""

    def test_uuid_block_id_is_accepted(self):
        assert is_migration("<p>x</p>", '<p data-id="%s">x</p>' % uuid.uuid4()) is True

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "a",
            "Meet me at noon instead",
            "x" * 5000,
            "3f2504e04f8941d39a0c0305e82c3301",
            "3F2504E0-4F89-41D3-9A0C-0305E82C3301",
            " 3f2504e0-4f89-41d3-9a0c-0305e82c3301",
            "3f2504e0-4f89-41d3-9a0c-0305e82c3301\n",
            "3f2504e0-4f89-41d3-9a0c-0305e82c3301x",
        ],
        ids=["empty", "letter", "sentence", "long", "no-hyphens", "upper", "leading-space", "newline", "extra"],
    )
    def test_other_block_id_values_are_a_change(self, value):
        assert is_migration("<p>x</p>", '<p data-id="%s">x</p>' % value) is False

    def test_an_id_already_stored_is_left_alone(self):
        # Only *added* IDs are judged: stored content that survives unchanged is not an edit.
        old = '<p data-id="legacy">x</p><p>y</p>'
        new = '<p data-id="legacy">x</p><p data-id="%s">y</p>' % uuid.uuid4()
        assert is_migration(old, new) is True
