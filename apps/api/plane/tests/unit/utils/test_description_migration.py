# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""PSR-143: the migration check accepts only what the editor adds on first open, and fails closed."""

from types import SimpleNamespace

import pytest

from plane.utils.description_migration import is_description_migration_save


def is_migration(old_html, new_html, **extra):
    data = {"description_html": new_html, **extra}
    return is_description_migration_save("true", data, dict(data), SimpleNamespace(description_html=old_html))


EDITOR_LIST = (
    '<h2 class="editor-heading-block" data-id="a">Plan</h2>'
    '<p class="editor-paragraph-block" data-id="b">First</p>'
    '<ul class="list-disc pl-7 space-y-(--list-spacing-y)" data-id="d">'
    '<li class="not-prose space-y-2" data-id="e"><p class="editor-paragraph-block" data-id="f">one</p></li>'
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
                '<p class="editor-paragraph-block" data-id="x">Tom &amp; Jerry&#160;&lt;3</p>',
            ),
            (
                '<p>See <a href="https://example.com/a" rel="noopener noreferrer">doc</a></p>',
                '<p class="editor-paragraph-block" data-id="x">See <a target="_blank" rel="noopener noreferrer" '
                'class="text-accent-secondary underline" href="https://example.com/a">doc</a></p>',
            ),
            (
                "<ol><li>one<ul><li>two</li></ul></li></ol>",
                '<ol class="list-decimal pl-7 space-y-(--list-spacing-y)" data-id="1"><li data-id="2">'
                '<p data-id="3">one</p><ul data-id="4"><li data-id="5"><p data-id="6">two</p></li></ul></li></ol>',
            ),
            (
                '<p>Hi <mention-component entity_identifier="u1" entity_name="user_mention"></mention-component></p>',
                '<p class="editor-paragraph-block" data-id="x">Hi '
                '<mention-component entity_identifier="u1" entity_name="user_mention"></mention-component></p>',
            ),
            (
                '<image-component src="asset-1"></image-component>',
                '<image-component src="asset-1" width="35%" height="auto" alignment="left" status="pending" '
                'data-id="x"></image-component>',
            ),
            (
                '<p>x</p><img src="https://example.com/a.png">',
                '<p>x</p><img src="https://example.com/a.png" width="35%" alignment="left" data-id="i">',
            ),
            (
                "<p>Use <code>make</code></p>",
                '<p>Use <code class="rounded-sm bg-layer-3" spellcheck="false">make</code></p>',
            ),
            # Partial migration: blocks that already had an ID keep it, new blocks get one.
            ('<p data-id="a">kept</p><p>new</p>', '<p data-id="a">kept</p><p data-id="b">new</p>'),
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
            ('<p data-id="a">x</p>', '<p data-id="b">x</p>'),
            ('<p class="editor-paragraph-block">x</p>', "<p>x</p>"),
            ('<p><a href="h" target="_self">x</a></p>', '<p><a href="h" target="_blank">x</a></p>'),
            ('<p><a href="h">x</a></p>', '<p><a href="h" target="_top">x</a></p>'),
            ('<image-component src="a"></image-component>', '<image-component src="a" width="100%"></image-component>'),
            ('<p><span data-id="x">a</span></p>', "<p><span>a</span></p>"),
            ("<p><span>a</span></p>", '<p><span data-id="x">a</span></p>'),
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
        assert is_migration("<p>x</p>", '<p data-id="a">x</p>', description_binary="AA==") is False

    def test_description_json_rider_takes_the_normal_path(self):
        assert is_migration("<p>x</p>", '<p data-id="a">x</p>', description_json={}) is False
