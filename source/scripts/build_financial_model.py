"""Build the Terra financial model (CES checkpoint 2026-09-29). Run with a Python that has openpyxl: python3 scripts/build_financial_model.py"""
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.comments import Comment
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.utils import get_column_letter

OUT = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "outputs/Terra-Financial-Model-2026-09-29.xlsx")
F = "Arial"
BLUE = Font(name=F, color="0000FF"); BLACK = Font(name=F); GREEN = Font(name=F, color="008000")
BOLD = Font(name=F, bold=True); H1 = Font(name=F, bold=True, size=14); H2 = Font(name=F, bold=True, size=11)
WHITE_B = Font(name=F, bold=True, color="FFFFFF")
HEAD = PatternFill("solid", fgColor="1F3A5F"); KEY = PatternFill("solid", fgColor="FFFF00")
SUB = PatternFill("solid", fgColor="E8EEF5")
USD = '$#,##0;($#,##0);"-"'; USD2 = '$#,##0.00;($#,##0.00);"-"'; PCT = '0.0%;(0.0%);"-"'; NUM = '#,##0;(#,##0);"-"'
NUM1 = '#,##0.0;(#,##0.0);"-"'
thin = Side(style="thin", color="B7C3D0"); BOX = Border(top=thin, bottom=thin, left=thin, right=thin)
WRAP = Alignment(wrap_text=True, vertical="top")

wb = Workbook()

def header(ws, row, labels, widths=None):
    for i, t in enumerate(labels, 1):
        c = ws.cell(row=row, column=i, value=t); c.font = WHITE_B; c.fill = HEAD; c.alignment = WRAP
    if widths:
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

def style_all(ws):
    for row in ws.iter_rows():
        for c in row:
            if c.font is None or c.font.name != F:
                c.font = Font(name=F, bold=c.font.bold if c.font else False, color=c.font.color if c.font else None,
                              size=c.font.size if c.font else 11)

# ---------------------------------------------------------------- README
ws = wb.active; ws.title = "README"
rows = [
    ("Terra: financial model and go/no-go (CES checkpoint, 2026-09-29)", H1),
    ("Company: software that turns 3D LiDAR scans of caves into editable 2D survey maps (plan walls, centerline, sections).", None),
    ("Status: every price, volume and hour figure is an ASSUMPTION unless its row on the Assumptions sheet says Evidence or Research.", BOLD),
    ("We have no paid customers, no signed offers and no completed interviews with outside buyers yet (see Go-No-Go).", BOLD),
    ("", None),
    ("How to use", H2),
    ("1. Change inputs only on the Assumptions sheet (blue text). Yellow = the few assumptions that decide the answer.", None),
    ("2. Pick the scenario on Assumptions (1 = Low, 2 = Base, 3 = High). Every other sheet recalculates.", None),
    ("3. Unit Economics: profit per job. Break-Even: how many jobs cover costs. 3-Year Plan: revenue and profit by year.", None),
    ("4. Sensitivity: margin for any price x hours-per-job combination. Market: sourced sizing. Go-No-Go: evidence and decision.", None),
    ("", None),
    ("Colour code", H2),
    ("Blue text = hardcoded input  |  Black = formula  |  Green = link to another sheet  |  Yellow fill = key assumption", None),
    ("Type column: Evidence = observed by us; Research = from a cited public source; Assumption = our estimate, to be tested.", None),
    ("", None),
    ("Labor is costed at a founder 'shadow' rate even though founders are unpaid: unpaid founders are not free capacity.", None),
    ("Two break-evens are shown: CASH (founders unpaid) and ECONOMIC (founder hours valued at the shadow rate).", None),
    ("Sources and working papers: GitHub cherkaibohdan/cave-mapping, docs/10, docs/13, docs/22, research/02, research/04.", None),
]
for i, (t, f) in enumerate(rows, 1):
    c = ws.cell(row=i, column=1, value=t); c.font = f or BLACK
ws.column_dimensions["A"].width = 130

