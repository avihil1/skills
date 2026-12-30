#!/usr/bin/env python3
"""Self-check for the document parser.

Every document here is invented: made-up names, amounts and IDs, laid out like the real
forms. pdf() returns what pdfplumber gives for a right-to-left page: the words of a line in
visual order and each Hebrew word reversed. A row is written as (amount, description, field).

Run: python3 scripts/test_parser.py
"""
import contextlib
import io
import re
import tempfile
from pathlib import Path

import parse_documents as pd
from calculate_tax import calculate_capital_gains, capital_gain_transactions, load_tax_year_data

DANA, YOAV = "123456782", "876543216"       # synthetic, valid check digit
DEDUCTION_FILE = "912345675"                # also valid, so only its label can rule it out


def visual(text):
    """Logical Hebrew text as it comes out of a PDF."""
    return " ".join(pd._reverse_word(w) if re.search("[א-ת]", w) else w for w in reversed(text.split()))


def pdf(*lines):
    raw = [visual(ln) if isinstance(ln, str) else " ".join(filter(None, (ln[0], visual(ln[1]), ln[2])))
           for ln in lines]
    return pd.normalize_text("\n".join(raw))


def parse(docs, primary=None):
    """parse_folder over {filename: [page, ...]}."""
    original = pd.extract_pages
    with tempfile.TemporaryDirectory() as folder:
        for name in docs:
            (Path(folder) / name).touch()
        pd.extract_pages = lambda path: docs[Path(path).name]
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                return pd.parse_folder(folder, "2025", primary)
        finally:
            pd.extract_pages = original


def warned(result, text):
    return any(text in w for w in result["warnings"])


def plain_106(person_id, salary, deduction_file=DEDUCTION_FILE):
    """A non-Hilan 106 with the deduction file printed above the employee block."""
    return pdf(
        "טופס 106 לשנת המס 2025",
        "שם המעביד חברה לדוגמה בע\"מ",
        f"תיק ניכויים מס הכנסה {deduction_file}",
        f"מספר ת.ז. {person_id}",
        (salary, "משכורת", "172/158"),
        ("10,000", "מס הכנסה", "042"),
    )


HILAN = pdf(
    "חברת דוגמה בע\"מ תיק ניכויים " + DEDUCTION_FILE,
    "תעודה למשכורת ולניכויים במקום טופס 106 לשנת המס 2025",
    f"אנו מאשרים בזה, כי העובד דנה לדוגמה מספר זהות {DANA}",
    ("400,000", "משכורת", "172/158"),
    ("150,000", "שווי הטבה לפי סעיף 102-מסלול הכנסת עבודה", "172/158"),
    ("60,000", "רווח הון מנייר ערך", ""),
    ("15,000", "מס רווח הון מנייר ערך", "042"),
    ("170,000.00", "מס הכנסה", "042"),
    ("24,000", "ניכוי לקופות גמל לקצבה כ\"עמית שכיר\"", "086/045"),
    ("26,000", "הפרשות מעביד לקופות גמל לקצבה", "249/248"),
    ("400,000", "הכנסה מבוטחת", "245/244"),
    ("6,534", "ערך נקודות זיכוי 2.25", ""),
    ("5,000", "זיכויים אחרים שניתנו ע\"י המעסיק", ""),
)


