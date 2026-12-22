# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""PSR-143: the migration check accepts only what the editor adds on first open, and fails closed."""

import signal
import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from plane.utils import description_migration
from plane.utils.description_migration import UnsupportedHTML, is_description_migration_save, parse_description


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


class _TooSlow(BaseException):
    """Not an ``Exception``: the check turns every ``Exception`` into "not a migration save"."""


@contextmanager
def _killed_after(seconds):
    def kill(signum, frame):
        raise _TooSlow(f"still running after {seconds} s")

    previous = signal.signal(signal.SIGALRM, kill)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.fixture
def budgets(monkeypatch):
    """The work budgets the check creates, to read what a comparison cost."""
    made = []

    class Recorded(description_migration._WorkBudget):
        def __init__(self, limit):
            super().__init__(limit)
            self.limit = limit
            made.append(self)

    monkeypatch.setattr(description_migration, "_WorkBudget", Recorded)
    return made


def _used(budgets):
    assert len(budgets) == 1
    return budgets[0].limit - budgets[0].left


# Text that only makes the document bigger (the budget used to grow with it).
_PAD = "<p>%s</p>" % ("a" * 100_000)
_TABLE = "<table><tbody><tr><td>%s</td></tr></tbody></table>"
_CALLOUT = '<div data-block-type="callout-component">%s</div>'
_TASK_LIST = '<ul data-type="taskList"><li data-type="taskItem">%s</li></ul>'
_CHECKBOX = '<label><input type="checkbox"><span></span></label>'
_BREAKS = "<p>%s</p>" % ("<br>" * 20_000)

# Each is (stored, sent): a small stored leaf against a long sent one under many wrappers.
_COSTLY_LEAVES = {
    "task-item": (_TASK_LIST % "x", _TASK_LIST % (_CHECKBOX + "<div>%s</div>" % _BREAKS)),
    "wrapped-cell": (_TABLE % "x", _TABLE % _BREAKS),
    "callout": (_CALLOUT % "x", _CALLOUT % _BREAKS),
    "code-block": ("<pre><code>%s</code></pre>" % ("a\n" * 40_000), "<pre><code>b</code></pre>"),
    "newline-run": ("<div><p>%s</p></div>" % ("a\n" * 15_000), "<div><p>%sb</p></div>" % ("a<br>" * 14_999)),
}
_WRAPPERS = {
    "tables": ([_TABLE], 20),
    "mixed": (
        [_TABLE, _CALLOUT, _TABLE, "<blockquote>%s</blockquote>", _TABLE, "<ul><li>%s</li></ul>", _TABLE, _TABLE],
        24,
    ),
}


def _wrapped(wrappers, depth, leaf):
    for level in reversed(range(depth)):
        leaf = wrappers[level % len(wrappers)] % leaf
    return _PAD + leaf