# ---------------------------------------------------------------- Assumptions
A = wb.create_sheet("Assumptions")
header(A, 1, ["Group", "Assumption", "Value", "Unit", "Type", "Source / reasoning"], [16, 46, 12, 14, 12, 95])
names = {}
data = [
    ("Scenario", "Scenario selector (1 Low, 2 Base, 3 High)", 2, "index", "Lever", "Drives customer volumes on 3-Year Plan and Break-Even.", "scen", True),
    ("Pricing", "Assisted-drafting job price (one scan, up to ~100 m passage)", 900, "$/job", "Assumption", "Experimental pilot quote in docs/10 (Codex, 2026-09-18). Not a market rate; no buyer has seen it.", "p_job", True),
    ("Pricing", "Organization project price (agency / show cave / consultant)", 2500, "$/project", "Assumption", "Mid-point of the $1k-5k per-project hypothesis (docs/13). A small point-cloud-only deliverable sells for $1,500-4,000 (Arrival 3D, research/04 sec. 8).", "p_proj", False),
    ("Pricing", "Annual organization license", 5000, "$/yr", "Assumption", "research/04 TAM table uses $5k for agencies/geotech. Reference: Leica Cyclone 3DR Standard lists at about $4,500/yr (docs/13).", "p_lic", False),
    ("Pricing", "Individual caver subscription", 150, "$/yr", "Assumption", "research/04 TAM table. Caving software today costs $0-50 (Compass $25, Ariane $40/yr; research/02), so this is a stretch.", "p_sub", False),
    ("Pricing", "Payment processing fee", 0.03, "% of price", "Assumption", "Typical card/ACH processing; replace with actual processor quote.", "fee", False),
    ("Delivery", "Founder shadow labor rate", 50, "$/hour", "Assumption", "Proposed in docs/10; sensitivity at $25 and $100 recommended.", "rate", False),
    ("Delivery", "Human hours per job, Year 1 (manual review, fixes, QA, admin)", 12, "hours", "Assumption", "Software run takes minutes (Evidence: ~10-180 s per scan in our tests), but review/correction time has NOT been timed. Set above the 9-hour cap on purpose (conservative).", "h_y1", True),
    ("Delivery", "Human hours per job, Year 2", 8, "hours", "Assumption", "Automation of the largest measured cost; to be measured in the Oct 15 tests.", "h_y2", False),
    ("Delivery", "Human hours per job, Year 3 (target)", 5, "hours", "Assumption", "Target after automating review and export fixes.", "h_y3", True),
    ("Delivery", "Hours per organization project (multiple of job hours)", 2.5, "x job hours", "Assumption", "Projects cover more passage, sections and meetings.", "proj_mult", False),
    ("Delivery", "Direct cost per job (compute, AI tools, storage)", 90, "$/job", "Assumption", "docs/10 working figure.", "direct", False),
    ("Sales", "Sales hours per won job or project (incl. lost deals)", 6, "hours", "Assumption", "Allocated acquisition time; B2B/agency sales are slow (docs/13 risk table).", "h_sales", False),
    ("Sales", "Support cost per subscriber", 20, "$/yr", "Assumption", "Email support + hosting per user.", "sub_cost", False),
    ("Sales", "Support hours per org license", 10, "hours/yr", "Assumption", "Onboarding + support.", "lic_hours", False),
    ("Fixed", "Software, cloud and AI tools", 1800, "$/yr", "Assumption", "Hosting, AI coding tools, storage.", "fx_sw", False),
    ("Fixed", "Website, domain, email, mailing list", 300, "$/yr", "Assumption", "", "fx_web", False),
    ("Fixed", "Legal, incorporation, accounting", 1500, "$/yr", "Assumption", "LLC formation + bookkeeping.", "fx_legal", False),
    ("Fixed", "Insurance (general / professional liability)", 1200, "$/yr", "Assumption", "Needed before selling maps used for safety or engineering decisions.", "fx_ins", False),
    ("Fixed", "Field and travel (cave visits, conferences)", 1500, "$/yr", "Assumption", "NSS convention, site visits.", "fx_travel", False),
    ("Fixed", "Founder cash salary per founder, Year 3", 30000, "$/yr", "Assumption", "Years 1-2: founders unpaid (cash). Used for the 'pay the founders' break-even.", "salary", False),
    ("Fixed", "Number of founders", 2, "people", "Evidence", "Bohdan (technical) and Ian (caver/surveyor).", "n_founders", False),
    ("Target", "Target contribution margin per job", 0.40, "%", "Assumption", "docs/10 proposal.", "tgt_margin", False),
    ("Evidence", "Scans processed end to end (Ian's 5 caves + 2 public)", 10, "scans", "Evidence", "8 private scans of 5 caves + 2 public Zenodo scans, 2026-09-28 (notes/2026-09-28-*).", "ev_scans", False),
    ("Evidence", "Plan-wall overlap with hand map, best / median / worst cave", "76 / 69 / 52", "IoU /100", "Evidence", "docs/22 (Codex): 75.8, 70.5, 64.7, 68.5 (extent only), 52.3. Fitted agreement, NOT independent accuracy.", None, False),
    ("Evidence", "Paying customers / signed offers / outside interviews", "0 / 0 / 0", "count", "Evidence", "As of 2026-09-28. This is the biggest gap.", None, False),
]
r = 2
for grp, lab, val, unit, typ, src, key, keyflag in data:
    A.cell(row=r, column=1, value=grp).font = BLACK
    A.cell(row=r, column=2, value=lab).font = BLACK
    c = A.cell(row=r, column=3, value=val); c.font = BLUE
    if keyflag:
        c.fill = KEY
    if isinstance(val, float) and val < 1:
        c.number_format = PCT
    elif unit.startswith("$"):
        c.number_format = USD
    A.cell(row=r, column=4, value=unit).font = BLACK
    t = A.cell(row=r, column=5, value=typ); t.font = BOLD if typ == "Evidence" else BLACK
    A.cell(row=r, column=6, value=src).font = BLACK
    A.cell(row=r, column=6).alignment = WRAP
    if key:
        names[key] = f"Assumptions!$C${r}"
    r += 1

