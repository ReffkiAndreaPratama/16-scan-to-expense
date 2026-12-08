"""Scan-to-Expense: photograph a receipt, get a booked expense.

  python receipt.py demo                 render a demo receipt, OCR it, book it
  python receipt.py scan receipt.pgm     OCR + parse a Netpbm scan
  python receipt.py scan photo.jpg       uses tesseract when installed
  python receipt.py list [--category X]
  python receipt.py totals
  python receipt.py export expenses.csv

Parsed expenses are stored in expenses.json (override with EXPENSES_FILE).
"""

import argparse
import csv
import io
import json
import os
import sys
import time
import uuid
from pathlib import Path

from font import render_lines
from ocr import ocr_file, write_pgm
from parser import format_money, guess_category, parse_receipt

ROOT = Path(__file__).resolve().parent

DEMO_LINES = [
    "MEGA MART SUPERMARKET",
    "12/03/2026  14:32",
    "WHOLE MILK 1L        $2.49",
    "SOURDOUGH BREAD      $3.99",
    "FREE RANGE EGGS 12   $4.79",
    "CHEDDAR CHEESE 400G  $6.25",
    "PASTA SPAGHETTI 500G $1.89",
    "TOMATO SAUCE         $2.35",
    "SUBTOTAL             $21.76",
    "TAX 8%               $1.74",
    "TOTAL                $23.50",
    "VISA **** 4242",
]


def store_path() -> Path:
    return Path(os.environ.get("EXPENSES_FILE", str(ROOT / "expenses.json")))


def load_expenses(path: Path | None = None) -> list[dict]:
    path = path or store_path()
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return []
    return []


def save_expenses(expenses: list[dict], path: Path | None = None):
    path = path or store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(expenses, indent=2), encoding="utf-8")
    tmp.replace(path)


def book_expense(parsed: dict, category: str | None = None) -> dict:
    expense = {
        "id": uuid.uuid4().hex,
        "merchant": parsed["merchant"],
        "date": parsed["date"],
        "items": parsed["items"],
        "subtotal_cents": parsed["subtotal_cents"],
        "tax_cents": parsed["tax_cents"],
        "total_cents": parsed["total_cents"],
        "payment": parsed["payment"],
        "category": category or guess_category(parsed["merchant"]),
        "confidence": parsed["confidence"],
        "checks_ok": all(c["ok"] for c in parsed["checks"]) if parsed["checks"] else None,
        "booked_at": time.time(),
    }
    expenses = load_expenses()
    expenses.append(expense)
    save_expenses(expenses)
    return expense


def scan_and_book(image_path: Path, category: str | None = None) -> dict:
    text = ocr_file(image_path)
    parsed = parse_receipt(text)
    expense = book_expense(parsed, category)
    expense["ocr_text"] = text
    expense["parsed"] = parsed
    return expense


def totals(expenses: list[dict]) -> dict:
    by_category: dict[str, int] = {}
    by_month: dict[str, int] = {}
    grand = 0
    for expense in expenses:
        cents = expense.get("total_cents") or 0
        grand += cents
        by_category[expense["category"]] = by_category.get(expense["category"], 0) + cents
        month = (expense.get("date") or "unknown")[:7]
        by_month[month] = by_month.get(month, 0) + cents
    return {"grand_total_cents": grand, "by_category": by_category, "by_month": by_month}


def export_csv(expenses: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "date", "merchant", "category", "items", "tax_cents", "total_cents", "payment"])
    for expense in expenses:
        writer.writerow([
            expense["id"], expense.get("date") or "", expense["merchant"],
            expense["category"], len(expense.get("items", [])),
            expense.get("tax_cents") or 0, expense.get("total_cents") or 0,
            expense.get("payment") or "",
        ])
    return buffer.getvalue()


def describe(expense: dict) -> str:
    lines = [
        f"merchant : {expense['merchant']}",
        f"date     : {expense.get('date')}",
        f"category : {expense['category']}",
        f"items    : {len(expense.get('items', []))}",
        f"total    : {format_money(expense['total_cents'] or 0)}",
        f"confidence: {expense['confidence']}  checks_ok: {expense['checks_ok']}",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Scan a receipt into an expense ledger.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("demo")
    p = sub.add_parser("scan")
    p.add_argument("image")
    p.add_argument("--category")
    p.add_argument("--no-book", action="store_true", help="parse only, do not save")
    sub.add_parser("list")
    sub.add_parser("totals")
    p = sub.add_parser("export")
    p.add_argument("path")

    args = parser.parse_args(argv)

    if args.command == "demo":
        image = render_lines(DEMO_LINES, scale=3)
        demo_path = ROOT / "demo_receipt.pgm"
        write_pgm(demo_path, image)
        print(f"rendered demo receipt -> {demo_path} ({len(image[0])}x{len(image)})")
        expense = scan_and_book(demo_path)
        print("--- OCR text ---")
        print(expense.pop("ocr_text"))
        print("--- booked expense ---")
        print(describe(expense))
        return 0

    if args.command == "scan":
        image_path = Path(args.image)
        if not image_path.exists():
            print(f"error: no such file: {image_path}", file=sys.stderr)
            return 2
        text = ocr_file(image_path)
        parsed = parse_receipt(text)
        if args.no_book:
            print(json.dumps(parsed, indent=2))
            return 0
        expense = book_expense(parsed, args.category)
        print(describe(expense))
        return 0

    expenses = load_expenses()
    if args.command == "list":
        for expense in expenses:
            print(f"{expense.get('date') or '????-??-??'}  {expense['merchant']:<28} "
                  f"{expense['category']:<12} {format_money(expense['total_cents'] or 0)}")
        print(f"{len(expenses)} expense(s)")
        return 0
    if args.command == "totals":
        summary = totals(expenses)
        print(f"grand total: {format_money(summary['grand_total_cents'])}")
        for category, cents in sorted(summary["by_category"].items()):
            print(f"  {category:<14} {format_money(cents)}")
        return 0
    if args.command == "export":
        Path(args.path).write_text(export_csv(expenses), encoding="utf-8")
        print(f"wrote {len(expenses)} expense(s) -> {args.path}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
