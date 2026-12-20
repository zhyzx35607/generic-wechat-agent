from io import BytesIO

import pytest

from G4W.wechat.file_summary import extract_attachment_text


def _write_text_pdf(path, page_texts=("Text from PDF",)):
    import pypdf
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = pypdf.PdfWriter()
    for page_text in page_texts:
        page = writer.add_blank_page(width=300, height=200)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        fonts = DictionaryObject({NameObject("/F1"): writer._add_object(font)})
        resources = DictionaryObject({NameObject("/Font"): writer._add_object(fonts)})
        page[NameObject("/Resources")] = writer._add_object(resources)

        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 72 120 Td ({page_text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(content)

    buffer = BytesIO()
    writer.write(buffer)
    path.write_bytes(buffer.getvalue())


def test_extracts_text_from_pdf(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    pdf_path = inbox / "attachment.pdf"
    _write_text_pdf(pdf_path)

    result = extract_attachment_text(pdf_path, inbox)

    assert result["status"] == "extracted"
    assert result["text"] == "Text from PDF"
    assert result["chars"] == len("Text from PDF")
    assert result["truncated"] is False


def test_pdf_character_limit_includes_page_separators(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    pdf_path = inbox / "attachment.pdf"
    _write_text_pdf(pdf_path, ("ab", "cd"))

    result = extract_attachment_text(pdf_path, inbox, max_chars=5)

    assert result["status"] == "extracted"
    assert result["text"] == "ab\n\nc"
    assert result["chars"] == 5
    assert result["truncated"] is True


def test_pdf_at_exact_character_limit_is_not_truncated(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    pdf_path = inbox / "attachment.pdf"
    _write_text_pdf(pdf_path, ("abcd",))

    result = extract_attachment_text(pdf_path, inbox, max_chars=4)

    assert result["text"] == "abcd"
    assert result["chars"] == 4
    assert result["truncated"] is False


def test_pdf_page_whitespace_does_not_use_character_budget(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    pdf_path = inbox / "attachment.pdf"
    _write_text_pdf(pdf_path, ("  ab  ", " cd "))

    result = extract_attachment_text(pdf_path, inbox, max_chars=6)

    assert result["status"] == "extracted"
    assert result["text"] == "ab\n\ncd"
    assert result["chars"] == 6
    assert result["truncated"] is False


def test_pdf_page_limit_marks_result_truncated(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    pdf_path = inbox / "attachment.pdf"
    _write_text_pdf(pdf_path, ("first", "second"))

    result = extract_attachment_text(pdf_path, inbox, max_pdf_pages=1)

    assert result["text"] == "first"
    assert result["truncated"] is True


def test_extracts_markdown_without_removing_markup(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    markdown = "# Meeting notes\n\n- Keep **the original formatting**."
    path = inbox / "notes.markdown"
    path.write_text(markdown, encoding="utf-8")

    result = extract_attachment_text(path, inbox)

    assert result["status"] == "extracted"
    assert result["text"] == markdown
    assert result["chars"] == len(markdown)
    assert result["truncated"] is False


def test_extracts_plain_text(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path = inbox / "notes.txt"
    path.write_text("Plain text attachment", encoding="utf-8")

    result = extract_attachment_text(path, inbox)

    assert result["status"] == "extracted"
    assert result["text"] == "Plain text attachment"


@pytest.mark.parametrize("suffix", [".txt", ".md"])
def test_strips_outer_whitespace_before_applying_character_limit(tmp_path, suffix):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path = inbox / f"notes{suffix}"
    path.write_text("  abcd  ", encoding="utf-8")

    result = extract_attachment_text(path, inbox, max_chars=4)

    assert result["status"] == "extracted"
    assert result["text"] == "abcd"
    assert result["chars"] == 4
    assert result["truncated"] is False


def test_reports_empty_file(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path = inbox / "empty.txt"
    path.write_text(" \n\t", encoding="utf-8")

    result = extract_attachment_text(path, inbox)

    assert result["status"] == "empty"
    assert result["reason"] == "未提取到可用于摘要的文本。"


def test_reports_unsupported_file_type(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path = inbox / "image.png"
    path.write_bytes(b"not an image")

    result = extract_attachment_text(path, inbox)

    assert result["status"] == "unsupported"
    assert "仅支持提取 PDF、Markdown 和纯文本" in result["reason"]


def test_reports_file_over_byte_limit(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path = inbox / "large.txt"
    path.write_text("four", encoding="utf-8")

    result = extract_attachment_text(path, inbox, max_bytes=3)

    assert result["status"] == "too_large"
    assert result["reason"] == "文件超过 3 字节的提取上限。"


def test_truncates_text_at_character_limit(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path = inbox / "long.txt"
    path.write_text("abcdef", encoding="utf-8")

    result = extract_attachment_text(path, inbox, max_chars=4)

    assert result["status"] == "extracted"
    assert result["text"] == "abcd"
    assert result["chars"] == 4
    assert result["truncated"] is True


def test_rejects_file_outside_inbox(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("not in the inbox", encoding="utf-8")

    result = extract_attachment_text(outside, inbox)

    assert result["status"] == "unsafe_path"


def test_rejects_inbox_symlink_resolving_outside(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("not in the inbox", encoding="utf-8")
    shortcut = inbox / "shortcut.txt"
    try:
        shortcut.symlink_to(outside)
    except (NotImplementedError, OSError) as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    result = extract_attachment_text(shortcut, inbox)

    assert result["status"] == "unsafe_path"
