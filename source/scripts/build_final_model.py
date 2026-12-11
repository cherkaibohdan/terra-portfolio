#!/usr/bin/env python3
"""Build portfolio/files/Terra-Financial-Model.xlsx with live formulas.

Run:  python3 scripts/build_final_model.py
Blue cells are inputs. Black cells are formulas. Assumptions and Actuals live on
separate sheets; nothing on the Actuals sheet feeds an assumption without a label.
"""
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

OUT = Path(__file__).resolve().parent.parent / "portfolio" / "files" / "Terra-Financial-Model.xlsx"

INK = "10242B"
BLUE = Font(name="Arial", size=10, color="0000FF")
BLK = Font(name="Arial", size=10, color="000000")
BOLD = Font(name="Arial", size=10, bold=True)
HEAD = Font(name="Arial", size=10, bold=True, color="FFFFFF")
TITLE = Font(name="Arial", size=14, bold=True, color=INK)
NOTE = Font(name="Arial", size=9, italic=True, color="555555")
HFILL = PatternFill("solid", fgColor=INK)
INFILL = PatternFill("solid", fgColor="EAF1F8")
ACTFILL = PatternFill("solid", fgColor="E6F2EC")
WARNFILL = PatternFill("solid", fgColor="FBEFD9")
thin = Side(style="thin", color="C8CFCB")
BOX = Border(left=thin, right=thin, top=thin, bottom=thin)

wb = Workbook()


def header(ws, row, labels, widths=None):
    for i, text in enumerate(labels, 1):
        c = ws.cell(row=row, column=i, value=text)
        c.font, c.fill, c.alignment = HEAD, HFILL, Alignment(wrap_text=True, vertical="center")
    if widths:
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[chr(64 + i)].width = w


# ---------------------------------------------------------------- README
ws = wb.active
ws.title = "README"
ws["A1"] = "Terra financial model"
ws["A1"].font = TITLE
lines = [
    "Company: Terra, a free underground-exploration map (BUS 3221 final package). Decision: CLOSE. The model shows what continuing would have required.",
    "As of 2026-12-10. Built by scripts/build_final_model.py; every number is a live formula or a labelled input.",
    "",
    "HOW TO USE",
    "1. Pick a scenario in Assumptions!C3 (1 = Conservative, 2 = Base, 3 = Bullish). Every sheet recalculates.",
    "2. Blue cells with a light-blue fill are inputs you can change. Black cells are formulas. Do not overwrite them.",
    "3. Green-filled cells on the Actuals sheet are things that happened and have a record. Amber cells are actual costs: the two AI memberships are founder-stated ($200 a month each, no receipt filed); blank ones are unknown, not zero.",
    "",
    "WHAT IS ACTUAL AND WHAT IS NOT",
    "- Actuals sheet: counts from the repo and the live app, with the file that proves each one. Revenue to date is $0 and nobody has paid.",
    "- Assumptions sheet: every forward-looking number (price, conversion, churn, costs). Each has a source URL or the word 'assumption', plus a confidence rating.",
    "- The model's paid tiers are hypotheses to test. They are not forecasts supported by customer evidence.",
    "",
    "SHEETS",
    "Assumptions | Actuals | UnitEconomics (CAC, margin, AI cost per transaction, LTV) | BreakEven | Sensitivity | History (older models kept for the record) | Checks",
    "",
    "AI COST NOTE",
    "Terra's running app makes no AI model calls. AI is used to build and operate the company (Claude Code, Codex). So 'AI cost per transaction' is shown two ways: build-time AI cost per reviewed search area, and a placeholder for runtime AI cost if automated source extraction is added.",
]
for i, t in enumerate(lines, 3):
    ws.cell(row=i, column=1, value=t).font = BOLD if t.isupper() or t.startswith("HOW") or t.startswith("WHAT") or t.startswith("SHEETS") or t.startswith("AI COST") else BLK
ws.column_dimensions["A"].width = 150

