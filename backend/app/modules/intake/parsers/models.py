from dataclasses import dataclass, field


@dataclass
class ParsedPassage:
    ref: str
    chapter: int | None
    verse: int | None
    padas: list[str]
    page_number: int | None = None
    # The numbers of all the pages that have a part of the passage, in order.
    pages: list[int] = field(default_factory=list)
    # The line number of the verse, for an issue that a later check adds.
    line: int = field(default=0, compare=False)


@dataclass
class ParseIssue:
    line: int
    code: str
    text: str


@dataclass
class ParseResult:
    passages: list[ParsedPassage] = field(default_factory=list)
    issues: list[ParseIssue] = field(default_factory=list)
    _refs: set[str] = field(default_factory=set, init=False, repr=False, compare=False)

    def add(self, passage: ParsedPassage, line: int) -> None:
        """Add a passage. A ref that the file has before gives an issue with its text."""
        if passage.ref in self._refs:
            text = " ".join([passage.ref, *passage.padas])
            self.issues.append(ParseIssue(line, "duplicate_ref", text))
        else:
            self._refs.add(passage.ref)
            passage.line = line
            self.passages.append(passage)
