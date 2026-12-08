# Scan-to-Expense

Photograph a receipt, get a booked expense. The pipeline — image loading,
binarisation, line/character segmentation, template OCR, receipt parsing
with arithmetic cross-checks, and a persistent ledger — is implemented from
scratch on the Python standard library.

## Quick start

```sh
cd 16-scan-to-expense

python receipt.py demo                 # render a demo receipt, OCR it, book it
python receipt.py scan receipt.pgm     # any binary PGM scan
python receipt.py scan photo.jpg       # uses tesseract if installed
python receipt.py list
python receipt.py totals
python receipt.py export expenses.csv
```

## How it works

```
image ──► binarise ──► row projection (lines) ──► column projection (glyphs)
      ──► 5×7 template match (Hamming) ──► text
      ──► parser: merchant · date · items · subtotal · tax · total · payment
      ──► arithmetic checks (items + tax ≟ total) ──► expense ledger (JSON)
```

- **Built-in OCR** (`ocr.py` + `font.py`) — a genuine miniature OCR:
  Netpbm (PGM) decoding, threshold binarisation, projection-profile
  segmentation into lines and glyphs, and nearest-template classification
  against a hand-built 5×7 bitmap font. Word spacing is recovered from gap
  widths relative to the estimated render scale. It reads clean printed
  text like our rendered demo receipts.
- **Real photos** — JPEG/PNG scans route to a locally installed `tesseract`
  binary when present; without one the tool says so plainly instead of
  pretending.
- **Parsing with scepticism** (`parser.py`) — money is integer cents; items,
  subtotal, tax and total are cross-checked (`items + tax == total` ±1¢)
  and every check is recorded on the expense. A mismatch drops the
  confidence score and is visible in `checks_ok: False` rather than booked
  silently.
- **Ledger** — expenses persist to `expenses.json` with keyword-guessed
  categories (MART → groceries, PIZZA → dining…), per-category/month totals,
  and CSV export.

## Tests

```sh
python -m unittest discover -s tests -v
```

11 tests: render→OCR round-trips (text, prices, payment), PGM file IO,
unsupported-format behaviour, money parsing/formatting, merchant/date/items
extraction, passing arithmetic checks, a tampered total being flagged with
lowered confidence, category guessing, and the ledger end to end
(book → list → totals → CSV, plus a full demo scan).

```
Ran 11 tests in 0.7s — OK
```

## Design notes

**Segmentation before recognition.** Splitting by projection profiles first
means the classifier only ever sees single glyphs — the same reason real OCR
engines separate layout analysis from character recognition. The template
matcher is deliberately the simplest thing that works (normalised Hamming
distance); the pipeline shape is what scales to a better classifier.

**Why render demo receipts?** It makes the OCR testable end-to-end without
committing photos of real receipts or depending on a system tesseract. The
renderer and the recogniser share the font definition — which the tests
would catch immediately if the two ever disagreed.

**Arithmetic is the ground truth.** OCR will eventually misread a digit.
Cross-checking items + tax = total catches exactly those errors at book-in
time, which is why `checks_ok` is stored on every expense instead of being
recomputed (and lost) later.

## Screenshot

CLI tool — `python receipt.py demo` prints the OCR'd receipt text followed
by the booked expense summary (merchant, 6 items, $23.50, confidence 1.0).
