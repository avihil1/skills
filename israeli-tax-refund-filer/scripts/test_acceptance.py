#!/usr/bin/env python3
"""End-to-end check: synthetic documents in, balance due out, compared with a sum done by hand.

An invented 2025 filer with a surtax-level salary, a §102 sale, a bank 867, a קופת גמל להשקעה
withdrawal, donations and a private life policy. All names, IDs and amounts are made up.

By hand:
  brackets on 1,200,000     8,412 + 5,124 + 14,616 + 23,398.80 + 101,850 + 300,668.40 = 454,069.20
  surtax                    3% x (1,200,000 + 200,000 + 8,000 - 721,560)              =  20,593.20
  capital                   25% x 200,000 + 25% x 2,000 + 15% x 1,000 + 25% x 5,000   =  51,900.00
  gross tax                                                                           = 526,562.40
  credits                   6,534 + 5,500 employer + 35% x 4,500 + 25% x 4,500        =  14,734.00
  withheld                  456,388 payroll + 50,000 §102 + 1,900 on 867 and גמל      = 508,288.00
  balance due               526,562.40 - 14,734 - 508,288                             =   3,540.40

Run: python3 scripts/test_acceptance.py
"""
from calculate_tax import calculate_refund
from generate_report import generate_report
from test_parser import DANA, DEDUCTION_FILE, parse, pdf, receipt

BALANCE_DUE = 3_540.40
TOLERANCE = 20

DOCS = {
    "106.pdf": [pdf(
        f"חברת דוגמה בע\"מ תיק ניכויים {DEDUCTION_FILE}",
        "תעודה למשכורת ולניכויים במקום טופס 106 לשנת המס 2025",
        f"אנו מאשרים בזה, כי העובד דנה לדוגמה מספר זהות {DANA}",
        ("900,000", "משכורת", "172/158"),
        ("300,000", "שווי הטבה לפי סעיף 102-מסלול הכנסת עבודה", "172/158"),
        ("200,000", "רווח הון מנייר ערך", ""),
        ("50,000", "מס רווח הון מנייר ערך", "042"),
        ("456,388", "מס הכנסה", "042"),
        ("54,000", "ניכוי לקופות גמל לקצבה כ\"עמית שכיר\"", "086/045"),
        ("900,000", "הכנסה מבוטחת", "245/244"),
        ("6,534", "ערך נקודות זיכוי 2.25", ""),
        ("5,500", "זיכויים אחרים שניתנו ע\"י המעסיק", ""),
    )],
    "867.pdf": [pdf(
        "אישור ניכוי מס במקור לשנת המס 2025 טופס 867", f"בעל החשבון מספר זהות {DANA}",
        ("1,000.00", "ריבית על פיקדונות 15%", "078"), ("150.00", "מס שנוכה מריבית", "043"),
        ("2,000.00", "רווח הון ריאלי 25% קוד 13", ""), ("500.00", "מס שנוכה מניירות ערך", "040"),
        ("40,000.00", "מחזור מכירות", "256"),
    )],
    "gemel.pdf": [pdf(
        "קופת גמל להשקעה - אישור משיכה חלקית", f"שם העמית דנה לדוגמה ת.ז. {DANA}",
        "מרווחים בגובה 5,000.00 ₪ נוכה מס בשיעור של 25%, בסך 1,250.00 ₪",
    )],
    "donations.pdf": [
        pdf("ריכוז תרומות 2025", "עמותה סכום", "עמותת דוגמה 1,500.00", "עמותה שנייה 3,000.00", "סה\"כ 4,500.00"),
        receipt(801, "1,500.00", "עמותת דוגמה", "88123 קמפיין חורף"),
        receipt(802, "3,000.00", "עמותה שנייה"),
    ],
    "life.pdf": [pdf(
        "אישור מס על תשלום פרמיה לפוליסה לשנת 2025", f"שם המבוטח דנה לדוגמה ת.ז. {DANA}",
        ("4,500.00", "פרמיה לביטוח חיים", "036/081"),
    )],
}


def demo():
    parsed = parse(DOCS)
    assert not parsed["warnings"], parsed["warnings"]
    assert parsed["aggregated_106"][DANA]["pension_employer_missing"] == ["106.pdf"]     # no 248/249 row
    calc = calculate_refund(parsed, {"gender": "male"})
    due = -calc["summary"]["refund_or_owed"]
    assert abs(due - BALANCE_DUE) <= TOLERANCE, f"balance due {due:,.2f}, by hand {BALANCE_DUE:,.2f}"
    assert calc["summary"]["total_tax_withheld"] == 508_288
    assert calc["donations_credit"]["credit"] == 1_575 and calc["insurance_credit"]["credit"] == 1_125

    report = generate_report(calc)
    assert "יתרה לתשלום" in report and "קופת גמל להשקעה" in report
    print(f"ok: balance due {due:,.2f}, by hand {BALANCE_DUE:,.2f}")


if __name__ == "__main__":
    demo()
