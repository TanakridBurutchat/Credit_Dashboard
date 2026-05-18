import io
import re

import pdfplumber


# Section header keywords (Thai + English)
USAGE_KEYWORDS = [
    "รายการใช้จ่าย", "รายการธุรกรรม", "usage", "purchases", "transaction detail",
]
INSTALLATION_KEYWORDS = [
    "รายการผ่อนชำระ", "แผนการผ่อนชำระ", "ผ่อนชำระ", "installation", "installment", "instalment",
]

# Krungsri-specific: amount column for installment section
INSTALL_AMOUNT_COLS = ["ยอดชำระงวดนี้", "งวดนี้", "ยอดชำระ"]

AMOUNT_RE = re.compile(r"([\d,]+\.\d{2})")
DATE_RE = re.compile(r"\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4}")


class PDFParser:
    def __init__(self, password: str = None):
        self.password = password

    def parse(self, file_obj) -> dict:
        try:
            return self._parse_pdf(file_obj)
        except Exception as primary_err:
            try:
                import pikepdf

                file_obj.seek(0)
                raw = file_obj.read()
                with pikepdf.open(io.BytesIO(raw), password=self.password or "") as pdf:
                    buf = io.BytesIO()
                    pdf.save(buf)
                    buf.seek(0)
                return self._parse_pdf(buf, password=None)
            except Exception as fallback_err:
                return {
                    "error": f"Primary: {primary_err} | Fallback: {fallback_err}",
                    "raw_text": "",
                    "tables": [],
                    "transactions": [],
                    "summary": {},
                    "page_count": 0,
                }

    def _parse_pdf(self, file_obj, password=None) -> dict:
        pw = password if password is not None else self.password
        kwargs = {"password": pw} if pw else {}

        with pdfplumber.open(file_obj, **kwargs) as pdf:
            text_pages, raw_tables = [], []

            for i, page in enumerate(pdf.pages):
                text_pages.append(page.extract_text() or "")

                tables = (
                    page.extract_tables(
                        {"vertical_strategy": "lines_strict", "horizontal_strategy": "lines_strict"}
                    )
                    or page.extract_tables()
                    or []
                )
                for t in tables:
                    raw_tables.append({"page": i + 1, "data": t})

            full_text = "\n".join(text_pages)
            transactions = self._extract_transactions(full_text, raw_tables)
            summary = self._extract_summary(full_text)

            return {
                "raw_text": full_text,
                "tables": raw_tables,
                "transactions": transactions,
                "summary": summary,
                "page_count": len(pdf.pages),
            }

    # ------------------------------------------------------------------ #

    def _extract_transactions(self, text: str, tables: list) -> list:
        transactions = []
        current_section = "usage"

        for table_info in tables:
            data = table_info.get("data") or []
            if not data:
                continue

            header_text = " ".join(str(c) for c in (data[0] or []) if c).lower()

            if any(k in header_text for k in INSTALLATION_KEYWORDS):
                current_section = "installation"
            elif any(k in header_text for k in USAGE_KEYWORDS):
                current_section = "usage"

            transactions.extend(self._parse_table(data, current_section))

        if not transactions:
            transactions = self._parse_text(text)

        return transactions

    def _parse_table(self, table: list, default_section: str = "usage") -> list:
        if not table or len(table) < 2:
            return []

        # Locate header row (check first 3 rows)
        header_row = None
        header_idx = 0
        for i, row in enumerate(table[:3]):
            if not row:
                continue
            combined = " ".join(str(c).strip() for c in row if c)
            combined_lower = combined.lower()
            if any(
                k in combined_lower
                for k in ("date", "วันที่", "amount", "จำนวน", "description", "รายการ", "merchant",
                          "ยอดชำระงวดนี้", "ยอดชำระ")
            ):
                header_row = [str(c).strip() if c else "" for c in row]
                header_idx = i
                break

        if header_row is None:
            header_row = [str(c).strip() if c else "" for c in (table[0] or [])]
            if not header_row:
                return []

        header_lower = [h.lower() for h in header_row]

        date_col = _find_col(header_lower, ["date", "วันที่", "txn date", "trans date", "posting date", "วันที่ซื้อ"])
        desc_col = _find_col(header_lower, ["description", "merchant", "รายการ", "detail", "particulars", "transaction", "ร้านค้า"])

        # For installation: prefer ยอดชำระงวดนี้; for usage: prefer amount/จำนวนเงิน
        if default_section == "installation":
            amount_col = _find_col(header_lower, INSTALL_AMOUNT_COLS + ["amount", "จำนวน", "thb", "baht"])
        else:
            amount_col = _find_col(header_lower, ["amount", "จำนวน", "thb", "baht", "debit", "charge", "credit"])

        if amount_col is None:
            amount_col = len(header_row) - 1
        if desc_col is None and date_col is not None:
            desc_col = date_col + 1 if date_col + 1 < len(header_row) else None

        section = default_section
        results = []

        for row in table[header_idx + 1:]:
            if not row:
                continue
            cells = [str(c).strip() if c is not None else "" for c in row]
            if not any(cells):
                continue

            row_text = " ".join(cells)
            row_text_lower = row_text.lower()

            # Section transitions within a table
            if any(k in row_text_lower for k in INSTALLATION_KEYWORDS):
                section = "installation"
                # Re-pick amount column for new section
                if _find_col(header_lower, INSTALL_AMOUNT_COLS) is not None:
                    amount_col = _find_col(header_lower, INSTALL_AMOUNT_COLS)
                continue
            if any(k in row_text_lower for k in USAGE_KEYWORDS):
                section = "usage"
                amount_col = _find_col(header_lower, ["amount", "จำนวน", "thb", "baht", "debit"])
                if amount_col is None:
                    amount_col = len(header_row) - 1
                continue

            date_val = cells[date_col] if date_col is not None and date_col < len(cells) else None
            desc_val = cells[desc_col] if desc_col is not None and desc_col < len(cells) else None
            amount_val = cells[amount_col] if amount_col is not None and amount_col < len(cells) else None

            amount = _parse_amount(amount_val)
            if amount is None:
                continue

            results.append({
                "date": date_val,
                "description": desc_val or "",
                "amount": amount,
                "section": section,
                "raw": " | ".join(cells),
            })

        return results

    def _parse_text(self, text: str) -> list:
        lines = text.splitlines()
        section = "usage"
        results = []

        for line in lines:
            line = line.strip()
            if not line:
                continue
            ll = line.lower()

            if any(k in ll for k in INSTALLATION_KEYWORDS):
                section = "installation"
                continue
            if any(k in ll for k in USAGE_KEYWORDS):
                section = "usage"
                continue

            date_m = DATE_RE.search(line)
            amounts = AMOUNT_RE.findall(line)
            if not (date_m and amounts):
                continue

            amount = _parse_amount(amounts[-1])
            if not amount:
                continue

            desc = line[date_m.end():].strip()
            desc = AMOUNT_RE.sub("", desc).strip()

            results.append({
                "date": date_m.group(),
                "description": desc,
                "amount": amount,
                "section": section,
                "raw": line,
            })

        return results

    def _extract_summary(self, text: str) -> dict:
        summary = {}
        patterns = {
            "total_amount_due": [
                r"ยอดที่ต้องชำระทั้งหมด[:\s]+([\d,]+\.?\d*)",
                r"ยอดที่ต้องชำระ[:\s]+([\d,]+\.?\d*)",
                r"ยอดรวมที่ต้องชำระ[:\s]+([\d,]+\.?\d*)",
                r"total\s+amount\s+due[:\s]+([\d,]+\.?\d*)",
                r"amount\s+due[:\s]+([\d,]+\.?\d*)",
                r"new\s+balance[:\s]+([\d,]+\.?\d*)",
            ],
            "minimum_payment": [
                r"ยอดชำระขั้นต่ำ[:\s]+([\d,]+\.?\d*)",
                r"ชำระขั้นต่ำ[:\s]+([\d,]+\.?\d*)",
                r"minimum\s+payment[:\s]+([\d,]+\.?\d*)",
            ],
            # งวดจ่าย = payment due date (billing period reference)
            "due_date": [
                r"วันครบกำหนดชำระ[:\s]+(\d{1,2}[\/\-\s][ก-ฮA-Za-z.]+[\/\-\s]\d{2,4})",
                r"กำหนดชำระ[:\s]+(\d{1,2}[\/\-\s][ก-ฮA-Za-z.]+[\/\-\s]\d{2,4})",
                r"due\s+date[:\s]+(\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4})",
                r"วันครบกำหนดชำระ[:\s]+(\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4})",
            ],
            "billing_cycle": [
                r"รอบบัญชี[:\s]+(.+?)(?:\n|$)",
                r"billing\s+cycle[:\s]+(.+?)(?:\n|$)",
                r"รอบวันที่[:\s]+(.+?)(?:\n|$)",
            ],
            "statement_date": [
                r"วันที่ออกใบแจ้งหนี้[:\s]+(\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4})",
                r"statement\s+date[:\s]+(\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4})",
            ],
        }
        for key, pats in patterns.items():
            for pat in pats:
                m = re.search(pat, text, re.IGNORECASE)
                if m:
                    val = m.group(1).strip()
                    if key in ("total_amount_due", "minimum_payment"):
                        summary[key] = _parse_amount(val)
                    else:
                        summary[key] = val
                    break
        return summary


# ------------------------------------------------------------------ #

def detect_card_from_filename(filename: str) -> str | None:
    """Extract last-4 digits from filenames like 525667xxxxxx7173.pdf."""
    name = filename.rsplit(".", 1)[0]
    # Pattern: digits + optional x-mask + digits at end
    m = re.search(r"[xX\*]{2,}(\d{4})$", name)
    if m:
        return f"Card-{m.group(1)}"
    # Plain number filename: take last 4 digits
    digits = re.sub(r"\D", "", name)
    if len(digits) >= 4:
        return f"Card-{digits[-4:]}"
    return None


def _find_col(header: list, keywords: list) -> int | None:
    for i, h in enumerate(header):
        if any(k in h for k in keywords):
            return i
    return None


def _parse_amount(text) -> float | None:
    if not text:
        return None
    clean = re.sub(r"[^\d.]", "", str(text))
    if not clean:
        return None
    try:
        val = float(clean)
        return val if val > 0 else None
    except ValueError:
        return None
