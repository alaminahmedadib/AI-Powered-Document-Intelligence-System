import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";

const ACTIVE = ["queued", "processing"];
const LABEL = { queued: "Queued", processing: "Processing", completed: "Completed", needs_review: "Needs review", failed: "Failed" };
const FIELDS = [
  ["invoice_number", "Invoice number", "text"], ["invoice_date", "Invoice date", "date"],
  ["supplier_name", "Supplier", "text"], ["customer_name", "Customer", "text"],
  ["subtotal", "Subtotal", "number"], ["tax", "Tax", "number"], ["total", "Total", "number"], ["currency", "Currency", "text"],
];

const Badge = ({ status }) => <span className={`badge ${status}`}>{LABEL[status] || status}</span>;
const kb = (n) => (n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

function Upload({ onDone }) {
  const [busy, setBusy] = useState(false);
  const [msgs, setMsgs] = useState([]);
  const [over, setOver] = useState(false);
  const input = useRef();
  const send = async (files) => {
    if (!files.length) return;
    setBusy(true);
    try {
      const r = await api.upload(files);
      setMsgs(r.documents.filter((d) => d.error).map((d) => `${d.filename}: ${d.error}`));
      onDone();
    } catch (e) {
      setMsgs([e.message]);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section>
      <div className={`drop ${over ? "over" : ""}`} onClick={() => input.current.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); send(e.dataTransfer.files); }}>
        <input ref={input} type="file" multiple hidden accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv"
          onChange={(e) => { send(e.target.files); e.target.value = ""; }} />
        <strong>{busy ? "Uploading…" : "Drop invoices here or click to choose files"}</strong>
        <span>PDF, JPG, PNG, TIFF, XLSX, XLS, CSV</span>
      </div>
      {msgs.map((m, i) => <p key={i} className="err">{m}</p>)}
    </section>
  );
}

function DocList({ docs, selected, onSelect, filter, setFilter }) {
  return (
    <div className="list">
      <div className="filters">
        {["", "needs_review", "failed", "completed"].map((s) => (
          <button key={s} className={filter === s ? "chip on" : "chip"} onClick={() => setFilter(s)}>{s ? LABEL[s] : "All"}</button>
        ))}
      </div>
      {docs.length === 0 && <p className="muted pad">No documents yet. Upload some to get started.</p>}
      {docs.map((d) => (
        <button key={d.id} className={`row ${selected === d.id ? "sel" : ""}`} onClick={() => onSelect(d.id)}>
          <div className="rowtop"><span className="name">{d.filename}</span><Badge status={d.status} /></div>
          <div className="rowsub">
            {ACTIVE.includes(d.status) ? <div className="bar"><i /></div> :
              <span>{d.kind || "—"} · {kb(d.size_bytes)}{d.processing_ms != null ? ` · ${(d.processing_ms / 1000).toFixed(1)}s` : ""}{d.open_issues ? ` · ${d.open_issues} issue${d.open_issues > 1 ? "s" : ""}` : ""}</span>}
          </div>
        </button>
      ))}
    </div>
  );
}

