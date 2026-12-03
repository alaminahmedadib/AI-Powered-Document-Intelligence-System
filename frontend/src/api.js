const KEY = import.meta.env.VITE_API_KEY || "";
const BASE = import.meta.env.VITE_API_BASE || "";

async function req(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (KEY) headers["X-API-Key"] = KEY;
  if (opts.json) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
  }
  const res = await fetch(BASE + path, { ...opts, headers });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

export const api = {
  upload: (files) => {
    const fd = new FormData();
    [...files].forEach((f) => fd.append("files", f));
    return req("/api/documents", { method: "POST", body: fd });
  },
  list: (status) => req(`/api/documents?page_size=100${status ? `&status=${status}` : ""}`),
  get: (id) => req(`/api/documents/${id}`),
  text: (id) => req(`/api/documents/${id}/text`),
  reprocess: (id, force = false) => req(`/api/documents/${id}/reprocess?force=${force}`, { method: "POST" }),
  remove: (id) => req(`/api/documents/${id}`, { method: "DELETE" }),
  correct: (invId, body) => req(`/api/invoices/${invId}`, { method: "PATCH", json: body }),
  approve: (invId) => req(`/api/invoices/${invId}/approve`, { method: "POST" }),
  search: (params) => {
    const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null));
    return req(`/api/search?${qs}`);
  },
  stats: () => req("/api/stats"),
};