def test_ids_and_primary():
    assert pd.is_valid_israeli_id(DANA) and not pd.is_valid_israeli_id("123456789")
    assert pd.is_valid_israeli_id(DEDUCTION_FILE), "the fixture must be ruled out by label, not check digit"

    # The same person at two employers stays one person, whichever deduction file is printed.
    r = parse({"a.pdf": [plain_106(YOAV, "100,000")], "b.pdf": [plain_106(DANA, "200,000")],
               "c.pdf": [plain_106(DANA, "50,000", "934567894")]})
    assert set(r["aggregated_106"]) == {DANA, YOAV}, r["aggregated_106"].keys()
    assert r["aggregated_106"][DANA]["total_gross_salary"] == 250_000
    # Primary is not the first file. It is proposed by income, and the user must be asked.
    assert r["persons"]["primary"]["id"] == DANA and r["persons"]["spouse"]["id"] == YOAV
    assert r["primary_selection"] == {"rule": "highest_income", "needs_confirmation": True}
    assert warned(r, "--primary")

    r = parse({"a.pdf": [plain_106(YOAV, "100,000")], "b.pdf": [plain_106(DANA, "200,000")]}, primary=YOAV)
    assert (r["persons"]["primary"]["id"], r["primary_selection"]["needs_confirmation"]) == (YOAV, False)
    try:
        parse({"a.pdf": [plain_106(YOAV, "1")]}, primary=DANA)
        raise AssertionError("an ID that is on no 106 must be refused")
    except ValueError:
        pass
    assert parse({"a.pdf": [plain_106(DANA, "1")]})["primary_selection"]["rule"] == "only_person"

    # Only a deduction file, or a wrong check digit: unknown, never a guess.
    no_id = pdf("טופס 106 לשנת המס 2025", f"תיק ניכויים {DEDUCTION_FILE}", f"אסמכתא {DEDUCTION_FILE}",
                ("90,000", "משכורת", "172/158"))
    assert pd.extract_form_106(no_id, "x.pdf")["person_id"] == ""
    assert pd.extract_form_106(plain_106("123456789", "1"), "x.pdf")["person_id"] == ""
    assert warned(parse({"x.pdf": [no_id]}), "no valid employee ID")
    # Label in a table header, value on the next line.
    assert pd.find_person_ids(pdf("שם העובד מספר זהות מחלקה", f"דנה לדוגמה {DANA} 12"))[0] == [DANA]


def test_hilan_106():
    assert pd.classify_document(HILAN, "x.pdf") == "form_106"
    f = pd.extract_form_106(HILAN, "x.pdf")
    expected = {
        "person_id": DANA, "person_name": "דנה לדוגמה", "employer_name": "חברת דוגמה בע\"מ",
        "gross_salary": 550_000, "section_102_work_income": 150_000,
        "tax_withheld": 170_000, "section_102_capital_gain_tax": 15_000, "section_102_capital_gain": 60_000,
        "pension_employee": 24_000, "pension_employer": 26_000, "insured_income": 400_000,
        "nekudot_zikui_employer_nis": 6_534, "nekudot_zikui_points": 2.25, "employer_other_credits": 5_000,
    }
    assert {k: f.get(k) for k in expected} == expected, {k: f.get(k) for k in expected if f.get(k) != expected[k]}
    # A second copy of the form in the same file adds nothing.
    assert pd.extract_form_106(HILAN + "\n" + HILAN, "x.pdf")["gross_salary"] == 550_000
    agg = parse({"x.pdf": [HILAN]})["aggregated_106"][DANA]
    assert (agg["total_section_102_capital_gain_tax"], agg["total_employer_other_credits"]) == (15_000, 5_000)


def receipt(number, amount, name="עמותת דוגמה", *extra):
    return pdf(name, "ע.ר 580000019", f"קבלה מס' {number}", "תאריך 05/03/2025", *extra,
               f"סה\"כ {amount} ₪", "מוכר לפי סעיף 46 לפקודה")


