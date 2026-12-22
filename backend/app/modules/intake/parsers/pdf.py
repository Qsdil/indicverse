from app.modules.intake.parsers.models import ParseResult
from app.modules.intake.parsers.plain import parse_lines, split_lines


def parse_pdf_text(pages: list[str], source_code: str) -> ParseResult:
    """Join the text of the pages and read the verses. A verse has the number of its first page."""
    lines: list[str] = []
    line_pages: list[int] = []
    for number, page in enumerate(pages, start=1):
        page_lines = split_lines(page)
        lines.extend(page_lines)
        line_pages.extend([number] * len(page_lines))
    return parse_lines(lines, source_code, line_pages)