# volumes by scenario
r += 1
A.cell(row=r, column=1, value="Customer volumes by year and scenario (all Assumption)").font = H2; r += 1
header_row = r
for i, t in enumerate(["Scenario", "Customer type", "Year 1", "Year 2", "Year 3", "Reasoning"], 1):
    c = A.cell(row=r, column=i, value=t); c.font = WHITE_B; c.fill = HEAD
r += 1
vols = {
    "Low":  {"jobs": (3, 8, 12), "proj": (0, 2, 4), "lic": (0, 0, 1), "subs": (10, 40, 80)},
    "Base": {"jobs": (8, 20, 30), "proj": (2, 6, 12), "lic": (0, 2, 5), "subs": (40, 150, 350)},
    "High": {"jobs": (15, 40, 60), "proj": (4, 12, 25), "lic": (1, 5, 12), "subs": (80, 400, 900)},
}
why = {"jobs": "Assisted-drafting jobs: Ian's network first, then Texas/US surveyors and Brazil licensing firms.",
       "proj": "Agency / show cave / consultant projects; slow procurement (months).",
       "lic": "Annual licenses only after repeat use is shown.",
       "subs": "Individual cavers; NSS has ~8,000 members, ~800 assumed to survey (research/04)."}
labels = {"jobs": "Assisted-drafting jobs", "proj": "Organization projects", "lic": "Organization licenses", "subs": "Caver subscribers"}
vol_cells = {}  # (scen, kind) -> row
for s in ("Low", "Base", "High"):
    for kind in ("jobs", "proj", "lic", "subs"):
        A.cell(row=r, column=1, value=s).font = BLACK
        A.cell(row=r, column=2, value=labels[kind]).font = BLACK
        for j, v in enumerate(vols[s][kind]):
            c = A.cell(row=r, column=3 + j, value=v); c.font = BLUE; c.number_format = NUM
        A.cell(row=r, column=6, value=why[kind]).font = BLACK
        vol_cells[(s, kind)] = r
        r += 1
A.freeze_panes = "A2"

def N(k):
    return names[k]

# ---------------------------------------------------------------- Unit Economics
U = wb.create_sheet("Unit Economics")
header(U, 1, ["Line", "Job, Year 1 (now)", "Job, Year 3 (target)", "Org project, Year 1", "Org license (per yr)", "Caver sub (per yr)", "Notes"],
       [44, 18, 18, 18, 18, 18, 60])
