import io
import shutil
import unittest
import zipfile
from unittest.mock import patch

from docx import Document
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas

from app.extraction import ExtractionError, extract_bytes, validate_filename, MAX_UPLOAD_BYTES
from app.ingestion import extract_isolated


def sample_image():
    im = Image.new("RGB", (1000, 350), "white")
    draw = ImageDraw.Draw(im)
    font = ImageFont.truetype("DejaVuSans.ttf", 40)
    draw.text((60, 75), "Fictional scan: breakfast", fill="black", font=font)
    draw.text((60, 145), "opens at seven AM.", fill="black", font=font)
    return im


def digital_pdf():
    out = io.BytesIO()
    c = canvas.Canvas(out)
    c.drawString(55, 700, "Fictional hotel breakfast begins at seven AM.")
    c.showPage()
    c.drawString(55, 700, "Fictional hotel checkout is at noon.")
    c.save()
    return out.getvalue()


def scanned_pdf():
    out = io.BytesIO()
    sample_image().save(out, "PDF", resolution=150)
    return out.getvalue()


class ExtractionTests(unittest.TestCase):
    def assert_code(self, expected, fn, *args):
        with self.assertRaises(ExtractionError) as result:
            fn(*args)
        self.assertEqual(result.exception.code, expected)

    def test_filename_extensions_and_path_rejection(self):
        self.assertEqual(validate_filename("Report.PDF"), ".pdf")
        for name in ("../secret.pdf", "a/b.pdf", "a\\b.pdf", "evil\x00.pdf"):
            self.assert_code("invalid_filename", validate_filename, name)
        self.assert_code("unsupported_format", validate_filename, "legacy.doc")

    def test_txt_extraction_preserves_line_breaks(self):
        result = extract_isolated(b"First line\r\nSecond line", ".txt")
        self.assertEqual(result["sections"][0]["text"], "First line\nSecond line")
        self.assertFalse(result["ocr_used"])

    def test_markdown_preserves_structure(self):
        result = extract_isolated(b"# FAQ\n- Open at seven", ".md")
        self.assertEqual(result["sections"][0], {"text": "# FAQ\n- Open at seven", "page": None, "method": "markdown"})

    def test_utf16_bom(self):
        result = extract_bytes("Fictional text".encode("utf-16"), ".txt")
        self.assertEqual(result["sections"][0]["text"], "Fictional text")

    def test_bad_text_binary(self):
        self.assert_code("invalid_text", extract_isolated, b"foo\0bar", ".txt")
        self.assert_code("invalid_text", extract_isolated, b"\x93\xff\x00", ".md")

    def test_empty_and_whitespace(self):
        self.assert_code("empty_file", extract_isolated, b"", ".txt")
        self.assert_code("no_text", extract_isolated, b" \n ", ".md")

    def test_size_limit(self):
        self.assert_code("file_too_large", extract_isolated, b"x" * (MAX_UPLOAD_BYTES + 1), ".txt")

    def test_text_limit(self):
        self.assert_code("text_limit", extract_isolated, b"x" * 200001, ".txt")

    def test_docx_paragraphs_and_table(self):
        doc = Document()
        doc.add_paragraph("Fictional price list")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Breakfast"
        table.cell(0, 1).text = "7 AM"
        out = io.BytesIO()
        doc.save(out)
        result = extract_isolated(out.getvalue(), ".docx")
        self.assertIn("Fictional price list\nBreakfast | 7 AM", result["sections"][0]["text"])

    def test_docx_rejects_other_zip(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("test.txt", "not Word")
        self.assert_code("invalid_docx", extract_isolated, out.getvalue(), ".docx")

    def test_docx_rejects_excessive_uncompressed_archive(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("huge.xml", "a" * (32 * 1024 * 1024 + 1))
        self.assert_code("docx_too_large", extract_isolated, out.getvalue(), ".docx")

    def test_digital_pdf_with_page_provenance_and_no_ocr(self):
        with patch("app.extraction._ocr", side_effect=AssertionError("digital PDF should avoid OCR")):
            result = extract_bytes(digital_pdf(), ".pdf")
        self.assertEqual([s["page"] for s in result["sections"]], [1, 2])
        self.assertEqual([s["method"] for s in result["sections"]], ["pdf_text", "pdf_text"])
        self.assertIn("breakfast", result["sections"][0]["text"])

    def test_password_protected_pdf(self):
        writer = PdfWriter()
        writer.add_blank_page(100, 100)
        writer.encrypt("fictional")
        out = io.BytesIO()
        writer.write(out)
        self.assert_code("encrypted_pdf", extract_isolated, out.getvalue(), ".pdf")

    def test_page_limit(self):
        writer = PdfWriter()
        for _ in range(26):
            writer.add_blank_page(100, 100)
        out = io.BytesIO()
        writer.write(out)
        self.assert_code("page_limit", extract_isolated, out.getvalue(), ".pdf")

    def test_renamed_non_pdf_rejected(self):
        self.assert_code("invalid_pdf", extract_isolated, b"not a PDF", ".pdf")

    def test_renamed_non_image_rejected(self):
        self.assert_code("invalid_image", extract_isolated, b"not an image", ".png")

    def test_image_pixel_limit(self):
        out = io.BytesIO()
        Image.new("1", (5000, 3000), 1).save(out, "PNG")
        self.assert_code("image_too_large", extract_isolated, out.getvalue(), ".png")

    @unittest.skipUnless(shutil.which("tesseract"), "Tesseract not installed; OCR tests required in CI")
    def test_real_png_and_jpeg_ocr(self):
        for extension, fmt in ((".png", "PNG"), (".jpg", "JPEG"), (".jpeg", "JPEG")):
            with self.subTest(extension=extension):
                out = io.BytesIO()
                sample_image().save(out, fmt)
                result = extract_isolated(out.getvalue(), extension)
                self.assertTrue(result["ocr_used"])
                self.assertIn("breakfast", result["sections"][0]["text"].lower())

    @unittest.skipUnless(shutil.which("tesseract"), "Tesseract not installed; OCR tests required in CI")
    def test_real_scanned_pdf_ocr(self):
        result = extract_isolated(scanned_pdf(), ".pdf")
        self.assertTrue(result["ocr_used"])
        self.assertEqual(result["sections"][0]["page"], 1)
        self.assertIn("breakfast", result["sections"][0]["text"].lower())

    @unittest.skipUnless(shutil.which("tesseract"), "Tesseract not installed; OCR tests required in CI")
    def test_mixed_pdf_ocr_only_on_scanned_page(self):
        writer = PdfWriter()
        writer.add_page(PdfReader(io.BytesIO(digital_pdf())).pages[0])
        writer.add_page(PdfReader(io.BytesIO(scanned_pdf())).pages[0])
        out = io.BytesIO()
        writer.write(out)
        result = extract_isolated(out.getvalue(), ".pdf")
        self.assertEqual([s["method"] for s in result["sections"]], ["pdf_text", "ocr"])
        self.assertEqual([s["page"] for s in result["sections"]], [1, 2])
        self.assertIn("breakfast", result["sections"][1]["text"].lower())


if __name__ == "__main__":
    unittest.main()