# ---------------------------------------------------------------- Assumptions
A = wb.create_sheet("Assumptions")
A["A1"] = "Assumptions (inputs). Scenario columns B-D; column E is the live selected value."
A["A1"].font = TITLE
A["A3"] = "Scenario selector (1 Conservative, 2 Base, 3 Bullish)"
A["A3"].font = BOLD
A["C3"] = 2
A["C3"].font, A["C3"].fill, A["C3"].border = BLUE, INFILL, BOX
A["D3"] = '=CHOOSE(C3,"Conservative","Base","Bullish")'
A["D3"].font = BOLD
dv = DataValidation(type="whole", operator="between", formula1="1", formula2="3", allow_blank=False)
A.add_data_validation(dv)
dv.add("C3")
header(A, 5, ["Input", "Conservative", "Base", "Bullish", "Selected", "Unit", "Source / basis", "Confidence"],
       [52, 14, 14, 14, 14, 16, 90, 12])

NSS = "https://www.wikipedia.com/wiki/NSS_News (NSS: ~10,000 members, ~250 grottos; sources range 8,000-12,000)"
GAIA = "https://subger.com/en/nz/service/gaia-gps (third-party listing: Gaia Premium $39.99/yr, Premium World $59.99/yr); verify at gaiagps.com"
STRIPE = "https://stripe.com/pricing (standard card pricing 2.9% + $0.30); verify before use"
ROWS = [
    # key, label, cons, base, bull, unit, source, confidence, fmt
    ("sec_market", "MARKET AND FUNNEL", None, None, None, None, None, None, None),
    ("nss_members", "Reachable cavers (NSS-sized community)", 10000, 10000, 10000, "people", NSS, "Medium", "#,##0"),
    ("grottos", "Local chapters (grottos)", 250, 250, 250, "chapters", NSS, "Medium", "#,##0"),
    ("signup_share", "Year-1 free accounts as share of reachable cavers", 0.05, 0.12, 0.25, "%", "Assumption. Evidence: 3 seed cavers brought 6 more (2 each) in about a week (docs: Terra-Traction-Evidence.docx). One contributor covered nearly every Austin cave.", "Low", "0.0%"),
    ("paid_conv", "Free accounts that become paying individuals", 0.02, 0.04, 0.08, "%", "Assumption. No customer has paid yet. Typical freemium conversion is a hypothesis to test, not an observed number.", "Low", "0.0%"),
    ("grotto_share", "Grottos that pay for private group sharing", 0.02, 0.06, 0.12, "%", "Assumption. Private grotto sharing was requested by reviewers; no grotto has been offered a price.", "Low", "0.0%"),
    ("sec_price", "PRICES", None, None, None, None, None, None, None),
    ("price_ind", "Individual membership, per year", 29, 39, 59, "$/yr", GAIA, "Medium", "$#,##0.00"),
    ("price_grotto", "Grotto plan (private group sharing), per year", 120, 180, 300, "$/yr", "Assumption: about the price of 3-5 individual memberships. Untested.", "Low", "$#,##0.00"),
    ("churn", "Annual churn of paying accounts", 0.40, 0.30, 0.20, "%", "Assumption. No retention data beyond 3 of 3 seed cavers still storing pins privately after about 3 weeks.", "Low", "0.0%"),
    ("sec_cost", "COSTS (cash)", None, None, None, None, None, None, None),
    ("ai_sub", "AI membership per founder, per month", 200, 200, 200, "$/mo", "Founder-stated on 2026-12-10: each founder paid for a $200 AI membership. No receipt is filed with the project. Was unverified.", "Medium", "$#,##0.00"),
    ("founders", "Founders paying subscriptions", 2, 2, 2, "people", "Bohdan and Ian.", "High", "0"),
    ("vps", "Server (VPS) per month", 20, 20, 20, "$/mo", "Assumption. Ian's server bill is unknown (see Actuals).", "Low", "$#,##0.00"),
    ("domain", "Domain and hosting per year", 15, 15, 15, "$/yr", "Assumption. The chatgpt.site hosting has no known charge.", "Low", "$#,##0.00"),
    ("marketing", "Marketing spend per month", 0, 100, 250, "$/mo", "Assumption. No paid marketing has run.", "Low", "$#,##0.00"),
    ("fee_pct", "Card fee, percent of sale", 0.029, 0.029, 0.029, "%", STRIPE, "Medium", "0.0%"),
    ("fee_fix", "Card fee, fixed per charge", 0.30, 0.30, 0.30, "$", STRIPE, "Medium", "$#,##0.00"),
    ("sec_var", "VARIABLE COSTS AND AI", None, None, None, None, None, None, None),
    ("host_var", "Storage and bandwidth per paying account, per month", 0.02, 0.02, 0.02, "$/mo", "Assumption. Uploads are capped at 5 MB per file and 50 MB per workspace in the hosted worker (worker.mjs, 0000_workspace.sql).", "Low", "$#,##0.00"),
    ("circles_pm", "Search areas a paying account has reviewed, per month", 2, 2, 2, "areas", "Assumption.", "Low", "0.0"),
    ("ai_runtime", "Runtime AI cost per reviewed search area (if automated extraction is added)", 0.10, 0.10, 0.10, "$/area", "Placeholder to be measured. The shipped app makes no model calls, so today this is $0.", "Low", "$#,##0.00"),
    ("sec_labor", "LABOR AND ACQUISITION EFFORT", None, None, None, None, None, None, None),
    ("rate", "Founder time valued at", 25, 25, 25, "$/hr", "docs/terra_class_final_20261127.md (same $25/hr used in the class report).", "Medium", "$#,##0.00"),
    ("ops_hours", "Support and review hours per month (fixed)", 20, 20, 20, "hrs/mo", "Assumption. The class report modelled 1-10 review hours per ten areas.", "Low", "0.0"),
    ("grotto_hours", "Hours to win one grotto (outreach, call, demo)", 4, 3, 2, "hrs", "Assumption. No grotto sales conversation has been timed.", "Low", "0.0"),
]
r = 6
REF = {}
for key, label, c, b, u, unit, src, conf, fmt in ROWS:
    if key.startswith("sec_"):
        A.cell(row=r, column=1, value=label).font = BOLD
        for col in range(1, 9):
            A.cell(row=r, column=col).fill = PatternFill("solid", fgColor="DDE5E4")
        r += 1
        continue
    A.cell(row=r, column=1, value=label).font = BLK
    for col, v in zip((2, 3, 4), (c, b, u)):
        cell = A.cell(row=r, column=col, value=v)
        cell.font, cell.fill, cell.border = BLUE, INFILL, BOX
        cell.number_format = fmt
    e = A.cell(row=r, column=5, value=f"=CHOOSE($C$3,B{r},C{r},D{r})")
    e.font, e.border, e.number_format = BOLD, BOX, fmt
    A.cell(row=r, column=6, value=unit).font = BLK
    s = A.cell(row=r, column=7, value=src)
    s.font, s.alignment = NOTE, Alignment(wrap_text=True, vertical="top")
    A.cell(row=r, column=8, value=conf).font = BLK
    REF[key] = f"Assumptions!$E${r}"
    r += 1
