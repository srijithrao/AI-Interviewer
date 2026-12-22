import pymupdf


def extract_pdf(data: bytes, max_pages: int) -> tuple[str, str | None]:
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
        raise ValueError("Malformed or unreadable PDF") from exc

    with document:
        if document.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported")
        if document.page_count > max_pages:
            raise ValueError(f"PDF exceeds the {max_pages}-page limit")
        text_parts = [page.get_text("text") for page in document]
    text = "\n".join(text_parts).strip()
    if not text:
        return "", "Scanned or empty PDF; provide a readable replacement or paste resume text"
    return text[:50000], None
