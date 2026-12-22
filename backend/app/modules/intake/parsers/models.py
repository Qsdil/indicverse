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
    # The codes of the issues of this verse, for the review.
    issue_codes: list[str] = field(default_factory=list, compare=False)

    def add_codes(self, codes: list[str]) -> None:
        """Add issue codes. Each code is one time in the list."""
        self.issue_codes = list(dict.fromkeys([*self.issue_codes, *codes]))


@dataclass
class ParseIssue:
    line: int
    code: str
    text: str


@dataclass
class ParseResult:
    passages: list[ParsedPassage] = field(default_factory=list)
    issues: list[ParseIssue] = field(default_factory=list)
    _refs: dict[str, ParsedPassage] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def add(self, passage: ParsedPassage, line: int) -> None:
        """Add a passage. A ref that the file has before gives an issue with its text.

        The first passage with the ref gets the code of this issue.
        """
        if passage.ref in self._refs:
            text = " ".join([passage.ref, *passage.padas])
            self.issues.append(ParseIssue(line, "duplicate_ref", text))
            self._refs[passage.ref].add_codes(["duplicate_ref"])
        else:
            self._refs[passage.ref] = passage
            passage.line = line
            self.passages.append(passage)