function InvoiceForm({ inv, issues, onChanged }) {
  const [vals, setVals] = useState(inv);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => setVals(inv), [inv]);
  const mine = issues.filter((i) => i.invoice_id === inv.id);
  const issueFor = (f) => mine.filter((i) => !i.resolved && (i.field || "").split(",").includes(f));
  const set = (k, v) => setVals((p) => ({ ...p, [k]: v }));
  const setItem = (i, k, v) => set("line_items", vals.line_items.map((it, j) => (j === i ? { ...it, [k]: v } : it)));
  const dirty = JSON.stringify(vals) !== JSON.stringify(inv);

  const save = async () => {
    setSaving(true); setErr("");
    try {
      const body = {};
      FIELDS.forEach(([k, , t]) => {
        if (vals[k] !== inv[k]) body[k] = t === "number" ? (vals[k] === "" || vals[k] == null ? null : Number(vals[k])) : (vals[k] === "" ? null : vals[k]);
      });
      if (JSON.stringify(vals.line_items) !== JSON.stringify(inv.line_items)) body.line_items = vals.line_items;
      await api.correct(inv.id, body);
      onChanged();
    } catch (e) { setErr(e.message); } finally { setSaving(false); }
  };
  const approve = async () => { await api.approve(inv.id); onChanged(); };

  return (
    <div className="invoice">
      <div className="grid">
        {FIELDS.map(([k, label, t]) => {
          const c = inv.confidence?.[k];
          const bad = issueFor(k).length > 0;
          return (
            <label key={k} className={bad ? "field bad" : "field"}>
              <span>{label}{c != null && inv[k] != null && <em className={c < 0.6 ? "low" : ""}> {Math.round(c * 100)}%</em>}{inv[k] == null && <em className="low"> not found</em>}</span>
              <input type={t === "number" ? "number" : "text"} step="0.01" value={vals[k] ?? ""}
                placeholder={t === "date" ? "YYYY-MM-DD" : ""} onChange={(e) => set(k, e.target.value)} />
              {issueFor(k).map((i) => <small key={i.id}>{i.message}</small>)}
            </label>
          );
        })}
      </div>
      <h4>Line items</h4>
      <div className="scroll">
        <table>
          <thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr></thead>
          <tbody>
            {vals.line_items.length === 0 && <tr><td colSpan="4" className="muted">No line items extracted</td></tr>}
            {vals.line_items.map((it, i) => (
              <tr key={i}>{["description", "quantity", "unit_price", "amount"].map((k) => (
                <td key={k}><input value={it[k] ?? ""} onChange={(e) => setItem(i, k, e.target.value)} /></td>))}</tr>
            ))}
          </tbody>
        </table>
      </div>
      {inv.notes && <p className="muted small">Note: {inv.notes}</p>}
      {err && <p className="err">{err}</p>}
      <div className="actions">
        <button className="primary" disabled={!dirty || saving} onClick={save}>{saving ? "Saving…" : "Save corrections"}</button>
        <button disabled={dirty || mine.every((i) => i.resolved)} onClick={approve}>Approve as is</button>
        {inv.corrected && <span className="muted small">Corrected by a reviewer</span>}
        {inv.reviewed && <span className="muted small">Approved</span>}
      </div>
    </div>
  );
}