A.freeze_panes = "B6"

# ---------------------------------------------------------------- Actuals
T = wb.create_sheet("Actuals")
T["A1"] = "Actuals: things that happened, each with a record. Green = verified. Amber blank = not verified, left empty on purpose."
T["A1"].font = TITLE
header(T, 3, ["Metric", "Value", "Unit", "As of", "Record that proves it"], [58, 16, 14, 14, 100])
ACT = [
    ("Revenue to date", 0, "$", "2026-12-10", "docs/terra_class_final_20261127.md (core price $0; nobody has paid); notes/ian/company-readiness-20261028/cost-and-evidence-record.json", True),
    ("Paid orders to date", 0, "orders", "2026-12-10", "Same record. The $19 sales flow in PR #9 is a local simulator and never charged.", True),
    ("Cavers who reviewed Terra (named in traction doc)", 9, "people", "2026-11-28", "Terra-Traction-Evidence.docx (Ian): 3 direct, 6 referred; 3 grotto leaders among them", True),
    ("Cavers who kept using it (stored pins privately)", 3, "people", "2026-11-28", "Terra-Traction-Evidence.docx", True),
    ("Reviewed source search areas (circles) on the map", 4781, "areas", "2026-12-01", "docs/terra_class_final_20261127.md (revised Dec 1)", True),
    ("Source records in the public catalog", 262221, "records", "2026-12-01", "docs/terra_class_final_20261127.md", True),
    ("  of which classified as caves", 83530, "records", "2026-12-01", "docs/terra_class_final_20261127.md", True),
    ("Source pages retained by the Nov 16-19 crawl", 568, "records", "2026-11-27", "notes/ian/company-readiness-20261028/cost-and-evidence-record.json (source_campaign)", True),
    ("Crawl seed URLs", 355, "URLs", "2026-11-27", "Same record", True),
    ("Keyword mentions found in crawl", 2946, "mentions", "2026-11-27", "docs/terra_class_final_20261127.md", True),
    ("Explicit distance clues (original run)", 7, "clues", "2026-11-27", "Same", True),
    ("Explicit distance clues (reprocessed, same cache)", 15, "clues", "2026-11-27", "Same", True),
    ("Campaign records in the app", 2, "campaigns", "2026-11-27", "cost-and-evidence-record.json (observed_operations)", True),
    ("Campaign page-visit rows", 1, "rows", "2026-11-27", "Same. A visit row is not a unique visitor or a conversion.", True),
    ("Campaign responses and qualified responses", 0, "responses", "2026-11-27", "docs/terra_current_state.md", True),
    ("Python tests passing (apps/public_explore), my run", 297, "tests", "2026-12-10", "pytest apps/public_explore on branch claude/final-package (from team/class-map-dec2 at 6d16aa6)", True),
    ("JavaScript tests passing / failing", "76 pass / 3 fail", "tests", "2026-12-10", "portfolio/records/test-run-2026-12-10.txt (was 50 pass / 29 fail before the test-setup fix in PR #17)", True),
    ("Commits across all branches", 281, "commits", "2026-12-03", "git rev-list --all --count (Bohdan 179, Codex 92, Ian 3 by author line)", True),
    ("Pull requests opened / merged", "16 / 6", "PRs", "2026-12-10", "gh pr list on cherkaibohdan/cave-mapping", True),
    ("Measured Claude Code tokens, this Mac, Dec 2026: input", 312, "tokens", "2026-12-10", "~/.claude/projects/*Cave-Mapping*/*.jsonl, model claude-haiku-5-5, 156 calls. Earlier months are not on this Mac.", True),
    ("  output", 102248, "tokens", "2026-12-10", "Same", True),
    ("  cache write", 1031409, "tokens", "2026-12-10", "Same", True),
    ("  cache read", 12434568, "tokens", "2026-12-10", "Same", True),
]
r = 4
for label, val, unit, asof, rec, ok in ACT:
    T.cell(row=r, column=1, value=label).font = BLK
    c = T.cell(row=r, column=2, value=val)
    c.font, c.fill, c.border = BLK, ACTFILL, BOX
    if isinstance(val, int):
        c.number_format = "#,##0"
    T.cell(row=r, column=3, value=unit).font = BLK
    T.cell(row=r, column=4, value=asof).font = BLK
    x = T.cell(row=r, column=5, value=rec)
    x.font, x.alignment = NOTE, Alignment(wrap_text=True, vertical="top")
    if label.startswith("Reviewed source search"):
        ACT_CIRCLES = f"Actuals!$B${r}"
    if label.startswith("Cavers who reviewed"):
        ACT_REVIEW = f"Actuals!$B${r}"
    r += 1
