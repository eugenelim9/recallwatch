import io
import json
import os
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import recallwatch as rw  # noqa: E402

FX = json.load(open(os.path.join(HERE, "fixtures.json"), encoding="utf-8"))
KEY = {d["id"]: str(i + 1) for i, d in enumerate(FX["docs"])}


def test_fixture_cases():
    for c in FX["cases"]:
        row = {"title": "", "upc": "", "brand": "", "model": "", **c["row"]}
        got = {KEY[h["id"]]: h["type"] for h in rw.match_row(row, FX["docs"])}
        assert got == c["expect"], c["name"]


def test_summarize_separates_exact_from_possible():
    row = {"brand": "Acme", "model": "KT-200X", "upc": ""}
    res = rw.run_check([row], FX["docs"])[0]
    assert res["status"] == "match"
    assert [h["type"] for h in res["exact"]] == ["model"]
    res = rw.run_check([{"brand": "Acme", "model": "", "upc": ""}], FX["docs"])[0]
    assert res["status"] == "possible" and res["exact"] == []


def test_csv_roundtrip_wording():
    rows = rw.read_rows(io.StringIO("Title,Brand,Model,UPC\nKettle,Acme,,\nNothing,Zebra,,\n"))
    out = io.StringIO()
    rw.write_csv(rw.run_check(rows, FX["docs"]), out)
    text = out.getvalue()
    assert "possible match, verify the label" in text
    assert "no match found" in text and "not a clearance" in text


def test_cpsc_doc_real_shape():
    rec = {"RecallID": 1, "RecallNumber": "9", "Title": "X", "URL": "u", "RecallDate": "2026-12-03T00:00:00",
           "Products": [{"Name": "Widget", "Model": ""}], "ProductUPCs": [{"UPC": "840059614922"}],
           "Manufacturers": [{"Name": "Acme Co"}], "Importers": [], "Retailers": [{"Name": "Amazon"}]}
    d = rw.cpsc_doc(rec)
    assert d["date"] == "2026-12-03" and d["upcs"] == ["840059614922"]
    assert "Acme Co" in d["hay"] and "Amazon" not in d["hay"]


def test_fda_fetch_builds_query_and_handles_404():
    calls = []

    def getter(url):
        calls.append(url)
        if "/drug/" in url:
            e = Exception("nf")
            e.code = 404
            raise e
        return {"results": [{"recall_number": "F-9", "product_description": "Sunny Oat cookies UPC 012345678905",
                             "recalling_firm": "Sunny", "status": "Ongoing", "classification": "Class II"}]}
    f = rw.make_fda_fetch(sleep=0, getter=getter)
    docs = f({"brand": "Sunny", "upc": "012345678905", "model": ""})
    assert len(calls) == 3 and "product_description" in calls[0] and "%20OR%20" in calls[0]
    assert len(docs) == 2
    assert rw.match_row({"upc": "012345678905", "brand": "", "model": ""}, docs)[0]["type"] == "upc"
    assert f({"brand": "", "upc": "", "model": "x"}) == []


# ---- regression tests for interrogator t_147965f8 ----

def _row(**k):
    return {"title": "", "brand": "", "model": "", "upc": "", **k}


def test_h1_title_only_csv_matches_recall_title():
    rows = rw.read_rows(io.StringIO("Title\nFantasia Trading Recalls AnkerWork Speakers\nRed mug\n"))
    res = rw.run_check(rows, FX["docs"])
    assert [r["status"] for r in res] == ["match", "no match found"]
    assert res[0]["exact"][0]["type"] == "title"


def test_h2_short_brand_and_model_checked_and_warned():
    res = rw.run_check([_row(brand="HP")], FX["docs"])[0]
    assert res["status"] == "possible"
    r = rw.run_check([_row(brand="X", model="ab", upc="1234")], FX["docs"])[0]
    w = " ".join(r["warnings"])
    assert "brand too short" in w and "model too short" in w and "UPC too short" in w
    out = io.StringIO()
    rw.write_csv([r], out)
    assert "brand too short" in out.getvalue()


