# Terra source code and tests

A snapshot of the code from the private Terra repository, commit `3681233` on branch
`claude/final-package`, taken 2026-12-10. 297 files.

| Folder | What it is |
|---|---|
| `apps/public_explore/` | The public map: server, catalog import, accounts, and the hosted worker in `static_demo/hosted/` |
| `apps/lead_review/` | The LiDAR lead finder and review app |
| `src/cavemap/` | The scan-to-map pipeline, lead model, and field-app backend |
| `tests/` and `apps/public_explore/test_*` | The test suites |
| `scripts/` | Pipeline, crawler, model-training and package build scripts |
| `.github/workflows/` | The automated test run |

Run the tests:

```
pip install -r requirements.txt -r apps/public_explore/requirements-test.txt
pytest apps/public_explore        # 297 passed on 2026-12-10
node --test apps/public_explore/test_*.cjs
```

What is left out, and why: the private repository also holds cave survey data, private
pin locations, interview notes and internal messages. Cave locations are sensitive in the
caving community, so those stay private. Five files of Austin-area cave records were
removed from this snapshot for the same reason. The full version history is summarized in
`records/commit-log.csv` and `records/pull-requests.csv`.