U["A2"] = "Price"; U["B2"] = f"={N('p_job')}"; U["C2"] = f"={N('p_job')}"; U["D2"] = f"={N('p_proj')}"; U["E2"] = f"={N('p_lic')}"; U["F2"] = f"={N('p_sub')}"
U["A3"] = "Payment fee"; [U.__setitem__(f"{c}3", f"=-{c}2*{N('fee')}") for c in "BCDEF"]
U["A4"] = "Net revenue"; [U.__setitem__(f"{c}4", f"={c}2+{c}3") for c in "BCDEF"]
U["A5"] = "Delivery hours"; U["B5"] = f"={N('h_y1')}"; U["C5"] = f"={N('h_y3')}"; U["D5"] = f"={N('h_y1')}*{N('proj_mult')}"; U["E5"] = f"={N('lic_hours')}"; U["F5"] = 0
U["A6"] = "Sales hours (allocated)"; U["B6"] = f"={N('h_sales')}"; U["C6"] = f"={N('h_sales')}"; U["D6"] = f"={N('h_sales')}"; U["E6"] = f"={N('h_sales')}"; U["F6"] = 0
U["A7"] = "Labor cost at shadow rate"; [U.__setitem__(f"{c}7", f"=-({c}5+{c}6)*{N('rate')}") for c in "BCDEF"]
U["A8"] = "Direct costs"; U["B8"] = f"=-{N('direct')}"; U["C8"] = f"=-{N('direct')}"; U["D8"] = f"=-{N('direct')}*{N('proj_mult')}"; U["E8"] = f"=-{N('direct')}"; U["F8"] = f"=-{N('sub_cost')}"
U["A9"] = "Contribution, founders unpaid (cash)"; [U.__setitem__(f"{c}9", f"={c}4+{c}8") for c in "BCDEF"]
U["A10"] = "Contribution, labor at shadow rate (economic)"; [U.__setitem__(f"{c}10", f"={c}4+{c}7+{c}8") for c in "BCDEF"]
U["A11"] = "Economic contribution margin"; [U.__setitem__(f"{c}11", f"=IF({c}2=0,0,{c}10/{c}2)") for c in "BCDEF"]
U["A12"] = "Meets target margin?"; [U.__setitem__(f"{c}12", f'=IF({c}11>={N("tgt_margin")},"Yes","No")') for c in "BCDEF"]
U["A14"] = "Minimum price for target margin"; [U.__setitem__(f"{c}14", f"=-({c}7+{c}8)/(1-{N('fee')}-{N('tgt_margin')})") for c in "BCDEF"]
U["A15"] = "Max total hours at this price for target margin"; [U.__setitem__(f"{c}15", f"=IF({N('rate')}=0,0,({c}2*(1-{N('fee')}-{N('tgt_margin')})+{c}8)/{N('rate')})") for c in "BCDE"]
U["F15"] = "n/a"
for rr in range(2, 16):
    U.cell(row=rr, column=1).font = BOLD if rr in (4, 9, 10, 11) else BLACK
    for cc in range(2, 7):
        c = U.cell(row=rr, column=cc)
        c.font = GREEN if rr in (2, 5, 6) else BLACK
        c.number_format = PCT if rr == 11 else (NUM1 if rr in (5, 6, 15) else USD)
notes = {2: "From Assumptions.", 5: "Year-1 hours are an untimed estimate; the Oct 15 checkpoint must time them.",
         10: "Positive = each sale pays for the founders' time at $50/h.", 14: "Lowest price that still leaves the target margin after labor and direct costs.",
         15: "docs/10 rule: at $900 and $90 direct cost the budget is 9 hours including sales."}
for rr, t in notes.items():
    U.cell(row=rr, column=7, value=t).font = BLACK
U.freeze_panes = "B2"

# ---------------------------------------------------------------- 3-Year Plan
P = wb.create_sheet("3-Year Plan")
header(P, 1, ["Line ($ unless noted)", "Year 1", "Year 2", "Year 3", "Notes"], [46, 16, 16, 16, 70])
P["A2"] = "Scenario in use"; P["B2"] = f'=CHOOSE({N("scen")},"Low","Base","High")'
def vol(kind, yi):
    col = "CDE"[yi]
    return f"=CHOOSE({N('scen')},Assumptions!${col}${vol_cells[('Low',kind)]},Assumptions!${col}${vol_cells[('Base',kind)]},Assumptions!${col}${vol_cells[('High',kind)]})"
rowdef = [
    (4, "Assisted-drafting jobs (count)", "jobs"), (5, "Organization projects (count)", "proj"),
    (6, "Organization licenses (count)", "lic"), (7, "Caver subscribers (count)", "subs")]