r += 1
T.cell(row=r, column=1, value="ACTUAL COSTS (founder-stated where filled; blank means unknown, not zero)").font = BOLD
r += 1
header(T, r, ["Cost line", "Amount paid", "Period", "Terra share", "What is needed to verify"])
r += 1
COSTS = [
    ("AI membership (Bohdan)", 200, "per month, Sep-Dec 2026", "Founder-stated 2026-12-10. No receipt filed."),
    ("AI membership (Ian)", 200, "per month, Sep-Dec 2026", "Founder-stated by Bohdan 2026-12-10. No receipt filed."),
    ("VPS (Ian)", None, None, "Invoice or receipt with amount and billing period"),
    ("Domain / stable hosting", None, None, "Invoice or receipt with amount and billing period"),
    ("Email / storage", None, None, "Invoice or receipt with amount and billing period"),
    ("Other tools", None, None, "Invoice or receipt with amount and billing period"),
]
COST_FIRST = r
for line, amt, period, note in COSTS:
    T.cell(row=r, column=1, value=line).font = BLK
    for col in (2, 3, 4):
        c = T.cell(row=r, column=col)
        c.fill, c.border = WARNFILL, BOX
    if amt is not None:
        T.cell(row=r, column=2, value=amt).number_format = "$#,##0.00"
        T.cell(row=r, column=3, value=period)
    T.cell(row=r, column=5, value=note).font = NOTE
    r += 1