def test_donations():
    # A compiled file: summary table, then one receipt per page. "88123" is a project code.
    summary = pdf("ריכוז תרומות 2025", "עמותה סכום", "עמותת דוגמה 300.00", "עמותה שנייה 1,200.00", "סה\"כ 1,500.00")
    coded = pdf("עמותה שנייה", "ע.ר 580000027", "קבלה מס' 702", "תאריך 07/06/2025", "תיאור סכום",
                "88123 קמפיין חורף", "סה\"כ 1,200.00", "סעיף 46")
    pages = [summary, receipt(701, "300.00"), coded]
    r = parse({"d.pdf": pages})
    assert [(d["amount"], d["page"], d["date"]) for d in r["donations"]] == \
        [(300, 2, "05/03/2025"), (1_200, 3, "07/06/2025")], r["donations"]
    assert r["donation_checks"][0]["match"] and not warned(r, "summary table")

    r = parse({"d.pdf": pages[:2]})
    assert r["donation_checks"][0]["match"] is False and warned(r, "summary table")

    # No total row at all: the code is still not an amount.
    untotalled = pdf("עמותת דוגמה", "קבלה מס' 703", "תיאור סכום", "88123 קמפיין חורף", "סעיף 46")
    assert pd.extract_donation(untotalled, "x")["amount"] == 0

    # The annual consolidated receipt: the total row and the receipt's date, not a monthly charge.
    annual = pdf("עמותת דוגמה", "קבלת תרומה מרכזת לשנת 2025", "תאריך הפקה 04/01/2026", "תאריך חיוב אסמכתא מחיר",
                 *(f"{m:02}/2025 10/{m:02}/2025 4411{m:02} 50.00" for m in range(1, 13)), "סה\"כ מחיר 600.00", "סעיף 46")
    r = parse({"annual.pdf": [annual]})
    assert [(d["amount"], d["date"]) for d in r["donations"]] == [(600, "04/01/2026")], r["donations"]
    # The same receipt with its total on a second page is still one donation.
    first, second = annual.split("סה\"כ")[0].rsplit("\n", 1)[0], pdf("סה\"כ מחיר 600.00", "סעיף 46 לפקודה מוסד")
    assert [d["amount"] for d in parse({"annual.pdf": [first, second]})["donations"]] == [600]

    # A repeated copy counts once, and a scanned page is reported.
    r = parse({"d.pdf": [receipt(701, "300.00"), receipt(701, "300.00"), ""]})
    assert sum(d["amount"] for d in r["donations"]) == 300 and warned(r, "counted once") and warned(r, "page 3")

    # Plausibility: above 10% of salary, or above the fixed limit however high the salary.
    for salary, amount, flagged in (("100,000", "9,000.00", False), ("100,000", "11,000.00", True),
                                    ("2,000,000", "19,000.00", False), ("2,000,000", "90,000.00", True)):
        r = parse({"a.pdf": [plain_106(DANA, salary)], "d.pdf": [receipt(1701, amount)]})
        assert bool(r["donations"][0].get("needs_confirmation")) is flagged, (salary, amount)
        assert warned(r, "unusually large") is flagged


BANK_867 = pdf(
    "אישור ניכוי מס במקור לשנת המס 2025 טופס 867",
    f"בעלי החשבון מספר זהות {DANA} מספר זהות {YOAV}",
    ("1,000.00", "ריבית על פיקדונות החייבת במס 15%", "078"),
    ("150.00", "מס שנוכה מריבית", "043"),
    ("2,000.00", "רווח הון ריאלי 25% קוד 13", ""),
    ("400.00", "דיבידנד 25%", "141"),
    ("30,000.00", "מחזור מכירות", "256"),
    ("600.00", "מס שנוכה מניירות ערך", "040"),
)
GEMEL = pdf(
    "קופת גמל להשקעה - אישור משיכה חלקית", f"שם העמית דנה לדוגמה ת.ז. {DANA}",
    "מתוך הסכום שנמשך, מרווחים בגובה 5,000.00 ₪ נוכה מס בשיעור של 25%, בסך 1,250.00 ₪",
)
LIFE = pdf(
    "חברת דוגמה חברה לביטוח בע\"מ", "אישור מס על תשלום פרמיה לפוליסה לשנת 2025",
    "מספר פוליסה 4455667", f"שם המבוטח יואב לדוגמה ת.ז. {YOAV}",
    ("4,000.00", "פרמיה לביטוח חיים", "036/081"),
    ("900.00", "פרמיה לאובדן כושר עבודה", "112/113"),
)


