---
name: israeli-tax-refund-filer
description: "Prepare and file an Israeli tax refund (Form 135) for salaried employees. Reads Form 106 + donation receipts from a local folder, calculates the refund, generates a detailed report and pre-filled PDF, and optionally auto-fills the SHAAM portal. Use when user says 'tax refund', 'hechzer mas', 'form 135', 'החזר מס', 'דוח מקוצר', or 'submit refund'. Do NOT use for self-employed (Form 1301), corporate (Form 1214), or VAT. For tax knowledge only (no filing), use israeli-tax-returns instead."
allowed-tools: Bash(python3:*), Bash(pip:*), Bash(open:*), Read, Write, Edit
---

# Israeli Tax Refund Filer

Automates Form 135 (דוח שנתי מקוצר) preparation and filing for salaried employees.

## Displaying Hebrew in chat (read this before printing anything)

The terminal picks a line's direction from its **first strong character**. One Hebrew word at the
start of a Markdown row flips the whole row RTL — columns swap sides, values detach from their
labels, and a mixed row like `| שכר 158/172 | 120,000 |` renders as garbage.

Rules for anything you print to the user:

- **Start every line and every table row with a Latin character.** English label first, Hebrew after.
  Put digits and field numbers in the Latin part and the Hebrew label last in the cell:
  `| Salary (158/172) — שכר | 120,000 |` renders correctly; `| שכר 158/172 | 120,000 |` does not.
- **Never paste the generated Hebrew `.md` report into chat.** It is Hebrew-first by design and is
  meant to be read in an editor. Summarize it in English instead and point at the file.
- Hebrew inside a value (employer name, institution) is fine — it is not the first character of the line.
- Do not "fix" it with spaces or by reversing strings; that corrupts the text. Reorder the line.

## Prerequisites

Install once (the skill checks and installs if missing):
```bash
pip install pdfplumber reportlab
```

For scanned PDFs (optional): `brew install tesseract` + `pip install pytesseract`

## Steps

### Step 1: Set up the data folder

Ask the user for:
- **Tax year** (default: previous calendar year). A refund can be claimed until 31 December of the
  sixth year after the tax year (§160): 2020 closes 31.12.2026, 2025 closes 31.12.2031. Each year is
  a separate request with its own documents. Ask whether earlier open years were ever claimed.
- **Document folder** (default: `~/Documents/tax-refund-<YEAR>/`)

Verify the folder exists and list its contents. If empty, tell the user to place their documents there:
- Form 106 PDFs (from each employer)
- ביטוח לאומי annual confirmation (אישור שנתי למס הכנסה), if they received דמי לידה, אבטלה, דמי פגיעה or
  שמירת היריון. These are taxable. Check whether the employer already included them in the Form 106;
  only amounts that are **not** in a 106 are entered separately (see *Income tab*)
- Donation receipts (PDFs **and** images — jpg, jpeg, bmp, gif)
- Bank account management confirmation (אישור ניהול חשבון) — required for refund deposit
- Brokerage statements (optional)
- Pension fund annual statements (optional)
- ID card / appendix documents (optional)

### Step 2: Parse documents

```bash
python3 ~/.claude/skills/israeli-tax-refund-filer/scripts/parse_documents.py "<FOLDER>" --year <YEAR> > /tmp/tax-parsed-<YEAR>.json
```

Review the output. Report to the user:
- How many documents were found and classified
- Any documents that were skipped and why
- If multiple Form 106s were found for the same person (summed)
- If a spouse was detected (second ID number)
- **Every donation receipt, one row each** — index, amount, date, institution. Never report only a
  count or a total: a receipt the parser mis-read or dropped is invisible in a total, and the user
  is the only one who can spot a missing one. Latin-first rows (see *Displaying Hebrew in chat*):

  | # | Amount | Date | Institution |
  |---|---|---|---|
  | 1 | 1,000 | 01/01/YYYY | עמותה לדוגמה |

- **Reconcile the file count.** `len(files)` must equal the number of non-hidden files in the
  folder. Anything missing means a classifier or glob dropped it silently.
- **If any key fields are zero or missing, ask the user to provide them**

**Read `warnings` first, and settle each one with the user before calculating:**
- **Who is the registered spouse (בן זוג רשום)?** No document says. With two people the parser proposes
  the higher earner and sets `primary_selection.needs_confirmation`. Ask, then rerun with `--primary <ID>`.
- **`person_id` empty:** no number with a valid check digit was printed next to ת.ז / מספר זהות. The
  parser never uses the employer's תיק ניכויים. Read the ID off the form and set it, here and in
  `aggregated_106`; otherwise that 106 is left out.
- **Donations:** confirm every receipt marked `needs_confirmation`, and any file where the summary table
  and the receipts disagree (`donation_checks`). The amount comes only from a סה"כ, סכום or ₪ line, so a
  receipt without one is 0 and needs manual entry.
- **Joint 867:** it counts in full for the person in `counted_for`. Never count it for both spouses.

Do not trust the parser's numbers. Before using them, dump the raw text of each Form 106, 867, גמל and
insurance certificate (`pdfplumber` / `pdftotext -layout`) and check every field against it. On a 106,
`gross_salary` must equal salary **plus** `section_102_work_income` (both rows are field 158), and
`tax_withheld` must **not** include `section_102_capital_gain_tax`, which is kept apart.

Scanned PDFs and images are NOT parsed. Read each one yourself (render the PDF, view the image)
before concluding a document is irrelevant — donation receipts and insurance confirmations
routinely arrive as scans.

**Open every file the parser labelled "לא מזוהה" or "דולג", without exception.** In one run those five
files were an IDF reserve-service certificate, a credit-points statement, a life-insurance premium
certificate, and two donation receipts already counted — and the parser's own filename-based guess was
wrong about which was which (`Asakim_*.pdf` is the name of the receipt-printing vendor, not "עסקאות").
A total hides a dropped receipt; a category label hides a misread document.

**Two extraction traps.** `pdfplumber` returns many Hebrew PDFs with each line **reversed**, digits
included — `654,321` is `123,456`. Reverse whole lines before reading, and never regex a year or an ID
out of raw extracted text without accounting for it. Second, some Hebrew PDFs use a broken font
encoding that yields pure garbage rather than reversed text, and true scans return 0 characters; for
both, **render the page as an image and read it visually** instead of trusting any text at all.

If `~/Documents` is involved, note that macOS TCC can deny it to spawned processes (`ls` returns
`Operation not permitted`) even while the agent's own file reader works — and a browser pointed at
`file://` will render the folder as *empty* rather than erroring. Ask the user to grant access or move
the folder rather than reporting the documents as missing.