def test_h2_default_since_covers_all_years_and_coverage_is_stated():
    import inspect
    assert "1973-01-01" in inspect.getsource(rw.main)
    cov = rw.coverage_text([{"date": "2019-05-01"}, {"date": "2026-12-03"}], "1973-01-01")
    assert "2019-05-01 to 2026-12-03" in cov and "2 recalls" in cov
    out = io.StringIO()
    rw.write_csv(rw.run_check([_row(brand="Zebra")], FX["docs"]), out, cov)
    assert "2019-05-01 to 2026-12-03" in out.getvalue()


def test_h3_cpsc_outage_or_empty_is_error_not_all_clear():
    for bad in ([], {}, None, "oops"):
        with pytest.raises(rw.LoadError):
            rw.load_cpsc("2020-01-01", getter=lambda u, bad=bad: bad)

    def boom(u):
        raise OSError("down")
    with pytest.raises(rw.LoadError):
        rw.load_cpsc("2020-01-01", getter=boom)
    with pytest.raises(rw.LoadError):
        rw.load_cpsc("2020-01-01", getter=lambda u: [{"Title": "x"}, "junk"])


def test_h3_cli_nonzero_exit_and_no_output_file_on_outage(tmp_path, monkeypatch, capsys):
    p = tmp_path / "in.csv"
    p.write_text("title\nKettle\n", encoding="utf-8")

    def boom(since):
        raise rw.LoadError("CPSC returned no recalls")
    monkeypatch.setattr(rw, "load_cpsc", boom)
    assert rw.main([str(p)]) == 3
    assert not (tmp_path / "in.csv.recalls.csv").exists()
    assert "NOT an all-clear" in capsys.readouterr().err


def test_h3_fda_failure_is_could_not_check_and_exit_4(tmp_path, monkeypatch, capsys):
    p = tmp_path / "in.csv"
    p.write_text("title,brand\nx,Zebra\n", encoding="utf-8")
    monkeypatch.setattr(rw, "load_cpsc", lambda since: [rw.cpsc_doc({"RecallNumber": "1", "Title": "Other thing", "RecallDate": "2020-01-01T00:00:00"})])
    monkeypatch.setattr(rw, "make_fda_fetch", lambda counter=None: (lambda row: None))
    assert rw.main([str(p), "--fda"]) == 4
    text = (tmp_path / "in.csv.recalls.csv").read_text(encoding="utf-8")
    assert "could not check" in text.lower() and "NOT an all-clear" in text
    assert "no match found" not in text.split("\n", 1)[1].split(",")[4]
    cap = capsys.readouterr()
    assert "could not check=1" in cap.out


def test_h3_fda_getter_error_returns_none():
    def getter(url):
        raise OSError("429")
    f = rw.make_fda_fetch(sleep=0, getter=getter)
    assert f({"brand": "Sunny", "upc": "", "model": ""}) is None


def test_m4_performance_1000_rows_under_budget():
    docs = [rw.cpsc_doc({"RecallNumber": str(i), "Title": "Recall number %d widget" % i,
                         "Description": "Long description of hazard " * 40 + " model ZX%d" % i,
                         "Products": [{"Name": "Widget %d" % i}], "RecallDate": "2020-01-01T00:00:00"})
            for i in range(1300)]
    rows = [_row(title="Item %d widget" % i, brand="Brand%d" % i, model="ZX%d9" % i, upc="84005961%04d" % i) for i in range(1000)]
    t = time.time()
    res = rw.run_check(rows, docs)
    dt = time.time() - t
    assert len(res) == 1000 and dt < 10, dt


def test_m5_ragged_rows_do_not_crash():
    rows = rw.read_rows(io.StringIO("title,brand\nKettle,Acme,extra,more\nShort\n"))
    assert rows[0]["brand"] == "Acme" and rows[1]["brand"] == ""


def test_m6_formula_injection_escaped_in_every_cell():
    for bad in ('=HYPERLINK("http://evil","x")', "@SUM(1)", "+1", "-2", "\tcmd"):
        assert rw.csv_cell(bad) == "'" + bad
    assert rw.csv_cell("Kettle") == "Kettle"
    out = io.StringIO()
    rows = rw.read_rows(io.StringIO('title,brand\n"=HYPERLINK(""http://evil"",""x"")",@SUM(1)\n'))
    rw.write_csv(rw.run_check(rows, FX["docs"]), out)
    import csv as _csv
    cells = list(_csv.reader(io.StringIO(out.getvalue())))[1]
    assert cells[0].startswith("'=") and cells[1].startswith("'@")
