#!/usr/bin/env python3
"""Self-check for credit points, donation floor and the s.45א cap.

Expected values are from the Income Tax Ordinance (ss. 35, 39ב, 40, 40ג, 45א, 46, 66)
and the Tax Authority's 2020-2026 deductions booklets.

Run: python3 scripts/test_credits.py
"""
from calculate_tax import (
    calculate_donations_credit, calculate_insurance_credit, calculate_nekudot_zikui,
    calculate_pension_credit, calculate_refund, load_tax_year_data,
)


def extra(year, **personal):
    """Points beyond the resident base."""
    base = 2.75 if personal.get("gender") == "female" else 2.25
    td = load_tax_year_data(str(year))
    return round(calculate_nekudot_zikui(personal, td, year)["total_points"] - base, 4)


def kids(*ages):
    return [{"age": a} for a in ages]


def raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def refund(personal=None, life_insurance=0, employer_45a=0, policies=()):
    """calculate_refund for one 2025 filer: salary 100,000, pension deposits 6,000."""
    return calculate_refund({
        "tax_year": "2025", "files": [],
        "persons": {"primary": {"id": "1"}, "spouse": None},
        "form_106": [{"person_id": "1", "section_45a_credit": employer_45a}],
        "insurance": [{"claimed_by": "1", "amount": a} for a in policies],
        "aggregated_106": {"1": {
            "employers": [], "total_gross_salary": 100_000, "total_tax_withheld": 5_000,
            "total_pension_employee": 6_000, "total_life_insurance": life_insurance}},
    }, personal or {})