COST_LAST = r - 1
T.cell(row=r, column=1, value="Total known actual spend, per month").font = BOLD
tot = T.cell(row=r, column=2, value=f'=IF(COUNT(B{COST_FIRST}:B{COST_LAST})=0,"unverified",SUM(B{COST_FIRST}:B{COST_LAST}))')
tot.font, tot.border = BOLD, BOX
T.cell(row=r, column=5, value="Monthly total of the amounts entered. Server and other tools are still unknown.").font = NOTE
T.freeze_panes = "A4"

# ---------------------------------------------------------------- UnitEconomics
U = wb.create_sheet("UnitEconomics")
U["A1"] = '="Unit economics: "&Assumptions!D3&" scenario"'
U["A1"].font = TITLE
header(U, 3, ["Line", "Individual", "Grotto", "How it is calculated"], [58, 16, 16, 100])
UROW = {}


def put(row, key, label, f_ind, f_grot, how, fmt="$#,##0.00", bold=False):
    U.cell(row=row, column=1, value=label).font = BOLD if bold else BLK
    for col, f in ((2, f_ind), (3, f_grot)):
        if f is None:
            continue
        c = U.cell(row=row, column=col, value=f)
        c.font, c.number_format, c.border = (BOLD if bold else BLK), fmt, BOX
    U.cell(row=row, column=4, value=how).font = NOTE
    UROW[key] = row


R = REF
put(4, "price_y", "Price per year", f"={R['price_ind']}", f"={R['price_grotto']}", "Assumptions")
put(5, "price_m", "Revenue per account-month", "=B4/12", "=C4/12", "Annual price divided by 12")
put(6, "fee_m", "Card fee per account-month", f"=(B4*{R['fee_pct']}+{R['fee_fix']})/12", f"=(C4*{R['fee_pct']}+{R['fee_fix']})/12", "One annual charge per account: percent plus fixed fee, spread over 12 months")
put(7, "var_m", "Storage and bandwidth per account-month", f"={R['host_var']}", f"={R['host_var']}*5", "Grottos assumed to hold 5x one individual's files")
put(8, "ai_m", "Runtime AI cost per account-month", f"={R['ai_runtime']}*{R['circles_pm']}", f"={R['ai_runtime']}*{R['circles_pm']}*5", "AI cost per area x areas reviewed per month. $0.10 is a placeholder; today the app makes no model calls")
put(9, "cm", "Margin per account-month (contribution)", "=B5-B6-B7-B8", "=C5-C6-C7-C8", "Revenue minus fee, storage and AI", bold=True)
put(10, "cmp", "Margin per sale, percent of revenue", "=B9/B5", "=C9/C5", "Contribution divided by revenue", fmt="0.0%")
put(11, "msale", "Margin per annual sale ($)", "=B9*12", "=C9*12", "Contribution x 12", bold=True)