for rr, lab, kind in rowdef:
    P[f"A{rr}"] = lab
    for yi, col in enumerate("BCD"):
        P[f"{col}{rr}"] = vol(kind, yi); P[f"{col}{rr}"].font = GREEN; P[f"{col}{rr}"].number_format = NUM
P["A8"] = "Human hours per job"
P["B8"] = f"={N('h_y1')}"; P["C8"] = f"={N('h_y2')}"; P["D8"] = f"={N('h_y3')}"
P["A10"] = "Revenue"; P["A10"].font = BOLD
P["A11"] = "  Jobs"; P["A12"] = "  Projects"; P["A13"] = "  Licenses"; P["A14"] = "  Subscriptions"; P["A15"] = "Total revenue"
for col in "BCD":
    P[f"{col}11"] = f"={col}4*{N('p_job')}"; P[f"{col}12"] = f"={col}5*{N('p_proj')}"
    P[f"{col}13"] = f"={col}6*{N('p_lic')}"; P[f"{col}14"] = f"={col}7*{N('p_sub')}"
    P[f"{col}15"] = f"=SUM({col}11:{col}14)"
P["A17"] = "Variable costs"; P["A17"].font = BOLD
P["A18"] = "  Payment fees"; P["A19"] = "  Direct costs (compute, tools, support)"; P["A20"] = "Gross profit (founders unpaid)"; P["A21"] = "Gross margin"
for col in "BCD":
    P[f"{col}18"] = f"=-{col}15*{N('fee')}"
    P[f"{col}19"] = f"=-(({col}4+{col}6)*{N('direct')}+{col}5*{N('direct')}*{N('proj_mult')}+{col}7*{N('sub_cost')})"
    P[f"{col}20"] = f"={col}15+{col}18+{col}19"
    P[f"{col}21"] = f"=IF({col}15=0,0,{col}20/{col}15)"
P["A23"] = "Fixed costs"; P["A23"].font = BOLD
P["A24"] = "  Software, web, legal, insurance, travel"; P["A25"] = "  Founder cash salaries (Year 3 only)"; P["A26"] = "Total fixed costs"
for col in "BCD":
    P[f"{col}24"] = f"=-({N('fx_sw')}+{N('fx_web')}+{N('fx_legal')}+{N('fx_ins')}+{N('fx_travel')})"
    P[f"{col}25"] = f"=-{N('salary')}*{N('n_founders')}" if col == "D" else 0
    P[f"{col}26"] = f"={col}24+{col}25"
P["A28"] = "Operating profit (cash)"; P["A28"].font = BOLD
P["A29"] = "Cumulative cash profit"
P["A31"] = "Founder hours required"; P["A31"].font = BOLD
P["A32"] = "  Delivery + sales hours"; P["A33"] = "  Hours per founder per week (48 weeks)"
P["A34"] = "  Value of founder time at shadow rate"; P["A35"] = "Economic profit (after valuing founder time)"; P["A35"].font = BOLD
for i, col in enumerate("BCD"):
    P[f"{col}28"] = f"={col}20+{col}26"
    P[f"{col}29"] = f"={col}28" if i == 0 else f"={'BCD'[i-1]}29+{col}28"
    P[f"{col}32"] = (f"={col}4*({col}8+{N('h_sales')})+{col}5*({col}8*{N('proj_mult')}+{N('h_sales')})"
                     f"+{col}6*({N('lic_hours')}+{N('h_sales')})")
    P[f"{col}33"] = f"={col}32/{N('n_founders')}/48"
    P[f"{col}34"] = f"=-{col}32*{N('rate')}"
    P[f"{col}35"] = f"={col}28+{col}34" if col != "D" else f"={col}28+{col}34-{col}25"
P["E35"] = "Year 3 already pays salaries in cash, so founder time is not double counted there."
P["E8"] = "Falls as review and export fixes are automated (assumption)."
P["E19"] = "Jobs and licenses use the per-job direct cost; projects scale by the project multiple."
P["E24"] = "Year 1 includes incorporation/legal; kept flat for simplicity."
P["E33"] = "Sanity check: students can give maybe 5-10 h/week each."
for rr in range(2, 36):
    for cc in range(2, 5):
        c = P.cell(row=rr, column=cc)
        if rr in (4, 5, 6, 7):
            continue
        if c.value is None:
            continue
        c.font = GREEN if rr == 8 else BLACK
        c.number_format = PCT if rr == 21 else (NUM1 if rr in (8, 32, 33) else USD)
    if P.cell(row=rr, column=1).value in ("Total revenue", "Gross profit (founders unpaid)", "Total fixed costs"):
        P.cell(row=rr, column=1).font = BOLD
