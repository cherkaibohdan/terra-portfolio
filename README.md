# Terra portfolio site (final company package)

Live: https://cherkaibohdan.github.io/terra-portfolio/ (public copy in the repo cherkaibohdan/terra-portfolio).

Open `index.html` in a browser. Everything is static: no server, no build service.

| File | What it is |
|---|---|
| `index.html` | The site: memo summary, model, traction, system map, experiments, growth plan, code and links |
| `files/Terra-Investor-Memo.docx`, `.pdf`, `memo.html` | The investor memo: Ian's text plus Bohdan's financial section (`data/memo_financial_section.txt`) |
| `records/` | Ian's source documents and the December 10 test run |
| `files/Terra-Financial-Model.xlsx` | Editable model with live formulas (assumptions and actuals on separate sheets) |
| `data/*.csv` | Traction records: reviewers, funnel, orders, campaigns, feedback |
| `assets/` | Screenshots of the live app and the September site, taken 2026-12-10 |

Rebuild after editing a CSV or the text:

```
python3 scripts/build_final_model.py
python3 scripts/build_final_memo.py
python3 scripts/build_portfolio.py
```

Rules: no cave coordinates, no cave names from private data, no reviewer names. Unknown values stay
"not recorded" or blank; they are never filled with a guess.