U.cell(row=13, column=1, value="ACQUISITION").font = BOLD
put(14, "newpay", "New paying accounts in year 1", f"={R['nss_members']}*{R['signup_share']}*{R['paid_conv']}", f"={R['grottos']}*{R['grotto_share']}", "Free accounts x conversion; grottos x share that pay", fmt="#,##0.0")
put(15, "mkt", "Marketing spend in year 1", f"={R['marketing']}*12", "=0", "All marketing is assigned to individuals; grottos are won by founder outreach")
put(16, "lab", "Founder time to win them (value)", f"=0", f"={R['grotto_hours']}*{R['rate']}", "Hours per grotto x hourly value, per grotto won")
put(17, "cac", "Customer acquisition cost (CAC)", '=IF(B14>0,B15/B14,"n/a")', f"=C16", "Individuals: marketing / new payers. Grotto: outreach time to win one", bold=True)
put(18, "payback", "Payback on CAC (months)", '=IF(AND(ISNUMBER(B17),B9>0),B17/B9,"n/a")', '=IF(C9>0,C17/C9,"n/a")', "CAC / margin per month", fmt="0.0")
put(19, "ltv", "Lifetime value (LTV)", f"=B9*12/{R['churn']}", f"=C9*12/{R['churn']}", "Annual margin / annual churn", bold=True)
put(20, "ltvcac", "LTV to CAC", '=IF(AND(ISNUMBER(B17),B17>0),B19/B17,"no paid CAC")', '=IF(C17>0,C19/C17,"n/a")', "A ratio above 3 is a common rule of thumb", fmt="0.0")

U.cell(row=22, column=1, value="AI COST PER TRANSACTION").font = BOLD
put(23, "ai_build", "Build-time AI cost per reviewed search area", f"={R['ai_sub']}*{R['founders']}*3/{ACT_CIRCLES}", None,
    "Subscriptions x 2 founders x 3 months (Sep 18-Dec 10) / 4,781 areas. Founder-stated $200 a month each; no receipt filed")
put(24, "ai_run", "Runtime AI cost per reviewed search area", "=0", None, "The shipped app makes no model calls: $0 per transaction today")
put(25, "ai_acc", "AI cost per paying account-month (if automated extraction added)", "=B8", "=C8", "From the placeholder above")

U.cell(row=27, column=1, value="YEAR-1 P&L (selected scenario)").font = BOLD
put(28, "rev", "Revenue", f"=B14*B4+C14*C4", None, "New payers x annual price (assumes all payers join at the start; an upper bound for year 1)", bold=True)
put(29, "fees", "Card fees", f"=B14*(B4*{R['fee_pct']}+{R['fee_fix']})+C14*(C4*{R['fee_pct']}+{R['fee_fix']})", None, "Per charge")
put(30, "varc", "Storage and runtime AI", "=12*(B14*(B7+B8)+C14*(C7+C8))", None, "Variable cost x 12 months")
put(31, "fixed", "Fixed cash costs", f"=12*{R['ai_sub']}*{R['founders']}+12*{R['vps']}+{R['domain']}+{R['marketing']}*12", None, "AI subscriptions, server, domain, marketing")
put(32, "net", "Net cash result", "=B28-B29-B30-B31", None, "Revenue minus all of the above", bold=True)
put(33, "labor", "Founder time (valued)", f"=12*{R['ops_hours']}*{R['rate']}+C14*{R['grotto_hours']}*{R['rate']}", None, "Ops hours + grotto outreach, at $25/hr")
put(34, "netl", "Net result including founder time", "=B32-B33", None, "What the business earns after paying the founders $25/hr", bold=True)
U.freeze_panes = "B4"

# ---------------------------------------------------------------- BreakEven
B = wb.create_sheet("BreakEven")
B["A1"] = '="Break-even: "&Assumptions!D3&" scenario"'
B["A1"].font = TITLE
header(B, 3, ["Line", "Cash only", "With founder time", "How it is calculated"], [60, 18, 18, 100])


def bput(row, label, f1, f2, how, fmt="$#,##0.00", bold=False):
    B.cell(row=row, column=1, value=label).font = BOLD if bold else BLK
    for col, f in ((2, f1), (3, f2)):
        c = B.cell(row=row, column=col, value=f)
        c.font, c.number_format, c.border = (BOLD if bold else BLK), fmt, BOX
    B.cell(row=row, column=4, value=how).font = NOTE


