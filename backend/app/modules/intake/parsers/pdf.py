from collections.abc import Collection

from app.modules.intake.parsers.models import ParseResult
from app.modules.intake.parsers.plain import parse_lines, split_lines


def parse_pdf_text(
    pages: list[str], source_code: str, ocr_pages: Collection[int] = ()
) -> ParseResult:
    """Join the text of the pages and read the verses. A verse has the number of its first page.

    The pages in `ocr_pages` have no text. A verse that starts on such a page, or goes across it,
    gives the issue `check_text`.
    """
    lines: list[str] = []
    line_pages: list[int] = []
    for number, page in enumerate(pages, start=1):
        page_lines = split_lines(page)
        lines.extend(page_lines)
        line_pages.extend([number] * len(page_lines))
    gaps = {line for line, number in enumerate(line_pages, start=1) if number in ocr_pages}
    return parse_lines(lines, source_code, line_pages, gaps=gaps)