function Detail({ id, onGone, refreshList }) {
  const [d, setD] = useState(null);
  const [text, setText] = useState(null);
  const [tab, setTab] = useState("data");
  const load = useCallback(() => api.get(id).then(setD).catch(() => onGone()), [id, onGone]);
  useEffect(() => { setD(null); setText(null); setTab("data"); load(); }, [id, load]);
  useEffect(() => {
    if (!d || !ACTIVE.includes(d.status)) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [d, load]);
  useEffect(() => { if (tab === "text" && text == null) api.text(id).then((r) => setText(r.text)); }, [tab, id, text]);
  if (!d) return <div className="detail muted pad">Loading…</div>;
  const changed = () => { load(); refreshList(); };
  const open = d.issues.filter((i) => !i.resolved);
  return (
    <div className="detail">
      <header>
        <div><h2>{d.filename}</h2><Badge status={d.status} /> <span className="muted small">{d.kind} · {d.page_count} page(s){d.ocr_used ? " · OCR used" : ""}{d.method ? ` · ${d.method}` : ""}</span></div>
        <div className="actions">
          {(d.status === "failed" || d.status === "needs_review") && <button onClick={() => api.reprocess(d.id, d.status !== "failed").then(changed)}>Reprocess</button>}
          <button className="danger" onClick={() => confirm("Delete this document and its data?") && api.remove(d.id).then(() => { onGone(); refreshList(); })}>Delete</button>
        </div>
      </header>
      {ACTIVE.includes(d.status) && <div className="bar big"><i /></div>}
      {d.error && <div className="banner err">Processing failed: {d.error}</div>}
      {(d.warnings || []).map((w, i) => <div key={i} className="banner warn">{w}</div>)}
      <nav className="tabs">
        {[["data", `Extracted data (${d.invoices.length})`], ["issues", `Validation (${open.length})`], ["text", "Raw text"], ["history", "History"]].map(([k, l]) => (
          <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>))}
      </nav>
      {tab === "data" && (d.invoices.length ? d.invoices.map((inv, i) => (
        <div key={inv.id}>{d.invoices.length > 1 && <h3>Invoice {i + 1} of {d.invoices.length}</h3>}<InvoiceForm inv={inv} issues={d.issues} onChanged={changed} /></div>))
        : <p className="muted pad">{ACTIVE.includes(d.status) ? "Extraction in progress…" : "No invoice data was extracted from this document."}</p>)}
      {tab === "issues" && (d.issues.length ? <ul className="issues">{d.issues.map((i) => (
        <li key={i.id} className={`${i.severity} ${i.resolved ? "done" : ""}`}><b>{i.code.replaceAll("_", " ").toLowerCase()}</b> {i.message}{i.resolved && " (resolved)"}</li>))}</ul>
        : <p className="muted pad">No validation issues.</p>)}
      {tab === "text" && <pre className="text">{text ?? "Loading…"}</pre>}
      {tab === "history" && <ul className="history">{d.events.map((e) => (
        <li key={e.id}><time>{new Date(e.created_at).toLocaleTimeString()}</time><b>{e.stage}</b> {e.message}{e.duration_ms != null && <em> {e.duration_ms} ms</em>}</li>))}</ul>}
    </div>
  );
}

function Search({ onOpen }) {
  const [f, setF] = useState({ q: "", mode: "hybrid", supplier: "", customer: "", currency: "", date_from: "", date_to: "", min_total: "", max_total: "" });
  const [res, setRes] = useState(null);
  const [err, setErr] = useState("");
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const run = async (e) => { e?.preventDefault(); setErr(""); try { setRes(await api.search(f)); } catch (x) { setErr(x.message); } };
  return (
    <div className="searchpage">
      <form onSubmit={run} className="sform">
        <input className="big" placeholder="Search text, suppliers, invoice numbers, or describe what you need…" value={f.q} onChange={set("q")} />
        <select value={f.mode} onChange={set("mode")}><option value="hybrid">Keyword + semantic</option><option value="keyword">Keyword</option><option value="semantic">Semantic</option></select>
        <input placeholder="Supplier" value={f.supplier} onChange={set("supplier")} />
        <input placeholder="Customer" value={f.customer} onChange={set("customer")} />
        <input placeholder="Currency" value={f.currency} onChange={set("currency")} maxLength={3} />
        <input type="date" value={f.date_from} onChange={set("date_from")} title="From date" />
        <input type="date" value={f.date_to} onChange={set("date_to")} title="To date" />
        <input type="number" placeholder="Min total" value={f.min_total} onChange={set("min_total")} />
        <input type="number" placeholder="Max total" value={f.max_total} onChange={set("max_total")} />
        <button className="primary">Search</button>
      </form>
      {err && <p className="err">{err}</p>}
      {res && <p className="muted small">{res.count} result{res.count === 1 ? "" : "s"}</p>}
      {res?.items.map((d) => (
        <button key={d.id} className="row" onClick={() => onOpen(d.id)}>
          <div className="rowtop"><span className="name">{d.filename}</span><Badge status={d.status} /></div>
          {d.invoices[0] && <div className="rowsub">{d.invoices[0].supplier_name || "Unknown supplier"} · {d.invoices[0].invoice_number || "no number"} · {d.invoices[0].total != null ? `${d.invoices[0].total} ${d.invoices[0].currency || ""}` : "no total"}</div>}
          {d.snippet && <div className="snip">…{d.snippet.replace(/\s+/g, " ")}…</div>}
          {d.matched_by && <span className="muted small">matched by {d.matched_by}</span>}
        </button>))}
    </div>
  );
}

export default function App() {
  const [view, setView] = useState("docs");
  const [docs, setDocs] = useState([]);
  const [sel, setSel] = useState(null);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const refresh = useCallback(() => api.list(filter).then((r) => { setDocs(r.items); setError(""); }).catch((e) => setError(e.message)), [filter]);
  useEffect(() => { refresh(); }, [refresh]);
  const active = docs.some((d) => ACTIVE.includes(d.status));
  useEffect(() => { if (!active) return; const t = setInterval(refresh, 2000); return () => clearInterval(t); }, [active, refresh]);
  const done = docs.filter((d) => !ACTIVE.includes(d.status)).length;

  return (
    <div className="app">
      <header className="top">
        <h1>Document Intelligence</h1>
        <nav>
          <button className={view === "docs" ? "on" : ""} onClick={() => setView("docs")}>Documents</button>
          <button className={view === "search" ? "on" : ""} onClick={() => setView("search")}>Search</button>
        </nav>
        {active && <span className="progress">Processing {docs.length - done} of {docs.length}…</span>}
      </header>
      {error && <div className="banner err">Cannot reach the API: {error}</div>}
      {view === "docs" ? (
        <main className="split">
          <aside><Upload onDone={refresh} /><DocList docs={docs} selected={sel} onSelect={setSel} filter={filter} setFilter={setFilter} /></aside>
          <section className="pane">{sel ? <Detail key={sel} id={sel} onGone={() => setSel(null)} refreshList={refresh} /> : <p className="muted pad">Select a document to inspect its extracted data.</p>}</section>
        </main>
      ) : (
        <main className="single"><Search onOpen={(id) => { setSel(id); setView("docs"); }} /></main>
      )}
    </div>
  );
}