def test_867_rows():
    """Losses and several rows for one field and rate."""
    def tax(*rows):
        r = parse({"867.pdf": [pdf("אישור ניכוי מס במקור לשנת המס 2025 טופס 867", *rows)]})
        cert, = r["form_867"]
        gains = calculate_capital_gains(capital_gain_transactions({}, {}, [cert]), load_tax_year_data("2025"))
        return cert, gains["tax"], warned(r, "appears twice")

    gain = ("2,000.00", "רווח הון 25% קוד 13", "")
    signed, unsigned = ("-1,000.00", "הפסד הון 25% קוד 13", ""), ("1,000.00", "הפסד הון 25% קוד 13", "")
    for loss in (signed, unsigned):
        cert, due, _ = tax(loss)
        assert (cert["capital_gains"], due) == ([{"code": "13", "rate": 0.25, "amount": -1_000}], 0)
        for rows in ((gain, loss), (loss, gain)):
            assert tax(*rows)[1:] == (250, False), rows
    assert tax(("1,000.00", "רווח/הפסד הון 25% קוד 13", ""))[1] == 250      # the label names both: keep the sign
    assert tax(gain, gain)[1:] == (500, True)                               # a copy of the same row
    assert tax(gain, unsigned, ("1,000.00", "סה\"כ רווח הון 25% קוד 13", ""))[1:] == (250, False)

    total = ("1,000.00", 'סה"כ רווח הון 25%', "")
    for rows in ((gain, unsigned, total), (total, unsigned, gain), (gain, unsigned, total, total)):
        cert, due, _ = tax(*rows)
        assert due == 250 and cert["capital_gains"] == [{"code": "13", "rate": 0.25, "amount": 1_000}]
    assert tax(total)[1] == 250
    assert tax(gain, ("1,000.00", "הפסד הון 25%", ""), total)[1] == 250
    assert tax(gain, ("1,000.00", 'סה"כ רווח הון 15%', ""))[1] == 650
    assert tax(("1,000.00", "ריבית 15%", "078"), ("1,000.00", 'סה"כ ריבית 15%', ""))[0]["interest"] == [
        {"field": "078", "rate": 0.15, "amount": 1_000}]
    r = parse({"867.pdf": [pdf("אישור ניכוי מס במקור לשנת המס 2025 טופס 867", gain, total)]})
    assert warned(r, "uncoded total")
    assert r["form_867"][0]["capital_gains"] == [{"code": "13", "rate": 0.25, "amount": 2_000}]

    cert = tax(("1,000.00", "ריבית 15%", "078"), ("500.00", "ריבית 15%", "078"),
               ("150.00", "מס שנוכה מריבית", "043"), ("75.00", "מס שנוכה מריבית", "043"))[0]
    assert (cert["interest"][0]["amount"], cert["tax_withheld_043"]) == (1_500, 225)


def test_certificates():
    docs = {"106a.pdf": [plain_106(DANA, "300,000")], "106b.pdf": [plain_106(YOAV, "200,000")],
            "867.pdf": [BANK_867], "gemel.pdf": [GEMEL], "life.pdf": [LIFE]}
    r = parse(docs)
    assert {f["path"]: (f["type"], f["status"]) for f in r["files"]} == {
        "106a.pdf": ("form_106", "used"), "106b.pdf": ("form_106", "used"), "867.pdf": ("form_867", "used"),
        "gemel.pdf": ("gemel_withdrawal", "used"), "life.pdf": ("insurance", "used")}

    c = r["form_867"][0]
    assert c["interest"] == [{"field": "078", "rate": 0.15, "amount": 1_000}]
    assert c["dividends"] == [{"field": "141", "rate": 0.25, "amount": 400}]
    assert c["capital_gains"] == [{"code": "13", "rate": 0.25, "amount": 2_000}]
    assert (c["turnover"], c["tax_withheld_040"], c["tax_withheld_043"]) == (30_000, 600, 150)
    assert c["person_ids"] == [DANA, YOAV] and c["counted_for"] == DANA and warned(r, "joint account")

    g = r["gemel_withdrawals"][0]
    assert (g["field"], g["real_gain"], g["rate"], g["tax_withheld"], g["counted_for"]) == \
        ("157", 5_000, 0.25, 1_250, DANA)

    assert [(p["kind"], p["claimed_by"], p["amount"]) for p in r["insurance"]] == \
        [("life", YOAV, 4_000), ("disability", YOAV, 900)], r["insurance"]
    deposits = pdf("אישור מס על הפקדות המבוטחת לפוליסות ביטוח חיים", f"מבוטחת דנה לדוגמה מספר זהות {DANA}",
                   ("1,000.00", "פוליסה א", "036/081"), ("1,500.00", "פוליסה ב", "036/081"),
                   ("2,500.00", "סה\"כ", "036/081"))
    p, = parse({"p.pdf": [deposits]})["insurance"]
    assert (p["kind"], p["claimed_by"], p["amount"]) == ("life", DANA, 2_500)

    # Recognized but unreadable must not look like "used", nor be listed as a donation image.
    r = parse({"867.pdf": [pdf("אישור ניכוי מס במקור לשנת המס 2025 טופס 867", "ראה נספח מצורף")]})
    assert r["files"][0]["status"] == "manual" and warned(r, "no figures were read") and not r["donation_summary"]


def demo():
    test_ids_and_primary()
    test_hilan_106()
    test_donations()
    test_867_rows()
    test_certificates()
    print("ok: person ID and primary, Hilan 106 rows, donations per page, 867 / גמל / insurance certificates")


if __name__ == "__main__":
    demo()
