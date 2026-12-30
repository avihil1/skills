#!/usr/bin/env python3
"""Self-check for the capital-gains and surtax logic.

Made-up numbers: salary 800,000, a nominal gain of 100,000 and a real gain of 93,000
after the inflationary split. Expected by hand: CG tax 93,000 x 25% = 23,250 and
surtax (893,000 - 721,560) x 3% = 5,143.20.

These numbers pin the arithmetic for a supplied `real_gain`. They do not show that a
§102 gain should be indexed: Form 1399י' does it automatically, and the law is unsettled
(see SKILL.md, Step 4).

Run: python3 scripts/test_capital_gains.py
"""
from calculate_tax import calculate_capital_gains, calculate_refund, load_tax_year_data

TD = load_tax_year_data("2025")
SALARY = 800_000
NOMINAL = 100_000
REAL = 93_000


def surtax(taxable_income, capital_income):
    """Mirror of the surtax block in calculate_refund."""
    base = taxable_income + capital_income
    thr = TD["surtax_threshold"]
    if base <= thr:
        return 0.0
    tier1 = (base - thr) * TD["surtax_rate_active"]
    tier2 = max(0, capital_income - thr) * TD.get("surtax_rate_capital_extra", 0)
    return tier1 + tier2


def refund(agg=None, personal=None, form_106=None, **parsed):
    """calculate_refund for one 2025 filer with a salary of 800,000 and 200,000 withheld."""
    return calculate_refund({
        "tax_year": "2025", "files": [], "persons": {"primary": {"id": "1"}, "spouse": {"id": "2"}},
        "form_106": [{"person_id": "1", **(form_106 or {})}],
        "aggregated_106": {"1": {"employers": [], "total_gross_salary": SALARY, "total_tax_withheld": 200_000, **(agg or {})}},
        **parsed}, personal or {})


def test_section_102():
    """The §102 gain and its tax come off the 106 with no manual step."""
    base = refund()["summary"]
    r = refund({"total_section_102_capital_gain": 100_000, "total_section_102_capital_gain_tax": 25_000})
    assert r["capital_gains"]["tax"] == 25_000 and r["capital_gains"]["basis"] == "real"
    assert r["summary"]["total_tax_withheld"] == 225_000 and r["withholding"]["section_102"] == 25_000
    # The withholding covers the 25%, so only the 3% surtax on the gain is left to pay.
    assert abs(base["refund_or_owed"] - r["summary"]["refund_or_owed"] - 3_000) < 0.01
    assert not r["warnings"]
    assert refund({"total_section_102_capital_gain": 100_000})["warnings"], "a gain with no tax row must be flagged"


def test_other_withholding():
    """867 and גמל withholding is credited, and interest is taxed at its own rate."""
    cert = {"file": "867.pdf", "counted_for": "1", "interest": [{"field": "078", "rate": 0.15, "amount": 1_000}],
            "dividends": [], "capital_gains": [{"code": "13", "rate": 0.25, "amount": 2_000}],
            "tax_withheld_040": 500, "tax_withheld_043": 150}
    gemel = {"file": "g.pdf", "counted_for": "1", "field": "157", "real_gain": 5_000, "rate": 0.25, "tax_withheld": 1_250}
    base = refund()["summary"]
    r = refund(form_867=[cert], gemel_withdrawals=[gemel])
    assert [i["tax"] for i in r["investment_income"]["items"]] == [150, 1_250]
    assert (r["withholding"]["field_040"], r["withholding"]["field_043"]) == (1_750, 150)
    assert abs(r["summary"]["gross_tax"] - base["gross_tax"] - (1_900 + 8_000 * 0.03)) < 0.01
    assert abs(base["refund_or_owed"] - r["summary"]["refund_or_owed"] - 8_000 * 0.03) < 0.01

    # A joint certificate counts in one spouse's return only.
    other = refund(form_867=[{**cert, "counted_for": "2"}])["summary"]
    assert other == base
    # Certificates the parser could not read are entered by hand.
    assert refund(personal={"other_withholding": 700})["summary"]["refund_or_owed"] - base["refund_or_owed"] == 700
    # A loss offsets gains, highest rate first, and leaves interest taxed.
    mixed = calculate_capital_gains([{"gain_loss": 1_000, "rate": 0.25}, {"gain_loss": 1_000, "rate": 0.30},
                                     {"gain_loss": -1_500}], TD)
    assert mixed["tax"] == 125 and mixed["carry_forward_loss"] == 0


def test_employer_other_credits():
    """"Other credits" already includes §45א, so the two are never added together."""
    credits = refund(form_106={"employer_other_credits": 5_000, "section_45a_credit": 2_850})["summary"]["employer_credits"]
    assert credits == 5_000
    assert refund(form_106={"section_45a_credit": 2_850})["summary"]["employer_credits"] == 2_850


def demo():
    # --- the 2% tier keys on capital income ALONE, not on the combined excess ---
    s = surtax(SALARY, REAL)
    assert abs(s - 5_143.20) < 0.01, f"surtax {s} != 5,143.20"
    # the old bug applied 2% to min(capital, excess), inventing ~2,000 of tax
    assert abs(s - (SALARY + REAL - TD["surtax_threshold"]) * 0.03) < 0.01, "tier2 must be 0 here"

    # it must still fire when capital income genuinely clears the threshold
    big = 900_000
    s_big = surtax(0, big)
    expected = (big - TD["surtax_threshold"]) * (
        TD["surtax_rate_active"] + TD["surtax_rate_capital_extra"])
    assert abs(s_big - expected) < 0.01, f"{s_big} != {expected}"

    # --- real gain is what gets taxed, and nominal input is flagged ---
    nominal = calculate_capital_gains([{"gain_loss": NOMINAL}], TD)
    assert nominal["basis"] == "nominal" and nominal["note"], "nominal must be flagged"
    assert abs(nominal["tax"] - NOMINAL * 0.25) < 0.01

    real = calculate_capital_gains(
        [{"gain_loss": NOMINAL, "real_gain": REAL}], TD)
    assert real["basis"] == "real" and real["note"] is None
    assert abs(real["tax"] - 23_250) < 0.01, f"{real['tax']} != 23,250"
    assert real["net_gain_loss"] == NOMINAL, "nominal gain still reported"

    # a loss carries forward and is never taxed
    loss = calculate_capital_gains([{"gain_loss": -5_000}], TD)
    assert loss["tax"] == 0 and loss["carry_forward_loss"] == 5_000

    test_section_102()
    test_other_withholding()
    test_employer_other_credits()

    print("ok: surtax tier2 gated on capital income alone; real gain taxed, nominal flagged as an "
          "upper bound; §102, 867 and גמל withholding credited; interest at its own rate")


if __name__ == "__main__":
    demo()