### Step 3: Confirm extracted data and collect missing details

First, **show the user what was already extracted** from the Form 106 documents:
- Person name and ID (from `person_name`, `person_id`)
- Employer name (`employer_name`) for each Form 106. Use the employer listed on that year's form.
  If the name is missing or ambiguous, ask the filer. Never infer it from their current workplace,
  email address, or workspace.
- Gross salary and tax withheld
- Nekudot zikui already applied by employer, in NIS (from `nekudot_zikui_employer_nis`)
- Pension contributions (employee + employer)
- Insured income (`insured_income`) — NOT the same as gross salary; uses the Form 106 value for fields 244/245
- Keren hishtalmut salary (`keren_hishtalmut_salary`) — fields 218/219
- Life insurance (`life_insurance`) — fields 036/081
- Section 45A credit (`section_45a_credit`)

Ask the user to **confirm** the extracted data is correct (especially the name, which may be concatenated without spaces in Hebrew PDFs).

Then ask **only** for details that are NOT in the Form 106:
- Gender (male/female)
- Children: the age each one **reaches during the tax year** (0 = born that year, 18 = turns 18)
- Single parent? (yes/no)
- Oleh chadash? (month of aliyah)
- Academic degree or vocational certificate? (BA/MA/vocational, year studies ended, number of study years).
  For studies that ended **before 2023** the credit is given once, in either the first or the second year
  after they ended: ask which year they elected and whether it was already used, for example in the other
  year's Form 106 or refund. If it was used, leave the degree out
- **Combat** reserve days in the year **before** the tax year, per the IDF certificate (only matters from
  tax year 2026)
- ביטוח לאומי benefits not in any Form 106: gross and tax withheld
- Anything in *Entitlements the calculator does not model* below

Save as `/tmp/tax-personal-<YEAR>.json`:
```json
{
  "gender": "male",
  "children": [{"age": 3}, {"age": 7}],
  "single_parent": false,
  "aliyah_month": null,
  "degree": "ba",
  "degree_graduation_year": 2023,
  "degree_study_years": 3,
  "degree_claim_year": null,
  "combat_reserve_days_prev_year": 0,
  "national_insurance_benefits": 0,
  "national_insurance_tax_withheld": 0
}
```

`aliyah_month` is `"YYYY-MM"`. The script picks the point schedule for the tax year itself: child points
changed in 2022 and again in 2024, and from age 6 the mother (or a single parent) gets more than the
father. Run it once per spouse, never on combined salaries.

#### Entitlements the calculator does not model

Ask about each one. If any applies, tell the user the estimate leaves it out and rely on the portal's
`חישוב` for the figure.

| Entitlement | What it gives |
|---|---|
| Discharged soldier / national service — §39א | 2 points a year (1 for service under 23 months for men, 22 for women) over the 36 months after discharge; portal fields `ddl024`/`ddl124` |
| Preferred locality (יישוב מוטב) — §11 | A percentage of earned income up to a ceiling, after 12 consecutive months of residence. Rate **and** ceiling are per locality and per year: read both from that year's Tax Authority deductions booklet (לוח ניכויים) |
| Disability — §9(5) | An income **exemption**, not credit points. From 15.11.2021: 90% medical disability (one impairment at 40%+ if weighted), permanent or 185+ days. Ceiling for work income, 365+ days, 2024-2027: 445,200 ₪ |
| Disabled child (נטול יכולת) — §45(א) | 2 points per child, Form 116א. Cannot be combined with §44 for the same child |
| Relative in an institution — §44 | 35% of the cost above 12.5% of taxable income, Form 116א |
| Aliyah / תושב חוזר ותיק between 5.11.2025 and 31.12.2026 | Exemption on Israeli work income for 2026-2030, up to 600,000 ₪ in 2026 (pro-rated from arrival), on top of the oleh points |
| Child whose other parent died or is unregistered — §40(ב)(1ב) | The father's child points as well as the mother's |
| Shift work in an industrial plant — §10 | 15% credit on second/third-shift pay, capped |
| Early קרן השתלמות withdrawal | Taxed at source at 47%; the real marginal rate may be lower |

### Step 4: Calculate tax

**First confirm the year's parameters exist and are current.** `references/tax_years.json` carries
per-year values that drift annually — brackets, `surtax_threshold`, `credit_point_value`,
`donation_floor`, `mashkoret_mezaka_monthly`. `calculate_tax.py` refuses to run when one is missing
rather than substituting a wrong basis, so a `tax_years.json is incomplete` error means look the
value up for that specific year. Never copy a figure across years and never guess one.

