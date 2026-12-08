#!/usr/bin/env python3
"""recallwatch: check a CSV of products against public CPSC + openFDA recall data.

AI-assisted tool. Fuzzy text matching on public data: NOT complete, NOT safety or
legal advice. Always verify the label/model/lot against the official recall notice.
Your CSV is read locally and never uploaded anywhere except the public search
terms (brand/UPC) sent to openFDA when --fda is used.
"""
import argparse
import csv
import json
import re
import sys
import time
import urllib.parse
import urllib.request

CPSC_URL = "https://www.saferproducts.gov/RestWebServices/Recall?format=json"
FDA_ENDPOINTS = ["food", "drug", "device"]
FDA_URL = "https://api.fda.gov/{ep}/enforcement.json"
NOTE_POSSIBLE = "possible match, verify the label"
NOTE_MATCH = "match on UPC/model/recall title, verify the label and lot against the official notice"
DISCLAIMER = ("AI-assisted tool using fuzzy matching on public data. Not complete; not safety or "
              "legal advice. Verify every result against the official recall notice.")
UA = "recallwatch/0.1 (+free CSV recall checker)"


def tokens(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split()


def digits_runs(text):
    return re.findall(r"\d{8,14}", text or "")


def norm_upc(u):
    d = re.sub(r"\D", "", u or "")
    return d.lstrip("0") if len(d) >= 8 else ""


MIN_BRAND = 2      # HP, LG must be checked (as "possible", never silently skipped)
MIN_TITLE_TOKENS = 3


def model_ok(model):
    """Strict model (letters+digits, >=4 chars, or >=5 digits) => exact 'model' match."""
    m = re.sub(r"[^a-z0-9]", "", (model or "").lower())
    return m if len(m) >= 4 and re.search(r"\d", m) and re.search(r"[a-z]", m) or len(m) >= 5 and m.isdigit() else ""


UNIT_RE = re.compile(r"^(\d+x)*\d+(\d|v|w|a|f|c|k|kg|g|lb|lbs|oz|mm|cm|m|in|ft|gb|tb|mb|hz|khz|mhz|ghz|mah|wh|ah|kw|kwh|psi|rpm|btu|ml|l|dpi|fps|mp|p|pc|pcs|pk|pack)+$")
SPEC_PREFIXES = ("usb", "usbc", "hdmi", "ddr", "wifi", "ip", "bt", "cr", "lr", "sr", "ag", "lithium", "type", "ps",
                 "xbox", "iphone", "ipad", "galaxy")
SPEC_RE = re.compile(r"^(%s)\d+[a-z]?$" % "|".join(SPEC_PREFIXES))


def distinctive_model(t):
    """Title-column token strong enough to claim a 'match': letters+digits, >=4 chars, >=2 digits,
    not a unit/spec (12v, 450f, 2x24v, usb3, cr2032, ip67...)."""
    m = model_ok(t)
    if not m or len(re.findall(r"\d", m)) < 2:
        return ""
    if UNIT_RE.match(m) or SPEC_RE.match(m):
        return ""
    return m


def weak_model(model):
    """Short/wordy models (A33, Rocker): checked, but only ever 'possible'."""
    m = re.sub(r"[^a-z0-9]", "", (model or "").lower())
    return m if len(m) >= 3 and not model_ok(model) else ""


def prep_doc(d):
    """Precompute everything matching needs, ONCE per recall (not once per row)."""
    t = tokens(d["hay"])
    cats = set()
    for i in range(len(t)):
        s = ""
        for j in range(i, min(i + 3, len(t))):
            s += t[j]
            cats.add(s)
    upcs = {norm_upc(u) for u in d["upcs"]} | {norm_upc(x) for x in digits_runs(d["hay"])}
    upcs.discard("")
    p = dict(d)
    p["_text"] = " " + " ".join(t) + " "
    p["_tokset"] = set(t)
    p["_cats"] = cats
    p["_upcs"] = upcs
    p["_title"] = " " + " ".join(tokens(d.get("title"))) + " "
    p["_ntitle"] = len(tokens(d.get("title")))
    return p


def prep_docs(docs):
    return [d if "_text" in d else prep_doc(d) for d in docs]


def phrase_in(text, phrase, minlen):
    p = tokens(phrase)
    if not p or len("".join(p)) < minlen:
        return False
    return " " + " ".join(p) + " " in text


def row_warnings(row):
    """Fields that are present but too weak to check reliably. Never silent."""
    w = []
    if row.get("upc") and not norm_upc(row["upc"]):
        w.append("UPC too short (<8 digits) - not checked")
    b = tokens(row.get("brand"))
    if row.get("brand") and len("".join(b)) < MIN_BRAND:
        w.append("brand too short - not checked")
    if row.get("model") and not model_ok(row["model"]) and not weak_model(row["model"]):
        w.append("model too short (<3 chars) - not checked")
    elif row.get("model") and weak_model(row["model"]):
        w.append("model is short/generic - only possible matches")
    if not any(row.get(k) for k in ("title", "brand", "model", "upc")):
        w.append("empty row - nothing checked")
    return w


def cpsc_doc(r):
    parts = [r.get("Title"), r.get("Description")]
    for p in r.get("Products") or []:
        parts += [p.get("Name"), p.get("Description"), p.get("Model")]
    for k in ("Manufacturers", "Importers"):
        parts += [x.get("Name") for x in r.get(k) or []]
    hay = " ".join(x for x in parts if x)
    upcs = [u.get("UPC") for u in r.get("ProductUPCs") or []]
    return {"source": "CPSC", "id": str(r.get("RecallNumber") or r.get("RecallID") or ""),
            "title": r.get("Title") or "", "url": r.get("URL") or "",
            "date": (r.get("RecallDate") or "")[:10], "hay": hay, "upcs": upcs}


def fda_doc(r, ep):
    hay = " ".join(x for x in [r.get("product_description"), r.get("recalling_firm")] if x)
    return {"source": "openFDA/" + ep, "id": r.get("recall_number") or "",
            "title": (r.get("product_description") or "")[:140],
            "url": "https://open.fda.gov/apis/%s/enforcement/" % ep,
            "date": r.get("report_date") or "", "hay": hay, "upcs": [],
            "status": r.get("status") or "", "classification": r.get("classification") or ""}


def match_row(row, docs):
    """Return list of hits: {type: 'upc'|'model'|'title'|'brand', ...doc fields}.
    docs may be raw or prep_docs() output (prepare once for many rows)."""
    docs = prep_docs(docs)
    upc = norm_upc(row.get("upc"))
    model = model_ok(row.get("model"))
    wmodel = weak_model(row.get("model"))
    rt = tokens(row.get("title"))
    rtitle = " " + " ".join(rt) + " " if rt else ""
    title_models = {t for t in rt if distinctive_model(t)}
    title_weak = {t for t in rt if model_ok(t)} - title_models
    hits = []
    for d in docs:
        kind = None
        if upc and upc in d["_upcs"]:
            kind = "upc"
        elif model and model in d["_cats"]:
            kind = "model"
        elif rtitle and d["_ntitle"] >= MIN_TITLE_TOKENS and d["_title"] in rtitle:
            kind = "title"  # the recall's full title appears in the row title
        elif title_models and title_models & d["_tokset"]:
            kind = "model"  # distinctive model token typed into the title column
        elif title_weak and title_weak & d["_tokset"]:
            kind = "spec"  # generic spec-like token in title: possible only
        elif phrase_in(d["_text"], row.get("brand"), MIN_BRAND) or (wmodel and wmodel in d["_cats"]):
            kind = "brand"
        if kind:
            h = {k: d[k] for k in d if not k.startswith("_") and k not in ("hay", "upcs")}
            h["type"] = kind
            hits.append(h)
    return hits


def summarize(hits):
    exact = [h for h in hits if h["type"] in ("upc", "model", "title")]
    poss = [h for h in hits if h["type"] in ("brand", "spec")]
    status = "match" if exact else "possible" if poss else "no match found"
    return status, exact, poss


def read_rows(f):
    rd = csv.DictReader(f)
    rows = []
    for r in rd:
        # ragged rows: extra cells land under key None as a list; ignore them
        low = {(k or "").strip().lower(): (v if isinstance(v, str) else "").strip()
               for k, v in r.items() if k is not None}
        rows.append({"title": low.get("title", ""), "brand": low.get("brand", ""),
                     "model": low.get("model", ""), "upc": low.get("upc", "")})
    return rows


COULD_NOT = "could not check"


def run_check(rows, cpsc_docs, fda_fetch=None):
    """fda_fetch(row)->list of docs, or None if openFDA failed for this row.
    Returns result dicts. A failed openFDA lookup yields status 'could not check',
    never 'no match found'."""
    cpsc_docs = prep_docs(cpsc_docs)
    out = []
    for row in rows:
        hits = match_row(row, cpsc_docs)
        failed = False
        if fda_fetch:
            fd = fda_fetch(row)
            if fd is None:
                failed = True
            else:
                hits += match_row(row, fd)
        status, exact, poss = summarize(hits)
        if failed and status != "match":
            status = COULD_NOT
        out.append({"row": row, "status": status, "exact": exact, "possible": poss,
                    "warnings": row_warnings(row)})
    return out


def fmt(h):
    extra = " [%s %s]" % (h.get("status", ""), h.get("classification", "")) if h.get("classification") else ""
    return "%s %s %s%s %s" % (h["source"], h["id"], h["date"], extra, h["url"])


def csv_cell(v):
    """Neutralise spreadsheet formulas (same rule as docs/matcher.js csvCell)."""
    v = "" if v is None else str(v)
    return "'" + v if v and v[0] in "=+-@\t\r" else v


def write_csv(results, f, coverage=""):
    w = csv.writer(f)
    w.writerow(["title", "brand", "model", "upc", "status", "note",
                "exact_matches (UPC/model/title)", "possible_matches (brand / generic spec only)", "warnings"])
    for r in results:
        row = r["row"]
        if r["status"] == "match":
            note = NOTE_MATCH
        elif r["status"] == "possible":
            note = NOTE_POSSIBLE
        elif r["status"] == COULD_NOT:
            note = "COULD NOT CHECK (openFDA lookup failed) - this is NOT an all-clear; re-run later"
        else:
            note = "no match found in the data checked (not a clearance; coverage is incomplete). " + coverage
        w.writerow([csv_cell(x) for x in [row["title"], row["brand"], row["model"], row["upc"], r["status"], note.strip(),
                    " | ".join("%s (%s)" % (fmt(h), h["type"]) for h in r["exact"]),
                    " | ".join(fmt(h) + (" (generic spec token in title)" if h["type"] == "spec" else "") for h in r["possible"]),
                    "; ".join(r.get("warnings", []))]])


def coverage_text(docs, since):
    dates = sorted(d["date"] for d in docs if d.get("date"))
    first = dates[0] if dates else since
    return "CPSC data checked: %d recalls dated %s to %s (requested since %s); openFDA only with --fda." % (
        len(docs), first, dates[-1] if dates else "?", since)


def http_json(url, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as x:
        return json.loads(x.read().decode("utf-8"))


class LoadError(Exception):
    pass


def load_cpsc(since, getter=http_json):
    """Raises LoadError on any outage / malformed / empty response: never return an empty list."""
    try:
        data = getter(CPSC_URL + "&RecallDateStart=" + since)
    except Exception as e:
        raise LoadError("CPSC request failed: %s" % e)
    if not isinstance(data, list) or not data:
        raise LoadError("CPSC returned no recalls (outage or bad response)")
    docs = [cpsc_doc(r) for r in data if isinstance(r, dict)]
    if len(docs) != len(data):
        raise LoadError("CPSC response looks partial (%d of %d records usable)" % (len(docs), len(data)))
    return docs


def make_fda_fetch(sleep=0.3, counter=None, getter=http_json):
    def esc(s):
        return s.replace('"', " ").strip()

    def fetch(row):
        terms = []
        if row.get("upc") and len(re.sub(r"\D", "", row["upc"])) >= 8:
            terms.append('product_description:"%s"' % re.sub(r"\D", "", row["upc"]))
        if row.get("brand") and len(esc(row["brand"])) >= 3:
            terms.append('product_description:"%s"' % esc(row["brand"]))
        if not terms:
            return []
        docs = []
        failed = False
        for ep in FDA_ENDPOINTS:
            q = urllib.parse.quote(" OR ".join(terms), safe=':"')
            url = FDA_URL.format(ep=ep) + "?search=" + q + "&limit=25"
            time.sleep(sleep)
            if counter is not None:
                counter[0] += 1
            try:
                data = getter(url)
            except Exception as e:  # 404 = no results on openFDA
                if getattr(e, "code", None) != 404:
                    print("openFDA error (%s): %s" % (ep, e), file=sys.stderr)
                    failed = True
                continue
            docs += [fda_doc(r, ep) for r in data.get("results", [])]
        return None if failed else docs
    return fetch


def main(argv=None):
    ap = argparse.ArgumentParser(description=DISCLAIMER)
    ap.add_argument("csv", help="CSV with columns title,brand,model,upc")
    ap.add_argument("-o", "--out", help="output CSV path (default: <input>.recalls.csv)")
    ap.add_argument("--since", default="1973-01-01", help="CPSC recalls from this date (YYYY-MM-DD); default = all years CPSC has (1973)")
    ap.add_argument("--fda", action="store_true",
                    help="also query openFDA (sends brand/UPC text to api.fda.gov; 3 requests per row; ~1000/day/IP limit)")
    ap.add_argument("--max-fda-rows", type=int, default=100)
    a = ap.parse_args(argv)
    with open(a.csv, newline="", encoding="utf-8-sig") as f:
        rows = read_rows(f)
    print("Loading CPSC recalls since %s ..." % a.since, file=sys.stderr)
    try:
        docs = load_cpsc(a.since)
    except LoadError as e:
        print("COULD NOT CHECK: %s. No results written. This is NOT an all-clear." % e, file=sys.stderr)
        return 3
    cov = coverage_text(docs, a.since)
    print(cov, file=sys.stderr)
    cnt = [0]
    fetch = None
    if a.fda:
        if len(rows) > a.max_fda_rows:
            print("Too many rows for --fda (%d > %d); raise --max-fda-rows if you accept the daily quota use."
                  % (len(rows), a.max_fda_rows), file=sys.stderr)
            return 2
        fetch = make_fda_fetch(counter=cnt)
    results = run_check(rows, docs, fetch)
    out = a.out or a.csv + ".recalls.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        write_csv(results, f, cov)
    keys = ("match", "possible", "no match found", COULD_NOT)
    c = {s: sum(1 for r in results if r["status"] == s) for s in keys}
    print("rows=%d  match=%d  possible=%d  no match found=%d  could not check=%d  (openFDA requests: %d)" %
          (len(rows), c["match"], c["possible"], c["no match found"], c[COULD_NOT], cnt[0]))
    print(cov)
    nw = sum(1 for r in results if r["warnings"])
    if nw:
        print("%d row(s) had weak/skipped fields; see the warnings column." % nw)
    print("wrote " + out)
    print(DISCLAIMER)
    if c[COULD_NOT]:
        print("COULD NOT CHECK %d row(s) (openFDA failed). Not an all-clear. Exiting 4." % c[COULD_NOT], file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
