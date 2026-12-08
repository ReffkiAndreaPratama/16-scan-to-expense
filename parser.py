"""Receipt parsing: OCR text -> structured expense.

Extracts merchant, date, line items, subtotal/tax/total and payment method,
then cross-checks the arithmetic (items + tax ≈ total) so a bad scan is
flagged instead of silently booked. Money is handled as integer cents.
"""

import re

DATE_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2}-\d{1,2}-\d{4}|\d{1,2}\s+(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\s+\d{4})",
    re.IGNORECASE,
)
MONEY_RE = re.compile(r"\$?\s?(\d{1,3}(?:,\d{3})*)\.(\d{2})")


def parse_money(text: str) -> int | None:
    """'$1,234.56' -> 123456 cents. None when no money amount is present."""
    match = MONEY_RE.search(text)
    if not match:
        return None
    dollars = int(match.group(1).replace(",", ""))
    return dollars * 100 + int(match.group(2))


def _amount_at_end(line: str) -> int | None:
    matches = list(MONEY_RE.finditer(line))
    if not matches:
        return None
    return parse_money(matches[-1].group(0))


def format_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"


def parse_receipt(text: str) -> dict:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    upper_lines = [line.upper() for line in lines]

    merchant = lines[0] if lines else "UNKNOWN"

    date = None
    for line in lines:
        match = DATE_RE.search(line)
        if match:
            date = match.group(1)
            break

    items = []
    subtotal = tax = total = None
    payment = None
    for line, upper in zip(lines, upper_lines):
        amount = _amount_at_end(line)
        if "SUBTOTAL" in upper or upper.startswith("SUB-TOTAL"):
            if amount is not None:
                subtotal = amount
            continue
        if upper.startswith("TOTAL") or upper == "AMOUNT DUE" or "TOTAL DUE" in upper:
            if amount is not None:
                total = amount
            continue
        if "TAX" in upper or "VAT" in upper:
            if amount is not None:
                tax = amount
            continue
        if upper.startswith(("VISA", "MASTERCARD", "AMEX", "CASH", "CARD")) and payment is None:
            payment = line
            continue
        if amount is not None:
            name = MONEY_RE.sub("", line).strip(" .-")
            # Quantity prefixes like "2 x" stay part of the name; skip pure
            # numbers-only lines and very short labels.
            if name and len(name) >= 2 and any(ch.isalpha() for ch in name):
                items.append({"name": name, "amount_cents": amount})

    checks = []
    items_sum = sum(item["amount_cents"] for item in items)
    if items and tax is not None and total is not None:
        ok = abs(items_sum + tax - total) <= 1
        checks.append({
            "name": "items_plus_tax_equals_total",
            "ok": ok,
            "detail": f"items {format_money(items_sum)} + tax {format_money(tax)} vs total {format_money(total)}",
        })
    elif items and total is not None:
        ok = abs(items_sum - total) <= 1
        checks.append({
            "name": "items_equal_total",
            "ok": ok,
            "detail": f"items {format_money(items_sum)} vs total {format_money(total)}",
        })
    if subtotal is not None and items:
        ok = abs(items_sum - subtotal) <= 1
        checks.append({
            "name": "items_equal_subtotal",
            "ok": ok,
            "detail": f"items {format_money(items_sum)} vs subtotal {format_money(subtotal)}",
        })
    if total is not None and subtotal is not None and tax is not None:
        ok = abs(subtotal + tax - total) <= 1
        checks.append({
            "name": "subtotal_plus_tax_equals_total",
            "ok": ok,
            "detail": f"{format_money(subtotal)} + {format_money(tax)} vs {format_money(total)}",
        })

    confidence = 0.5
    if merchant != "UNKNOWN":
        confidence += 0.15
    if date:
        confidence += 0.1
    if items:
        confidence += 0.15
    if total is not None:
        confidence += 0.1
    if checks and all(c["ok"] for c in checks):
        confidence += 0.1
    if checks and not all(c["ok"] for c in checks):
        confidence -= 0.2

    return {
        "merchant": merchant,
        "date": date,
        "items": items,
        "subtotal_cents": subtotal,
        "tax_cents": tax,
        "total_cents": total,
        "payment": payment,
        "checks": checks,
        "confidence": round(max(0.0, min(1.0, confidence)), 2),
    }


CATEGORY_KEYWORDS = {
    "groceries": ["MART", "MARKET", "FOOD", "GROCER", "SUPER"],
    "dining": ["CAFE", "RESTAURANT", "PIZZA", "BURGER", "BAKERY"],
    "transport": ["FUEL", "GAS", "TAXI", "AIRLINE", "RAIL"],
    "office": ["STATIONERY", "OFFICE", "PAPER", "INK"],
}


def guess_category(merchant: str) -> str:
    upper = merchant.upper()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(k in upper for k in keywords):
            return category
    return "other"
