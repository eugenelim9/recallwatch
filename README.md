# recallwatch

recallwatch v0: free CSV recall checker. Input title,brand,model,upc; output per-row status against CPSC recalls (browser or CLI) and openFDA enforcement (CLI only).
Free lead-gen test of reseller/thrift demand . Free and open source. No accounts, no uploads.

## Use
- CLI: `python recallwatch.py items.csv [--since 2022-01-01] [--fda]` writes `items.csv.recalls.csv`. Stdlib only.
- Page: `docs/index.html` + `docs/matcher.js` (static; CSV stays in the browser).
- Tests: `uv venv .venv && uv pip install --python .venv/Scripts/python.exe pytest`, then `.venv/Scripts/python.exe -m pytest tests` and `node tests/test_matcher.js`.
- Python and JS matchers share `tests/fixtures.json` to stay in parity.

## Behaviour
- "match" = UPC, model, or the recall's full title found (title-only CSVs work; eBay-style titles containing the recall title match); "possible" = brand-only ("possible match, verify the label"); "no match found" is never a clearance. **"could not check"** = a data source failed (CLI exits nonzero: 3 CPSC down/empty, 4 openFDA failed); it is never shown as all-clear.
- Coverage: default is every CPSC recall since 1973; the exact first/last recall date and count loaded are printed and written to the CSV/page.
- Short brands (HP, LG) and short/wordy models (A33, Rocker) are checked as "possible" only; fields too weak to check (<2-char brand, <3-char model, <8-digit UPC) get a per-row warning, never silent.
- Limits: page max 5000 rows / 2 MB, matched in chunks (1000 rows x 1300 recalls ~4 s in node); CSV output escapes =,+,-,@ cells.
- CPSC records have no usable Model field, so model matches are text matches in title/description.
- CORS checked 2026-12-08: CPSC and openFDA both send `Access-Control-Allow-Origin: *`, so the page can call CPSC directly. openFDA is CLI-only in v0.
- openFDA: 3 requests per row (food/drug/device), 1000/day/IP unkeyed; CLI refuses >100 rows unless raised.

## Limits / honesty
- AI-assisted; fuzzy; incomplete; not safety or legal advice. Page and CLI say so.
- Never uploads or stores CSVs. With --fda, brand/UPC text goes to api.fda.gov.
- Not verified: real-world match precision. Expect false positives and false negatives.

## AI-assisted disclosure
This tool was written with AI assistance (an LLM coding agent) and checked by automated tests, not by a safety professional. Treat results as leads to verify, not as clearances.

## License
MIT, see LICENSE.
