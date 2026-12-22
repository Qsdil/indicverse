import re
from dataclasses import dataclass, field
from xml.parsers import expat

from app.errors import AppError
from app.modules.intake.parsers.models import ParsedPassage, ParseIssue, ParseResult
from app.modules.search.letters import is_letter

_NUMBER = re.compile(r"\d+")
# A number has a maximum of four digits, as in the plain text parser.
_MAX_DIGITS = 4
_XML_ID = "http://www.w3.org/XML/1998/namespace id"


@dataclass
class _Node:
    name: str
    attrs: dict[str, str]
    line: int
    parent: "_Node | None" = None
    # The text in the node, and its child nodes, in document order.
    parts: list["str | _Node"] = field(default_factory=list)


def _reject_doctype(*_: object) -> None:
    raise AppError(422, "xml_not_allowed", "The XML file must not have a DOCTYPE.")


def _read_tree(data: bytes) -> list[_Node]:
    """Read the XML data. Return the nodes in document order. Reject a DOCTYPE."""
    parser = expat.ParserCreate(namespace_separator=" ")
    nodes: list[_Node] = []
    stack: list[_Node] = []

    def start(name: str, attrs: dict[str, str]) -> None:
        node = _Node(
            name.rpartition(" ")[2], attrs, parser.CurrentLineNumber, stack[-1] if stack else None
        )
        if stack:
            stack[-1].parts.append(node)
        stack.append(node)
        nodes.append(node)

    def end(_: str) -> None:
        stack.pop()

    def characters(text: str) -> None:
        if stack:
            stack[-1].parts.append(text)

    # The expat parser decodes the data. This works for each encoding, for example UTF-16.
    # The handler runs before the parser reads an entity.
    parser.StartDoctypeDeclHandler = _reject_doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    try:
        parser.Parse(data, True)
    except expat.ExpatError:
        raise AppError(422, "invalid_xml", "The XML file is not valid.") from None
    return nodes


def _ancestors(node: _Node) -> list[_Node]:
    found = []
    while node.parent is not None:
        node = node.parent
        found.append(node)
    return found


# In a line, these elements are not used. The line then gives an issue.
_NOT_USED = ("rdg", "note", "sic", "del")
# The text of these elements stays. A person decides about it.
_UNSURE = ("add", "unclear")
# A group or a line in one of these elements is not a part of the verse.
_NOT_IN_VERSE = ("rdg", "del")
# A mark that is not a letter. A line with only marks has no text to see.
_MARK_CHARS = "।॥|"


def _is_not_used(node: _Node) -> bool:
    """Tell if the text of the element is not the text of the source.

    In a `choice`, the text of the source is in `orig`. So its `reg` is not used.
    """
    if node.name != "reg" or node.parent is None or node.parent.name != "choice":
        return node.name in _NOT_USED
    return any(isinstance(part, _Node) and part.name == "orig" for part in node.parent.parts)


def _line(node: _Node) -> tuple[str, bool]:
    """Return the text of the node, with the spaces made one, and a flag.

    The text has no `rdg`, `note`, `sic`, `del`, or `reg` next to an `orig`; a `corr`, an `add`,
    and an `unclear` are used. The flag is true if the node has or is in one of these elements,
    because a person must decide about it.
    """
    found: list[str] = []
    flag = any(item.name in _UNSURE for item in [node, *_ancestors(node)])
    todo: list[str | _Node] = [node]
    while todo:
        item = todo.pop()
        if isinstance(item, str):
            found.append(item)
            continue
        if item is not node and _is_not_used(item):
            flag = True
            continue
        flag = flag or item.name in ("corr", *_UNSURE)
        todo.extend(reversed(item.parts))
    return " ".join("".join(found).split()), flag


def _text(node: _Node) -> str:
    """Return all the text of the node and of all the nodes in it, with the spaces made one."""
    found: list[str] = []
    todo: list[str | _Node] = [node]
    while todo:
        item = todo.pop()
        if isinstance(item, str):
            found.append(item)
        else:
            todo.extend(reversed(item.parts))
    return " ".join("".join(found).split())


def _own_text(node: _Node) -> str:
    return " ".join("".join(part for part in node.parts if isinstance(part, str)).split())


def _has_letters(text: str) -> bool:
    return any(is_letter(char) for char in text)