P["B2"].font = GREEN
P.freeze_panes = "B2"

# ---------------------------------------------------------------- Break-Even
B = wb.create_sheet("Break-Even")
header(B, 1, ["Question", "Answer", "Unit", "How it is calculated"], [58, 16, 14, 80])
be = [
    ("Annual fixed costs excluding salaries", f"={N('fx_sw')}+{N('fx_web')}+{N('fx_legal')}+{N('fx_ins')}+{N('fx_travel')}", "$/yr", "Sum of fixed cost inputs.", USD),
    ("Cash contribution per job (founders unpaid)", "='Unit Economics'!B9", "$/job", "Net price minus direct cost.", USD),
    ("CASH break-even: jobs per year", "=IF(B3<=0,\"never\",ROUNDUP(B2/B3,0))", "jobs/yr", "Fixed costs / cash contribution, rounded up to whole jobs. Founders work for free.", NUM1),
    ("Economic contribution per job, Year-1 hours", "='Unit Economics'!B10", "$/job", "Also pays founder time at the shadow rate.", USD),
    ("ECONOMIC break-even, Year-1 hours: jobs per year", "=IF(B5<=0,\"never at this price\",ROUNDUP(B2/B5,0))", "jobs/yr", "If the contribution is negative, every extra job loses money once time is valued.", NUM1),
    ("Economic contribution per job, Year-3 hours", "='Unit Economics'!C10", "$/job", "", USD),
    ("ECONOMIC break-even, Year-3 hours: jobs per year", "=IF(B7<=0,\"never at this price\",ROUNDUP(B2/B7,0))", "jobs/yr", "", NUM1),
    ("Salaries to pay all founders", f"={N('salary')}*{N('n_founders')}", "$/yr", "Year-3 salary x founders.", USD),
    ("Jobs per year to pay founders (cash)", "=IF(B3<=0,\"never\",ROUNDUP((B2+B9)/B3,0))", "jobs/yr", "Fixed costs + salaries, over cash contribution per job.", NUM1),
    ("  ...as founder hours per week each (Year-3 hours)", f"=IF(ISNUMBER(B10),B10*({N('h_y3')}+{N('h_sales')})/{N('n_founders')}/48,\"n/a\")", "h/week", "Capacity check: can two people deliver that many jobs?", NUM1),
    ("Price at which a Year-1 job meets the target margin", "='Unit Economics'!B14", "$/job", "With Year-1 hours. Compare with the $900 hypothesis.", USD),
    ("Max hours per $900-style job for the target margin", "='Unit Economics'!B15", "hours", "Includes sales time. The number to beat in the Oct 15 time test.", NUM1),
    ("Break-even year in selected scenario (cash)", "=IF('3-Year Plan'!B29>=0,\"Year 1\",IF('3-Year Plan'!C29>=0,\"Year 2\",IF('3-Year Plan'!D29>=0,\"Year 3\",\"after Year 3\")))", "", "First year cumulative cash profit is >= 0.", None),
]
for i, (q, f, unit, how, fmt) in enumerate(be, 2):
    B.cell(row=i, column=1, value=q).font = BOLD if q.startswith(("CASH", "ECONOMIC", "Jobs per year", "Break-even year")) else BLACK
    c = B.cell(row=i, column=2, value=f); c.font = GREEN if "!" in f and f.count("!") == 1 and f.startswith("='") else BLACK
    if fmt:
        c.number_format = fmt
    B.cell(row=i, column=3, value=unit).font = BLACK
    B.cell(row=i, column=4, value=how).font = BLACK

# ---------------------------------------------------------------- Sensitivity
S = wb.create_sheet("Sensitivity")
S["A1"] = "Economic contribution margin per job by price (rows) and delivery hours per job (columns); sales hours and fees from Assumptions"; S["A1"].font = H2
prices = [500, 750, 900, 1200, 1500, 2000, 2500, 3000]
hours = [2, 3, 4, 5, 6, 8, 10, 12, 16]
S["A3"] = "Price \\ hours"; S["A3"].font = WHITE_B; S["A3"].fill = HEAD
for j, h in enumerate(hours):
    c = S.cell(row=3, column=2 + j, value=h); c.font = Font(name=F, bold=True, color="0000FF"); c.fill = SUB