bput(4, "Fixed cash cost per month", f"=(UnitEconomics!B31)/12", f"=(UnitEconomics!B31)/12", "From UnitEconomics (year-1 fixed cash / 12)")
bput(5, "Founder time per month (valued)", "=0", f"={R['ops_hours']}*{R['rate']}", "Ops hours x hourly value")
bput(6, "Total monthly cost to cover", "=B4+B5", "=C4+C5", "")
bput(7, "Margin from grottos at scenario count, per month", "=UnitEconomics!C14*UnitEconomics!C9", "=UnitEconomics!C14*UnitEconomics!C9-UnitEconomics!C14*UnitEconomics!C16/12", "Paying grottos x margin per grotto-month (second column nets out outreach time spread over 12 months)")
bput(8, "Margin still needed from individuals, per month", "=MAX(0,B6-B7)", "=MAX(0,C6-C7)", "")
bput(9, "Paying individuals needed to break even", '=IF(UnitEconomics!B9>0,B8/UnitEconomics!B9,"n/a")', '=IF(UnitEconomics!B9>0,C8/UnitEconomics!B9,"n/a")', "Needed margin / margin per individual-month", fmt="#,##0", bold=True)
bput(10, "Free accounts needed at the scenario's conversion", f'=IF(ISNUMBER(B9),B9/{R["paid_conv"]},"n/a")', f'=IF(ISNUMBER(C9),C9/{R["paid_conv"]},"n/a")', "Paying individuals / conversion rate", fmt="#,##0", bold=True)
bput(11, "...as share of the reachable community", f'=IF(ISNUMBER(B10),B10/{R["nss_members"]},"n/a")', f'=IF(ISNUMBER(C10),C10/{R["nss_members"]},"n/a")', "Free accounts needed / reachable cavers", fmt="0.0%")
bput(12, "Months to break even at the scenario's year-1 pace", '=IF(AND(ISNUMBER(B9),UnitEconomics!B14>0),B9/(UnitEconomics!B14/12),"n/a")', '=IF(AND(ISNUMBER(C9),UnitEconomics!B14>0),C9/(UnitEconomics!B14/12),"n/a")', "Assumes new individual payers arrive evenly across 12 months", fmt="0.0")
bput(14, "Reference: Gaia-like pricing check", f'=UnitEconomics!B4', "", "Individual price vs. Gaia Premium $39.99/yr (third-party listing)")

# ---------------------------------------------------------------- Sensitivity
S = wb.create_sheet("Sensitivity")
S["A1"] = "Paying individuals needed to break even (cash only): price vs. fixed monthly cash cost"
S["A1"].font = TITLE
S["A2"] = "Uses the selected scenario's fee, storage and AI assumptions. Grotto income is ignored here to show the worst case."
S["A2"].font = NOTE
S["A4"] = "Price per year (rows) / fixed monthly cash cost (columns)"
S["A4"].font = BOLD
costs = [150, 250, 350, 500]
prices = [19, 29, 39, 49, 59, 79]
for j, cst in enumerate(costs):
    c = S.cell(row=4, column=2 + j, value=cst)
    c.font, c.fill, c.number_format = BLUE, INFILL, "$#,##0"
for i, p in enumerate(prices):
    rr = 5 + i
    c = S.cell(row=rr, column=1, value=p)
    c.font, c.fill, c.number_format = BLUE, INFILL, "$#,##0"
    for j in range(len(costs)):
        col = chr(66 + j)
        f = (f"=IF(($A{rr}/12-($A{rr}*{R['fee_pct']}+{R['fee_fix']})/12-{R['host_var']}-{R['ai_runtime']}*{R['circles_pm']})>0,"
             f"{col}$4/($A{rr}/12-($A{rr}*{R['fee_pct']}+{R['fee_fix']})/12-{R['host_var']}-{R['ai_runtime']}*{R['circles_pm']}),\"n/a\")")
        c = S.cell(row=rr, column=2 + j, value=f)
        c.number_format, c.border, c.font = "#,##0", BOX, BLK
S.column_dimensions["A"].width = 52
for col in "BCDE":
    S.column_dimensions[col].width = 14

