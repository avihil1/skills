#!/usr/bin/env python3
"""Parse tax documents from a local folder.

Usage: python3 parse_documents.py <folder_path> [--year YYYY] [--primary ID]

Outputs JSON to stdout with structure:
{
  "files": [{"path": "...", "type": "form_106|donation|form_867|gemel_withdrawal|insurance|brokerage|pension|unknown",
             "status": "used|manual|skipped", "reason": "..."}],
  "form_106": [{"person_id": "...", "employer": "...", "gross_salary": ..., "tax_withheld": ..., ...}],
  "donations": [{"institution": "...", "amount": ..., "date": "...", "section_46": true, "file": "..."}],
  "brokerage": [{"security": "...", "buy_date": "...", "sell_date": "...", "buy_price": ..., "sell_price": ..., "gain_loss": ...}],
  "form_867": [{"file": "...", "person_ids": [...], "counted_for": "...", "interest": [{"field": "078", "rate": 0.15, "amount": ...}],
                "dividends": [...], "capital_gains": [{"code": "13", "rate": 0.25, "amount": ...}], "turnover": ...,
                "tax_withheld_040": ..., "tax_withheld_043": ...}],
  "gemel_withdrawals": [{"file": "...", "counted_for": "...", "field": "157", "real_gain": ..., "rate": 0.25, "tax_withheld": ...}],
  "insurance": [{"file": "...", "kind": "life" | "disability", "claimed_by": "...", "amount": ...}],
  "persons": {"primary": {"id": "...", "name": "..."}, "spouse": {"id": "...", "name": "..."} | null},
  "primary_selection": {"rule": "given" | "only_person" | "highest_income" | "none", "needs_confirmation": true | false},
  "warnings": ["..."]
}

The registered spouse is not printed on any document. With two people the script proposes the one with
the higher income and sets needs_confirmation; confirm with the user and pass --primary <ID>.
"""

import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path

try:
    import pdfplumber
except ImportError:
    print("ERROR: pdfplumber not installed. Run: pip install pdfplumber", file=sys.stderr)
    sys.exit(1)


def try_fix_encoding(text: str) -> str:
    """Fix garbled Hebrew text encoded as Latin-1 instead of CP1255."""
    high_latin = sum(1 for c in text if '\x80' <= c <= '\xff')
    hebrew = sum(1 for c in text if '֐' <= c <= '׿')
    if high_latin > hebrew and high_latin > 20:
        try:
            fixed = text.encode('latin-1').decode('cp1255')
            return fixed
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return text


def _reverse_word(word: str) -> str:
    """Reverse a visual-order word, leaving digit runs glued to it ("102-מסלול") as they were."""
    return re.sub(r'\d[\d.,/]*\d', lambda m: m.group()[::-1], word[::-1])


def reverse_hebrew_words(text: str) -> str:
    """Reverse visual-order Hebrew text to logical order."""
    hebrew = sum(1 for c in text if '֐' <= c <= '׿')
    if hebrew < 10:
        return text
    lines = text.split('\n')
    result = []
    for line in lines:
        words = line.split()
        reversed_words = [_reverse_word(w) if any('֐' <= c <= '׿' for c in w) else w for w in words]
        result.append(' '.join(reversed_words))
    return '\n'.join(result)


def normalize_text(raw_text: str) -> str:
    """Normalize extracted PDF text: fix encoding, then reverse visual Hebrew if needed."""
    text = try_fix_encoding(raw_text)
    return reverse_hebrew_words(text)


def extract_pages(pdf_path: str) -> list:
    """Extract a PDF's text page by page, normalized. A page with no text (a scan) is ""."""
    pages = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text() or ""
                pages.append(normalize_text(text) if text.strip() else "")
    except Exception as e:
        print(f"WARNING: Could not read {pdf_path}: {e}", file=sys.stderr)
    return pages


# --- Shared line helpers -------------------------------------------------------------
#
# After normalization every Hebrew word reads correctly, but the words of a line are
# still in visual order ("הכנסה מס"), with the row's amount first. Match rows by the words
# they contain, and use _logical_lines() where a phrase or a sentence must be read.

_PHRASES = [('תיק', 'ניכויים'), ('מספר', 'זהות'), ('שם', 'המעביד'), ('מס', 'הכנסה'), ('טופס', '106'),
            ('טופס', '867'), ('לשנת', 'המס'), ('אנו', 'מאשרים'), ('רווח', 'הון'), ('ניכוי', 'מס'),
            ('אישור', 'מס'), ('מס', 'בשיעור'), ('נוכה', 'מס'), ('קופת', 'גמל'), ('ביטוח', 'חיים'), ('כי', 'העובד'),
            ('קבלה', 'מס'), ('קבלה', 'מספר'), ('קבלת', 'תרומה'), ('סעיף', '46')]
_LIMITED = r'בע["״\']+מ'


def _order_score(words: list) -> int:
    bare = [w.strip('.,:;()\'׳') for w in words]
    pairs = list(zip(bare, bare[1:]))
    score = sum((p in pairs) - (p[::-1] in pairs) for p in _PHRASES)
    if len(words) > 1 and re.fullmatch(_LIMITED, bare[0]):
        score -= 1                      # "Ltd." never opens a line
    return score


def _logical_lines(text: str) -> list:
    """Lines with their words in reading order. Lines that give no hint follow the document,
    and a document that gives none is taken as visual order, which is what pdfplumber returns."""
    lines = [ln.split() for ln in text.split('\n')]
    scores = [_order_score(ln) for ln in lines]
    default = sum(scores) or -1
    return [' '.join(ln[::-1] if (sc or default) < 0 else ln) for ln, sc in zip(lines, scores)]


def _flat(text: str) -> str:
    return ' '.join(' '.join(_logical_lines(text)).split())


def _has_word(line: str, word: str) -> bool:
    return bool(re.search(rf'(?<![א-ת]){word}(?![א-ת])', line))


def _has_code(line: str, *codes: str) -> bool:
    """True if the line carries one of these form field codes, alone or as part of '086/045'."""
    return any(re.search(rf'(?<![\d.,\-]){c}(?!\d|[.,]\d)', line) for c in codes)


_NUMBER = re.compile(r'(?<![\d/.,\-%])(-?\d[\d,]*(?:\.\d+)?)(-(?=\s|$))?(?![\d/%]|[.,]\d)')
_CURRENCY = r'₪|ש["״]ח|NIS|ILS'


