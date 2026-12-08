const assert = require("assert");
const fs = require("fs");
const path = require("path");
const rw = require("../docs/matcher.js");
const fx = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures.json"), "utf8"));
let n = 0;
fx.cases.forEach((c) => {
  const got = {};
  rw.matchRow(c.row, fx.docs).forEach((h) => { got[String(fx.docs.findIndex((d) => d.id === h.id) + 1)] = h.type; });
  assert.deepStrictEqual(got, c.expect, c.name);
  n++;
});
// CSV parsing + formula-injection guard
const rows = rw.parseCsv('Title,Brand,Model,UPC\r\n"Kettle, red",Acme,KT-200X,"0840059614922"\r\n\r\n');
assert.strictEqual(rows.length, 1);
assert.strictEqual(rows[0].title, "Kettle, red");
assert.strictEqual(rw.csvCell("=HYPERLINK(1)"), "'=HYPERLINK(1)");
assert.strictEqual(rw.csvCell('a"b'), '"a""b"');
// CPSC record shape
const d = rw.cpscDoc({ RecallNumber: "1", Title: "T", Products: [{ Name: "Foo Bar" }], ProductUPCs: [{ UPC: "840059614922" }], RecallDate: "2026-01-02T00:00:00" });
assert.strictEqual(d.date, "2026-01-02");
assert.strictEqual(rw.matchRow({ upc: "840059614922" }, [d])[0].type, "upc");


// ---- regression tests for interrogator t_147965f8 ----
// M6: formula injection in every leading-char class
["=HYPERLINK(1)", "@SUM(1)", "+1", "-2", "\tcmd"].forEach((b) => assert.strictEqual(rw.csvCell(b), "'" + b));
// H1: title-only CSV
const tr = rw.parseCsv("Title\nFantasia Trading Recalls AnkerWork Speakers\n");
assert.strictEqual(rw.summarize(rw.matchRow(tr[0], fx.docs)).status, "match");
// H2: warnings are produced, not silent
const w = rw.rowWarnings({ brand: "X", model: "ab", upc: "1234" }).join(" ");
assert.ok(/brand too short/.test(w) && /model too short/.test(w) && /UPC too short/.test(w));
// H2/H3: coverage states the real window
const cov = rw.coverage([{ date: "2019-05-01" }, { date: "2026-12-03" }], "1973-01-01");
assert.ok(cov.includes("2019-05-01 to 2026-12-03") && cov.includes("2 recalls"));
// H3: outage / empty / partial must throw, never read as all-clear
[[], {}, null, "x", [{}, null]].forEach((bad) => assert.throws(() => rw.validateCpsc(bad)));
assert.strictEqual(rw.validateCpsc([{ Title: "x" }]).length, 1);
// M4: caps exist and 1000 rows x 1300 recalls finishes in seconds, chunked (async)
assert.ok(rw.MAX_ROWS > 0 && rw.MAX_BYTES > 0);
const docs = [];
for (let i = 0; i < 1300; i++) docs.push({ source: "CPSC", id: "p" + i, title: "Recall number " + i + " widget", url: "", date: "2020-01-01",
  hay: "Long description of hazard ".repeat(40) + " model ZX" + i, upcs: [] });
const rws = [];
for (let i = 0; i < 1000; i++) rws.push({ title: "Item " + i + " widget", brand: "Brand" + i, model: "ZX" + i + "9", upc: "84005961" + String(i).padStart(4, "0") });
const t0 = Date.now();
rw.checkAll(rws, docs, null, 25).then((res) => {
  const dt = Date.now() - t0;
  assert.strictEqual(res.length, 1000);
  assert.ok(dt < 10000, "1000 rows took " + dt + "ms");
  console.log("js ok: " + n + " fixture cases + regression checks; 1000 rows x 1300 recalls in " + dt + " ms");
});