for i, p in enumerate(prices):
    rr = 4 + i
    c = S.cell(row=rr, column=1, value=p); c.font = Font(name=F, bold=True, color="0000FF"); c.number_format = USD; c.fill = SUB
    for j in range(len(hours)):
        col = get_column_letter(2 + j)
        f = (f"=($A{rr}*(1-{N('fee')})-({col}$3+{N('h_sales')})*{N('rate')}-{N('direct')})/$A{rr}")
        cc = S.cell(row=rr, column=2 + j, value=f); cc.number_format = PCT; cc.font = BLACK
last = 3 + len(prices)
S.conditional_formatting.add(f"B4:{get_column_letter(1+len(hours))}{last}",
                             ColorScaleRule(start_type="num", start_value=-0.5, start_color="F8696B",
                                            mid_type="num", mid_value=0.4, mid_color="FFEB84",
                                            end_type="num", end_value=0.8, end_color="63BE7B"))
S.cell(row=last + 2, column=1, value="Read: green = meets or beats the 40% target margin; red = loses money once founder time is valued. At $900, a 40% margin needs about 2-3 delivery hours (plus ~6 allocated sales hours); at $1,500-2,000 there is room for 8-12 hours.").font = BLACK
S.column_dimensions["A"].width = 16
for j in range(len(hours)):
    S.column_dimensions[get_column_letter(2 + j)].width = 10

# ---------------------------------------------------------------- Market
M = wb.create_sheet("Market")
header(M, 1, ["Segment (US, cave-specific)", "Count", "Assumed $/yr per buyer", "Annual $ at 100% adoption", "Type", "Source"], [44, 10, 14, 16, 12, 80])
mk = [
    ("NPS units with active cave programs", 14, 8000, "Research + Assumption", "research/04 sec. 10.1; NPS/USGS"),
    ("USFS forests with active cave programs", 20, 5000, "Assumption", "research/04; USFS >100 forests with karst"),
    ("BLM state programs / field offices", 14, 5000, "Assumption", "research/04; BLM caves and karst program"),
    ("US show caves", 100, 3000, "Research + Assumption", "National Caves Association ~100 members (research/04)"),
    ("Karst geotech firms (void-mapping module)", 50, 5000, "Assumption", "research/04; firm count assumed"),
    ("Cave conservancies", 20, 1000, "Research + Assumption", "Wikipedia: ~20 US conservancies (research/04)"),
    ("State surveys / state agencies", 19, 2000, "Research + Assumption", "11 NSS state surveys + ~8 agencies (research/04)"),
    ("Universities / research labs", 25, 1500, "Assumption", "research/04"),
    ("Grottos (caving clubs)", 230, 400, "Research + Assumption", "NSS: 210-250 grottos (research/04)"),
    ("Individual cavers who survey", 800, 150, "Assumption", "10% of ~8,000 NSS members (research/04)"),
]
for i, (seg, n, p, typ, src) in enumerate(mk, 2):
    M.cell(row=i, column=1, value=seg).font = BLACK
    c = M.cell(row=i, column=2, value=n); c.font = BLUE; c.number_format = NUM
    c = M.cell(row=i, column=3, value=p); c.font = BLUE; c.number_format = USD
    c = M.cell(row=i, column=4, value=f"=B{i}*C{i}"); c.font = BLACK; c.number_format = USD
    M.cell(row=i, column=5, value=typ).font = BLACK
    M.cell(row=i, column=6, value=src).font = BLACK
