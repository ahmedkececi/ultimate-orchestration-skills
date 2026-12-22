#!/usr/bin/env python3
"""Find Markdown code blocks, including those inside list items and quotes.

Every check that must tell an example from the real text uses this module, so they all agree.
"""

import re

TEXT = "text"
FENCED = "fenced"
INDENTED = "indented"

FENCE_RE = re.compile(r"(`{3,}|~{3,})(.*)$")
BREAK_RE = re.compile(r"(?:(?:- *){3,}|(?:\* *){3,}|(?:_ *){3,})$")  # A horizontal rule.
UNDERLINE_RE = re.compile(r"(?:=+|-+) *$")
LIST_MARK_RE = re.compile(r"([-*+]|(\d{1,9})[.)])( +|$)")


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _enter_open_containers(line, containers):
    """Return (rest of the line, how many of the open list items and quotes it continues)."""
    for count, width in enumerate(containers):
        indent = _indent(line)
        if width is None:  # A quote.
            if indent > 3 or line[indent:indent + 1] != ">":
                return line, count
            line = line[indent + 1:]
            line = line[1:] if line.startswith(" ") else line
        elif line.strip() and indent < width:
            return line, count
        else:
            line = line[width:]
    return line, len(containers)


def _closes(line, marker):
    closing = FENCE_RE.match(line.strip())
    return (closing is not None and closing.group(1)[0] == marker[0] and len(closing.group(1)) >= len(marker)
            and not closing.group(2).strip())


def classify_lines(lines, *, unindented_blocks=False):
    """Return one (kind, start) pair per line; start is the index of a fenced block's first line, else None.

    In Markdown, a fenced block in a list item ends at a line that is not indented like the item.
    With unindented_blocks, a block whose first line is already unindented continues if its closing fence follows.
    """
    result = []
    last_closing = {}  # Per fence marker, the index of the last line that could close it.
    containers = []  # The content width of a list item, or None for a quote.
    fence = None  # (marker, index of its first line, whether it goes on without the indentation of its list item)
    paragraph = comment = False
    empty_item = None  # The index of a line that holds only a list mark.
    for idx, raw in enumerate(lines):
        rest, matched = _enter_open_containers(raw.rstrip("\r\n").expandtabs(4), containers)
        if matched < len(containers):
            # A block ends together with the list item or quote that holds it.
            comment = False
            careless = unindented_blocks and fence is not None and (
                fence[2] or (fence[1] == idx - 1 and containers[matched] is not None))
            if careless and fence[0] not in last_closing:
                last_closing[fence[0]] = max((n for n, line in enumerate(lines) if _closes(line, fence[0])), default=-1)
            if careless and last_closing[fence[0]] >= idx:
                fence = (fence[0], fence[1], True)
            else:
                fence = None
        if fence is not None:
            result.append((FENCED, fence[1]))
            if _indent(rest) <= 3 and _closes(rest, fence[0]):
                fence = None
            continue
        if comment:
            comment = "-->" not in rest
            result.append((TEXT, None))
            continue

        interrupts = paragraph and matched == len(containers)
        opened = containers[:matched]
        while True:
            indent = _indent(rest)
            body = rest[indent:]
            if indent > 3 or not body or BREAK_RE.match(body) or (interrupts and UNDERLINE_RE.match(body)):
                break
            if body[0] == ">":
                opened.append(None)
                rest = body[2:] if body[1:2] == " " else body[1:]
            else:
                mark = LIST_MARK_RE.match(body)
                if not mark:
                    break
                empty = not body[mark.end():]
                if interrupts and (empty or mark.group(2) not in (None, "1")):
                    break  # Such a line continues the paragraph.
                spaces = 1 if empty or len(mark.group(3)) > 4 else len(mark.group(3))
                width = len(mark.group(1)) + spaces
                opened.append(indent + width)
                rest = body[width:]
            interrupts = False

        indent = _indent(rest)
        body = rest[indent:]
        # A paragraph can go on without the marks of its list item or quote.
        lazy = paragraph and len(opened) == matched < len(containers)
        opening = FENCE_RE.match(body) if indent <= 3 else None
        if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
            containers, paragraph = opened, False
            fence = (opening.group(1), idx, False)
            result.append((FENCED, idx))
            continue
        if not body:
            if len(opened) > matched and opened[-1] is not None:
                empty_item = idx
            elif opened and opened[-1] is not None and empty_item == idx - 1:
                opened.pop()  # A list item cannot begin with two blank lines.
            containers, paragraph = opened, False
            result.append((TEXT, None))
            continue
        if indent > 3:
            if not lazy:
                containers = opened
                paragraph = interrupts
            result.append((INDENTED, None))
            continue
        if body.startswith("<!--"):
            comment = "-->" not in body[4:]
            containers, paragraph = opened, False
        elif BREAK_RE.match(body) or re.match(r"#{1,6}(?: |$)", body) or (interrupts and UNDERLINE_RE.match(body)):
            containers, paragraph = opened, False
        elif not lazy:
            containers, paragraph = opened, True
        result.append((TEXT, None))
    return result


def strip_fenced_code_blocks(text):
    """Return text without its fenced code blocks (``` or ~~~)."""
    lines = text.splitlines()
    return "\n".join(line for line, (kind, _) in zip(lines, classify_lines(lines)) if kind != FENCED)


def without_examples(text, marker):
    """Blank out the code blocks that hold marker, since those are documentation."""
    lines = text.splitlines(keepends=True)
    kinds = classify_lines(lines, unindented_blocks=True)
    examples = {start for line, (kind, start) in zip(lines, kinds) if kind == FENCED and marker in line}
    return "".join(
        "\n" if (kind == FENCED and start in examples) or (kind == INDENTED and marker in line) else line
        for line, (kind, start) in zip(lines, kinds)
    )