def _numbers(line: str, codes: tuple = ()) -> list:
    """Amounts on a line, as dicts. Leaves out dates, percentages, field codes and ID-like numbers."""
    # Money never has three decimals: "00.001,1" is a reversed 1,100.00.
    line = re.sub(r'(?<![\d.,])\d{2}\.\d{3}(?:,\d{3})*(?:,\d{1,3})?(?![\d.,])', lambda m: m.group()[::-1], line)
    line = re.sub(r'\d{1,4}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d[\d.]*\s?%|%\s?\d[\d.]*', lambda m: ' ' * len(m.group()), line)
    found = []
    for m in _NUMBER.finditer(line):
        token = m.group(1)
        digits = token.lstrip('-')
        formatted = '.' in digits or bool(re.search(r',\d{3}', digits))
        if not formatted and (digits in codes or len(digits) >= 7 or re.fullmatch(r'0\d+', digits)):
            continue
        value = float(token.replace(',', ''))
        near = line[max(0, m.start() - 5):m.start()] + '|' + line[m.end():m.end() + 5]
        found.append({"value": -value if m.group(2) else value, "start": m.start(), "end": m.end(),
                      "formatted": formatted,
                      "currency": bool(re.search(rf'(?:{_CURRENCY})\s*\||\|\s*(?:{_CURRENCY})', near))})
    return found


def _row_amount(line: str) -> float | None:
    """Amount of an "<amount> <description> <field>" row, or of the same row laid out field first."""
    m = re.match(r'\s*(?!0\d)(\d[\d,]*(?:\.\d+)?)(?![\d/]|[.,]\d|-\d)', line)
    if not m and re.match(r'\s*(?:\d{3}\s*/\s*\d{3}|0\d{2})\s', line):
        m = re.search(r'\s(?!0\d)(\d[\d,]*(?:\.\d+)?)\s*$', line)
    return float(m.group(1).replace(',', '')) if m else None


def _rate_on_line(line: str) -> float | None:
    m = re.search(r'(\d{1,2}(?:\.\d+)?)\s?%|%\s?(\d{1,2}(?:\.\d+)?)', line)
    return round(float(m.group(1) or m.group(2)) / 100, 4) if m else None


def _valid_date(text: str) -> str:
    """First real calendar date in the text, as printed, or ""."""
    for m in re.finditer(r'(?<![\d.,/])(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?![\d/]|[.,]\d)', text):
        year = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        try:
            datetime(year, int(m.group(2)), int(m.group(1)))
        except ValueError:
            continue
        if 1990 <= year <= date.today().year + 1:
            return m.group()
    return ""


# --- Israeli ID ------------------------------------------------------------------------