e = 2 + len(mk)
M.cell(row=e, column=1, value="US cave TAM (100% adoption)").font = BOLD
c = M.cell(row=e, column=4, value=f"=SUM(D2:D{e-1})"); c.font = BOLD; c.number_format = USD
M.cell(row=e + 1, column=1, value="Global cave TAM, order of magnitude").font = BLACK
c = M.cell(row=e + 1, column=4, value=7000000); c.font = BLUE; c.number_format = USD
M.cell(row=e + 1, column=6, value="research/04 sec. 10.2: ~$6-8M/yr (show caves worldwide, federations, foreign agencies).").font = BLACK
M.cell(row=e + 2, column=1, value="Year-3 revenue as share of US cave TAM (selected scenario)").font = BLACK
c = M.cell(row=e + 2, column=4, value=f"='3-Year Plan'!D15/D{e}"); c.font = BLACK; c.number_format = PCT
M.cell(row=e + 4, column=1, value="Takeaway: cave-only is a ~$1-2M/yr US market. It is a proving ground. A real company needs adjacent buyers with budgets (karst geotech, Brazil mining cave licensing, legacy mines), which are unmeasured.").font = BOLD
M.cell(row=e + 5, column=1, value="Brazil licensing (research/09): ~28,400 registered caves, ~1,300-2,700 new per year near mining projects must be mapped; drafting is manual in AutoCAD.").font = BLACK

# ---------------------------------------------------------------- Go-No-Go
G = wb.create_sheet("Go-No-Go")
header(G, 1, ["Question", "What we need to see", "What we have (2026-09-28)", "Status"], [30, 42, 70, 12])
gg = [
    ("Is the problem real?", "Surveyors spend many hours turning scans into maps.",
     "Ian (co-founder, practicing surveyor) and his team hand-drafted all 5 maps from scans. Published cavers: drafting takes as long as surveying (SPG); a 5 km cave needed 200+ h of digitising (DIVER). No outside interview yet.", "Partial"),
    ("Can the product do the core task?", "Draft map close to what a human drafts, from a raw scan.",
     "Runs on 10 real scans in minutes. Plan walls overlap the hand-drawn map 52-76 (IoU /100) on Ian's caves (docs/22). Rock symbols no better than chance yet.", "Partial"),
    ("Is it accurate?", "Errors measured against independent survey stations.",
     "No independent check measurements yet. Three of five maps were drawn from the same scans.", "Not yet"),
    ("Will someone pay?", "2 organizations pay for a pilot; 1 repeat.",
     "0 interviews with outside buyers, 0 offers, 0 revenue.", "Not yet"),
    ("Do the unit economics work?", "40%+ margin after valuing founder time.",
     "At $900 a job loses $117 once founder time is valued (12 delivery + 6 sales hours). A 40% margin needs ~$1,740 per job at today's hours, or ~2.5 delivery hours at $900. Hours not yet timed.", "Conditional"),
    ("Is the market big enough?", "Path to $1M+ revenue.",
     "Cave-only US market ~$1-2M/yr in total: too small alone. Adjacent karst geotech / Brazil licensing budgets are larger but unmeasured.", "Risk"),
]
for i, row in enumerate(gg, 2):
    for j, v in enumerate(row, 1):
        c = G.cell(row=i, column=j, value=v); c.font = BLACK; c.alignment = WRAP
    st = G.cell(row=i, column=4)
    st.font = Font(name=F, bold=True, color={"Partial": "B7791F", "Not yet": "C0392B", "Conditional": "B7791F", "Risk": "C0392B"}[row[3]])
d = 2 + len(gg) + 1
G.cell(row=d, column=1, value="Recommendation (team to confirm)").font = H2
rec = [
    "CHANGE DIRECTION and keep going, not a full GO and not a STOP.",
    "Stop: building a subscription app for hobby cavers (they pay $0-50 for software today; the volunteer market does not have a budget).",
    "Go: a paid, per-job assisted-drafting service priced near $1,500-2,000 (not $900) for organizations that already own scans and must deliver maps (agencies, show caves, consultants, Brazil licensing firms). Cavers remain the design-partner channel.",
    "Next two weeks (to Oct 15): 10 buyer interviews, 3 written offers at $1,500-2,000, time 3 real jobs end to end, independent check measurements on one cave.",
    "Stop rules: if 3 qualified offers get 0 paid yes by Nov 15, or a job cannot be delivered in about 5-9 human hours after automation, park the service offer and reassess.",
]
for i, t in enumerate(rec, d + 1):
    c = G.cell(row=i, column=1, value=t); c.font = BOLD if i == d + 1 else BLACK
    G.merge_cells(start_row=i, start_column=1, end_row=i, end_column=4); c.alignment = WRAP
    G.row_dimensions[i].height = 32

for wsx in wb.worksheets:
    wsx.sheet_view.showGridLines = wsx.title not in ("README",)
wb.save(OUT)
print(OUT)
