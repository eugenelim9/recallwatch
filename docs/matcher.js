/* recallwatch matcher: JS port of recallwatch.py (kept in parity via tests/fixtures.json).
   AI-assisted. Fuzzy matching on public data; not complete; not safety/legal advice. */
(function (root) {
  function tokens(t) { return String(t || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").split(" ").filter(Boolean); }
  function digitsRuns(t) { return String(t || "").match(/\d{8,14}/g) || []; }
  function normUpc(u) { var d = String(u || "").replace(/\D/g, ""); return d.length >= 8 ? d.replace(/^0+/, "") : ""; }
  var MIN_BRAND = 2, MIN_TITLE_TOKENS = 3;
  function modelOk(m) {
    m = String(m || "").toLowerCase().replace(/[^a-z0-9]/g, "");
    if ((m.length >= 4 && /\d/.test(m) && /[a-z]/.test(m)) || (m.length >= 5 && /^\d+$/.test(m))) return m;
    return "";
  }
  var UNIT_RE = /^(\d+x)*\d+(\d|v|w|a|f|c|k|kg|g|lb|lbs|oz|mm|cm|m|in|ft|gb|tb|mb|hz|khz|mhz|ghz|mah|wh|ah|kw|kwh|psi|rpm|btu|ml|l|dpi|fps|mp|p|pc|pcs|pk|pack)+$/;
  var SPEC_RE = /^(usb|usbc|hdmi|ddr|wifi|ip|bt|cr|lr|sr|ag|lithium|type|ps|xbox|iphone|ipad|galaxy)\d+[a-z]?$/;
  function distinctiveModel(t) {
    var m = modelOk(t);
    if (!m || (m.match(/\d/g) || []).length < 2) return "";
    return UNIT_RE.test(m) || SPEC_RE.test(m) ? "" : m;
  }
  function weakModel(m) {
    var x = String(m || "").toLowerCase().replace(/[^a-z0-9]/g, "");
    return x.length >= 3 && !modelOk(m) ? x : "";
  }
  // Precompute per-recall data ONCE (not once per row).
  function prepDoc(d) {
    if (d._text !== undefined) return d;
    var t = tokens(d.hay), cats = {}, upcs = {}, i, j, s, tt = tokens(d.title), tokset = {};
    for (i = 0; i < t.length; i++) {
      tokset[t[i]] = 1; s = "";
      for (j = i; j < Math.min(i + 3, t.length); j++) { s += t[j]; cats[s] = 1; }
    }
    (d.upcs || []).concat(digitsRuns(d.hay)).forEach(function (u) { var n = normUpc(u); if (n) upcs[n] = 1; });
    var p = {}; for (var k in d) p[k] = d[k];
    p._text = " " + t.join(" ") + " "; p._tokset = tokset; p._cats = cats; p._upcs = upcs;
    p._title = " " + tt.join(" ") + " "; p._ntitle = tt.length;
    return p;
  }
  function prepDocs(docs) { return docs.map(prepDoc); }
  function phraseIn(text, phrase, minlen) {
    var p = tokens(phrase);
    if (!p.length || p.join("").length < minlen) return false;
    return text.indexOf(" " + p.join(" ") + " ") >= 0;
  }
  function rowWarnings(row) {
    var w = [];
    if (row.upc && !normUpc(row.upc)) w.push("UPC too short (<8 digits) - not checked");
    if (row.brand && tokens(row.brand).join("").length < MIN_BRAND) w.push("brand too short - not checked");
    if (row.model && !modelOk(row.model) && !weakModel(row.model)) w.push("model too short (<3 chars) - not checked");
    else if (row.model && weakModel(row.model)) w.push("model is short/generic - only possible matches");
    if (!(row.title || row.brand || row.model || row.upc)) w.push("empty row - nothing checked");
    return w;
  }
  function cpscDoc(r) {
    var parts = [r.Title, r.Description];
    (r.Products || []).forEach(function (p) { parts.push(p.Name, p.Description, p.Model); });
    ["Manufacturers", "Importers"].forEach(function (k) { (r[k] || []).forEach(function (x) { parts.push(x.Name); }); });
    return { source: "CPSC", id: String(r.RecallNumber || r.RecallID || ""), title: r.Title || "", url: r.URL || "",
      date: (r.RecallDate || "").slice(0, 10), hay: parts.filter(Boolean).join(" "),
      upcs: (r.ProductUPCs || []).map(function (u) { return u.UPC; }) };
  }
  function matchRow(row, docs) {
    docs = prepDocs(docs);
    var upc = normUpc(row.upc), model = modelOk(row.model), wm = weakModel(row.model), hits = [];
    var rt = tokens(row.title), rtitle = rt.length ? " " + rt.join(" ") + " " : "";
    var titleModels = rt.filter(function (t) { return distinctiveModel(t); });
    var titleWeak = rt.filter(function (t) { return modelOk(t) && !distinctiveModel(t); });
    docs.forEach(function (d) {
      var kind = null;
      if (upc && d._upcs[upc]) kind = "upc";
      else if (model && d._cats[model]) kind = "model";
      else if (rtitle && d._ntitle >= MIN_TITLE_TOKENS && rtitle.indexOf(d._title) >= 0) kind = "title";
      else if (titleModels.some(function (t) { return d._tokset[t]; })) kind = "model";
      else if (titleWeak.some(function (t) { return d._tokset[t]; })) kind = "spec";
      else if (phraseIn(d._text, row.brand, MIN_BRAND) || (wm && d._cats[wm])) kind = "brand";
      if (kind) hits.push({ type: kind, source: d.source, id: d.id, title: d.title, url: d.url, date: d.date });
    });
    return hits;
  }
  // Chunked so the page never freezes: yields to the event loop between chunks.
  function checkAll(rows, docs, onProgress, chunk) {
    var pd = prepDocs(docs), out = [], i = 0; chunk = chunk || 25;
    return new Promise(function (resolve) {
      (function step() {
        var end = Math.min(i + chunk, rows.length);
        for (; i < end; i++) { var s = summarize(matchRow(rows[i], pd)); s.row = rows[i]; s.warnings = rowWarnings(rows[i]); out.push(s); }
        if (onProgress) onProgress(i, rows.length);
        if (i < rows.length) setTimeout(step, 0); else resolve(out);
      })();
    });
  }
  function validateCpsc(data) {
    if (!Array.isArray(data) || !data.length) throw new Error("CPSC returned no recalls (outage or bad response)");
    if (data.some(function (r) { return !r || typeof r !== "object"; })) throw new Error("CPSC response looks partial");
    return data;
  }
  function coverage(docs, since) {
    var d = docs.map(function (x) { return x.date; }).filter(Boolean).sort();
    return "CPSC data checked: " + docs.length + " recalls dated " + (d[0] || since) + " to " + (d[d.length - 1] || "?") + " (requested since " + since + "). openFDA is not checked on this page.";
  }
  function summarize(hits) {
    var exact = hits.filter(function (h) { return h.type !== "brand" && h.type !== "spec"; });
    var poss = hits.filter(function (h) { return h.type === "brand" || h.type === "spec"; });
    return { status: exact.length ? "match" : poss.length ? "possible" : "no match found", exact: exact, possible: poss };
  }
  // Minimal RFC4180 CSV parser (quotes, escaped quotes, CRLF).
  function parseCsv(text) {
    var rows = [], row = [], f = "", q = false, i = 0;
    text = text.replace(/^\uFEFF/, "");
    for (; i < text.length; i++) {
      var c = text[i];
      if (q) { if (c === '"') { if (text[i + 1] === '"') { f += '"'; i++; } else q = false; } else f += c; }
      else if (c === '"') q = true;
      else if (c === ",") { row.push(f); f = ""; }
      else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; row.push(f); rows.push(row); row = []; f = ""; }
      else f += c;
    }
    if (f !== "" || row.length) { row.push(f); rows.push(row); }
    if (!rows.length) return [];
    var head = rows[0].map(function (h) { return h.trim().toLowerCase(); });
    return rows.slice(1).filter(function (r) { return r.some(function (x) { return x.trim(); }); }).map(function (r) {
      var o = {}; head.forEach(function (h, k) { o[h] = (r[k] || "").trim(); });
      return { title: o.title || "", brand: o.brand || "", model: o.model || "", upc: o.upc || "" };
    });
  }
  function csvCell(s) { s = String(s == null ? "" : s); if (/^[=+\-@\t\r]/.test(s)) s = "'" + s; return /[",\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; }
  var api = { tokens: tokens, normUpc: normUpc, cpscDoc: cpscDoc,
    matchRow: matchRow, prepDocs: prepDocs, checkAll: checkAll, validateCpsc: validateCpsc, coverage: coverage, rowWarnings: rowWarnings,
    MAX_ROWS: 5000, MAX_BYTES: 2000000, summarize: summarize, parseCsv: parseCsv, csvCell: csvCell };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.RecallWatch = api;
})(typeof self !== "undefined" ? self : this);