def is_valid_israeli_id(number: str) -> bool:
    """Check digit of a 9-digit Israeli ID."""
    if not re.fullmatch(r'\d{9}', number) or number == '0' * 9:
        return False
    total = 0
    for i, d in enumerate(number):
        n = int(d) * (1 + i % 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


_ID_LABEL = r'ת\.\s?ז|(?<![א-ת])ת["״]?ז(?![א-ת])|(?:מספר|מס[\'.]?|תעודת)\s*זהות'
_DEDUCTION_FILE = r'תיק\s*(?:ה)?ניכויים'
_OTHER_ENTITY = r'חברה|ח\.?פ|ע\.?מ|ע\.?ר|מעביד|מעסיק|תאגיד'


def _ids_on_line(line: str) -> list:
    ids = [m.group().replace('-', '').zfill(9)
           for m in re.finditer(r'(?<![\d/.,\-])(?:\d{7,8}-\d|\d{7,9})(?!\d|[/.,\-]\d)', line)]
    return [i for i in ids if is_valid_israeli_id(i)]


def find_person_ids(text: str) -> tuple:
    """Return (ids, source): valid IDs printed next to a ת.ז / מספר זהות label.

    An employer's תיק ניכויים also has 9 digits and sits near the employee block, so a line
    with that label is never used, and neither is its number when it shows up elsewhere.
    With no labelled ID, a single unlabelled valid number is returned as source "unlabelled".
    """
    lines = _logical_lines(text)
    usable = [ln for ln in lines if not re.search(_DEDUCTION_FILE, ln)]
    banned = {i for ln in lines if re.search(_DEDUCTION_FILE, ln) and not re.search(_ID_LABEL, ln)
              for i in _ids_on_line(ln)}

    labelled = []
    for pos, ln in enumerate(usable):
        if not re.search(_ID_LABEL, ln):
            continue
        ids = _ids_on_line(ln)
        if not ids and not re.search(r'\d{7,}', ln) and pos + 1 < len(usable):
            ids = _ids_on_line(usable[pos + 1])         # label in a table header, value below it
        labelled += [i for i in ids if i not in banned and i not in labelled]
    if labelled:
        return labelled, "labelled"

    # Company numbers (5…) share the check digit and deduction files start with 9.
    loose = {i for ln in usable if not re.search(_OTHER_ENTITY, ln) for i in _ids_on_line(ln)
             if i not in banned and i[0] not in '59'}
    return (list(loose), "unlabelled") if len(loose) == 1 else ([], "unknown")


_GEMEL_SENTENCE = re.compile(r'רי?ווחים בגובה\D{0,12}(\d[\d,]*(?:\.\d+)?)\D{0,12}נוכה מס בשיעור של\D{0,4}(\d+(?:\.\d+)?)'
                             r'\D{0,12}בסך\D{0,8}(\d[\d,]*(?:\.\d+)?)')


# --- Classification ----------------------------------------------------------------------

def classify_document(text: str, filename: str) -> str:
    """Classify a document based on its text content."""
    flat = _flat(text)
    is_106 = re.search(r'טופס\s*106|106\s*טופס|דוח\s*שנתי\s*למעביד|סיכום\s*שנתי', text) or 'טופס 106' in flat
    if not is_106:
        # Specific certificates first: their wording also matches the generic patterns below.
        if re.search(r'אישור מס על (?:תשלום פרמי|הפקדות)[^.]{0,60}פוליס', flat):
            return "insurance"
        if _GEMEL_SENTENCE.search(flat):
            return "gemel_withdrawal"
        if re.search(r'טופס\s*867', flat) or (re.search(r'ניכוי מס במקור', flat) and re.search(r'(?<!\d)867(?!\d)', flat)):
            return "form_867"
    if is_106:
        return "form_106"
    if re.search(r'סעיף\s*46|46\s*סעיף|תרומה|תרומות|קבלה|קבלת', text):
        return "donation"
    if re.search(r'867|רווח\s*הון|הון\s*רווח|ניירות\s*ערך|ערך\s*ניירות|דוח.*ברוקר', text):
        return "brokerage"
    if re.search(r'קופת\s*גמל|גמל\s*קופת|פנסי|ביטוח\s*מנהלים|קרן\s*השתלמות|השתלמות\s*קרן', text):
        return "pension"
    return "unknown"


def extract_form_106(text: str, filename: str) -> dict:
    """Extract fields from a Form 106 PDF."""
    data = {
        "file": filename,
        "person_id": "",
        "person_name": "",
        "employer_name": "",
        "employer_id": "",
        "gross_salary": 0.0,
        "tax_withheld": 0.0,
        "bituach_leumi": 0.0,
        "health_tax": 0.0,
        "pension_employee": 0.0,
        "pension_employer": 0.0,
        "keren_hishtalmut_employee": 0.0,
        "keren_hishtalmut_employer": 0.0,
        "keren_hishtalmut_salary": 0.0,
        "insured_income": 0.0,
        "life_insurance": 0.0,
        "section_45a_credit": 0.0,
        "section_102_work_income": 0.0,
        "section_102_capital_gain": 0.0,
        "section_102_capital_gain_tax": 0.0,
        "employer_other_credits": 0.0,
    }

    # Concatenated layout: "NAMEת.זDIGITS".
    name_match = re.search(r'([֐-׿]+[֐-׿\s]*?)ת\.?ז\.?\s*:?\s*\d{7,9}', text)
    if name_match:
        data["person_name"] = name_match.group(1).strip()

    ids, data["person_id_source"] = find_person_ids(text)
    data["person_id"] = ids[0] if ids else ""

    # Company/employer ID
    emp_id_match = re.search(r'חברה\s*:?\s*(\d+)', text)
    if emp_id_match:
        data["employer_id"] = emp_id_match.group(1)

    # Employer name: find "בע"מ" on a single line, skip processing companies
    for line in text.split('\n'):
        bam_match = re.search(r'(\S+בע"מ)', line)
        if bam_match:
            candidate = bam_match.group(1)
            if 'חילן' not in candidate and 'עיבוד' not in candidate:
                data["employer_name"] = candidate
                break
    if not data["employer_name"]:
        emp_name = re.search(r'שם\s*המעביד\s*:?\s*(.+?)(?:\n|$)', text)
        if emp_name:
            data["employer_name"] = emp_name.group(1).strip()

    # Nekudot zikui already applied by employer
    nz_match = re.search(r'([\d,]+)\s*ערך\s*נקודות\s*זיכוי|ערכנקודותזיכוי', text)
    if nz_match:
        try:
            data["nekudot_zikui_employer_nis"] = float(nz_match.group(1).replace(",", ""))
        except (ValueError, AttributeError):
            pass

    # Form 106 field codes (number BEFORE label pattern: "AMOUNT LABEL CODE")
    field_code_patterns = {
        "gross_salary": [r'([\d,]+)\s*משכורת\s*\d+'],
        "tax_withheld": [r'([\d,]+)\s*מס\s*הכנסה\s*\d+', r'([\d,]+)\s*מסהכנסה\s*\d+'],
        "bituach_leumi": [r'([\d,]+)\s*דמי\s*ביטוח\s*לאומי', r'([\d,]+)\s*דמיביטוחלאומי'],
        "health_tax": [r'([\d,]+)\s*דמי\s*ביטוח\s*בריאות', r'([\d,]+)\s*דמיביטוחבריאות'],
        "pension_employee": [r'([\d,]+)\s*ניכוי\s*לקופות', r'([\d,]+)\s*ניכוילקופות'],
    }

    for field, patterns in field_code_patterns.items():
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                value_str = match.group(1).replace(",", "")
                try:
                    data[field] = float(value_str)
                except ValueError:
                    pass
                break

    # Fallback: label THEN number patterns (standard format)
    if data["gross_salary"] == 0:
        fallback = {
            "gross_salary": [r'שכר\s*ברוטו.*?([\d,]+)', r'הכנסת?\s*עבודה.*?([\d,]+)'],
            "tax_withheld": [r'מס\s*שנוכה.*?([\d,]+)', r'ניכוי\s*מס.*?([\d,]+)'],
            "bituach_leumi": [r'ביטוח\s*לאומי.*?([\d,]+)'],
            "health_tax": [r'מס\s*בריאות.*?([\d,]+)', r'בריאות.*?([\d,]+)'],
        }
        for field, patterns in fallback.items():
            if data[field] == 0:
                for pattern in patterns:
                    match = re.search(pattern, text)
                    if match:
                        value_str = match.group(1).replace(",", "")
                        try:
                            data[field] = float(value_str)
                        except ValueError:
                            pass
                        break

    # Pension: sum קופ"ג לקצבה employer contributions
    pension_employer_total = 0
    for m in re.finditer(r'([\d,]+)\s+([\d,]+)\s+[\d.]+%\s+[\d,]+\s+קופ"?ג\s*לקצבה|קופ"גלקצבה', text):
        try:
            pension_employer_total += float(m.group(2).replace(",", ""))
        except (ValueError, AttributeError):
            pass
    if pension_employer_total > 0:
        data["pension_employer"] = pension_employer_total

    # Field-code anchors for both readable and garbled text.
    # These match "AMOUNT label CODE" where CODE is e.g. "219/218" or "245/244".
    field_code_extra = {
        "keren_hishtalmut_salary": r'219/218',
        "insured_income": r'245/244',
        "life_insurance": r'081\s*,\s*036|036\s*,\s*081',
    }
    for field, code_pat in field_code_extra.items():
        if data[field] == 0:
            for line in text.split('\n'):
                if re.search(code_pat, line):
                    m = re.match(r'\s*([\d,]+)', line)
                    if m:
                        try:
                            data[field] = float(m.group(1).replace(",", ""))
                        except ValueError:
                            pass
                    break

    # Structured "סעיף / שדה" table fallback (e.g. the מלם שכר payroll format).
    _apply_structured_106(text, data)

    # "<amount> <description> <field>" rows, last: they carry the field code, so they win.
    _apply_field_rows(text, data)
    _apply_names(text, data)

    return data


def _apply_field_rows(text: str, data: dict) -> None:
    """Read 106 rows by field code and words, including the §102 and credit rows.

    The first matching row wins, so a second copy of the form in the file is not added twice.
    """
    rows = {}
    for line in text.split('\n'):
        amount = _row_amount(line)
        if amount is None or re.search(r'מזה|מתוכם', line):
            continue
        tax = _has_word(line, 'מס')
        gain = re.search(r'רי?ווח', line) and 'הון' in line
        key = None
        if re.search(r'172\s*/\s*158|158\s*/\s*172', line):
            benefit = _has_code(line, '102') and re.search(r'הטבה|מסלול', line)
            key = "section_102_work_income" if benefit else "gross_salary"
        elif gain and tax and _has_code(line, '042'):
            key = "section_102_capital_gain_tax"
        elif gain and not tax and 'נייר' in line and 'שיעור' not in line:
            key = "section_102_capital_gain"
        elif tax and 'הכנסה' in line and _has_code(line, '042'):
            key = "tax_withheld"
        elif re.search(r'086\s*[,/]\s*045|045\s*[,/]\s*086', line):
            key = "pension_employee"
        elif re.search(r'248\s*/\s*249|249\s*/\s*248', line) and not data["pension_employer"]:
            key = "pension_employer"
        elif 'זיכויים' in line and 'אחרים' in line:
            key = "employer_other_credits"
        elif all(_has_word(line, w) for w in ('ערך', 'נקודות', 'זיכוי')):
            key = "nekudot_zikui_employer_nis"
            points = [n["value"] for n in _numbers(line)[1:] if n["value"] <= 60]
            if key not in rows and points:
                data["nekudot_zikui_points"] = points[0]
        if key:
            rows.setdefault(key, amount)
    data.update(rows)

    # Field 158 is salary plus the §102 work-income benefit; the form prints them as two rows.
    if "section_102_work_income" in rows:
        data["gross_salary"] += rows["section_102_work_income"]


def _apply_names(text: str, data: dict) -> None:
    """Employee and employer names from label phrases, when no other layout supplied them."""
    lines = _logical_lines(text)
    if not data["person_name"]:
        for ln in lines:
            m = re.search(rf'(?:כי\s+)?העובדת?(?:/ת)?\s*:?\s*([א-ת][א-ת\'"״\- ]+?)\s*,?\s*(?:{_ID_LABEL}|\d|$)', ln) \
                if 'מאשרים' in ln else None
            m = m or re.search(rf'^([א-ת][א-ת\'"״\- ]+?)\s*,?\s*(?:{_ID_LABEL})', ln)
            name = re.sub(r'^(?:שם\s+)?(?:העובדת?|פרטי)\s*:?\s*', '', m.group(1)).strip() if m else ""
            if len(name.split()) >= 2:
                data["person_name"] = name
                break
    if not data["employer_name"]:
        for ln in lines:
            m = re.search(rf'([א-תA-Za-z][^:\d]*?)\s+{_LIMITED}', ln)
            if m and 'חילן' not in ln and 'עיבוד' not in ln:
                name = re.sub(r'^(?:שם\s+)?ה?(?:מעביד|מעסיק)\s*', '', m.group(1)).strip()
                data["employer_name"] = f'{name} בע"מ'
                break


def _amount_on_line(text: str, line_pattern: str) -> float | None:
    """Return the leading numeric amount of the first line matching line_pattern.

    Structured Form 106 rows put the amount first: "12,345 <label> [field code]".
    The Hebrew label words may be in visual (reversed) order, so callers should
    anchor on a field code or on individual words rather than a fixed phrase.
    """
    for line in text.split('\n'):
        if not re.search(line_pattern, line):
            continue
        m = re.match(r'\s*([\d,]+)(?:\.\d+)?\b', line)
        if m:
            try:
                return float(m.group(1).replace(",", ""))
            except ValueError:
                continue
    return None


def _words_anywhere(*words: str) -> str:
    """Build a pattern requiring all words on a line, in any order."""
    return "".join(rf'(?=[^\n]*{re.escape(w)})' for w in words)


def _apply_structured_106(text: str, data: dict) -> None:
    """Fill missing Form 106 fields from a labeled 'סעיף / שדה' table."""
    if not re.search(r'סעיף\s*/\s*שדה|שדה\s*/\s*סעיף', text):
        return

    # The structured table is authoritative for this format, so overwrite any
    # values the loose text patterns may have picked up from other lines.
    anchors = {
        # Field codes are the most reliable anchors (immune to Hebrew word order).
        "gross_salary": r'172/158',
        "pension_employee": r'086\s*,\s*045|045\s*,\s*086',
        "pension_employer": r'249/248',
        "keren_hishtalmut_salary": r'219/218',
        "insured_income": r'245/244',
        "life_insurance": r'081\s*,\s*036|036\s*,\s*081',
        # Word-set anchors for rows without a stable code.
        "tax_withheld": _words_anywhere('הכנסה', 'שנוכה', 'במקור'),
        "bituach_leumi": _words_anywhere('ביטוח', 'לאומי')
            + r'(?=[^\n]*\.\s*נ|[^\n]*נ\s*\.)',
        "health_tax": _words_anywhere('ביטוח', 'בריאות')
            + r'(?=[^\n]*\.\s*נ|[^\n]*נ\s*\.)',
    }
    for field, pattern in anchors.items():
        value = _amount_on_line(text, pattern)
        if value is not None:
            # Don't overwrite pension_employer from the detailed table sum
            # (field 249/248 on some 106s includes severance/pitsuyim).
            if field == "pension_employer" and data[field] > 0:
                continue
            data[field] = value

    # נקודות זיכוי credit applied by the employer (NIS). Anchor on "על פי" so we
    # don't match the month-column header row that also contains "נקודות".
    nz = _amount_on_line(text, _words_anywhere('זיכוי', 'נקודות', 'פי'))
    if nz is not None:
        data["nekudot_zikui_employer_nis"] = nz

    # Section 45A credit applied by employer.
    s45a = _amount_on_line(text, r'45\s*א|א\s*45')
    if s45a is not None:
        data["section_45a_credit"] = s45a

    # The header line carrying מעסיק: / עובד: is in visual (reversed) word order.
    # Reversing its words restores logical order for clean field extraction.
    header = None
    for line in text.split('\n'):
        if 'מעסיק' in line and 'עובד' in line and re.search(r'ת\.?\s*ז', line):
            header = ' '.join(line.split()[::-1])
            break

    if header:
        # "מעסיק:שם המעסיק בע"מ" → employer name (up to end / next label).
        emp = re.search(r'מעסיק\s*:?\s*(.+?)\s*$', header)
        if emp and not data["employer_name"]:
            data["employer_name"] = emp.group(1).strip()

        # "עובד:לוי ישראל[מספר]" → name (stop at מספר / ת.ז).
        nm = re.search(r'עובד\s*:?\s*(.+?)(?:מספר|\s*ת\.?\s*ז|$)', header)
        if nm:
            name = nm.group(1).strip()
            if name:
                data["person_name"] = name


def _looks_like_year(value: float) -> bool:
    """True if a number looks like a calendar year (2020-2030) rather than an amount."""
    return value == int(value) and 2020 <= value <= 2030


_TOTAL = r'סה["״\']*כ|סך\s*הכל|הכל\s*סך'
_SUM = r'(?<![א-ת])ה?סכום(?![א-ת])'
_RECEIPT_NUMBER = r'קבל(?:ה|ת\s+תרומה)[ \t]*(?:מס[\'׳.]*|מספר)?[ \t]*:?[ \t]*(\d{2,})'


def _labelled_amount(lines: list, label: str) -> float | None:
    """Largest amount on the lines carrying `label`, or alone on the line right below one."""
    amounts = []
    for i, ln in enumerate(lines):
        m = re.search(label, ln)
        if not m:
            continue
        nums = _numbers(ln)
        if not nums and i + 1 < len(lines) and not re.search(r'[א-תA-Za-z]', re.sub(_CURRENCY, '', lines[i + 1])):
            nums = _numbers(lines[i + 1])
        # Prefer a number marked as money over a count or a reference number on the same line.
        for kind in ("currency", "formatted"):
            nums = [n for n in nums if n[kind]] or nums
        nums = [n for n in nums if n["value"] > 0 and (n["currency"] or n["formatted"] or not _looks_like_year(n["value"]))]
        if nums:
            amounts.append(min(nums, key=lambda n: min(abs(n["start"] - m.end()), abs(m.start() - n["end"])))["value"])
    return max(amounts) if amounts else None


def find_receipt_total(text: str) -> float | None:
    """Total of one receipt: a סה"כ line, else a סכום line, else a line whose only number is a ₪ amount.

    Never a number from a free-text line: a receipt description can open with a project code
    ("<code> <campaign name>") that is far larger than the donation.
    """
    lines = [ln for ln in text.split('\n') if ln.strip()]
    for label in (_TOTAL, _SUM):
        amount = _labelled_amount(lines, label)
        if amount is not None:
            return amount
    money = [nums[0]["value"] for nums in map(_numbers, lines)
             if len(nums) == 1 and nums[0]["currency"] and nums[0]["value"] > 0]
    return max(money) if money else None


def _receipt_number(text: str) -> str:
    m = re.search(_RECEIPT_NUMBER, '\n'.join(_logical_lines(text)))
    return m.group(1) if m else ""


def _amuta_id(text: str) -> str:
    """Registration number of the institution (ע.ר / ח.פ / מלכ"ר), before or after its marker."""
    marker = r'ע\.?ר/ח\.?פ|ע\.?ר|ע"ר|ח\.?פ|מלכ"ר|עמותה/חל"צ'
    m = re.search(rf'(?:{marker})\s*[:/]?\s*(\d{{8,9}})', text) or re.search(rf'(\d{{8,9}})\s*[-:]?\s*(?:{marker})', text)
    return m.group(1) if m else ""


def _is_summary_page(text: str) -> bool:
    """True for a table that lists several receipts, as opposed to a receipt."""
    flat = _flat(text)
    if _receipt_number(text) or re.search(r'מרכזת', flat):
        return False
    rows = [ln for ln in text.split('\n') if _numbers(ln) and re.search(r'[א-ת]', ln) and not re.search(_TOTAL, ln)]
    return len(rows) >= 2 and bool(re.search(r'(?:סיכום|ריכוז|רשימת|טבלת|פירוט)\s+(?:ה?תרומות|ה?קבלות)', flat)
                                   or re.search(_TOTAL, text))


def _continues(last: str, text: str) -> bool:
    """True if a page belongs to the receipt before it rather than starting a new one."""
    last_total, total = find_receipt_total(last), find_receipt_total(text)
    number = _receipt_number(text)
    if not number:
        return total is None or last_total is None
    # Same number and same total is a repeated copy, which extract_donations drops with a warning.
    return number == _receipt_number(last) and total != last_total \
        and _amuta_id(text) in ("", _amuta_id(last))


def split_receipts(pages: list) -> tuple:
    """Split a donation file into receipts. Returns (receipts, summary_total | None, has_summary).

    Each receipt is {"text", "page"}. A page without a total or a receipt number of its own
    continues the receipt before it.
    """
    receipts, summary_total, has_summary = [], None, False
    for number, text in enumerate(pages, 1):
        if number == 1 and len(pages) > 1 and _is_summary_page(text):
            has_summary, summary_total = True, find_receipt_total(text)
            continue
        last = receipts[-1]["text"] if receipts else ""
        if last.strip() and text.strip() and _continues(last, text):
            receipts[-1]["text"] += "\n" + text
        else:
            receipts.append({"text": text, "page": number})
    return receipts, summary_total, has_summary


def _receipt_date(text: str) -> str:
    """The receipt's own date, not the date of a charge listed on it."""
    lines = _logical_lines(text)
    without_amounts = [ln for ln in lines if not _numbers(ln) or _receipt_number(ln)]
    labelled = [ln for ln in without_amounts if 'תאריך' in ln]
    for group in (labelled, without_amounts, lines):
        found = next(filter(None, map(_valid_date, group)), "")
        if found:
            return found
    return ""


def extract_donation(text: str, filename: str) -> dict:
    """Extract fields from one donation receipt."""
    data = {
        "file": filename,
        "institution": "",
        "amuta_id": _amuta_id(text),
        "amount": find_receipt_total(text) or 0.0,
        "date": _receipt_date(text),
        "receipt_number": _receipt_number(text),
        "section_46_number": "",
        "section_46": False,
    }

    lines = [ln.strip() for ln in text.split('\n') if ln.strip()]

    # Section 46 recognition (handles both word orders)
    if re.search(r'סעיף\s*46|46\s*סעיף', text):
        data["section_46"] = True
        s46_num = re.search(r'(?:סעיף\s*46|46\s*סעיף).*?(\d{5,})', text)
        if s46_num:
            data["section_46_number"] = s46_num.group(1)

    # --- Institution name ---
    data["institution"] = _extract_institution(lines, text)

    return data


def _extract_institution(lines: list, text: str) -> str:
    """Extract the donating institution's name, excluding the donor and the signing service."""
    donor_markers = ('לכבוד', 'עבור')
    noise = ('smartbee', 'tranzila', 'ע"י', 'ונחתם', 'הופק', 'ממוחשב',
             'מסמך', 'דוא"ל', 'טלפון', 'דיגיטלית', 'page ', 'מקור')

    def is_noise(s: str) -> bool:
        low = s.lower()
        return any(n.lower() in low for n in noise)

    # 1. מאת: line names the institution (opposite of לכבוד:). In visual-order
    #    text the name can appear before OR after the מאת: marker.
    for i, ln in enumerate(lines):
        if 'מאת:' in ln:
            before, after = ln.split('מאת:', 1)
            for candidate in (before.strip(), re.split(r'לכבוד', after)[0].strip()):
                if len(candidate) > 2 and not is_noise(candidate) \
                        and not any(m in candidate for m in donor_markers) \
                        and any('֐' <= c <= '׿' for c in candidate):
                    return candidate
            # Institution may sit on the next line.
            for nxt in lines[i + 1:i + 3]:
                if any('֐' <= c <= '׿' for c in nxt) and not is_noise(nxt) \
                        and not any(m in nxt for m in donor_markers) \
                        and not re.search(r'ע\.?ר|ח\.?פ|מלכ"ר', nxt):
                    return nxt

    # 2. Line carrying an עמותה/חל"צ / ע.ר marker — the org name is usually the
    #    first Hebrew line(s) above it.
    org_marker_idx = None
    for i, ln in enumerate(lines):
        if re.search(r'עמותה/חל"צ|ע\.?ר/ח\.?פ|ע\.?ר\b|ע"ר|מלכ"ר', ln):
            org_marker_idx = i
            break
    if org_marker_idx is not None:
        collected = []
        for ln in lines[:org_marker_idx]:
            if not any('֐' <= c <= '׿' for c in ln):
                continue
            if is_noise(ln) or any(m in ln for m in donor_markers):
                continue
            collected.append(ln)
        if collected:
            name = collected[0]
            # Some org names spill onto a second short line (e.g. a surname).
            if len(collected) > 1 and len(collected[1]) <= 12:
                name = f"{name} ({collected[1]})"
            return name

    # 3. Fallback: first Hebrew, non-noise, non-donor line.
    for ln in lines:
        if any('֐' <= c <= '׿' for c in ln) and not is_noise(ln) \
                and not any(m in ln for m in donor_markers) and 2 < len(ln) < 80:
            return ln

    return ""


def extract_brokerage(text: str, filename: str) -> list:
    """Extract capital gains transactions from a brokerage statement."""
    transactions = []
    rows = re.findall(
        r'(\S+)\s+(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})\s+(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})\s+([\d,]+\.?\d*)\s+([\d,]+\.?\d*)',
        text
    )
    for row in rows:
        security, buy_date, sell_date, buy_price_s, sell_price_s = row
        buy_price = float(buy_price_s.replace(",", ""))
        sell_price = float(sell_price_s.replace(",", ""))
        transactions.append({
            "security": security,
            "buy_date": buy_date,
            "sell_date": sell_date,
            "buy_price": buy_price,
            "sell_price": sell_price,
            "gain_loss": sell_price - buy_price,
            "file": filename,
        })
    return transactions


def extract_form_867(text: str, filename: str, warn) -> dict | None:
    """Extract a bank's Form 867: income by field and rate, turnover and tax withheld.

    Rows are matched by the 1301 field code printed on them. Different amounts for the same field
    and rate add up, unless a total row is printed; a repeated amount is taken as a copy of the
    same row. A row labelled only as a loss is negative even when printed without a sign.
    None if no row was read.
    """
    rows = {}
    codes = ('13', '078', '043', '040', '141', '256')
    for line in text.split('\n'):
        nums = _numbers(line, codes)
        if not nums:
            continue
        nums = [n for n in nums if n["formatted"]] or nums
        amount, rate = nums[0]["value"], _rate_on_line(line)
        if _has_code(line, '043'):
            key = ("tax_withheld_043", "", None)
        elif _has_code(line, '040'):
            key = ("tax_withheld_040", "", None)
        elif _has_code(line, '256'):
            key = ("turnover", "", None)
        elif _has_code(line, '141'):
            key = ("dividends", '141', rate or 0.25)
        elif _has_code(line, '078'):
            key = ("interest", '078', 0.15)
        elif 'ריבית' in line and rate and 'נוכה' not in line:
            key = ("interest", "", rate)
        elif re.search(r'רי?ווח|הפסד', line) and 'הון' in line and (_has_code(line, '13') or rate) and 'נוכה' not in line:
            key = ("capital_gains", '13' if _has_code(line, '13') else '', rate or 0.25)
            if not re.search(r'רי?ווח', line):
                amount = -abs(amount)
        else:
            continue
        amounts = rows.setdefault(key, {True: [], False: []})[bool(re.search(_TOTAL, line))]
        if amount in amounts:
            warn(f"{filename}: {amount:,.2f} appears twice for {' '.join(filter(None, key[:2]))} — "
                 f"counted once; check that it is a copy")
        else:
            amounts.append(amount)
    if not rows:
        return None

    amounts = {key: round(sum(found[True] or found[False]), 2) for key, found in rows.items()}

    # A summary can omit the field code printed on the detail rows (13 for gains, 078 for interest).
    for kind, code, rate in rows:
        key = (kind, "", rate)
        if not code or key not in rows or not rows[key][True]:
            continue
        total = amounts.pop(key)
        if rows[key][False]:
            amounts[key] = round(sum(rows[key][False]), 2)
        details = round(amounts[kind, code, rate] + amounts.get(key, 0), 2)
        if total != details or len(rows[key][True]) > 1:
            warn(f"{filename}: check uncoded total for {kind} at {rate:.0%} manually — "
                 f"used detail rows ({details:,.2f}) instead of totals ({total:,.2f})")

    def items(kind, code_name):
        return [{code_name: code, "rate": rate, "amount": amount}
                for (k, code, rate), amount in amounts.items() if k == kind]
    return {
        "file": filename,
        "person_ids": find_person_ids(text)[0],
        "interest": items("interest", "field"),
        "dividends": items("dividends", "field"),
        "capital_gains": items("capital_gains", "code"),
        **{k: amounts.get((k, "", None), 0.0) for k in ("turnover", "tax_withheld_040", "tax_withheld_043")},
    }


def extract_gemel_withdrawal(text: str, filename: str) -> dict:
    """Extract the real gain (field 157) and the tax withheld from a קופת גמל להשקעה withdrawal letter."""
    m = _GEMEL_SENTENCE.search(_flat(text))
    gain, rate, tax = (float(g.replace(',', '')) for g in m.groups())
    return {"file": filename, "person_ids": find_person_ids(text)[0], "field": "157",
            "real_gain": gain, "rate": round(rate / 100, 4), "tax_withheld": tax}


# Life premiums give a §45א credit. Loss-of-earning-capacity premiums are a deduction instead.
_INSURANCE_FIELDS = {"life": ('036', '081'), "disability": ('112', '113', '206', '207')}


def extract_insurance(text: str, filename: str) -> list:
    """Extract premiums from an insurer's annual tax certificate, by 1301 field."""
    lines = _logical_lines(text)
    insured = '\n'.join(ln for ln in lines if 'מבוטח' in ln)
    ids = find_person_ids(insured)[0] or find_person_ids(text)[0]
    insurer = next((m.group().strip() for m in (re.search(r'[א-ת][א-ת\'"״ ]*חברה לביטוח', ln) for ln in lines) if m), "")
    policies = []
    for kind, codes in _INSURANCE_FIELDS.items():
        rows = []
        for line in lines:
            nums = _numbers(line, codes) if _has_code(line, *codes) else []
            if nums:
                nums = [n for n in nums if n["formatted"] or n["currency"]] or nums
                rows.append((bool(re.search(_TOTAL, line)), nums[-1]["value"]))
        totals = [v for is_total, v in rows if is_total]
        # One premium can be printed twice, once per field (036 registered, 081 spouse).
        amount = max(totals) if totals else sum({v for _, v in rows})
        if amount > 0:
            policies.append({"file": filename, "kind": kind, "type": "ביטוח חיים" if kind == "life" else "אובדן כושר עבודה",
                             "insurer": insurer, "claimed_by": ids[0] if ids else "",
                             "fields": '/'.join(codes), "amount": round(amount, 2)})
    return policies


def extract_donations(pages: list, filename: str, warn) -> tuple:
    """Extract every receipt in a donation file, and check them against its summary table."""
    receipts, summary_total, has_summary = split_receipts(pages)
    donations, seen = [], set()
    for receipt in receipts:
        d = extract_donation(receipt["text"], filename)
        d["page"] = receipt["page"]
        key = (d["receipt_number"], d["amount"], d["amuta_id"])
        if d["receipt_number"] and key in seen:
            warn(f"{filename}: page {d['page']} repeats receipt {d['receipt_number']} — counted once")
            continue
        seen.add(key)
        donations.append(d)
    if not has_summary:
        return donations, None
    receipts_total = round(sum(d["amount"] for d in donations), 2)
    match = summary_total is not None and abs(summary_total - receipts_total) < 1
    if not match:
        warn(f"{filename}: the summary table says {summary_total}, but its {len(donations)} receipts "
             f"add up to {receipts_total} — check every page")
    return donations, {"file": filename, "summary_total": summary_total, "receipts_total": receipts_total,
                       "receipts": len(donations), "match": match}


# 10% of a high salary still lets a five- or six-digit misread through, hence the fixed limit too.
LARGE_DONATION_SHARE, LARGE_DONATION = 0.10, 20_000


def flag_large_donations(result: dict, warn) -> None:
    """Mark any single donation too large to accept without asking the user."""
    salaries = [a["total_gross_salary"] for a in result["aggregated_106"].values() if a["total_gross_salary"] > 0]
    limit = min(LARGE_DONATION, max(salaries) * LARGE_DONATION_SHARE) if salaries else LARGE_DONATION
    for d in result["donations"]:
        if d["amount"] > limit:
            d["needs_confirmation"] = True
            warn(f"{d['file']} page {d.get('page')}: donation of {d['amount']:,.2f} is unusually large — "
                 f"confirm it with the user before calculating")


def choose_primary(forms: list, primary_id: str | None = None) -> tuple:
    """Pick the registered spouse by rule, never by file order. Returns (persons, selection)."""
    people = {}
    for f in forms:
        if f["person_id"]:
            p = people.setdefault(f["person_id"], {"id": f["person_id"], "name": "", "gross": 0})
            p["name"] = p["name"] or f.get("person_name", "")
            p["gross"] += f["gross_salary"]
    ranked = sorted(people.values(), key=lambda p: (-p["gross"], p["id"]))
    rule = "none" if not ranked else "only_person" if len(ranked) == 1 else "highest_income"
    if primary_id:
        primary_id = primary_id.zfill(9)
        if primary_id not in people:
            raise ValueError(f"--primary {primary_id} is not on any Form 106. Found: {', '.join(people) or 'none'}")
        ranked.sort(key=lambda p: p["id"] != primary_id)        # stable: the rest keep their order
        rule = "given"
    persons = [{"id": p["id"], "name": p["name"]} for p in ranked[:2]] + [None, None]
    return ({"primary": persons[0], "spouse": persons[1]},
            {"rule": rule, "needs_confirmation": rule == "highest_income"})


def _assign_owners(result: dict, warn) -> None:
    """Decide whose return each 867 / גמל certificate counts in, so a joint one is not counted twice."""
    primary = (result["persons"]["primary"] or {}).get("id", "")
    spouse = (result["persons"]["spouse"] or {}).get("id", "")
    for doc in result["form_867"] + result["gemel_withdrawals"]:
        ids = doc["person_ids"]
        doc["counted_for"] = spouse if spouse and spouse in ids and primary not in ids else primary
        if len(ids) > 1:
            warn(f"{doc['file']}: joint account — counted in full for {primary or 'the primary filer'}; "
                 f"change counted_for if it belongs to the other spouse")
        elif primary and doc["counted_for"] not in ids:
            warn(f"{doc['file']}: no known owner ID — counted for {primary}")


def parse_folder(folder_path: str, tax_year: str, primary_id: str | None = None) -> dict:
    """Parse all documents in the folder and return structured data."""
    result = {
        "tax_year": tax_year,
        "folder": folder_path,
        "files": [],
        "form_106": [],
        "donations": [],
        "donation_checks": [],
        "brokerage": [],
        "form_867": [],
        "gemel_withdrawals": [],
        "insurance": [],
        "persons": {"primary": None, "spouse": None},
        "warnings": [],
    }

    warn = result["warnings"].append
    folder = Path(folder_path)
    pdf_files = sorted(f for f in folder.iterdir() if f.suffix.lower() == ".pdf")
    image_exts = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
    image_files = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in image_exts
    )
    if not pdf_files and not image_files:
        print(f"WARNING: No PDF or image files found in {folder_path}", file=sys.stderr)

    # Image documents (e.g. photographed donation receipts) can't be text-parsed
    # here — flag them for manual data entry but keep them in the output.
    for img_path in image_files:
        result["files"].append({
            "path": img_path.name, "type": "unknown",
            "status": "manual", "reason": "Image file — requires manual data entry",
        })

    def add_file(name, doc_type, extracted, missing="no figures were read — enter them manually"):
        """Record a file as used only if something was read from it."""
        result["files"].append({"path": name, "type": doc_type, "status": "used" if extracted else "manual",
                                "reason": "" if extracted else f"Recognized, but {missing}"})
        if not extracted:
            warn(f"{name}: recognized as {doc_type}, but {missing}")

    for pdf_path in pdf_files:
        filename = pdf_path.name
        pages = extract_pages(str(pdf_path))
        text = "\n".join(pages)

        if not text.strip():
            result["files"].append({
                "path": filename, "type": "unknown",
                "status": "skipped", "reason": "Could not extract text (scanned PDF — OCR not available)"
            })
            continue
        for number, page in enumerate(pages, 1):
            if not page.strip():
                warn(f"{filename}: page {number} has no text (a scan) — read it visually")

        doc_type = classify_document(text, filename)

        if doc_type == "form_106":
            form_data = extract_form_106(text, filename)
            result["form_106"].append(form_data)
            result["files"].append({"path": filename, "type": "form_106", "status": "used", "reason": ""})
            if not form_data["person_id"]:
                warn(f"{filename}: no valid employee ID found — set person_id by hand, or this 106 is left out")
            elif form_data["person_id_source"] == "unlabelled":
                warn(f"{filename}: employee ID {form_data['person_id']} was not labelled — confirm it")

        elif doc_type == "donation":
            donations, check = extract_donations(pages, filename, warn)
            result["donations"].extend(donations)
            if check:
                result["donation_checks"].append(check)
            result["files"].append({"path": filename, "type": "donation", "status": "used", "reason": ""})

        elif doc_type in ("brokerage", "form_867"):
            cert = extract_form_867(text, filename, warn) if doc_type == "form_867" else None
            if cert:
                result["form_867"].append(cert)
            # A certificate's own gain line already sums its trades.
            trades = [] if cert and cert["capital_gains"] else extract_brokerage(text, filename)
            result["brokerage"].extend(trades)
            add_file(filename, doc_type, cert or trades)

        elif doc_type == "gemel_withdrawal":
            withdrawal = extract_gemel_withdrawal(text, filename)
            result["gemel_withdrawals"].append(withdrawal)
            add_file(filename, doc_type, withdrawal)

        elif doc_type == "insurance":
            policies = extract_insurance(text, filename)
            result["insurance"].extend(policies)
            add_file(filename, doc_type, policies)
            if policies and not policies[0]["claimed_by"]:
                warn(f"{filename}: no valid ID of the insured person — set claimed_by by hand")

        elif doc_type == "pension":
            result["files"].append({"path": filename, "type": "pension", "status": "used", "reason": "Pension data supplementary"})

        else:
            result["files"].append({"path": filename, "type": "unknown", "status": "skipped", "reason": "Not recognized as a tax document"})

    result["persons"], result["primary_selection"] = choose_primary(result["form_106"], primary_id)
    if result["primary_selection"]["needs_confirmation"]:
        warn("Two people found: ask who the registered spouse (בן זוג רשום) is and rerun with --primary <ID>. "
             "The higher earner was used for now")
    if len({f["person_id"] for f in result["form_106"] if f["person_id"]}) > 2:
        warn("Form 106s for more than two people: check every person_id")

    _assign_owners(result, warn)

    # Aggregate Form 106 data per person
    aggregated_106 = {}
    for form in result["form_106"]:
        pid = form["person_id"] or "unknown"
        if pid not in aggregated_106:
            aggregated_106[pid] = {
                "person_id": pid,
                "person_name": form["person_name"],
                "employers": [],
                "total_gross_salary": 0,
                "total_tax_withheld": 0,
                "total_bituach_leumi": 0,
                "total_health_tax": 0,
                "total_pension_employee": 0,
                "total_pension_employer": 0,
                "pension_employer_missing": [],
                "total_nekudot_zikui_employer_nis": 0,
                "total_keren_hishtalmut_salary": 0,
                "total_insured_income": 0,
                "total_life_insurance": 0,
                "total_section_45a_credit": 0,
                "total_section_102_work_income": 0,
                "total_section_102_capital_gain": 0,
                "total_section_102_capital_gain_tax": 0,
                "total_employer_other_credits": 0,
            }
        agg = aggregated_106[pid]
        agg["employers"].append(form["employer_name"] or form["file"])
        agg["total_gross_salary"] += form["gross_salary"]
        agg["total_tax_withheld"] += form["tax_withheld"]
        agg["total_bituach_leumi"] += form["bituach_leumi"]
        agg["total_health_tax"] += form["health_tax"]
        agg["total_pension_employee"] += form["pension_employee"]
        agg["total_pension_employer"] += form["pension_employer"]
        if form["pension_employee"] and not form["pension_employer"]:
            agg["pension_employer_missing"].append(form["file"])
        agg["total_nekudot_zikui_employer_nis"] += form.get("nekudot_zikui_employer_nis", 0)
        agg["total_keren_hishtalmut_salary"] += form.get("keren_hishtalmut_salary", 0)
        agg["total_insured_income"] += form.get("insured_income", 0)
        agg["total_life_insurance"] += form.get("life_insurance", 0)
        for key in ("section_45a_credit", "section_102_work_income", "section_102_capital_gain",
                    "section_102_capital_gain_tax", "employer_other_credits"):
            agg[f"total_{key}"] += form.get(key, 0)

    result["aggregated_106"] = aggregated_106

    flag_large_donations(result, warn)

    # Presentation-friendly donation summary.
    donation_summary = []
    index = 1
    for d in result["donations"]:
        notes = []
        if d["amount"] == 0:
            notes.append("Amount not found — manual entry needed")
        elif _looks_like_year(d["amount"]):
            notes.append("Amount may be wrong")
        if d.get("needs_confirmation"):
            notes.append("Unusually large — confirm the amount with the user")
        if not d.get("section_46"):
            notes.append("No Section 46 language found")
        if not d.get("institution"):
            notes.append("Institution not found")
        if not d.get("amuta_id"):
            notes.append("Amuta ID not found")
        donation_summary.append({
            "index": index,
            "file": d["file"],
            "page": d.get("page"),
            "institution": d.get("institution", ""),
            "amuta_id": d.get("amuta_id", ""),
            "amount": d["amount"],
            "date": d.get("date", ""),
            "section_46": d.get("section_46", False),
            "status": "parsed" if d["amount"] > 0 and not d.get("needs_confirmation") else "needs_review",
            "notes": "; ".join(notes),
        })
        index += 1

    for f in result["files"]:
        if f.get("status") == "manual" and f["type"] == "unknown":
            donation_summary.append({
                "index": index,
                "file": f["path"],
                "institution": "",
                "amuta_id": "",
                "amount": 0.0,
                "date": "",
                "section_46": False,
                "status": "manual",
                "notes": "Image file - manual entry needed",
            })
            index += 1

    result["donation_summary"] = donation_summary

    return result


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 parse_documents.py <folder_path> [--year YYYY] [--primary ID]", file=sys.stderr)
        sys.exit(1)

    folder = sys.argv[1]
    year = str(date.today().year - 1)
    if "--year" in sys.argv:
        idx = sys.argv.index("--year")
        if idx + 1 < len(sys.argv):
            year = sys.argv[idx + 1]

    if not os.path.isdir(folder):
        print(f"ERROR: {folder} is not a directory", file=sys.stderr)
        sys.exit(1)

    primary = None
    if "--primary" in sys.argv:
        idx = sys.argv.index("--primary")
        if idx + 1 < len(sys.argv):
            primary = sys.argv[idx + 1]

    try:
        result = parse_folder(folder, year, primary)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
    for w in result["warnings"]:
        print(f"WARNING: {w}", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2))
