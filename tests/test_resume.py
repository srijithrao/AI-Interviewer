import pytest
import pymupdf

from app.services.resume import extract_pdf


def test_extract_pdf():
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Python SQL Education: B.Tech")
    data = document.tobytes()
    document.close()
    text, warning = extract_pdf(data, 10)
    assert "Python" in text
    assert warning is None


def test_malformed_pdf():
    with pytest.raises(ValueError, match="Malformed"):
        extract_pdf(b"not a pdf", 10)


def test_empty_pdf_has_recovery_warning_without_fabricated_text():
    document = pymupdf.open()
    document.new_page()
    data = document.tobytes()
    document.close()

    text, warning = extract_pdf(data, 10)

    assert text == ""
    assert warning is not None
    assert "paste" in warning