Cross-check two of them against documents you already have, which is cheaper than trusting the file:
`credit_point_value` = the 106's נקודות זיכוי value ÷ its point count, and `mashkoret_mezaka_monthly`
= (the 106's §45א credit ÷ 0.35 ÷ 0.07) ÷ 12.


```bash
python3 ~/.claude/skills/israeli-tax-refund-filer/scripts/calculate_tax.py /tmp/tax-parsed-<YEAR>.json /tmp/tax-personal-<YEAR>.json > /tmp/tax-calc-<YEAR>.json
```

**Check the withholding.** The calculator adds up the 106 tax, the §102 capital-gain tax
(`מס רווח הון מנייר ערך`) and the 040/043 tax on 867 and גמל certificates; see `withholding` in its output.
If the 106 shows a §102 capital gain, make sure `section_102` there equals that row, and do **not** also
add it to `total_tax_withheld`. For a certificate the parser could not read, put its tax in
`other_withholding` in the personal JSON.

**Sanity-check the result before showing it.** Recompute what the employer should have withheld —
brackets + surtax on salary alone, minus the credits the 106 says were applied — and compare with
the 106's withholding **on salary only**, leaving out any §102 capital-gain tax. An employer's payroll
system is right far more often than this calculator is; a gap over ~1% means the model is wrong, not the
employer. This check is what surfaces bracket-table and ceiling errors, which otherwise show up only as an implausibly large
refund.

**Compare the credit points too.** The refund line uses the points the *employer* applied, not the ones
computed here. If `nekudot_zikui.total_nis` is higher than the 106's `nekudot_zikui_employer_nis`, the gap
is a credit the employer missed and the estimate omits. Tell the user the amount and what caused it.

**A private life policy can add a credit on top of a full pension credit.** §45א(ה)(2) gives a filer with
regular pension deposits two allowances. On income insured for pension, deposits and premiums share 7% of
that income, up to the salary ceiling (premiums alone: 5%). On income that is **not** insured, such as
equity income, there is a further 5%, worth up to 25% × 5,820 = 1,455 ₪ in 2025. So a filer whose pension
fills the first allowance still gets 25% of the premium if enough salary is uninsured: compare
`insured_income` (244/245) with `gross_salary`. If all of the salary is insured, a full pension leaves
nothing. Premiums already credited through payroll count against the total.

Treat any refund over a few thousand ₪ as a red flag to investigate, not a result to report.

**With a capital gain, this calculator's refund is a FLOOR, not the answer.** Only the *real* gain is
taxable: §88 splits a capital gain into a real part (25%) and an **inflationary part that is exempt**,
by indexing the original cost to the CPI between purchase and sale. This skill carries no CPI table,
so `calculate_capital_gains` taxes the nominal gain unless a transaction supplies `real_gain`, and
flags the result (`basis: "nominal"`). Say plainly that the figure is an estimate and do not present it
as the refund.

**§102 capital-track sales through a trustee: estimate on the nominal gain.** The trustee withholds on
the nominal gain (its statement shows Madad 1.000), so set `real_gain` equal to `gain_loss`. Whether the
*Income Component* counts as a cost that can be indexed is not settled in §102, and practitioners
disagree. The 1399י' annex indexes it anyway once it is entered as the original cost with the grant date:
for example, a nominal gain of 100,000 can become a taxable gain of 93,000, cutting the tax
25,000 → 23,250. The portal computing that figure does not mean the assessor accepts it. Show the user
both amounts and have them confirm the position with a CPA before filing.

**מס יסף has two tiers and they have different bases.** The 3% applies to *total* taxable income above
`surtax_threshold`. The extra 2% (`surtax_rate_capital_extra`, from 2025) applies only when
**capital-source income by itself** exceeds that same threshold, and then only to that excess — with a
721,560 ₪ ceiling it almost never fires for a salaried filer. Applying it to whatever capital sits
above the *combined* threshold would add 2,000 ₪ of tax that is not due on a 100,000 ₪ gain.
`scripts/test_capital_gains.py` pins both tiers; run it after touching this logic.

**Estimating the balance due for a surtax filer.** Payroll already withholds the 3% on salary above the
threshold. What is left is mainly 3% on the capital income stacked above it, plus the shortfall on
any income withheld below its own tax rate, minus credits payroll did not give (life insurance 25%,
donations 35%) and minus excess withholding on 867 certificates. Do not count the same 3% twice. Illustrative: salary
1,000,000 + capital 200,000 gives surtax of 3% × (1,200,000 − 721,560) = 14,353. Payroll withheld
3% × (1,000,000 − 721,560) = 8,353, so about 6,000 is still due, before credits.

**Reserve-duty credit points belong to the FOLLOWING tax year.** Under חוק 283 (effective 1.1.2026),
service in year N grants points in year N+1, and **no points existed for tax year 2025 or earlier**.
Only combat service (לוחם) counts. For tax years 2026-2027: 30-39 days give 0.5 point, 40-49 give 0.75,
50 give 1, and every further 5 days add 0.25, up to 4. From 2028 the scale starts at 20 days.
An IDF certificate headed "נקודות זיכוי לשנת <N>" is therefore *not* for year N's return — read its
own body, which says so. Never infer the credit year by symmetry from another certificate; check the
statute's effective date.

### Step 5: Generate report

```bash
python3 ~/.claude/skills/israeli-tax-refund-filer/scripts/generate_report.py /tmp/tax-calc-<YEAR>.json --output "<FOLDER>/refund-report-<YEAR>.md"
```

**Do not print the Markdown file into chat** — it is Hebrew-first and the terminal will scramble it
(see *Displaying Hebrew in chat*). Instead:

1. `open "<FOLDER>/refund-report-<YEAR>.md"` so the user reads it with correct RTL rendering.
2. Print an English-first summary table in chat, one row per figure, Latin label first:

   | Field | Value |
   |---|---|
   | Salary (158/172) — שכר | 120,000 |
   | Tax withheld (042) — מס שנוכה | 0 |
   | Donations credit — זיכוי תרומות | 3,500 |
   | **Expected refund** | **4,200** |

### Step 6: Generate PDF

```bash
python3 ~/.claude/skills/israeli-tax-refund-filer/scripts/generate_pdf.py /tmp/tax-calc-<YEAR>.json --output "<FOLDER>/form-135-filled-<YEAR>.pdf"
```

Open the PDF for the user: `open "<FOLDER>/form-135-filled-<YEAR>.pdf"`

### Step 7: Auto-fill SHAAM portal (optional)

Ask the user if they want to auto-fill the SHAAM portal.

If yes:

**1. Launch your own browser — never ask the user to quit theirs.**

Chrome only opens the debug port at launch, so "relaunch Chrome with
`--remote-debugging-port=9222`" means killing their running session and losing every open tab.
Don't. Start a *separate* browser binary with a throwaway profile instead; their Chrome, its tabs
and the system `https` handler stay untouched.

```bash
# Prefer an automation build already on disk. Playwright's is under ~/Library/Caches/ms-playwright,
# a puppeteer one under ~/.cache/puppeteer/chrome/*/chrome-mac-arm64/. Verify before launching:
# p.chromium.executable_path returns the path Playwright EXPECTS, which may not be installed.
CHROME="$HOME/.cache/puppeteer/chrome/<version>/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
test -x "$CHROME" || echo "not installed — run: playwright install chromium"
nohup "$CHROME" --remote-debugging-port=9222 --user-data-dir="<scratchdir>/chrome-profile" \
  --no-first-run --no-default-browser-check \
  "https://secapp.taxes.gov.il/shdochshana1301/frmMenu.aspx" >"<scratchdir>/chrome.log" 2>&1 &
```

**Confirm the port is actually listening** — a failed launch is silent, and `nohup ... &` returns 0
either way:

```bash
lsof -nP -iTCP:9222 -sTCP:LISTEN
curl -s http://localhost:9222/json/version
```

Never identify the browser with `pgrep | head -1`. Machines routinely have leaked automation
browsers from other projects; in one run `pgrep "Chrome for Testing"` returned a stale headless
instance belonging to an unrelated tool. Anchor on the port and the profile path you passed.

**2. The user logs in — you do not.** Fill the ת.ז field (`#ID`) to save typing, then focus
`#code` and hand over. Never type, read, or store the קוד משתמש קבוע. Wait for them to confirm,
then verify by DOM before acting.

**3. Connect over CDP** (`pip install playwright && playwright install chromium`):
   ```python
   from playwright.sync_api import sync_playwright
   p = sync_playwright().start()
   browser = p.chromium.connect_over_cdp('http://localhost:9222')
   ```

**Check which tab you are on by DOM, not `page.url`.** After a postback `page.url` frequently
reports the *previous* page; probe for a field unique to the tab (`txtKtovetMail` = personal,
`rbl02Hon_0` = general, `txt158` = income) instead.
4. The form has 4 tabs navigated via `__doPostBack('ctl00$ctl00$ContentUsersPage$ChildContent1$wcTabs1$LinkButtonN', '')`:
   - LinkButton0: פרטים אישיים (Personal details) — pre-filled from login
   - LinkButton1: פרטים כלליים (General details) — radio buttons for salaried employee
   - LinkButton2/4: פירוט הכנסות (Income / Form 1301) — the main data entry page
   - LinkButton8: נספחים (Appendices)

#### Tab navigation
- Direct `__doPostBack` bypasses client-side validation; use it to move between tabs.
- Before any navigation or save, clear stale validation state:
  ```js
  CNT_LAST_TEXTBOX_ERR = ''; Page_IsValid = true;
  ```

#### Personal details tab (LinkButton0)
Most fields are pre-filled from login. **Verify and fill:**
- **Email**: check that the email checkbox is checked and the email field is filled. If empty, ask the user for their email or read from previous filing data.
- **Phone (נייד)**: check that the phone checkbox is checked and mobile number is filled. If empty, ask the user or read from previous filing data.
These are required for the Tax Authority to send confirmation and correspondence.

#### General details tab (LinkButton1)

Nothing is pre-selected and **every group is a required field** — the form will not
validate with any left blank. Enumerate the groups rather than working from this list alone;
the form changes between tax years.

**Never assume an option's index.** Read each option's own `<label for=...>` text and match on
that. `_1` is "לא" in a כן/לא pair but "תושב חוזר ותיק" in the עולה groups — a positional guess
puts a wrong declaration on a tax return.

```js
[...document.querySelectorAll("input[type=radio]")].forEach(r=>{ /* group by id.replace(/_\d+$/,'') */ })
// then per option: document.querySelector("label[for='"+id+"']").innerText
```

For a salaried employee filing jointly:

| Group | Set to | Meaning |
|---|---|---|
| `rbl02Hul` | לא | No foreign-income annex ד' |
| `rbl02Hon` | כן **if** any capital gain is reported | Return includes a capital-gains annex |
| `rbl02DochAl` | הכנסותי והכנסות בן/בת זוגי | Joint return covering both incomes |
| `rbl03Meshutaf` | לא | Section 66(d) joint assessment = No |
| `rbl04OleBzr` | לא רלוונטי | **עולה חדש / תושב חוזר — registered spouse** |
| `rbl04OleBz` | לא רלוונטי | **עולה חדש / תושב חוזר — spouse** |
| `rbl02PrisaDmeyLeda` | לא | No maternity-pay spreading |
| `rbl02BaalShlita` / `rbl02BaalZhuyot` | לא | Not a controlling shareholder in a foreign body |
| `rbl03Shudar` | לא רלוונטי | Form 6111 not required |
| `rbl02Kupa` | לא | Operated no cash register (`הפעלתי קופה רושמת`) |
| `rbl02Nemanut` | לא רלוונטי | Not a trust settlor/beneficiary |
| `rbl02Meatim`, `rbl02KayemetPeula`, `rbl02KshurimBeHul`, `rbl02RevahimLoMehulakim`, `rbl02RevahimLoMehulakimNeches`, `rbl02SiyumBniya`, `rbl02HavatDaat`, `rbl02ChayavDivuach` | לא | Reportable-position / related-party declarations |

**עולה חדש groups** (`rbl04OleBzr` = registered spouse, `rbl04OleBz` = spouse): options are
`0`=עולה חדש, `1`=תושב חוזר ותיק, `2`=תושב חוזר, `3`=לא רלוונטי. Pick `3` unless the person is
inside their benefit window; an aliyah decades ago is לא רלוונטי. Choosing 0–2 reveals a
`תאריך הגעה לארץ` date field that must then be filled.

**These two are the exception to "every group is required": `לא רלוונטי` is stored as no-selection.**
They read back unselected on every fresh open even after being set and saved, and the tab still
validates with zero failing validators. Set them once and move on — do not keep "fixing" them, and
do not treat them as a blocker for שידור.

**Checkboxes on this tab** — enumerate these too; they are easy to miss because they sit
between the radio blocks:

- `chkHacnasaHayevet` — the **מס יסף** (surtax) declaration: *"בשנת המס היתה לי או לבן/בת זוגי
  הכנסה חייבת כהגדרתה בסעיף 121ב(ה) לפקודה העולה על <threshold> ש''ח"*. Check it whenever combined
  taxable income — **salary plus capital gains**, not salary alone — exceeds that year's threshold.
  Read the figure off the label on screen and compare against `surtax_threshold` in
  `references/tax_years.json`; **the threshold changes between years** (698,280 in 2023, 721,560 in
  2024–2025), so never carry a remembered number across tax years. If the label and the JSON
  disagree, the JSON is stale — fix it before trusting any computed figure, since the same
  threshold drives the surtax calculation. The portal may tick the box automatically once income
  fields are filled; verify rather than trust, and re-verify after every save.

**Bookkeeping groups:** `rbl02HanhalatHeshb` ("ניהלתי הנהלת חשבונות") and `rbl02NihulSfarim` ("ניהול
ספרים") each have a separate **לא רלוונטי** radio whose id has no `_N` suffix, so grouping by suffix
misses it: `rbl02HanhalatHeshbTmp` and `rbl02NihulSfarimTmp`. Select those. `rbl02BenZugi` is
disabled whenever `rbl02DochAl` = joint — its validator will not block.

**Re-verify this whole tab after any portal error or re-entry.** Radio selections are the first
thing lost when the session hiccups, and they fail silently — the tab still looks filled.

**"שליפה משנה קודמת" changes declarations silently.** It can tick the §9(5) disability checkboxes
(`chkIverONehe`, `chkIverONeheBz`, `chkNeche`) and `chkHevra` (family company), and clear the עולה
radios. After it runs, enumerate every checked checkbox and every radio group again, and confirm each
one with the user.

#### Income tab (LinkButton2/4) — field mapping
Fill from the **per-person Form 106 parsed data**, NOT from calculated totals:

| SHAAM Field | Form 106 Key | Description |
|-------------|-------------|-------------|
| `txt158` | primary `gross_salary` | Salary — registered spouse |
| `txt172` | spouse `gross_salary` | Salary — spouse |
| `txtMasNuka69Rashum` | primary `tax_withheld` + `section_102_capital_gain_tax` | Tax withheld — registered (per-person), **including §102 tax** |
| `txtMasNuka69Bz` | spouse `tax_withheld` + `section_102_capital_gain_tax` | Tax withheld — spouse (per-person) |
| `txt042` | sum of both | Tax withheld — total from the 106s, **including §102 tax** |
| `txtSeif69` | number of 106 forms | Number of Form 106 attached |
| `txt045` | primary `pension_employee` | Pension employee deposit — registered |
| `txt086` | spouse `pension_employee` | Pension employee deposit — spouse |
| `txt036` | primary `life_insurance` | Life insurance — registered |
| `txt081` | spouse `life_insurance` | Life insurance — spouse |
| `txt244` | primary `insured_income` | Insured income — registered (**NOT gross salary**) |
| `txt245` | spouse `insured_income` | Insured income — spouse (**NOT gross salary**) |
| `txt248` | primary `pension_employer` | Employer pension deposit — registered |
| `txt249` | spouse `pension_employer` | Employer pension deposit — spouse |
| `txt218` | primary `keren_hishtalmut_salary` | Keren hishtalmut salary — registered |
| `txt219` | spouse `keren_hishtalmut_salary` | Keren hishtalmut salary — spouse |

**ביטוח לאומי benefits not in a Form 106 go in field 194 (registered) / 196 (spouse), never in 158/172.**
158/172 are copied from the 106s and already contain benefits the employer paid out, so adding them there
double-counts or misfiles them. Fields 250/270 are for benefits *not* received as an employee. Field numbers
are from the 2025 Form 135: check that year's form, find each input by its on-screen label, and read the
form's help for which withholding field (042 or 040) takes the tax ביטוח לאומי deducted.

**Critical**: `txt244`/`txt245` (insured income) is the income insured for pension, NOT the gross salary. Use the `insured_income` value from the Form 106 parser.

**Withholding on a §102 sale goes in 042, once.** The 106 lists the §102 capital-gain tax under field
042 next to the salary tax. Report the sum of the two in `txt042` and in that spouse's
`txtMasNuka69Rashum` / `txtMasNuka69Bz`. Never repeat it in 040, or it is counted twice.
Form 1322 in the portal has no withholding field.

**Split the other withholding by income type, certificate by certificate.** One טופס 867 can carry both:

- **043** (`txtMasNuka71Rashum` / `Bz`): tax on interest from deposits and savings plans
  ([2025 guide, printed pp. 40-41](https://www.gov.il/BlobFolder/generalpage/income-tax-guide-knowyourright/he/Guides_IncomeTax_da-2025.pdf#page=42)).
- **040** (`txtMasNuka70Rashum` / `Bz`): tax on other income, such as securities gains, dividends or a
  קופת גמל להשקעה withdrawal.

Check that the two parts add up to the total withheld on each certificate.

#### Filling technique
- Use JavaScript `el.focus(); el.value = X; el.dispatchEvent(new Event('change', {bubbles: true})); el.blur()` to set values.
- Employer name fields (`txtMaavid1`, `txtMaavid2`) require a Hebrew first character — use employer names, not IDs.
- `txt037` (donations) is disabled/read-only. Use the donations wizard instead (see below).

#### Children wizard (nekudot zikui for children)
For married filers, run the wizard **twice** — once for each spouse:
1. **Registered spouse**: click `lnk260_190Help` (calls `showWizardYeladim('Bzr')`) — fills fields `txt260_*`
2. **Spouse**: click `lnk262_291Help` (calls `showWizardYeladim('BnBtZug')`) — fills fields `txt262_*`

Each wizard has 2 screens:
- **Screen 1**: select number of children (under 19), then for each child: select birth year from dropdown + select "ילד/ה בחזקתי" (in custody) radio button.
- **Screen 2**: auto-populated summary with disabled fields. Just click `btnIshur` (Confirm).

Both parents should receive credit for children aged 6-17 (1.0 point each). Forgetting the spouse wizard means losing those credits entirely.

**Important**: the `ddl024` / `ddl124` fields are for "חייל משוחרר" (discharged soldier mandatory service months) — NOT for reserve service (miluim). Do not confuse with reserve days.

#### Donations wizard
Click `lnkTrumot` (calls `showWizardTrumot('037','237')`) to open the wizard in `frmCst` iframe:
1. The wizard shows donations already reported to the Tax Authority — check the rows.
2. Fill `txt037` (total donations registered spouse) and `txt237` (total donations spouse) inside the wizard iframe.
3. Click `btnHaba` (Next), then `btnIshur` (Confirm) to transfer values to the main form.

The wizard lists only receipts that institutions transmitted digitally; one showing amount 0 is not
creditable. `txt037` must be the total of transmitted **plus** untransmitted receipts. Claim donations
under the spouse who has tax liability; per a CPA, they are not tied to a specific spouse.

**⚠ Donations field clearing bug**: `txt037`/`txt237` are disabled fields that get cleared by ANY postback — including other wizard confirmations and form saves. Always run the donations wizard **last** (after all other wizards), then save **immediately**. After save, verify `txt037` retained its value.

#### Settlement wizard (יישוב מוטב)
For residents of an eligible settlement, run `showWizardYeshuvim` for **both** spouses. It requires a
residence start date; an estimate is allowed if the filer has lived there 2+ years before the tax year.
Ask the user for the date.

#### Recommended fill order
1. Personal details tab — verify email + phone
2. General details tab — radio buttons
3. Income tab — salary, tax, pension, insurance fields
4. Capital-gains annexes, if `rbl02Hon` = כן — plus `txtNumNispachim` and the turnover
   field (`txt256` for 1322, `txt056` for 1399י')
5. Children wizard — registered spouse first (`Bzr`), then spouse (`BnBtZug`); settlement wizard if relevant
6. **חישוב** — loop until it reports no more errors; each round may need a fix on any tab
7. Donations wizard — **always last** (values clear on any postback)
8. Save immediately after donations, then **stop touching the form**

חישוב sits before donations deliberately: it bounces between tabs and will wipe `txt037`. Once a
חישוב round forces you back into another tab, re-run the donations wizard and save again before
calling the form done.

**"Last" means last, not "last in this pass."** After the donations save, going back to *any*
other tab — even just to tick one checkbox — wipes `txt037` again, because leaving a tab is a
postback. The failure is silent: the other tab saves fine, the donations field empties, and
nothing warns you.

So if you discover anything else that needs changing after donations are in:

1. Make that change first.
2. Re-run the donations wizard.
3. Save, and end there.

Treat the donations wizard as a commit you can only do once, at the very end. Before telling the
user the form is complete, re-read `txt037` one final time — a value you set earlier in the
session is not evidence it is still there.

**Children fields are NOT fragile this way.** `txt260_*` / `txt262_*` survive postbacks and
server errors normally, so an empty `txt260_6_17` means the wizard never ran, not that a postback
cleared it. Note that only the age brackets that apply get populated: with all children aged
6-17, `txt260_6_17` holds the count and `txt260Nolad` / `txt260_1_2` / `txt260_3` / `txt260_4_5`
are correctly empty — that is not a missing value.

#### Validate with בדיקת טופס before declaring the form done

Always click the check button and read the verdict. Never report the form complete on the strength
of having filled the fields.

**The check button is per-tab, and the wrong one silently no-ops.** `btnBdikatTofes` exists in the
DOM of every tab but is *visible only on the income tab* (`frmTofes1301_2025.aspx`, labelled
"בדיקת פירוט הכנסות, נספח חו''ל ורווח הון"). The פרטים כלליים and רווח הון tabs use **`btnBdika`**
instead. Clicking a hidden `btnBdikatTofes` does nothing and raises no error — so enumerate the
visible buttons for the tab you are on rather than hardcoding an id:

```python
pg.evaluate("""()=>[...document.querySelectorAll('input[type=button],input[type=submit]')]
  .map(e=>e.id+'|'+(e.offsetParent!==null?'vis':'hid')+'|'+(e.value||e.title||''))""")
```

**Each tab validates only itself.** A `false` from the income tab is not a whole-form verdict —
run the check on every tab that carries data, including רווח הון.

**Attach a dialog handler first.** Playwright auto-dismisses `window.alert`/`confirm`, so a popup
verdict disappears with no trace and the run looks clean:

```python
pg.on("dialog", lambda d: (captured.append(d.message), d.accept()))
pg.eval_on_selector('#btnBdikatTofes', "e=>e.click()")
```

**Never call `checkForm()` / `checkForm1301` from JS to "test" the page.** It passes, then runs
`enabledBtn()`, which leaves `#divBtns` disabled until the next postback, so every toolbar button is
dead, שידור included. If you already called it, reload the page.

**Read the verdict from the hidden state, not from scraped page text:**

| Read | Meaning |
|---|---|
| `hidHaveErr` | `"false"` = the form passed. **Empty string = the check never ran** — not a pass. Treat it as "no result" and find out why (usually a hidden button, or client-side validation refusing to submit). |
| `txtErr1` | The blocking message, when there is one. Populated even when not rendered where a text scrape would find it. |
| `hidSumKodsError` | Field-total mismatch flag. |

When a client-side validator blocks the postback, `hidHaveErr` stays empty and the failure shows
only as on-page red text — e.g. an empty required `txtNumNispachim` on רווח הון renders
"חובה למלא נתון זה". Scrape for `/חובה|שגיא|יש למלא/` as a secondary read whenever `hidHaveErr`
comes back empty.

**The income-tab check redirects to פרטים כלליים when it finishes.** That is normal, not a fault —
but it is a tab change, so it wipes `txt037`. Expect to land somewhere other than where you clicked.

**Do not read `errBcolor` or `hidErrCtlID` as errors.** `hidErrCtlID` is a *static registry* of every
control capable of showing an error, and dozens of fields carry the `errBcolor` class routinely — in
one real run 49 fields were pink while `hidHaveErr` was `false`. Counting pink fields reports
failures that do not exist.

**בדיקת טופס does NOT clear `txt037`** (verified), but navigating to another tab afterwards does. So
run it, and if you then move anywhere in the form, re-run the donations wizard before saving.

**A "cannot request a refund, income exceeds the threshold" verdict is not a form defect.** It means
the filer is above the refund-request ceiling and must file as an obligated filer with a תיק opened
at their פקיד שומה (number shown in the פרטי תיק header). No field edit clears it.

#### When the blocker is the filer's status, not the data

Some verdicts cannot be cleared by editing any field — the filer's *file type* is wrong, not their
numbers. The clearest example: `txtErr1` returning *"לא ניתן לבקש בקשה להחזר מס במקרה וההכנסה
החייבת גבוהה מ..."*. That means income exceeds the refund-request ceiling, so the short
refund-request route is closed and the person must file as an obligated filer with a proper תיק.

**Check for an existing פנייה before telling the user to open one.** They have very likely already
hit this and asked. Read `https://secapp.taxes.gov.il/sr-crm-pniyot/main/historyIncident` — the
same login already covers it — and report the inquiry number, date and status instead of sending
them to do work twice.

**Route for a new one:** אזור אישי → **הפניות שלי** → פנייה חדשה, category
**מס הכנסה > פתיחת או סגירת תיק ועדכון פרטים**. Quote the portal's exact error text in the body;
it identifies the problem to the assessor immediately.

**The "פתיחת תיק" tile in אזור אישי is a decoy here** — it opens only עוסק פטור, עסק זעיר or
rental-income files, none of which fit a salaried filer. Sending someone there wastes a round trip.

**The legal basis, useful if the assessor asks:** §131 requires an annual return from anyone liable
for the §121ב surtax — taxable income over the threshold — **even when the employer withheld
everything at source**. Salary plus capital gains both count toward it. This is the same condition
as the `chkHacnasaHayevet` checkbox.

**Fallback only if the פנייה stalls:** the פ"ש office named in the form's פרטי תיק header (code +
חוליה). Some offices additionally want **טופס 5329** (דו"ח פרטים אישיים והצהרה על מקורות הכנסה) as
the file-opening declaration. Do not submit 5329 or send the user to an office preemptively — the
פנייה is often sufficient, and filing the wrong instrument creates its own cleanup.

#### When the file is registered as self-employed

A salaried filer's תיק may still be registered as independent ("התיק הינו תיק עצמאי…"). Then:

- The portal demands `0` in 150 and 170, and after that `0` in 186/187 ("בעת שידור שדה 150, חובה לשדר
  שדה 186 ניתן לשדר עם אפס").
- If the registry holds a business address (`txtKtovetEsek` is disabled), `txtShemEsek` is mandatory and
  חישוב keeps bouncing to the personal tab until it is filled. Ask the user what to enter.
- At שידור, a "רגע לפני השידור" screen lists a missing 1320 annex. For a salaried filer with no business
  that year, a CPA advised continuing without it (המשך לשידור). That click is the user's, never yours.

#### Capital-gains annex tab

Answering `rbl02Hon` = כן makes a **רווח הון** tab appear (`LinkButton4`) that was not in the tab strip
before, and `txtNumNispachim` ("מספר כולל של נספחים") becomes a **required** field — leave it blank and
the tab's own check refuses to run. Transmission caps at 14 annexes. `lnkRH` is only a help popup and
`ddlNispach`'s `showUpload()` handler merely clears an error message: **nothing pre-populates the
annex**, so the per-sale data has to come from a document.

**What a Form 106 does and does not give you.** The 106 reports only the net gain and the tax
withheld. For §102 equity it shows two separate lines — `שווי הטבה לפי סעיף 102 - מסלול הכנסת עבודה`
(taxed as salary, already inside field 158) and `רווח הון מנייר ערך` — plus `מס רווח הון מנייר ערך`.
The annex needs sale date, proceeds and original cost **per sale**, which the 106 does not carry.

**Trustee sale confirmations.** If the filer sold shares through a trustee,
identify the trustee from the plan documents or ask the filer. Look for a confirmation for each sale,
such as a "Sale of Trustee Shares Activity Statement". Check the grant date, number of shares,
sale price, an *Income Component* (value at grant, taxed as
salary) and a *Capital Component*, plus the USD→NIS rate used. **Reconcile before entering
anything:** the income components summed in NIS must equal the 106's §102 salary line, and the
capital components its רווח הון line. On a real return these matched to within 0.31 ₪, which is what
proved the field mapping was right. These statements often print
*"cannot be submitted to the Tax Authorities as a statement
for tax return"* — they are fine as working data, but the formal instrument is the trustee's annual
certificate or טופס 867.

**Report a §102 capital-track sale on Form 1399י', `ddlNispach` option 53** (`טופס 1399י' - מניות/אופציות
לפי סעיף 102 מסלול הוני`). That is the Tax Authority's instruction for a gain the 106 shows at 25%:
[2025 guide, printed p. 48](https://www.gov.il/BlobFolder/generalpage/income-tax-guide-knowyourright/he/Guides_IncomeTax_da-2025.pdf#page=50) and [circular 3/2020, §2.10](https://www.gov.il/BlobFolder/policy/3-2020-income-tax-inst-/he/Policy_IncomeTaxInst_hor-03-2020.pdf#page=8).
The annex indexes the cost from the grant date, so settle the nominal-or-indexed question in Step 4 first.

**Alternative: Form 1322, option 60 (`ניירות ערך סחירים`), only if the filer's CPA confirms it.** Form
1399י' sends traded securities to 1322 in general, and one 2025 return was filed this way on a CPA's
advice: public-company RSUs, sold through the trustee, with the gain and its tax on the 106. The
assessment matched that return. Do not extend it to a sale with other paperwork or withholding, such as
shares moved to a private broker; ask the CPA. Never report the same sale on both forms. On the 1322:

- Code 13 (25%) gets the real gain: the 106's `רווח הון מנייר ערך` line.
- The sales-turnover field gets the total proceeds of **all** the trustee's sales that year, including
  sales that were 100% work-income component. Inside the 1322 annex this is field 56 (`txtRhC56`); on
  the main income tab it is **256** only. Field 056 excludes traded securities and must not get this
  amount.
- Withholding is not entered here; it goes in 042 (see *Income tab*).

**Adding an annex:** select `ddlNispach` (53 is the §102 annex; 60/64/65 are the 1322
tradable-securities annexes), click `btnHosafa`, then open the new row via `lnkArichaRH_<n>` (0-based). A 1399י' annex holds **one
sale**, so three sales means three annexes.

**1399י' annex form `frmRHseif102_<year>.aspx`:**

| Field | Value |
|---|---|
| `txtPirteiNeches` | free-text asset description |
| `ddlMocher` | `1` = בן הזוג הרשום (read the option labels; `3` = both spouses) |
| `rbl02Shayachut_0` | asset belongs to the registered spouse |
| `rbl02Prisa_1` | לא (spreading; `_0` reveals `ddlNumYear`) |
| `txt15` + `txtTar15` | gross proceeds **before** sale expenses, and sale date |
| `txt20` + `txtTar20` | original cost, and grant/acquisition date |
| `txt55` | sale expenses not already deducted from proceeds |

For §102 capital track the **original cost is the income component** already taxed as salary, and this
form indexes it from `txtTar20` (see Step 4).
`txtItra` ("יתרת מחיר מקורי") auto-computes — do not type into it.

**Validator types differ per field and `hidHaveErr` will not tell you.** `txt15` and `txt55` are
**Integer** (min 1); `txt20` is **Double**. Entering `50000.78` in `txt15` leaves `hidHaveErr` at
`"false"` while two `Page_Validators` sit invalid. Always read
`window.Page_Validators.filter(v => !v.isvalid)`, never `hidHaveErr` alone.

Validate each annex with its own `btnBdika`; the tab grid then shows
`הנספח עבר בדיקה בהצלחה` per row, and `btnChazara` returns to the רווח הון tab.

**Then feed the income tab summary**, or חישוב fails (see below): `txt054` = number of annexes
(auto-set), plus the total proceeds in the field that matches the annex. Per the portal's own help,
proceeds reported on **טופס 1399י' go in `txt056`**, and those on נספח ג1/ג2 (**1322**, tradable
securities) go in **`txt256`**.

#### Run חישוב — it validates far more than בדיקה does

`btnHishuv` ("חישוב") runs server-side cross-field checks that every tab's בדיקה passes straight
over, and it reports **one error at a time** as a red `.errfont` banner while `hidHaveErr` stays
`"false"`. So loop: run חישוב, read the banner, fix, save, run again — until no error is left. Treat a clean בדיקה on all tabs as necessary but nowhere near sufficient.

Read the banner with:

```python
pg.evaluate("""()=>[...document.querySelectorAll('.errfont')]
  .filter(e=>e.offsetParent!==null && (e.innerText||'').trim())
  .map(e=>e.innerText.trim())""")
```

**Disabled "mirror" code fields are the most common חישוב failure.** Several declarations store a
1-character code in a *disabled* field beside the radio (`txt331` for מקור הכנסה משותף, `txt263`
for the 85א/reportable-position pair, `txt365`, …). Disabled inputs are not submitted, so a postback
empties them while the radio still looks answered — producing
`אי התאמה בנתוני מקור הכנסה משותף לשדה 331` or `יש סימונים בשדות, אך אין ערך בשדה 263`.

The page ships the repair functions. Call **all** of them rather than chasing one code per חישוב
round, and diff the form afterwards to prove nothing else moved:

```python
pg.evaluate("""()=>{for(const k in window)
  if(typeof window[k]==='function' && /^check\\d+$/.test(k)) { try{ window[k]() }catch(e){} }}""")
```

Functions whose controls live on another tab throw harmlessly. The mapping is **not** the radio
index — `do331()` maps `_1`→"1", `_2`→"", `_0`→"2" — so never write these codes by hand.

**Per-spouse breakdowns must match their totals.** `אי התאמה בין סה''כ ניכוי במקור (שדה 040)` means
field 040 has a total with no split: fill `txtSeif70` (number of certificates attached) and
`txtMasNuka70Rashum` / `txtMasNuka70Bz`, exactly as row 84 does with `txtSeif69` → `txt042`.

**Leave the other spouse's cell EMPTY, never `0`.** The 040 and 043 splits (`txtMasNuka70Rashum`/`Bz`,
`txtMasNuka71Rashum`/`Bz`) have RangeValidators that reject `0`. While one fails, שידור does nothing
visible.

**Don't promise the user a number from חישוב.** In the online 1301 system it can finish by only
validating and recomputing the checksums (`hidSumKodsFromServer` / `hidSumKodsFromClient`), with no tax
result; the amount then arrives in the assessment notice. If `frmResult.aspx` does appear, it gives מס
ברוטו, זיכויים, מס מגיע, ניכויים במקור, חיוב שערוך and `יתרת מס להיום`: report that rather than the
skill's estimate, but it only computes what was entered, so it does not prove the right annex was used.

#### Saving
- Save button: `page.click('#btnShmiraZemani')` (NOT `__doPostBack` which may lose disabled fields).
- After save, verify all fields retained their values — especially `txt037` (donations), `txt086`, `txt249` which can be cleared by postbacks. If `txt037` was cleared, re-run the donations wizard and save again.
- Success message: "הדו''ח נשמר בהצלחה – שמירה זמנית"

#### Document upload (מערכת צרופות)

The **נספחים tab (LinkButton8) is empty** — it is not the upload route. Call `showZrufot()` from any
data tab (it is the top-nav "העלאת מסמכים"). It opens in the **same tab**, not a new one. A gate appears in the `frmGoToZrufot` iframe warning that
changes are not saved on the way out: pick `rbImShmira90` (with save) and click its `btnIshur`. That
lands on `TmDocMagrCntr/startpage.aspx`.

Accepted: xlsx, docx, jpeg, jpg, bmp, gif, pdf, csv — max 30MB each. **PNG is not accepted.** Do not
upload the skill's own `refund-report-*.md` or `form-135-filled-*.pdf`: they are working notes, and
uploading a self-generated "Form 135" carrying an estimated refund into a 1301 filing puts a wrong
number in front of the assessor.

Upload with the **file chooser**, through the visible `.k-upload-button` inside the open modal, not by
setting the input directly:

```python
with pg.expect_file_chooser() as fc:
    pg.evaluate("""()=>{const m=[...document.querySelectorAll('.modal')].filter(x=>x.offsetParent!==null)[0]||document;
      const d=[...m.querySelectorAll('.k-upload-button')].filter(e=>e.offsetParent!==null)[0];
      d.querySelector('input[type=file]').click();}""")
fc.value.set_files(files)          # all files in ONE action
```

`set_input_files` on the Kendo input **silently does nothing useful** — the widget shows every file as
`k-file-success` but no `GetDocDetailsByDocName` request fires and the Angular model stays empty, so
אישור saves nothing. The file-chooser path is the only one that drives the pipeline.

Then click **the visible** אישור: several hidden buttons share that label, and clicking one corrupts
the modal state and leaves the real button disabled (`enablebtnok`). Filter on `is_visible()`.
The commit is slow — the modal shows "שומר" for up to a minute, then clears.

**Verifying what actually landed — this is where it goes wrong.** Committed files live in
`Groups[].FilesList[].FileLoadName`, fetched by the category directive's `goBringGroups(0)`.
**`vm.filesUpload` is only the staging list and always reads 0 after a successful commit.** Reading it
to confirm makes a working upload look failed; retrying then duplicates everything. A `SaveTzrufa`
200 plus "נקלט בהצלחה" is the real success signal — trust it.

```python
pg.evaluate("""()=>{const outer=[...document.querySelectorAll('.ng-isolate-scope')]
   .filter(e=>/הוספת מסמכים לדו/.test(e.innerText||''))[0];
 const so=angular.element(outer).isolateScope(); so.vm.open=true; so.$apply();
 const cat=[...outer.querySelectorAll('.ng-isolate-scope')].filter(e=>e.getAttribute('categories')!==null)[0];
 angular.element(cat).isolateScope().vm.goBringGroups(0);}""")
# then read FilesList[].FileLoadName and count copies per name
```

**Removing duplicates.** The per-file delete buttons do not render when
`ctrlGroupData.ModEnter == 2`, so call the row directive's functions directly. Identity is **LogID**
(unique per upload); `vm.deleteDoc()` PUTs to `ShDocuments/deleteTzrufaFromMagar` and splices the
local list, so re-find the next target **by LogID after every delete** instead of precomputing
indices. Guard against deleting a filename's last copy.

```python
s.vm.toDelete(idx); s.vm.deleteDoc()   # idx = current index of the target LogID
```

Finish with "סיום" → confirm the `wnd_Close` modal's אישור, which returns to the form.

#### Ask the Authority what is missing, don't infer it

`בדיקת מסמכים חסרים` on `frmMenu` (`rbMismacimHaserim` + tik + year → `btnIshur`) returns the Tax
Authority's own verdict, e.g. `לא נמצאו מסמכים חסרים`. Run it before telling the user the paperwork is
complete — it beats reconstructing the requirement list from the form's "מצ"ב" labels.

5. **NEVER click Submit (btnShidur).** Tell the user: "All fields are filled. Review the form in the browser and submit manually when ready."

### Step 8: Summary

Report to the user:
- Expected refund (or balance owed)
- Files generated: report (.md) and PDF (.pdf)
- If Playwright was used: number of fields filled, screenshots taken
- Remind: "This is an estimate. The Tax Authority may adjust based on their records. Review all values before submitting."
