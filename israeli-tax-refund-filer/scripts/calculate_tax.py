#!/usr/bin/env python3
"""Calculate Israeli tax refund based on parsed documents.

Usage: python3 calculate_tax.py <parsed_data.json> <personal_details.json>

personal_details.json format:
{
  "gender": "male" | "female",
  "children": [{"age": 3}, {"age": 7}, {"age": 15}],
  "single_parent": false,
  "aliyah_month": null | "2024-07",
  "degree": null | "ba" | "ma" | "vocational",
  "degree_graduation_year": null | 2023,
  "degree_study_years": null | 3,
  "degree_claim_year": null | 2022,
  "combat_reserve_days_prev_year": 0,
  "national_insurance_benefits": 0,
  "national_insurance_tax_withheld": 0,
  "other_withholding": 0
}

degree_claim_year: only for studies that ended before 2023, the single year elected for the credit.
national_insurance_*: taxable benefits paid directly by ביטוח לאומי and NOT included in a Form 106.
other_withholding: tax withheld (portal fields 040/043) on certificates the parser did NOT extract. Amounts
under form_867 and gemel_withdrawals, and the §102 tax on a Form 106, are already counted.
A child's "age" is the age REACHED during the tax year (0 = born that year).

Outputs JSON to stdout with full calculation breakdown.
"""

import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent.parent / "references"


def load_tax_year_data(year: str) -> dict:
    """Load tax parameters for the given year."""
    tax_years_path = SCRIPT_DIR / "tax_years.json"
    with open(tax_years_path) as f:
        all_data = json.load(f)

    if year not in all_data:
        available = [k for k in all_data if k.isdigit()]
        raise ValueError(f"Tax year {year} not found. Available: {available}")

    data = all_data[year]
    data["nekudot_zikui"] = all_data["nekudot_zikui"]

    # Year parameters drift annually (thresholds, ceilings, point value). A missing
    # key must stop the run: every one of these silently degrades to a wrong number
    # rather than an error, and the output still looks plausible.
    required = [
        "brackets", "surtax_threshold", "surtax_rate_active", "credit_point_value",
        "donation_floor", "donation_ceiling_pct", "donation_credit_rate",
        "pension_45a_credit_rate", "pension_45a_employee_ceiling_pct",
        "capital_gains_rate", "mashkoret_mezaka_monthly",
    ]
    missing = [k for k in required if data.get(k) is None]
    if missing:
        raise ValueError(
            f"tax_years.json is incomplete for {year}: missing {', '.join(missing)}. "
            f"Look up each value for that tax year and add it — do not guess, and do not "
            f"copy another year's figure; these change annually."
        )
    return data


def child_points(year: int, age: int, mother_side: bool) -> float:
    """Points for one child (ss. 40(ב), 66(ג)(4)-(5)); the schedule changed in 2022 and 2024.

    mother_side also covers a single parent of either gender.
    """
    if not 0 <= age <= 18:
        return 0
    if age == 18:
        return 0.5 if mother_side else 0
    if age <= 5:
        return [2.5, 4.5, 4.5, 3.5, 2.5, 2.5][age] if year >= 2024 else (2.5 if age else 1.5)
    extra_point = year >= 2024 or (year >= 2022 and age <= 12)
    return mother_side + extra_point


def oleh_points(year: int, aliyah_month: str) -> float:
    """s.35: a fraction of a point per month since aliyah, assuming residence all year."""
    aliyah_year, month = map(int, aliyah_month.split("-"))
    if not 1 <= month <= 12:
        raise ValueError(f"aliyah_month must be YYYY-MM, got {aliyah_month}")
    twelfths_by_month = [3] * 18 + [2] * 12 + [1] * 12
    if aliyah_year >= 2022:
        twelfths_by_month = [1] * 12 + twelfths_by_month
    first = (year - aliyah_year) * 12 - (month - 1)
    return sum(twelfths_by_month[max(0, first):max(0, first + 12)]) / 12


def degree_points(year: int, degree: str, grad_year: int, study_years, claim_year) -> float:
    """ss. 40ג-40ד: points start the year AFTER studies ended."""
    points, max_years = (0.5, 2) if degree == "ma" else (1, 3)
    years_since = year - grad_year
    if grad_year < 2023:
        # One year only, the first or second after graduation, at the filer's choice.
        if years_since not in (1, 2):
            return 0
        if claim_year not in (grad_year + 1, grad_year + 2):
            raise ValueError(
                f"degree_claim_year must be {grad_year + 1} or {grad_year + 2}: the credit for studies "
                f"that ended in {grad_year} is given once, in the year the filer elected")
        return points if year == claim_year else 0
    if not study_years:
        raise ValueError("degree_study_years is required for studies that ended in 2023 or later")
    return points if 1 <= years_since <= min(study_years, max_years) else 0


