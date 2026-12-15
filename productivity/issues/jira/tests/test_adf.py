from lo9i_jira import adf


def test_a_document_reads_as_plain_text():
    doc = {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Steps"}]},
            {
                "type": "orderedList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Open the app"}]}],
                    },
                    {
                        "type": "listItem",
                        "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Log in"}]}],
                    },
                ],
            },
            {
                "type": "paragraph",
                "content": [
                    {"type": "mention", "attrs": {"id": "x", "text": "@Ana"}},
                    {"type": "text", "text": " see "},
                    {
                        "type": "text",
                        "text": "the docs",
                        "marks": [{"type": "link", "attrs": {"href": "https://d.io"}}],
                    },
                    {"type": "hardBreak"},
                    {"type": "text", "text": "thanks", "marks": [{"type": "strong"}]},
                ],
            },
            {"type": "codeBlock", "content": [{"type": "text", "text": "error 500"}]},
            {
                "type": "bulletList",
                "content": [
                    {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "a"}]}]}
                ],
            },
        ],
    }
    assert adf.to_text(doc) == (
        "Steps\n\n1. Open the app\n2. Log in\n\n@Ana see the docs (https://d.io)\nthanks\n\n```\nerror 500\n```\n\n- a"
    )


def test_nothing_strings_and_unknown_nodes():
    assert adf.to_text(None) == ""
    assert adf.to_text("old text") == "old text"
    unknown = {"type": "doc", "content": [{"type": "somethingNew", "content": [{"type": "text", "text": "kept"}]}]}
    assert adf.to_text(unknown) == "kept"


def test_plain_text_becomes_paragraphs_with_line_breaks():
    assert adf.from_text("First line\nsecond line\n\n\nNext paragraph\n") == {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "First line"},
                    {"type": "hardBreak"},
                    {"type": "text", "text": "second line"},
                ],
            },
            {"type": "paragraph", "content": [{"type": "text", "text": "Next paragraph"}]},
        ],
    }


def test_text_survives_the_round_trip():
    text = "Fixed in build 42.\nDeploying tomorrow.\n\nPing me if it comes back."
    assert adf.to_text(adf.from_text(text)) == text
