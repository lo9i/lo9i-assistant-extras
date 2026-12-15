"""Atlassian Document Format, the JSON Jira Cloud's REST API v3 keeps descriptions and comments in: read as plain
text for the agent, and written from the agent's plain text (a paragraph per blank-line-separated block, its line
breaks kept)."""

# Blocks that end with a line break of their own when read.
_BLOCKS = {"paragraph", "heading", "codeBlock", "blockquote", "rule", "panel", "mediaSingle", "mediaGroup"}


def to_text(doc: object) -> str:
    """The document's text: paragraphs apart, list items as "- " (or "1. ") lines, mentions as @name, links with
    their URL. Anything it doesn't know gives its text, if it has any. A string (an old v2 body) is returned as it
    is; None, ""."""
    if doc is None:
        return ""
    if isinstance(doc, str):
        return doc
    out = _node(doc, "") if isinstance(doc, dict) else ""
    lines = [line.rstrip() for line in out.strip("\n").split("\n")]
    # At most one blank line between blocks.
    text: list[str] = []
    for line in lines:
        if line or (text and text[-1]):
            text.append(line)
    return "\n".join(text).strip()


def _children(node: dict, indent: str) -> str:
    return "".join(_node(child, indent) for child in node.get("content") or [] if isinstance(child, dict))


def _node(node: dict, indent: str) -> str:
    kind = node.get("type")
    attrs = node.get("attrs") or {}
    match kind:
        case "text":
            text = node.get("text", "")
            for mark in node.get("marks") or []:
                href = (mark.get("attrs") or {}).get("href") if mark.get("type") == "link" else None
                if href and href != text:
                    text = f"{text} ({href})"
            return text
        case "hardBreak":
            return "\n" + indent
        case "mention":
            name = str(attrs.get("text") or "")
            return name if name.startswith("@") else "@" + name
        case "emoji":
            return str(attrs.get("text") or attrs.get("shortName") or "")
        case "inlineCard" | "blockCard" | "embedCard":
            return str(attrs.get("url") or "")
        case "date":
            return str(attrs.get("timestamp") or "")
        case "status":
            return f"[{attrs.get('text', '')}]"
        case "rule":
            return "\n---\n\n"
        case "codeBlock":
            return f"\n```\n{_children(node, '')}\n```\n\n"
        case "bulletList" | "orderedList":
            ordered = kind == "orderedList"
            start = int(attrs.get("order") or 1) if ordered else 1
            items = [c for c in node.get("content") or [] if isinstance(c, dict)]
            lines = []
            for n, item in enumerate(items):
                bullet = f"{start + n}. " if ordered else "- "
                body = _children(item, indent + "  ").strip("\n")
                lines.append(indent + bullet + body)
            return "\n".join(lines) + "\n\n"
        case "listItem":
            return _children(node, indent)
        case "blockquote":
            inner = _children(node, indent).strip("\n")
            return "\n".join("> " + line for line in inner.split("\n")) + "\n\n"
        case "table":
            rows = []
            for row in node.get("content") or []:
                cells = [_children(cell, "").strip().replace("\n", " ") for cell in row.get("content") or []]
                rows.append("| " + " | ".join(cells) + " |")
            return "\n".join(rows) + "\n\n"
        case "media" | "mediaInline":
            return f"[attachment {attrs.get('alt') or attrs.get('id') or ''}]".replace(" ]", "]")
        case _:
            inner = _children(node, indent)
            if kind in _BLOCKS:
                return inner + "\n\n"
            return inner


def from_text(text: str) -> dict:
    """An ADF document with the text: a paragraph for each block between blank lines, the lines in one kept apart
    with hard breaks."""
    paragraphs = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        content: list[dict] = []
        for n, line in enumerate(block.strip("\n").split("\n")):
            if n:
                content.append({"type": "hardBreak"})
            if line:
                content.append({"type": "text", "text": line})
        paragraphs.append({"type": "paragraph", "content": content})
    return {"type": "doc", "version": 1, "content": paragraphs}