def parse_tei(data: bytes, source_code: str) -> ParseResult:
    """Read verses from TEI. Each <lg> is a verse. Its <l> lines can be in a wrapper element.

    A nested <lg> is a separate verse. An <lg> in an <rdg> or a <del> is not a verse. Text in the
    body outside each <lg> and <l> is an issue. A DOCTYPE is not allowed.
    """
    result = ParseResult()
    for node in _read_tree(data):
        above = _ancestors(node)
        if node.name == "l":
            if not any(item.name in ("l", "lg") for item in above) and _text(node):
                result.issues.append(ParseIssue(node.line, "stray_line", _text(node)))
        elif node.name == "lg":
            outer = next((item for item in above if item.name in (*_NOT_IN_VERSE, "lg")), None)
            if any(item.name in _NOT_IN_VERSE for item in above):
                # Only the lemma is used. A person decides about a reading or deleted text.
                if outer is not None and outer.name in _NOT_IN_VERSE:
                    result.issues.append(ParseIssue(node.line, "check_text", _text(node)))
            else:
                _read_group(node, source_code, result)
        elif any(item.name == "body" for item in [node, *above]):
            if not any(item.name in ("l", "lg") for item in above) and _own_text(node):
                result.issues.append(ParseIssue(node.line, "stray_line", _own_text(node)))
    return result


def _read_group(group: _Node, source_code: str, result: ParseResult) -> None:
    lines, loose, readings = _scan(group)
    loose_text = " ".join(" ".join(loose).split())
    line_texts = [_line(item) for item in lines]
    # All the text of the group that is not in a verse yet, for an issue that gives no passage.
    shown = " ".join(
        [*(text for text, _ in line_texts), loose_text, *(_text(item) for item in readings)]
    ).strip()
    if not lines:
        if loose_text:
            result.issues.append(ParseIssue(group.line, "empty_verse", loose_text))
        for item in readings:
            result.issues.append(ParseIssue(group.line, "check_text", _text(item)))
        return
    name = group.attrs.get("n") or group.attrs.get(_XML_ID)
    if not name:
        result.issues.append(ParseIssue(group.line, "no_reference", shown))
        return
    numbers = _NUMBER.findall(name)
    if len(numbers) != 2 or any(len(number) > _MAX_DIGITS for number in numbers):
        result.issues.append(ParseIssue(group.line, "bad_reference", f"{name} {shown}".strip()))
        return
    chapter, verse = int(numbers[0]), int(numbers[1])
    # The issues from this point are about this verse.
    known = len(result.issues)
    padas: list[str] = []
    for text, flag in line_texts:
        if _has_letters(text):
            padas.append(text)
            if flag:
                result.issues.append(ParseIssue(group.line, "check_text", text))
    for item, (text, flag) in zip(lines, line_texts, strict=True):
        if not _has_letters(text) and (flag or text.strip(_MARK_CHARS + " ")):
            result.issues.append(ParseIssue(group.line, "check_text", _text(item)))
    if not padas:
        result.issues.append(ParseIssue(group.line, "empty_verse", f"{name} {shown}".strip()))
        return
    passage = ParsedPassage(f"{source_code} {chapter}.{verse}", chapter, verse, padas)
    passage.add_codes([issue.code for issue in result.issues[known:]])
    result.add(passage, group.line)
    # A person must decide about text that is not a line, and about other readings.
    if loose_text:
        result.issues.append(ParseIssue(group.line, "check_text", loose_text))
    if readings:
        result.issues.append(ParseIssue(group.line, "check_text", padas[0]))
    passage.add_codes([issue.code for issue in result.issues[known:]])


def _scan(group: _Node) -> tuple[list[_Node], list[str], list[_Node]]:
    """Read the group in document order, and skip nested <lg> groups.

    Return the outer <l> lines, the text that is not in a line, and the elements that are not
    used: each <rdg>, <del>, and <reg> next to an <orig>. Only the lemma of an <app> is a line.
    """
    lines: list[_Node] = []
    loose: list[str] = []
    readings: list[_Node] = []
    todo: list[str | _Node] = list(reversed(group.parts))
    while todo:
        item = todo.pop()
        if isinstance(item, str):
            loose.append(item)
        elif item.name == "l":
            lines.append(item)
        elif item.name in _NOT_IN_VERSE or (item.name == "reg" and _is_not_used(item)):
            readings.append(item)
        elif item.name != "lg":
            todo.extend(reversed(item.parts))
    return lines, loose, readings
