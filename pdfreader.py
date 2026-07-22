from pypdf import PdfReader
import time
from performance import log_timing


def extract_text(pdf_path: str) -> str:
    started = time.perf_counter()
    reader = PdfReader(pdf_path)
    pages = []
    for page in reader.pages:
        page_text = page.extract_text()
        if page_text:
            pages.append(page_text)

    text = "\n".join(pages)

    log_timing("pdf_read", started, page_count=len(reader.pages),
               character_count=len(text))
    return text
