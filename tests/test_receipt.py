"""Tests for scan-to-expense: OCR round-trip, parsing, ledger.

Run: python -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["EXPENSES_FILE"] = tempfile.mktemp(suffix=".json")

import receipt as app  # noqa: E402
from font import render_lines  # noqa: E402
from ocr import ocr_file, ocr_image, write_pgm  # noqa: E402
from parser import format_money, guess_category, parse_money, parse_receipt  # noqa: E402

RECEIPT_TEXT = """MEGA MART SUPERMARKET
12/03/2026  14:32
WHOLE MILK 1L        $2.49
SOURDOUGH BREAD      $3.99
FREE RANGE EGGS 12   $4.79
CHEDDAR CHEESE 400G  $6.25
PASTA SPAGHETTI 500G $1.89
TOMATO SAUCE         $2.35
SUBTOTAL             $21.76
TAX 8%               $1.74
TOTAL                $23.50
VISA **** 4242"""


class OcrTests(unittest.TestCase):
    def test_render_then_ocr_round_trips(self):
        image = render_lines(RECEIPT_TEXT.splitlines(), scale=3)
        text = ocr_image(image)
        for expected in ["MEGA MART", "WHOLE MILK", "$2.49", "TOTAL", "$23.50", "VISA"]:
            self.assertIn(expected, text)

    def test_pgm_file_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.pgm"
            write_pgm(path, render_lines(["HELLO WORLD", "TOTAL $9.99"], scale=2))
            text = ocr_file(path)
            self.assertIn("HELLO WORLD", text)
            self.assertIn("$9.99", text)

    def test_unsupported_format_without_tesseract(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "photo.jpg"
            fake.write_bytes(b"\xff\xd8\xff")
            if shutil.which("tesseract"):
                self.skipTest("tesseract installed; jpg path would succeed")
            with self.assertRaises(RuntimeError) as ctx:
                ocr_file(fake)
            self.assertIn("tesseract", str(ctx.exception))


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.parsed = parse_receipt(RECEIPT_TEXT)

    def test_money_parsing(self):
        self.assertEqual(parse_money("$1,234.56"), 123456)
        self.assertEqual(parse_money("paid 19.99 today"), 1999)
        self.assertIsNone(parse_money("no money here"))
        self.assertEqual(format_money(2350), "$23.50")
        self.assertEqual(format_money(5), "$0.05")

    def test_merchant_date_and_payment(self):
        self.assertEqual(self.parsed["merchant"], "MEGA MART SUPERMARKET")
        self.assertEqual(self.parsed["date"], "12/03/2026")
        self.assertIn("VISA", self.parsed["payment"])

    def test_items_and_totals(self):
        self.assertEqual(len(self.parsed["items"]), 6)
        self.assertEqual(self.parsed["items"][0], {"name": "WHOLE MILK 1L", "amount_cents": 249})
        self.assertEqual(self.parsed["subtotal_cents"], 2176)
        self.assertEqual(self.parsed["tax_cents"], 174)
        self.assertEqual(self.parsed["total_cents"], 2350)

    def test_arithmetic_checks_pass(self):
        self.assertTrue(self.parsed["checks"])
        self.assertTrue(all(c["ok"] for c in self.parsed["checks"]))

    def test_arithmetic_mismatch_is_flagged(self):
        broken = RECEIPT_TEXT.replace("$23.50", "$99.99")
        parsed = parse_receipt(broken)
        failing = [c for c in parsed["checks"] if not c["ok"]]
        self.assertTrue(failing)
        self.assertLess(parsed["confidence"], self.parsed["confidence"])

    def test_category_guess(self):
        self.assertEqual(guess_category("MEGA MART SUPERMARKET"), "groceries")
        self.assertEqual(guess_category("PIZZA PALACE"), "dining")
        self.assertEqual(guess_category("Random Store"), "other")


class LedgerTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.path = Path(tmp) / "expenses.json"
        os.environ["EXPENSES_FILE"] = str(self.path)

    def test_book_list_totals_export(self):
        expense = app.book_expense(parse_receipt(RECEIPT_TEXT))
        self.assertEqual(expense["category"], "groceries")
        self.assertEqual(expense["total_cents"], 2350)
        self.assertTrue(expense["checks_ok"])

        loaded = app.load_expenses()
        self.assertEqual(len(loaded), 1)

        summary = app.totals(loaded)
        self.assertEqual(summary["grand_total_cents"], 2350)
        self.assertEqual(summary["by_category"]["groceries"], 2350)

        csv_text = app.export_csv(loaded)
        self.assertIn("MEGA MART SUPERMARKET", csv_text)
        self.assertIn("2350", csv_text)

    def test_demo_scan_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            image_path = Path(tmp) / "demo.pgm"
            write_pgm(image_path, render_lines(app.DEMO_LINES, scale=3))
            expense = app.scan_and_book(image_path)
            self.assertEqual(expense["merchant"], "MEGA MART SUPERMARKET")
            self.assertEqual(expense["total_cents"], 2350)
            self.assertEqual(len(app.load_expenses()), 1)


if __name__ == "__main__":
    unittest.main()