def combat_reserve_points(year: int, days: int) -> float:
    """s.39ב, from the PREVIOUS year's combat reserve days.

    shortcut: the 2026-2027 temporary schedule only; from 2028 it starts at 20 days.
    """
    if year < 2026 or days < 30:
        return 0
    if days < 50:
        return 0.5 if days < 40 else 0.75
    return min(4, 1 + (days - 50) // 5 * 0.25)


def calculate_nekudot_zikui(personal: dict, tax_data: dict, tax_year: int) -> dict:
    """Calculate total nekudot zikui points and NIS value."""
    nz = tax_data["nekudot_zikui"]
    point_value = tax_data["credit_point_value"]
    breakdown = []

    retired = {
        "oleh_year": "use aliyah_month (YYYY-MM)",
        "reserve_days": "use combat_reserve_days_prev_year",
        "disability_100": "s.9(5) exempts income up to a ceiling, it is not credit points; "
                          "this calculator does not model it, use the portal's חישוב",
    }
    for key, fix in retired.items():
        if personal.get(key):
            raise ValueError(f"{key} is no longer supported: {fix}")

    gender = personal.get("gender", "male")
    if gender == "female":
        points = nz["resident_female"]
        breakdown.append({"category": "תושבת ישראל", "points": points})
    else:
        points = nz["resident_male"]
        breakdown.append({"category": "תושב ישראל", "points": points})

    total_points = points

    def add(category, p):
        nonlocal total_points
        if p:
            breakdown.append({"category": category, "points": p})
            total_points += p

    mother_side = gender == "female" or bool(personal.get("single_parent"))
    for child in personal.get("children", []):
        age = child["age"]
        add("ילד שנולד השנה" if age == 0 else f"ילד גיל {age}", child_points(tax_year, age, mother_side))

    if personal.get("single_parent"):
        add("הורה יחיד", nz["single_parent"])

    if personal.get("aliyah_month"):
        add("עולה חדש", round(oleh_points(tax_year, personal["aliyah_month"]), 4))

    degree, grad_year = personal.get("degree"), personal.get("degree_graduation_year")
    if degree and grad_year:
        add("תואר שני" if degree == "ma" else "תואר ראשון/מקצועי",
            degree_points(tax_year, degree, grad_year, personal.get("degree_study_years"),
                          personal.get("degree_claim_year")))

    reserve_days = personal.get("combat_reserve_days_prev_year", 0)
    add(f"מילואים כלוחם ({reserve_days} ימים בשנה הקודמת)", combat_reserve_points(tax_year, reserve_days))

    nis_value = total_points * point_value

    return {
        "breakdown": breakdown,
        "total_points": total_points,
        "point_value": point_value,
        "total_nis": nis_value,
    }


def calculate_income_tax(taxable_income: float, brackets: list) -> dict:
    """Calculate income tax using progressive brackets."""
    bracket_breakdown = []
    total_tax = 0
    remaining = taxable_income

    for bracket in brackets:
        bracket_from = bracket["from"]
        bracket_to = bracket["to"]
        rate = bracket["rate"]

        if remaining <= 0:
            break

        bracket_width = bracket_to - bracket_from + 1
        taxable_in_bracket = min(remaining, bracket_width)
        tax_in_bracket = taxable_in_bracket * rate

        bracket_breakdown.append({
            "from": bracket_from,
            "to": bracket_to,
            "rate": rate,
            "income_in_bracket": taxable_in_bracket,
            "tax": round(tax_in_bracket, 2),
        })

        total_tax += tax_in_bracket
        remaining -= taxable_in_bracket

    # Income above the highest bracket keeps being taxed at the top marginal rate.
    # Without this it fell off the table untaxed.
    if remaining > 0 and brackets:
        top = brackets[-1]
        tax_above = remaining * top["rate"]
        bracket_breakdown.append({
            "from": top["to"] + 1,
            "to": None,
            "rate": top["rate"],
            "income_in_bracket": remaining,
            "tax": round(tax_above, 2),
        })
        total_tax += tax_above

    return {
        "brackets": bracket_breakdown,
        "total_tax": round(total_tax, 2),
    }


def _selftest():
    """Top-rate continuation: income past the last bracket must still be taxed."""
    b = [{"from": 0, "to": 100, "rate": 0.1}, {"from": 101, "to": 200, "rate": 0.5}]
    assert calculate_income_tax(150, b)["total_tax"] == 34.6, "101*.1 + 49*.5"
    r = calculate_income_tax(300, b)                                 # 99 above the table
    assert r["total_tax"] == 109.6, r["total_tax"]                   # 10.1 + 50 + 99*.5
    assert r["brackets"][-1]["income_in_bracket"] == 99
    print("selftest ok")


def calculate_donations_credit(donations: list, taxable_income: float, tax_data: dict) -> dict:
    """Calculate Section 46 donation credit."""
    qualifying = [d for d in donations if d.get("section_46")]
    total_qualifying = sum(d["amount"] for d in qualifying)
    non_qualifying = [d for d in donations if not d.get("section_46")]

    floor = tax_data["donation_floor"]
    ceiling = taxable_income * tax_data["donation_ceiling_pct"]

    # The floor is a minimum-donation THRESHOLD, not a deductible: exceed it and the
    # whole amount qualifies. Subtracting it understated the credit.
    eligible = total_qualifying if total_qualifying > floor else 0
    eligible = min(eligible, ceiling)
    credit = eligible * tax_data["donation_credit_rate"]
    excess = max(0, (total_qualifying if total_qualifying > floor else 0) - ceiling)

    return {
        "qualifying_donations": qualifying,
        "non_qualifying_donations": non_qualifying,
        "total_qualifying_amount": total_qualifying,
        "floor_applied": floor,
        "ceiling_applied": round(ceiling, 2),
        "eligible_amount": round(eligible, 2),
        "credit_rate": tax_data["donation_credit_rate"],
        "credit": round(credit, 2),
        "excess_carried_forward": round(excess, 2),
    }


def calculate_pension_credit(aggregated_106: dict, tax_data: dict) -> dict:
    """Calculate Section 45A pension credit."""
    total_pension_employee = aggregated_106.get("total_pension_employee", 0)
    # The 7% cap runs on the capped "משכורת מזכה", NOT on full salary. Using full
    # salary inflated the credit ~4x for high earners.
    gross_salary = min(aggregated_106.get("total_gross_salary", 0), tax_data["mashkoret_mezaka_monthly"] * 12)

    ceiling = gross_salary * tax_data["pension_45a_employee_ceiling_pct"]
    qualifying = min(total_pension_employee, ceiling)
    credit = qualifying * tax_data["pension_45a_credit_rate"]

    return {
        "total_pension_employee": total_pension_employee,
        "salary_for_ceiling": gross_salary,
        "ceiling_pct": tax_data["pension_45a_employee_ceiling_pct"],
        "ceiling_amount": round(ceiling, 2),
        "qualifying_amount": round(qualifying, 2),
        "credit_rate": tax_data["pension_45a_credit_rate"],
        "credit": round(credit, 2),
    }


def calculate_insurance_credit(insurance: list, primary_id: str, aggregated_106: dict, tax_data: dict) -> dict:
    """Calculate Section 45A life insurance credit for private policies claimed by primary filer.

    s.45א(ה)(2) adds up two allowances for a filer whose pension deposits pass a minimum
    (עמית מוטב, s.47):
      (א) 7% of insured income up to the salary ceiling, shared with pension deposits; insurance
          alone at most 5%. Pension fills it first because its credit rate is higher.
      (ב) 5% of income that is NOT insured for pension (equity income, bonuses), up to twice
          the salary ceiling less the insured part. Pension within (א) does not use it, so a
          full pension credit and a premium credit can both be given.
    Other filers have only a shared 7% of qualifying salary, insured or not (s.45א(ד)). Premiums
    already credited through payroll come off the total.
    """
    claimable = [i for i in insurance if i.get("claimed_by") == primary_id and i.get("kind", "life") == "life"]
    total_premiums = sum(i["amount"] for i in claimable)
    pension = calculate_pension_credit(aggregated_106, tax_data)
    pension_used = pension["qualifying_amount"]
    shared_income = pension["salary_for_ceiling"]

    gross = aggregated_106.get("total_gross_salary", 0)
    # Without field 244/245, assume all salary except the §102 benefit is insured.
    insured = min(gross, aggregated_106.get("total_insured_income", 0)
                  or gross - aggregated_106.get("total_section_102_work_income", 0))
    employee = aggregated_106.get("total_pension_employee", 0)
    # Only what the 106 reports: an employer may deposit less than the employee (6.5% against 7%).
    employer = aggregated_106.get("total_pension_employer", 0)
    deposits = employee + employer
    minimum = tax_data.get("pension_min_deposit_45a")
    salary_cap = tax_data["mashkoret_mezaka_monthly"] * 12
    eligible_member = bool(minimum) and deposits >= minimum
    uninsured_room = 0
    if eligible_member:
        shared_income = min(salary_cap, insured)
        uninsured_room = 0.05 * min(gross - insured, 2 * salary_cap - shared_income)
    shared_left = shared_income * tax_data["pension_45a_employee_ceiling_pct"] - pension_used
    shared_room = max(0, min(shared_left, shared_income * 0.05))
    # Pension credited beyond (א) can only have come out of (ב).
    uninsured_room = max(0, uninsured_room + min(0, shared_left))

    limit = max(0, shared_room + uninsured_room - aggregated_106.get("total_life_insurance", 0))
    eligible = min(total_premiums, limit)
    credit_rate = 0.25
    credit = eligible * credit_rate
    employer_missing = employee > 0 and (not employer or bool(aggregated_106.get("pension_employer_missing")))

    return {
        "policies": claimable,
        "total_premiums": round(total_premiums, 2),
        "shared_room": round(shared_room, 2),
        "uninsured_income_room": round(uninsured_room, 2),
        "employer_deposit_missing": bool(minimum) and not eligible_member and employer_missing,
        "eligible_amount": round(eligible, 2),
        "credit_rate": credit_rate,
        "credit": round(credit, 2),
    }


def calculate_capital_gains(brokerage: list, tax_data: dict) -> dict:
    """Calculate capital gains tax from brokerage transactions.

    Only the REAL gain is taxable. Section 88 splits a capital gain into a real
    part (taxed at capital_gains_rate) and an inflationary part (exempt), by
    indexing the original cost to the CPI between purchase and sale. We carry no
    CPI table and a Form 106 reports only the nominal gain, so a transaction may
    supply `real_gain` explicitly; otherwise the nominal `gain_loss` is used and
    the result is flagged, because a nominal figure OVERSTATES the tax.
    A transaction may also carry its own `rate`; losses offset the highest rate first.
    """
    if not brokerage:
        return {"transactions": [], "net_gain_loss": 0, "taxable_gain": 0, "tax": 0,
                "carry_forward_loss": 0, "basis": "none", "note": None}

    net = sum(t["gain_loss"] for t in brokerage)
    taxable = sum(t.get("real_gain", t["gain_loss"]) for t in brokerage)
    nominal_only = any("real_gain" not in t for t in brokerage)

    gains, losses = {}, 0
    for t in brokerage:
        amount = t.get("real_gain", t["gain_loss"])
        if amount > 0:
            rate = t.get("rate") or tax_data["capital_gains_rate"]
            gains[rate] = gains.get(rate, 0) + amount
        else:
            losses -= amount
    tax = 0
    for rate in sorted(gains, reverse=True):
        offset = min(losses, gains[rate])
        losses -= offset
        tax += (gains[rate] - offset) * rate
    carry_forward = max(0, -taxable)

    note = None
    if nominal_only and net > 0:
        note = (
            "מס רווח ההון חושב על הרווח הנומינלי. החוק ממסה רק את הרווח הריאלי "
            "(הסכום האינפלציוני פטור), ולכן המס כאן הוא תקרה וההחזר בפועל גבוה יותר. "
            "החישוב המחייב הוא כפתור \"חישוב\" בפורטל."
        )

    return {
        "transactions": brokerage,
        "net_gain_loss": round(net, 2),
        "taxable_gain": round(taxable, 2),
        "tax": round(tax, 2),
        "carry_forward_loss": round(carry_forward, 2),
        "basis": "nominal" if nominal_only else "real",
        "note": note,
    }


def capital_gain_transactions(parsed_data: dict, primary_agg: dict, certificates: list) -> list:
    """Broker trades, plus the §102 gain on the 106 and the gains on 867 certificates."""
    transactions = list(parsed_data.get("brokerage", []))
    gain_102 = primary_agg.get("total_section_102_capital_gain", 0)
    if gain_102:
        # The trustee withholds on the nominal gain, so the estimate uses it too (SKILL.md, Step 4).
        transactions.append({"security": "סעיף 102 - מסלול רווח הון", "source": "form_106",
                             "gain_loss": gain_102, "real_gain": gain_102})
    for cert in certificates:
        for g in cert.get("capital_gains", []):
            transactions.append({"security": "טופס 867", "source": cert.get("file", ""), "rate": g["rate"],
                                 "gain_loss": g["amount"], "real_gain": g["amount"]})
    return transactions


def calculate_investment_income(certificates: list, withdrawals: list) -> dict:
    """Interest, dividends and קופת גמל להשקעה gains, each taxed at the rate on its certificate."""
    items = []
    for cert in certificates:
        for kind, label in (("interest", "ריבית"), ("dividends", "דיבידנד")):
            items += [{"type": label, "source": cert.get("file", ""), "field": i.get("field", ""),
                       "rate": i["rate"], "amount": i["amount"]} for i in cert.get(kind, [])]
    items += [{"type": "קופת גמל להשקעה", "source": w.get("file", ""), "field": w.get("field", "157"),
               "rate": w["rate"], "amount": w["real_gain"]} for w in withdrawals]
    for i in items:
        i["tax"] = round(i["amount"] * i["rate"], 2)
    return {"items": items, "total": round(sum(i["amount"] for i in items), 2),
            "tax": round(sum(i["tax"] for i in items), 2)}


def calculate_refund(parsed_data: dict, personal: dict) -> dict:
    """Main calculation: compute full tax refund."""
    year = parsed_data["tax_year"]
    tax_data = load_tax_year_data(year)

    agg = parsed_data.get("aggregated_106", {})
    primary_id = parsed_data["persons"]["primary"]["id"] if parsed_data["persons"]["primary"] else "unknown"
    primary_agg = agg.get(primary_id, {
        "total_gross_salary": 0, "total_tax_withheld": 0,
        "total_bituach_leumi": 0, "total_health_tax": 0,
        "total_pension_employee": 0, "total_pension_employer": 0,
        "employers": [],
    })

    benefits = personal.get("national_insurance_benefits", 0)
    taxable_income = primary_agg["total_gross_salary"] + benefits

    income_tax = calculate_income_tax(taxable_income, tax_data["brackets"])

    def counted(key):
        """Certificates that belong in this person's return (a joint one counts for one spouse)."""
        return [d for d in parsed_data.get(key, []) if d.get("counted_for") in (None, "", primary_id)]
    certificates, withdrawals = counted("form_867"), counted("gemel_withdrawals")

    capital_gains = calculate_capital_gains(
        capital_gain_transactions(parsed_data, primary_agg, certificates), tax_data)
    investment_income = calculate_investment_income(certificates, withdrawals)

    # Surtax base is ALL taxable income, salary + capital (the taxable/real gain).
    #
    # From 2025 there is a second tier of 2% — but it keys on CAPITAL-SOURCE income
    # ALONE exceeding the same threshold, and applies only to that excess. It is NOT
    # 2% on whatever capital sits above the combined threshold: with a 721,560 ceiling
    # that tier almost never fires for a salaried filer. Getting this wrong added a
    # phantom 2% of the gain to the tax and understated the refund.
    surtax = 0
    surtax_details = None
    capital_income = max(0, capital_gains["taxable_gain"]) + investment_income["total"]
    surtax_base = taxable_income + capital_income
    threshold = tax_data["surtax_threshold"]
    if surtax_base > threshold:
        excess = surtax_base - threshold
        tier1 = excess * tax_data["surtax_rate_active"]
        capital_excess = max(0, capital_income - threshold)
        tier2 = capital_excess * tax_data.get("surtax_rate_capital_extra", 0)
        surtax = tier1 + tier2
        surtax_details = {
            "threshold": threshold,
            "excess": round(excess, 2),
            "rate": tax_data["surtax_rate_active"],
            "tier1_amount": round(tier1, 2),
            "capital_above_threshold": round(capital_excess, 2),
            "capital_extra_rate": tax_data.get("surtax_rate_capital_extra", 0),
            "tier2_amount": round(tier2, 2),
            "amount": round(surtax, 2),
        }

    nekudot = calculate_nekudot_zikui(personal, tax_data, int(year))

    donations_credit = calculate_donations_credit(
        parsed_data.get("donations", []), taxable_income, tax_data
    )

    pension_credit = calculate_pension_credit(primary_agg, tax_data)

    insurance_credit = calculate_insurance_credit(
        parsed_data.get("insurance", []), primary_id, primary_agg, tax_data
    )

    gross_tax = income_tax["total_tax"] + surtax + capital_gains["tax"] + investment_income["tax"]

    # Use employer-applied credits as baseline (nekudot + pension/45A already in withholding).
    # Only add credits NOT applied by employer: donations and private insurance.
    employer_credits = primary_agg.get("total_nekudot_zikui_employer_nis", 0)
    employer_other_credits = 0
    for f106 in parsed_data.get("form_106", []):
        if f106.get("person_id") == primary_id:
            # "Other credits given by the employer" already includes §45א (and the §11 discount).
            employer_other_credits += f106.get("employer_other_credits", 0) or f106.get("section_45a_credit", 0)

    employer_total_credits = employer_credits + employer_other_credits
    additional_credits = donations_credit["credit"] + insurance_credit["credit"]
    total_credits = employer_total_credits + additional_credits
    net_tax = max(0, gross_tax - total_credits)

    withholding = {
        "payroll": primary_agg["total_tax_withheld"],
        "section_102": primary_agg.get("total_section_102_capital_gain_tax", 0),
        "national_insurance": personal.get("national_insurance_tax_withheld", 0),
        "field_040": sum(c.get("tax_withheld_040", 0) for c in certificates)
                     + sum(w["tax_withheld"] for w in withdrawals),
        "field_043": sum(c.get("tax_withheld_043", 0) for c in certificates),
        "other": personal.get("other_withholding", 0),
    }
    total_withheld = sum(withholding.values())

    warnings = list(parsed_data.get("warnings", []))
    if bool(primary_agg.get("total_section_102_capital_gain")) != bool(withholding["section_102"]):
        warnings.append("Form 106 shows only one of the §102 capital gain and its tax — check both rows")
    if insurance_credit["eligible_amount"] < insurance_credit["total_premiums"] and "pension_min_deposit_45a" not in tax_data:
        warnings.append(f"Life-insurance credit may be understated: tax_years.json has no pension_min_deposit_45a for {year}")
    if insurance_credit["eligible_amount"] < insurance_credit["total_premiums"] and insurance_credit["employer_deposit_missing"]:
        warnings.append("Life-insurance credit may be understated: the employer's pension deposit (248/249) was not read "
                        "on every Form 106 — fill in total_pension_employer and recalculate")
    if any(i.get("claimed_by") == primary_id and i.get("kind") == "disability" for i in parsed_data.get("insurance", [])):
        warnings.append("Loss-of-earning-capacity premiums are a deduction, which this calculator does not model")
    refund = total_withheld - net_tax

    return {
        "tax_year": year,
        "person": parsed_data["persons"]["primary"],
        "spouse": parsed_data["persons"]["spouse"],
        "income": {
            "gross_salary": primary_agg["total_gross_salary"],
            "national_insurance_benefits": benefits,
            "employers": primary_agg["employers"],
            "form_106_count": len([f for f in parsed_data["form_106"] if f["person_id"] == primary_id]),
        },
        "income_tax": income_tax,
        "surtax": surtax_details,
        "nekudot_zikui": nekudot,
        "donations_credit": donations_credit,
        "pension_credit": pension_credit,
        "insurance_credit": insurance_credit,
        "capital_gains": capital_gains,
        "investment_income": investment_income,
        "withholding": {k: round(v, 2) for k, v in withholding.items()},
        "warnings": warnings,
        "summary": {
            "gross_tax": round(gross_tax, 2),
            "employer_credits": round(employer_total_credits, 2),
            "additional_credits": round(additional_credits, 2),
            "total_credits": round(total_credits, 2),
            "net_tax_liability": round(net_tax, 2),
            "total_tax_withheld": round(total_withheld, 2),
            "refund_or_owed": round(refund, 2),
            "is_refund": refund > 0,
        },
        "files_inventory": parsed_data["files"],
    }


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python3 calculate_tax.py <parsed_data.json> <personal_details.json>", file=sys.stderr)
        sys.exit(1)

    with open(sys.argv[1]) as f:
        parsed = json.load(f)
    with open(sys.argv[2]) as f:
        personal = json.load(f)

    result = calculate_refund(parsed, personal)
    print(json.dumps(result, ensure_ascii=False, indent=2))