@pytest.mark.unit
class TestNothingIsReadForFreeOrTwice:
    """What the comparison costs is bounded whatever the markup is, not only for the shapes above."""

    @pytest.mark.parametrize("leaf", _COSTLY_LEAVES)
    @pytest.mark.parametrize("wrapper", _WRAPPERS)
    def test_long_leaf_under_many_wrappers(self, wrapper, leaf, budgets):
        stored, sent = _COSTLY_LEAVES[leaf]
        wrappers, depth = _WRAPPERS[wrapper]
        with _killed_after(10):
            assert is_migration(_wrapped(wrappers, depth, stored), _wrapped(wrappers, depth, sent)) is False
        assert _used(budgets) < 300_000

    def test_the_budget_does_not_grow_with_the_document(self, budgets):
        rows = "<table><tbody>" + "<tr></tr>" * 20_000 + "<tr><td>%s</td></tr></tbody></table>"
        with _killed_after(10):
            assert is_migration(_wrapped([_TABLE], 20, rows % "x"), _wrapped([_TABLE], 20, rows % "y")) is False
        assert _used(budgets) < 420_000

    # html.parser takes time that grows with the square of the length on each of these.
    @pytest.mark.parametrize("unit", ["<1", "< ", "</ ", "<a ", "<a='", "</a "])
    def test_broken_markup_is_refused_before_the_parser(self, unit, budgets):
        with _killed_after(5):
            assert is_migration(unit * (480_000 // len(unit)), "<p>x</p>") is False
        assert budgets == []

    def test_a_description_over_the_length_limit_is_not_read(self, monkeypatch):
        read = []

        def parse(html):
            read.append(len(html))
            return parse_description(html)

        monkeypatch.setattr(description_migration, "parse_description", parse)
        limit = description_migration.MAX_DESCRIPTION_LENGTH
        longest = "<p>%s</p>" % ("a" * (limit - len("<p></p>")))
        too_long = longest.replace("</p>", "a</p>")
        assert description_migration._same_description(too_long, "<p>x</p>") is False
        assert description_migration._same_description("<p>x</p>", too_long) is False
        assert description_migration._same_description(too_long, too_long) is False
        assert read == []
        assert description_migration._same_description(longest, longest) is True
        assert read == [limit, limit]

    @pytest.mark.parametrize("size", [1, 50_000])
    def test_every_comparison_gets_the_same_budget(self, size, budgets):
        html = "<p>%s</p>" % ("a" * size)
        assert is_migration(html, html) is True
        assert [budget.limit for budget in budgets] == [description_migration.MAX_WORK]

    def test_reading_siblings_is_paid_for_by_count_and_by_length(self):
        unit = description_migration.CHARACTERS_PER_UNIT
        breaks = parse_description("<p>%s</p>" % ("<br>" * 500)).children[0]
        text = parse_description("<p>%s</p>" % ("a" * 500 * unit)).children[0]
        for element in (breaks, text):
            for look in ("children", "significant"):
                work = description_migration._WorkBudget(10_000)
                getattr(work, look)(element)
                assert 10_000 - work.left >= 500

    def test_reading_attributes_is_paid_for_by_count_and_by_length(self):
        unit = description_migration.CHARACTERS_PER_UNIT
        many = parse_description("<p %s></p>" % " ".join("a%d" % index for index in range(500))).children[0]
        long_value = parse_description('<p title="%s"></p>' % ("a" * 500 * unit)).children[0]
        long_name = parse_description("<p %s></p>" % ("a" * 500 * unit)).children[0]
        for element in (many, long_value, long_name):
            work = description_migration._WorkBudget(10_000)
            work.attrs(element)
            assert 10_000 - work.left >= 500

    def test_line_breaks_are_paid_for_before_they_are_made(self, monkeypatch):
        made = []
        show = description_migration._show_newlines
        monkeypatch.setattr(description_migration, "_show_newlines", lambda nodes: made.append(1) or show(nodes))
        paragraph = parse_description("<p>%s</p>" % ("\n" * 1_000)).children[0]
        # Reading the text costs 64 and reading the 1,000 line breaks costs 1,001, so 1,500 covers both reads.
        work = description_migration._WorkBudget(1_500)
        with pytest.raises(UnsupportedHTML, match="too much work"):
            work.shown_newlines(paragraph, paragraph.children)
        work = description_migration._WorkBudget(900)
        made.clear()
        with pytest.raises(UnsupportedHTML, match="too much work"):
            work.shown_newlines(paragraph, paragraph.children)
        assert made == []

    def test_too_many_elements_take_the_normal_path(self, budgets):
        html = "<p>" + "<br>" * description_migration.MAX_NODES + "</p>"
        assert is_migration(html, html) is False
        assert budgets == []

    @pytest.mark.parametrize(
        "old",
        [
            "<p  style='color:red' >a</p >",
            "<p\nstyle = color:red>a</p>",
            '<p style="color:red" title="1 < 2 > 0">a</p>',
        ],
        ids=["single-quoted", "unquoted", "angle-brackets-in-a-value"],
    )
    def test_complete_tags_of_any_quoting_are_still_read(self, old):
        assert is_migration(old, old.replace("<p", '<p data-id="%s"' % uuid.uuid4(), 1)) is True

    def test_pretty_printed_deep_list_first_open_is_recognised(self):
        old = "<ul>\n  <li>" * 40 + "deep" + "</li>\n</ul>" * 40
        new = "".join('<ul data-id="%s"><li data-id="%s">' % (uuid.uuid4(), uuid.uuid4()) for _ in range(40))
        new += '<p data-id="%s">deep</p>' % uuid.uuid4() + "</li></ul>" * 40
        assert is_migration(old, new) is True

    def test_a_pair_already_compared_keeps_its_answer_and_is_not_compared_again(self):
        stored = description_migration.parse_description(_TASK_LIST % "x").children[0]
        same = description_migration.parse_description(_TASK_LIST % (_CHECKBOX + "<div><p>x</p></div>")).children[0]
        other = description_migration.parse_description(_TASK_LIST % (_CHECKBOX + "<div><p>y</p></div>")).children[0]
        work = description_migration._WorkBudget(description_migration.MAX_WORK)
        for sent, answer in ((same, True), (other, False)):
            assert description_migration._same_node(stored, sent, work) is answer
            left = work.left
            # Reached again as a member of a sequence: the two one-item lists are all that is paid for.
            assert description_migration._same_sequence([stored], [sent], work) is answer
            assert left - work.left <= 4

    @pytest.mark.parametrize(
        "leaf, sent, answer",
        [
            ("<ul><li>a\nb</li></ul>", "<ul><li><p>a<br>b</p></li></ul>", True),
            ("<ul><li>a\nb</li></ul>", "<ul><li><p>a<br>c</p></li></ul>", False),
            (_TABLE % "x", _TABLE % "<p>x</p>", True),
            (_TABLE % "x", _TABLE % "<p>y</p>", False),
            (_TASK_LIST % "x", _TASK_LIST % (_CHECKBOX + "<div><p>x</p></div>"), True),
        ],
    )
    def test_remembering_pairs_does_not_change_the_answer(self, leaf, sent, answer, monkeypatch):
        class Forgetful(dict):
            def __setitem__(self, key, value):
                pass

        class ForgetfulBudget(description_migration._WorkBudget):
            def __init__(self, limit):
                super().__init__(10**8)
                self.verdicts = Forgetful()

        old, new = leaf, sent
        for _ in range(5):
            old, new = _TABLE % old, _TABLE % new
        assert is_migration(old, new) is answer
        monkeypatch.setattr(description_migration, "_WorkBudget", ForgetfulBudget)
        assert is_migration(old, new) is answer


# Whitespace to Python (and so to html.parser) but not to a browser.
_ODD_SPACES = ["\x0b", "\x1c", "\x1d", "\x1e", "\x1f", "\x85", "\xa0", "\u1680", "\u2003", "\u2028", "\u202f", "\u3000"]


@pytest.mark.unit
class TestMarkupReadDifferentlyByABrowserIsRefused:
    """html.parser is only given markup that it and a browser read as the same tags, attributes and characters."""

    @pytest.mark.parametrize("start", ['<p \xa0=">', '<p a=\xa0 x=">'], ids=["name", "value"])
    @pytest.mark.parametrize("unit", ["<1", "<a\x00"], ids=["digit", "nul"])
    def test_a_quote_hidden_by_an_odd_space_does_not_reach_the_parser(self, start, unit, budgets):
        # html.parser ends the tag at the first ">" and then reads the "quoted" text as broken tags, in pieces.
        html = start + unit * (900_000 // len(unit)) + '">'
        with pytest.raises(UnsupportedHTML, match="not a complete tag"):
            parse_description(start + "<1" * 10 + '">')
        with _killed_after(5):
            assert is_migration(html, "<p>x</p>") is False
        assert budgets == []

    @pytest.mark.parametrize("space", _ODD_SPACES, ids=ascii)
    @pytest.mark.parametrize(
        "tag",
        ["<p{}>", "<p{}a>", "<p {}>", "<p {}a>", "<p a{}>", "<p a{}b>", "<p a{}=b>", "<p a={}>", "<p a={}b>"]
        + ["<p a=b{}>", "<p a=b{}c>", '<p a={}"b">', '<p a="b"{}>', '<p a="b"{}c>', "<{}p>"],
    )
    def test_an_odd_space_inside_a_tag_is_refused(self, tag, space):
        with pytest.raises(UnsupportedHTML, match="not a complete tag"):
            parse_description(tag.format(space) + "x</p>")

    @pytest.mark.parametrize("space", _ODD_SPACES, ids=ascii)
    def test_an_odd_space_in_text_or_in_quotes_is_still_read(self, space):
        old = "<p title=\"a%sb\">a%sb</p><p title='%s'>c</p>" % (space, space, space)
        assert is_migration(old, old.replace("<p", '<p data-id="%s"' % uuid.uuid4(), 1)) is True

    def test_text_in_pieces_is_refused_instead_of_joined(self):
        builder = description_migration._StrictTreeBuilder()
        builder.handle_starttag("p", [])
        builder.handle_data("a")
        with pytest.raises(UnsupportedHTML, match="pieces"):
            builder.handle_data("b")

    @pytest.mark.parametrize(
        "old, new",
        [
            # Stored: a link to "?a=1&copy=2". Sent: a link to "?a=1©=2".
            ('<a href="https://e.co/?a=1&copy=2">x</a>', '<a href="https://e.co/?a=1\xa9=2">x</a>'),
            ('<p title="a&copyb">x</p>', '<p title="a\xa9b">x</p>'),
            ('<p title="a&notit;b">x</p>', '<p title="a\xacit;b">x</p>'),
            ("<p title=a&copyb>x</p>", '<p title="a\xa9b">x</p>'),
            ('<p title="&frac12x">x</p>', '<p title="\xbdx">x</p>'),
            # Stored: a cell without a colour ("bac\u212aground" is not "background").
            (
                '<table><tbody><tr><td bac\u212aground="#ff0000">x</td></tr></tbody></table>',
                '<table><tbody><tr><td background="#ff0000">x</td></tr></tbody></table>',
            ),
            # Stored: a character that the sent text no longer has.
            ("<p>a&#1;b</p>", "<p>ab</p>"),
            ("<p>a&#xFFFE;b</p>", "<p>ab</p>"),
            ('<p title="a&#1;b">x</p>', '<p title="ab">x</p>'),
            # Stored: one line break. Sent: two.
            ("<p>a\r\nb</p>", "<p>a\r<br>b</p>"),
            # A browser reads the raw carriage return as a newline, and keeps the one written as a reference.
            ("<p>a&#13;b</p>", "<p>a\rb</p>"),
            ("<p>a&#13;\nb</p>", "<p>a\r\nb</p>"),
            ("<p>a\x00b</p>", "<p>a\x00b</p>"),
        ],
        ids=["copy=", "copyb", "notit;", "unquoted", "digits", "kelvin", "control", "fffe", "control-attr"]
        + ["crlf", "cr", "cr-lf", "nul"],
    )
    def test_a_change_only_a_browser_sees_is_a_change(self, old, new):
        assert is_migration(old, new) is False

    @pytest.mark.parametrize(
        "old",
        [
            '<a href="https://e.co/?a=1&b=2&amp;copy=3&copy;&copy">x</a>',
            '<p title="&notin; &hearts; &#169; &#xA9; &unknown; & &;">x</p>',
            "<p>&copy=1 &copyb &notit; &amp;#1; &#128; &#0;</p>",
            "<p>a\r\nb</p>\r\n<p>c</p>",
        ],
        ids=["link", "attribute", "text", "crlf"],
    )
    def test_references_read_the_same_way_are_still_read(self, old):
        assert is_migration(old, old.replace("<p", '<p data-id="%s"' % uuid.uuid4(), 1)) is True