def demo():
    for y in range(2020, 2026):         # the six completed years claimable during 2026
        load_tax_year_data(str(y))
    load_tax_year_data("2026")          # current-year estimate
    td = load_tax_year_data("2020")
    assert [b["to"] for b in td["brackets"]] == [75_960, 108_960, 174_960, 243_120, 505_920, 651_600]
    assert (td["surtax_threshold"], td["credit_point_value"]) == (651_600, 2_628)
    assert (td["donation_floor"], td["mashkoret_mezaka_monthly"]) == (190, 8_800)

    # children: three regimes, and mother != father from age 6
    assert [extra(2025, children=kids(a)) for a in (0, 1, 2, 3, 4, 5, 6, 17, 18)] == \
        [2.5, 4.5, 4.5, 3.5, 2.5, 2.5, 1, 1, 0]
    assert [extra(2025, gender="female", children=kids(a)) for a in (0, 6, 17, 18)] == [2.5, 2, 2, 0.5]
    assert [extra(2023, children=kids(a)) for a in (0, 1, 3, 6, 12, 13)] == [1.5, 2.5, 2.5, 1, 1, 0]
    assert [extra(2023, gender="female", children=kids(a)) for a in (12, 13)] == [2, 1]
    assert [extra(y, children=kids(a)) for y in (2020, 2021) for a in (5, 6)] == [2.5, 0] * 2
    # a single father takes the mother column plus the extra point
    assert extra(2025, single_parent=True, children=kids(10)) == 3

    # oleh: per month from aliyah, 54-month schedule from 2022, 42-month before
    assert extra(2023, aliyah_month="2023-01") == 1
    assert extra(2024, aliyah_month="2023-01") == 3
    assert extra(2025, aliyah_month="2023-01") == 2.5          # 6 x 1/4 + 6 x 1/6
    assert sum(extra(y, aliyah_month="2022-01") for y in range(2022, 2027)) == 8.5
    assert extra(2022, aliyah_month="2021-01") == 2.5          # old schedule: 6 x 1/4 + 6 x 1/6
    assert extra(2025, aliyah_month="2010-01") == 0

    # degree: starts the year AFTER studies ended
    ba = dict(degree="ba", degree_graduation_year=2023, degree_study_years=3)
    assert [extra(y, **ba) for y in (2023, 2024, 2025, 2026)] == [0, 1, 1, 1]
    ma = dict(degree="ma", degree_graduation_year=2023, degree_study_years=4)
    assert [extra(y, **ma) for y in (2023, 2024, 2025, 2026)] == [0, 0.5, 0.5, 0]
    old = dict(degree="ba", degree_graduation_year=2021)
    years = (2021, 2022, 2023, 2024)
    assert [extra(y, **old, degree_claim_year=2022) for y in years] == [0, 1, 0, 0]
    assert [extra(y, **old, degree_claim_year=2023) for y in years] == [0, 0, 1, 0]
    assert raises(lambda: extra(2022, **old))                   # the elected year must be stated
    assert raises(lambda: extra(2022, **old, degree_claim_year=2024))
    assert extra(2025, **old) == 0                              # too late to matter, so no question
    assert raises(lambda: extra(2025, degree="ba", degree_graduation_year=2023))

    # combat reserve: previous year's days, from tax year 2026 only
    days = (29, 30, 40, 50, 54, 65, 110, 300)
    assert [extra(2026, combat_reserve_days_prev_year=d) for d in days] == \
        [0, 0.5, 0.75, 1, 1, 1.75, 4, 4]
    assert extra(2025, combat_reserve_days_prev_year=100) == 0

    # retired inputs must stop the run, but their empty defaults must not
    for key, val in (("oleh_year", 1), ("disability_100", True), ("reserve_days", 60)):
        assert raises(lambda: extra(2026, **{key: val})), key
    assert extra(2026, oleh_year=None, disability_100=False, reserve_days=0) == 0

    # s.46: the total must EXCEED the year's minimum
    def donation(year, amount):
        return calculate_donations_credit(
            [{"amount": amount, "section_46": True}], 100_000, load_tax_year_data(str(year)))["credit"]
    assert donation(2024, 205) == 0 and donation(2026, 207) == 0
    assert donation(2022, 195) == 68.25

    # s.45א(ד) and (ה)(2)(א): on insured income, insurance shares the 7% cap with pension
    # and is itself capped at 5%
    td = load_tax_year_data("2025")                             # 7% cap = 8,148; 5% = 5,820
    pol = [{"claimed_by": "1", "amount": 6_000}]

    def ins(pension, salary=300_000):
        return calculate_insurance_credit(
            pol, "1", {"total_pension_employee": pension, "total_gross_salary": salary}, td)["credit"]
    assert ins(20_000) == 0
    assert ins(0) == 1_455
    assert ins(5_148) == 750
    assert ins(0, salary=50_000) == 625                         # 5% of actual salary

    # s.45א(ה)(2)(ב): income not insured for pension gives premiums 5% of their own, so a filer
    # gets the full pension credit (35% x 7% x 116,400 = 2,851.80) AND 25% of the premium
    def own(premium, salary=500_000, insured=300_000, pension=20_000, employer=20_000, year="2025", **extra):
        agg = {"total_pension_employee": pension, "total_pension_employer": employer,
               "total_gross_salary": salary, "total_insured_income": insured, **extra}
        params = load_tax_year_data(year)
        return (calculate_pension_credit(agg, params)["credit"], calculate_insurance_credit(
            [{"claimed_by": "1", "amount": premium}], "1", agg, params)["credit"])
    assert own(4_000) == (2_851.80, 1_000)
    assert own(9_000) == (2_851.80, 1_455)                       # 25% x 5% x 116,400
    assert own(4_000, insured=440_000)[1] == 750                 # 60,000 uninsured x 5% = 3,000
    assert own(4_000, insured=500_000)[1] == 0                   # all salary insured: shared cap only
    assert own(4_000, total_life_insurance=3_000)[1] == 705      # payroll premiums used 3,000 of 5,820
    # עמית מוטב minimum, 24,069: actual deposits, even if the employer's are below the employee's
    low = {"salary": 250_000, "insured": 200_000, "pension": 12_050}
    assert own(9_000, employer=12_018, **low)[1] == 0            # 24,068
    assert own(9_000, employer=12_019, **low)[1] == 625          # 24,069: 25% x 5% x 50,000
    assert own(9_000, employer=11_500, **low)[1] == 0
    # insured below the salary ceiling: the shared 7% runs on the insured 100,000, not on 116,400
    part = {"salary": 200_000, "insured": 100_000, "employer": 19_000}
    assert own(9_000, pension=6_000, **part)[1] == 1_500         # 25% x (1,000 shared + 5,000 uninsured)
    assert own(9_000, pension=8_000, **part)[1] == 1_000         # pension took 1,000 of the uninsured part
    # field 244/245 not read: only the §102 benefit is known to be uninsured
    assert own(4_000, insured=0)[1] == 0
    assert own(4_000, insured=0, total_section_102_work_income=200_000)[1] == 1_000
    # loss-of-earning-capacity premiums are a deduction, not a credit
    assert calculate_insurance_credit([{"claimed_by": "1", "amount": 1_000, "kind": "disability"}], "1",
                                      {"total_gross_salary": 100_000}, td)["credit"] == 0

    # an employer deposit that was not read is not guessed: no extra allowance, and a warning
    def unread(**agg):
        data = {"tax_year": "2025", "files": [], "persons": {"primary": {"id": "1"}, "spouse": None}, "form_106": [],
                "insurance": [{"claimed_by": "1", "amount": 4_000}],
                "aggregated_106": {"1": {"employers": [], "total_gross_salary": 500_000, "total_tax_withheld": 0,
                                         "total_insured_income": 300_000, "total_pension_employee": 20_000, **agg}}}
        calc = calculate_refund(data, {})
        return calc["insurance_credit"]["credit"], any("248/249" in w for w in calc["warnings"])
    assert unread() == (0, True)
    assert unread(total_pension_employer=2_000, pension_employer_missing=["b.pdf"]) == (0, True)
    assert unread(total_pension_employer=2_000) == (0, False)    # reported, and too low
    assert unread(total_pension_employer=20_000) == (1_000, False)

    # premiums already credited through payroll use up the same allowance
    base = refund(life_insurance=1_000, employer_45a=2_350)["summary"]["refund_or_owed"]
    more = refund(life_insurance=1_000, employer_45a=2_350, policies=[1_000])["summary"]["refund_or_owed"]
    assert more == base, more - base
    assert refund(life_insurance=9_000, policies=[1_000])["insurance_credit"]["credit"] == 0    # never negative
    assert refund(life_insurance=400, policies=[1_000])["insurance_credit"]["credit"] == 150    # 600 left

    # National Insurance benefits: in taxable income once, kept apart from salary
    plain, btl = refund(), refund({"national_insurance_benefits": 10_000, "national_insurance_tax_withheld": 700})
    assert btl["income"]["gross_salary"] == 100_000
    assert btl["income"]["national_insurance_benefits"] == 10_000
    assert btl["income_tax"]["total_tax"] - plain["income_tax"]["total_tax"] == 1_400           # 14% band
    assert btl["summary"]["total_tax_withheld"] == 5_700

    print("ok: credit points, donation minimum, 45א caps, National Insurance benefits")


if __name__ == "__main__":
    demo()
