#!/usr/bin/env python3
"""Build portfolio/evidence.html: for each key claim on the site, the file in the
private repository that backs it and the exact sentence, quoted. Also writes
portfolio/records/pull-requests.csv and commit-stats.txt from git and gh.

Run:  python3 scripts/build_evidence.py   (needs git and gh, run inside the repo)
"""
import csv
import html
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
P = ROOT / "portfolio"

# (claim on the site, file, text that must appear in the quoted sentence)
CLAIMS = [
    ("The catalog holds 262,221 public records, 83,530 of them caves", "docs/terra_class_final_20261127.md", "262,221 source records, including 83,530"),
    ("The map has 4,781 reviewed search areas", "docs/terra_class_final_20261127.md", "contains 4,781 reviewed source circles"),
    ("The November crawl kept 568 documents from 355 starting links", "docs/terra_class_final_20261127.md", "It retained 568 source records"),
    ("Only 7 documents held an explicit distance clue, about 1.2%", "docs/terra_class_final_20261127.md", "seven clues represented about 1.2%"),
    ("Reprocessing the same documents found 15 clues", "docs/terra_class_final_20261127.md", "found 15 explicit distance clues"),
    ("The core price is $0", "docs/terra_class_final_20261127.md", "Core access currently has a direct price of $0"),
    ("Actual spending was never reconciled", "docs/terra_class_final_20261127.md", "totals for spending, revenue and profit remain unknown"),
    ("The $900 mapping job lost $116.70 after labor", "docs/terra_class_final_20261127.md", "loss of $116.70 per job"),
    ("Review workload scenarios cost $5.00, $17.50 and $40.00 per area", "docs/terra_class_final_20261127.md", "| Moderate workload |"),
    ("Kentucky: average precision rose from 0.78 to 0.89; top-10 from 0.56 to 0.64", "docs/terra_class_final_20261127.md", "from 0.78 to 0.89"),
    ("Virginia: the trained model beat the hand score in all three regions", "README.md", "0.74->0.85 central, 0.57->0.75 north, 0.62->0.76 southwest"),
    ("The first model ranked small pits low because older inventories lack them", "README.md", "4-7% of dips under 100 m"),
    ("1 m elevation was tested and not adopted", "README.md", "79% vs 77% recall"),
    ("Lead pins were up to about 200 m off before the georeferencing fix", "README.md", "pins up to ~200 m off north-south"),
    ("A public LiDAR sample of 89,545 points returned zero candidates", "docs/terra_raw_detector.md", "None of the 1,942 examined non-ground returns"),
    ("The raw-return scanner has no field validation", "docs/terra_raw_detector.md", "It has no training set, field validation"),
    ("Campaign records: zero responses and zero qualified responses", "docs/terra_current_state.md", "zero responses and zero qualified responses"),
    ("The caver campaign was prepared but never run", "docs/32-class-launch-2026-10-19.md", "acquisition experiment is prepared but has not been run"),
    ("Shared photos are re-rendered so GPS data cannot leak", "docs/terra_class_final_20261127.md", "Shared photos are rendered as new JPEG copies"),
    ("Hosted private files survive a recovery into a second account", "docs/terra_class_final_20261127.md", "A hosted test recovered a file into a second account"),
]


def sentence(path, needle):
    text = (ROOT / path).read_text(encoding="utf-8", errors="replace")
    i = text.find(needle)
    if i < 0:
        raise SystemExit(f"NOT FOUND in {path}: {needle}")
    line_no = text.count("\n", 0, i) + 1
    start = max(text.rfind("\n", 0, i), text.rfind(". ", 0, i) + 1, i - 260) + 1
    end_candidates = [x for x in (text.find(". ", i + len(needle)), text.find("\n", i + len(needle))) if x > 0]
    end = min(min(end_candidates) + 1 if end_candidates else len(text), i + len(needle) + 260)
    quote = re.sub(r"\s+", " ", text[start:end]).strip(" |-")
    quote = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", quote)
    return quote, line_no


def sh(*args):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=True).stdout