# ---------------------------------------------------------------- History
H = wb.create_sheet("History")
H["A1"] = "Earlier models, kept as a record. They describe different offers and are not used above."
H["A1"].font = TITLE
header(H, 3, ["Model", "Offer", "Result", "Record"], [46, 50, 60, 80])
hist = [
    ("Sept 29 service model", "Assisted cave-mapping job at $900", "-$116.70 per job after labor (assumed price; no customer)", "docs/26-september-29-business-decision.md; outputs/01a0ea6b-b26a-7ec1-94e0-706edc8f0a50/Terra-Business-Model-2026-09-29.xlsx"),
    ("Class report, small workload", "Review ten source areas, $25 cash, 6 min each", "$5.00 per reviewed area (cash + time at $25/hr)", "docs/terra_class_final_20261127.md"),
    ("Class report, moderate workload", "$75 cash, 24 min each", "$17.50 per reviewed area", "same"),
    ("Class report, large workload", "$150 cash, 60 min each", "$40.00 per reviewed area", "same"),
]
for i, row in enumerate(hist, 4):
    for j, v in enumerate(row, 1):
        c = H.cell(row=i, column=j, value=v)
        c.font, c.alignment = BLK, Alignment(wrap_text=True, vertical="top")
H["A9"] = "Reconciliation of the class-report scenarios with this model's rate:"
H["A9"].font = BOLD
header(H, 10, ["Scenario", "Cash $", "Minutes per area", "Cost per reviewed area (formula)"])
for i, (nm, cash, mins) in enumerate([("Small", 25, 6), ("Moderate", 75, 24), ("Large", 150, 60)], 11):
    H.cell(row=i, column=1, value=nm).font = BLK
    for col, v in ((2, cash), (3, mins)):
        c = H.cell(row=i, column=col, value=v)
        c.font, c.fill = BLUE, INFILL
    f = H.cell(row=i, column=4, value=f"=(B{i}+(10*C{i}/60)*{R['rate']})/10")
    f.number_format, f.font = "$#,##0.00", BLK

# ---------------------------------------------------------------- Checks
C = wb.create_sheet("Checks")
C["A1"] = "Checks (all should be TRUE)"
C["A1"].font = TITLE
header(C, 3, ["Check", "Result"], [80, 14])
checks = [
    ("Scenario selector is 1, 2 or 3", "=OR(Assumptions!C3=1,Assumptions!C3=2,Assumptions!C3=3)"),
    ("Margin per individual account-month is positive", "=UnitEconomics!B9>0"),
    ("Margin per grotto account-month is positive", "=UnitEconomics!C9>0"),
    ("Net cash result = revenue - fees - variable - fixed", "=ROUND(UnitEconomics!B32-(UnitEconomics!B28-UnitEconomics!B29-UnitEconomics!B30-UnitEconomics!B31),6)=0"),
    ("Net with founder time = net cash - founder time", "=ROUND(UnitEconomics!B34-(UnitEconomics!B32-UnitEconomics!B33),6)=0"),
    ("Class-report small scenario reconciles to $5.00 per area", "=ROUND(History!D11,2)=5"),
    ("Class-report moderate scenario reconciles to $17.50 per area", "=ROUND(History!D12,2)=17.5"),
    ("Class-report large scenario reconciles to $40.00 per area", "=ROUND(History!D13,2)=40"),
    ("Actual revenue to date is 0 and actual orders are 0 (no paid orders recorded)", "=AND(Actuals!B4=0,Actuals!B5=0)"),
    ("Actual cost total is a number, or 'unverified' when nothing is entered", f'=OR(Actuals!B{COST_LAST + 1}="unverified",ISNUMBER(Actuals!B{COST_LAST + 1}))'),
]
for i, (label, f) in enumerate(checks, 4):
    C.cell(row=i, column=1, value=label).font = BLK
    c = C.cell(row=i, column=2, value=f)
    c.font, c.border = BOLD, BOX
C.cell(row=4 + len(checks) + 1, column=1, value="All checks pass").font = BOLD
C.cell(row=4 + len(checks) + 1, column=2, value=f"=AND(B4:B{3 + len(checks)})").font = BOLD

for sheet in wb.worksheets:
    sheet.sheet_view.showGridLines = False
OUT.parent.mkdir(parents=True, exist_ok=True)
wb.save(OUT)
print("wrote", OUT)
