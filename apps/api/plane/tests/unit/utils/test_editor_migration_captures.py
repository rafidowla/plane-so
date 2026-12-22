# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""PSR-143: the migration check against what the real editor writes on first open.

``editor_migration_captures.json`` holds before/after pairs captured in a real browser: old-style HTML was
opened in the built web app and the ``description_html`` of the save the editor sent was recorded.
``editor_addition_only`` is false where the editor really drops or changes content (those are real edits).
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from plane.utils.content_validator import validate_html_content
from plane.utils.description_migration import is_description_migration_save

CAPTURES = json.loads((Path(__file__).parent / "editor_migration_captures.json").read_text())


def sanitised(html):
    """``html`` as the API stores it: both the stored and the incoming description went through the sanitiser."""
    ok, error, clean = validate_html_content(html)
    assert ok, error
    return html if clean is None else clean


def is_migration(old_html, new_html):
    data = {"description_html": new_html}
    return is_description_migration_save("true", data, dict(data), SimpleNamespace(description_html=old_html))


@pytest.mark.unit
class TestCapturedEditorSaves:
    @pytest.mark.parametrize("name", sorted(CAPTURES))
    def test_capture(self, name):
        sample = CAPTURES[name]

        result = is_migration(sanitised(sample["before"]), sanitised(sample["after"]))

        assert result is sample["editor_addition_only"]

    def test_a_long_description_made_of_every_capture_is_still_recognised(self):
        """Twenty copies of all the accepted captures, about half of the length limit."""
        accepted = [sample for _, sample in sorted(CAPTURES.items()) if sample["editor_addition_only"]]
        before = "".join(sanitised(sample["before"]) for sample in accepted) * 20
        after = "".join(sanitised(sample["after"]) for sample in accepted) * 20

        assert is_migration(before, after) is True


# (capture, text in the editor's save, what a hand-made request puts there instead). Each one hides a change a
# reader can see inside an otherwise exact editor save, so it must be treated as a real edit.
TAMPERED = [
    ("cells_spans_no_width", 'colspan="2"', 'colspan="3"'),
    ("cells_spans_no_width", 'colwidth="150,150"', 'colwidth="150,900"'),
    ("table_plain", 'rowspan="1"', 'rowspan="2"'),
    ("table_plain", 'colspan="1"', 'colspan="2"'),
    ("table_plain", 'colwidth="150"', 'colwidth="600"'),
    ("table_thead", 'background="none"', 'background="#ff0000"'),
    ("table_thead", "<th ", "<td "),
    ("table_row_attrs", 'background="#aabbcc"', 'background="#ff0000"'),
    ("table_row_attrs", 'textcolor="#111111"', 'textcolor="#ff0000"'),
    ("table_row_attrs", "rgb(170, 187, 204)", "rgb(255, 0, 0)"),
    ("table_row_attrs", "rgb(17, 17, 17)", "rgb(255, 255, 255)"),
    ("links_sanitised", 'href="https://example.com"', 'href="https://evil.example.com"'),
    ("links_sanitised", 'target="_self"', 'target="_blank"'),
    ("links_sanitised", ">three</a>", ">four</a>"),
    ("images", "https://example.com/a.png", "https://example.com/other.png"),
    ("images", 'width="200px"', 'width="900px"'),
    ("images", 'alignment="left"', 'alignment="right"'),
    ("images", 'src="22222222-2222-4222-8222-222222222222"', 'src="33333333-3333-4333-8333-333333333333"'),
    ("mentions", "11111111-1111-4111-8111-111111111111", "44444444-4444-4444-8444-444444444444"),
    ("mentions", 'id="m1"', 'id="m9"'),
    ("mentions_nested", "</mention-component></p>", "</mention-component>x</p>"),
    ("task_list", 'data-checked="true"', 'data-checked="false"'),
    ("task_list", ' checked="checked"', ""),
    ("task_list", 'type="checkbox"', 'type="radio"'),
    ("task_no_checked", 'data-checked="false"', 'data-checked="true"'),
    ("task_no_checked", "no attr", "new words"),
    ("callouts_custom", "data-emoji-unicode=", "data-emoji-unicode2="),
    ("callout", 'data-background="light-blue"', 'data-background="red"'),
    ("paragraphs_marks", "<strong>bold</strong>", "bold"),
    ("paragraphs_marks", '"></p>', '">added</p>'),
    ("paragraphs_marks", "line<br>break", "line<br>broken"),
    ("lists_bare_li", "</li>", "</li><li><p>added</p></li>"),
    ("newlines", "<br>", "<br><br>"),
    ("quote_hr_code", "<pre ", '<pre title="x" '),
    ("trailing_table", "</tr>", "</tr><tr><td></td></tr>"),
    ("b_i_tags", "<strong>", '<strong style="color: red">'),
]


@pytest.mark.unit
class TestTamperedEditorSaveIsARealEdit:
    @pytest.mark.parametrize("name,find,replace", TAMPERED)
    def test_tampered_save(self, name, find, replace):
        sample = CAPTURES[name]
        old, new = sanitised(sample["before"]), sanitised(sample["after"])
        assert is_migration(old, new) is True
        assert find in new, "the capture no longer holds the text this case changes"

        assert is_migration(old, new.replace(find, replace, 1)) is False