def main():
    rows = []
    for claim, path, needle in CLAIMS:
        quote, line = sentence(path, needle)
        rows.append((claim, path, line, quote))

    prs = json.loads(sh("gh", "pr", "list", "--state", "all", "--limit", "100", "--json", "number,title,state,createdAt,mergedAt,additions,deletions,changedFiles"))
    prs.sort(key=lambda r: r["number"])
    with open(P / "records" / "pull-requests.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["number", "title", "state", "opened", "merged", "lines_added", "lines_removed", "files_changed"])
        for r in prs:
            w.writerow([r["number"], r["title"], r["state"], r["createdAt"][:10], (r["mergedAt"] or "")[:10], r["additions"], r["deletions"], r["changedFiles"]])

    days = sh("git", "log", "--all", "--no-merges", "--format=%ad", "--date=short").split()
    by_day = {}
    for d in days:
        by_day[d] = by_day.get(d, 0) + 1
    authors = sh("git", "shortlog", "-sn", "--all", "--no-merges")
    authors = "\n".join("  " + re.sub(r"^\s*(\d+)\s+(\S+).*$", r"\1  \2", a) for a in authors.strip().split("\n"))
    stats = [
        "Commit statistics for cherkaibohdan/cave-mapping (private), generated 2026-12-10",
        "",
        f"All commits on all branches (git rev-list --all --count): {sh('git', 'rev-list', '--all', '--count').strip()}",
        f"Non-merge commits: {len(days)}",
        f"First commit: {min(days)}   Last commit: {max(days)}",
        "",
        "Non-merge commits by author (first name or agent only):",
        authors,
        "",
        "Note: the memo's count of 281 commits was taken before the last commits of the final package.",
        "",
        "Non-merge commits by day:",
    ] + [f"  {d}  {n}" for d, n in sorted(by_day.items())]
    (P / "records" / "commit-stats.txt").write_text("\n".join(stats) + "\n")

    e = html.escape
    body = "".join(
        f'<tr><td><strong>{e(c)}</strong></td><td>&ldquo;{e(q)}&rdquo;</td><td><code>{e(p)}</code><br>line {n}</td></tr>'
        for c, p, n, q in rows)
    pr_rows = "".join(
        f'<tr><td class="num">{r["number"]}</td><td>{e(r["title"])}</td><td>{e(r["state"].title())}</td><td>{r["createdAt"][:10]}</td><td class="num">+{r["additions"]:,}</td><td class="num">{r["changedFiles"]}</td></tr>'
        for r in prs)
    page = (P / "index.html").read_text(encoding="utf-8")
    head = page[: page.find("</head>")]
    out = f"""{head}</head><body>
<header class="bar"><div class="in"><a class="brand" href="index.html"><i></i>Terra</a><nav aria-label="Sections"><a href="index.html">Back to the package</a></nav></div></header>
<main><section><div class="wrap">
<h2>Evidence index</h2>
<p class="ask">The main repository is private because it holds cave locations. The code and tests are public at <a href="https://github.com/cherkaibohdan/terra-portfolio/tree/main/source">terra-portfolio/source</a>. This page lets you check the site's key claims without access: each row quotes the exact sentence in the repository file that backs the claim. Quotes are copied by script, not retyped.</p>
<div class="scroll"><table class="wide"><thead><tr><th>Claim on the site</th><th>The sentence in the record</th><th>File in the private repository</th></tr></thead><tbody>{body}</tbody></table></div>
<p class="src">Built by <a href="https://github.com/cherkaibohdan/terra-portfolio/blob/main/scripts/build_evidence.py">scripts/build_evidence.py</a>, which fails if a quoted sentence is not found in its file. {len(rows)} claims.</p>
<h3>All pull requests</h3>
<div class="scroll"><table><thead><tr><th class="num">#</th><th>Title</th><th>State</th><th>Opened</th><th class="num">Lines added</th><th class="num">Files</th></tr></thead><tbody>{pr_rows}</tbody></table></div>
<p class="src">Records: <a href="records/pull-requests.csv">records/pull-requests.csv</a>, <a href="records/commit-stats.txt">records/commit-stats.txt</a>, <a href="records/commit-log.csv">records/commit-log.csv</a> (every non-merge commit with date, hash, author and subject; 44 subjects that name a specific place or person are withheld)</p>
<h3>Claims that come from Ian's written accounts</h3>
<p>The nine cavers, their referrals, what they asked for, the Austin contributor and the 14.2 ft and 21.6 ft LiDAR returns are documented in Ian's two accounts, which are public here in full: <a href="records/Terra-Traction-Evidence.docx">Terra-Traction-Evidence.docx</a> and <a href="records/Terra-Experiments-Failures-and-Fixes.docx">Terra-Experiments-Failures-and-Fixes.docx</a>.</p>
<h3>What has no record</h3>
<p>Two things on the site are marked as open because no record exists. Each founder paid for a $200-a-month AI membership, but no receipts were kept, so that figure is the founders' statement. The server bill is not in the records, so its cell in the model is blank. Ian's account names what the three direct cavers did, but not which of the six referred cavers uploaded pins or how each answered on privacy, so those cells say "not recorded".</p>
</div></section></main></body></html>"""
    (P / "evidence.html").write_text(out, encoding="utf-8")
    print("wrote evidence.html with", len(rows), "claims and", len(prs), "pull requests")


if __name__ == "__main__":
    main()
