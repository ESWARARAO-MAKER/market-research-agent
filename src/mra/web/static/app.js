"use strict";
// Everything shown comes from the local server. Text is inserted with textContent / DOM nodes,
// never innerHTML, because answers and headlines come from the internet.

const $ = (selector, root = document) => root.querySelector(selector);
function h(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  for (const kid of kids.flat()) if (kid != null) node.append(kid instanceof Node ? kid : String(kid));
  return node;
}
const num = (n) => Math.round(n).toLocaleString("en-IN");
const usd = (n) => "$" + (n < 1 ? n.toFixed(4) : n.toFixed(2));
const secs = (ms) => (ms / 1000).toFixed(1) + " s";
async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let message = response.statusText;
    try { message = (await response.json()).detail || message; } catch { /* keep status text */ }
    throw new Error(message);
  }
  return response.json();
}
const safeUrl = (url) => (/^https?:\/\//i.test(url || "") ? url : null);

// ---------- header ----------
async function refreshHeader() {
  try {
    const s = await api("/api/status");
    const conn = s.connection;
    const pill = $("#pill-conn");
    const labels = { typed: `Your key …${conn.hint}`, environment: `Key from .env …${conn.hint}`, default: "Default sign-in" };
    pill.textContent = labels[conn.source];
    pill.className = "pill " + (conn.source === "default" ? "warn" : "ok");
    $("#pill-model").textContent = `${s.model} · ${s.effort}`;
    const spend = $("#pill-spend");
    spend.textContent = `Today ${usd(s.today.cost_usd)} · ${s.today.runs} run${s.today.runs === 1 ? "" : "s"}`;
  } catch {
    $("#pill-conn").textContent = "Server not reachable";
    $("#pill-conn").className = "pill warn";
  }
}

// ---------- Ask (kept alive between page switches so a running question is not lost) ----------
const askView = (() => {
  const input = h("textarea", { id: "q", placeholder: "Ask about an NSE-listed company, e.g. What did Glenmark announce this week?", "aria-label": "Your question", maxlength: 1000 });
  const button = h("button", { type: "button" }, "Ask");
  const examples = [
    "What did Glenmark announce this week?",
    "How has Reliance Industries' share price moved recently?",
    "What are the main risks Infosys describes in its annual report?",
    "What was TCS's operating margin in FY26?",
  ];
  const chips = h("div", { class: "chips" }, examples.map((q) => h("button", { class: "chip", type: "button", onclick: () => { input.value = q; input.focus(); } }, q)));
  const out = h("div", { id: "ask-out" });
  const root = h("div", {}, h("div", { class: "card" }, h("h2", {}, "Question"), h("p", { class: "sub" }, "Answers cite their sources. This tool gives facts, not investment advice."), input, h("div", { class: "row", style: "margin-top:10px" }, button), chips), out);
  let running = false;

  async function ask() {
    const question = input.value.trim();
    if (question.length < 3 || running) return;
    running = true; button.disabled = true; out.replaceChildren();
    const stepsList = h("ul", { class: "steps" });
    const working = h("div", { class: "working" }, h("span", { class: "spinner" }), "Working…");
    out.append(h("div", { class: "card" }, h("h2", {}, "Steps"), stepsList, working));
    try {
      const response = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }) });
      if (!response.ok) { throw new Error((await response.json()).detail || response.statusText); }
      const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let cut;
        while ((cut = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, cut).trim(); buffer = buffer.slice(cut + 1);
          if (line) handle(JSON.parse(line), stepsList, working);
        }
      }
    } catch (error) {
      working.remove();
      out.append(h("div", { class: "status-banner bad" }, error.message));
    } finally {
      running = false; button.disabled = false; refreshHeader();
    }
  }

  function handle(event, stepsList, working) {
    if (event.type === "step") {
      const kind = { model: "Model", tool: "Tool", verify: "Check" }[event.kind] || event.kind;
      let detail = "";
      if (event.kind === "tool" && event.detail) detail = Object.entries(event.detail).map(([k, v]) => `${k}=${v}`).join(" ");
      if (event.kind === "model" && event.detail?.tools?.length) detail = "asked for " + event.detail.tools.join(", ");
      stepsList.append(h("li", {}, h("span", { class: "tag" }, kind), h("span", {}, event.name, detail ? h("div", { class: "detail" }, detail) : null, event.error ? h("div", { class: "detail err" }, event.error) : null), h("span", { class: "ms" }, secs(event.duration_ms))));
    } else if (event.type === "done") {
      working.remove(); renderAnswer(event);
    } else if (event.type === "error") {
      working.remove(); out.append(h("div", { class: "status-banner bad" }, event.message));
    }
  }

  function renderAnswer(done) {
    const byId = Object.fromEntries(done.sources.map((s) => [s.id, s]));
    if (done.status !== "ok") out.append(h("div", { class: `status-banner ${done.status === "refused" ? "warn" : "bad"}` }, `Run ended with status: ${done.status}`));
    out.append(h("div", { class: "card answer" }, h("h2", {}, "Answer"), formatAnswer(done.answer, byId)));
    if (done.sources.length) {
      out.append(h("div", { class: "card" }, h("h2", {}, "Sources"), h("ul", { class: "sources" }, done.sources.map((s) => {
        const link = safeUrl(s.url);
        const meta = [s.publisher, s.published_at].filter(Boolean).join(" · ");
        return h("li", { id: "src-" + s.id }, h("span", { class: "id" }, `[${s.id}]`), link ? h("a", { href: link, target: "_blank", rel: "noopener noreferrer" }, s.title) : s.title, h("div", { class: "meta" }, meta));
      }))));
    }
    const r = done.run; const cached = r.cache_read_tokens;
    out.append(h("div", { class: "runstats" },
      h("span", { class: "pill" }, `${num(r.input_tokens + r.cache_read_tokens + r.cache_write_tokens)} tokens in (${num(cached)} from cache)`),
      h("span", { class: "pill" }, `${num(r.output_tokens)} tokens out`),
      h("span", { class: "pill" }, `${usd(r.cost_usd)} estimated`),
      h("span", { class: "pill" }, secs(r.duration_ms)),
      h("span", { class: "pill muted" }, `${r.model} · ${r.effort}`)));
  }

  button.addEventListener("click", ask);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask(); });
  return root;
})();

// Turn the model's plain text into DOM: paragraphs, "- " bullets, **bold**, and [S1] as links.
function formatAnswer(text, byId) {
  const box = h("div");
  let list = null;
  for (const line of text.split("\n")) {
    if (!line.trim()) { list = null; continue; }
    const bullet = line.match(/^\s*[-*]\s+(.*)/);
    if (bullet) { if (!list) { list = h("ul"); box.append(list); } list.append(h("li", {}, inline(bullet[1], byId))); }
    else { list = null; box.append(h("p", {}, inline(line, byId))); }
  }
  return box;
}
function inline(text, byId) {
  const parts = [];
  for (const piece of text.split(/(\*\*[^*]+\*\*|\[S\d+\])/)) {
    if (!piece) continue;
    if (piece.startsWith("**")) parts.push(h("strong", {}, piece.slice(2, -2)));
    else if (/^\[S\d+\]$/.test(piece)) {
      const id = piece.slice(1, -1);
      const target = byId[id];
      parts.push(h("a", { class: "cite", href: "#src-" + id, title: target ? target.title : "", onclick: (e) => { e.preventDefault(); document.getElementById("src-" + id)?.scrollIntoView({ behavior: "smooth", block: "center" }); } }, id));
    } else parts.push(piece);
  }
  return parts;
}

// ---------- Usage ----------
async function renderUsage(main) {
  const [summary, daily, runs] = await Promise.all([api("/api/usage/summary"), api("/api/usage/daily?days=30"), api("/api/usage/runs?limit=50")]);
  const t = summary.totals;
  if (t.runs === 0) { main.append(h("div", { class: "card empty" }, "No runs yet. Ask a question and the real token counts and estimated cost will appear here.")); return; }
  const promptTokens = t.input_tokens + t.cache_read_tokens + t.cache_write_tokens;
  main.append(
    h("div", { class: "grid" },
      stat("Runs", num(t.runs), `${num(t.ok_runs)} answered`),
      stat("Tokens in", num(promptTokens), `${num(t.cache_read_tokens)} read from cache`),
      stat("Tokens out", num(t.output_tokens), ""),
      stat("Estimated cost", usd(t.cost_usd), `avg ${usd(t.cost_usd / t.runs)} per run`),
      stat("Average time", secs(t.avg_duration_ms), "")),
    h("p", { class: "sub" }, "Token counts are exact, read from each API response. Cost is those tokens × the list prices in tracing/pricing.py (an estimate: your Anthropic console is the bill). Questions asked inside Claude Desktop are not counted here."));

  const metric = { value: "cost" };
  const chartBox = h("div");
  const draw = () => chartBox.replaceChildren(chart(daily, metric.value));
  const toggle = h("div", { class: "row" }, ["cost", "tokens"].map((m) => h("button", { class: "secondary", type: "button", onclick: () => { metric.value = m; draw(); } }, m === "cost" ? "Cost per day" : "Tokens per day")));
  draw();
  main.append(h("div", { class: "card" }, h("h2", {}, "Last 30 days (India time)"), toggle, chartBox));

  main.append(h("div", { class: "card" }, h("h2", {}, "By model"), table(["Model", "Runs", "Tokens in", "Tokens out", "Est. cost"], summary.by_model.map((m) => [m.model, num(m.runs), num(m.input_tokens), num(m.output_tokens), usd(m.cost_usd)]), [1, 2, 3, 4])));

  const body = h("tbody", {}, runs.map((r) => {
    const row = h("tr", { class: "clickable", tabindex: 0, onclick: () => openRun(r.id), onkeydown: (e) => { if (e.key === "Enter") openRun(r.id); } },
      h("td", {}, new Date(r.created_at).toLocaleString("en-IN", { dateStyle: "short", timeStyle: "short" })),
      h("td", { class: "q-cell", title: r.question }, r.question),
      h("td", { class: r.status === "ok" ? "s-ok" : r.status === "refused" ? "s-warn" : "s-bad" }, r.status),
      h("td", { class: "num" }, num(r.input_tokens + r.cache_read_tokens + r.cache_write_tokens)),
      h("td", { class: "num" }, num(r.output_tokens)), h("td", { class: "num" }, usd(r.cost_usd)), h("td", { class: "num" }, secs(r.duration_ms)));
    return row;
  }));
  main.append(h("div", { class: "card" }, h("h2", {}, "Recent runs"), h("p", { class: "sub" }, "Click a run to see its steps."),
    h("table", {}, h("thead", {}, h("tr", {}, ["When", "Question", "Status", "Tokens in", "Out", "Cost", "Time"].map((c, i) => h("th", { class: i > 2 ? "num" : "" }, c)))), body)));
}
const stat = (label, value, hint) => h("div", { class: "stat" }, h("div", { class: "label" }, label), h("div", { class: "value" }, value), h("div", { class: "hint" }, hint));
function table(head, rows, numeric = []) {
  return h("table", {}, h("thead", {}, h("tr", {}, head.map((c, i) => h("th", { class: numeric.includes(i) ? "num" : "" }, c)))), h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c, i) => h("td", { class: numeric.includes(i) ? "num" : "" }, c))))));
}
function chart(daily, metric) {
  const W = 720, H = 200, pad = { l: 8, r: 8, t: 10, b: 24 };
  const value = (d) => (metric === "cost" ? d.cost_usd : d.input_tokens + d.output_tokens);
  const max = Math.max(...daily.map(value), 1e-9);
  const step = (W - pad.l - pad.r) / daily.length;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "chart"); svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", metric === "cost" ? "Estimated cost per day" : "Tokens per day");
  const ns = (tag, attrs) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; };
  daily.forEach((d, i) => {
    const v = value(d); const bh = (v / max) * (H - pad.t - pad.b);
    const x = pad.l + i * step + 2;
    const bar = ns("rect", { x, y: H - pad.b - Math.max(bh, 1.5), width: Math.max(step - 4, 2), height: Math.max(bh, 1.5), rx: 2, class: v ? "bar" : "zero" });
    const tip = ns("title", {}); tip.textContent = `${d.day}: ${d.runs} run(s), ${num(d.input_tokens)} in, ${num(d.output_tokens)} out, ${usd(d.cost_usd)}`;
    bar.append(tip); svg.append(bar);
    if (i % 5 === 0 || i === daily.length - 1) { const label = ns("text", { x: x + step / 2 - 2, y: H - 8, "text-anchor": "middle" }); label.textContent = d.day.slice(5); svg.append(label); }
  });
  const top = ns("text", { x: W - pad.r, y: 9, "text-anchor": "end" }); top.textContent = "max " + (metric === "cost" ? usd(max) : num(max) + " tokens"); svg.append(top);
  return svg;
}
async function openRun(id) {
  const d = await api("/api/usage/runs/" + id);
  const dialog = $("#run-dialog");
  const spans = d.spans.map((s) => h("li", {}, h("span", { class: "tag" }, s.kind), h("span", {}, s.name, s.input ? h("div", { class: "detail" }, JSON.stringify(s.input)) : null, s.output && s.kind !== "model" ? h("div", { class: "detail" }, JSON.stringify(s.output)) : null, s.error ? h("div", { class: "detail err" }, s.error) : null), h("span", { class: "ms" }, secs(s.duration_ms))));
  dialog.replaceChildren(h("div", { class: "dlg" },
    h("h2", {}, d.question),
    h("div", { class: "runstats" }, h("span", { class: "pill" }, `${num(d.input_tokens + d.cache_read_tokens + d.cache_write_tokens)} in (${num(d.cache_read_tokens)} cached)`), h("span", { class: "pill" }, `${num(d.output_tokens)} out`), h("span", { class: "pill" }, usd(d.cost_usd)), h("span", { class: "pill" }, secs(d.duration_ms)), h("span", { class: "pill muted" }, `${d.model} · ${d.effort} · ${d.status}`)),
    h("h2", { style: "margin-top:16px" }, "Steps"), h("ul", { class: "steps" }, spans),
    h("h2", { style: "margin-top:16px" }, "Answer"), formatAnswer(d.answer || "(none)", {}),
    h("div", { class: "row", style: "margin-top:12px" }, h("button", { type: "button", onclick: () => dialog.close() }, "Close"))));
  dialog.showModal();
}

// ---------- Data ----------
async function renderData(main) {
  const d = await api("/api/data");
  const range = (a) => (a.first ? `${a.first.slice(0, 10)} → ${a.last.slice(0, 10)}` : "none yet");
  main.append(h("div", { class: "grid" },
    stat("Companies", num(d.companies), "NSE equity list"),
    stat("Announcements", num(d.announcements.count), range(d.announcements)),
    stat("Price days", num(d.prices.days), range(d.prices)),
    stat("Reports loaded", num(d.reports.length), d.search_ready ? "search ready" : "search not set up")));
  const n = d.news; const pct = Math.min(100, (n.calls_today / n.limit) * 100);
  main.append(h("div", { class: "card" }, h("h2", {}, "News source: " + n.source),
    n.enabled ? h("div", {}, h("div", { class: "meter" }, h("span", { style: `width:${pct}%` })), h("div", { class: "sub" }, `${n.calls_today} of ${n.limit} GNews calls used today (UTC day). Answers are cached for 6 hours.`))
      : h("p", { class: "sub" }, "No GNews key found, so news comes from GDELT, which may rate limit. Add GNEWS_API_KEY to .env and restart the server.")));
  main.append(h("div", { class: "card" }, h("h2", {}, "Annual reports"), d.reports.length
    ? table(["Company", "Fiscal year", "Document", "Passages", "PDF pages"], d.reports.map((r) => [r.symbol, "FY" + r.fiscal_year, r.title, num(r.passages), num(r.pages)]), [3, 4])
    : h("p", { class: "empty" }, "None yet. Run: uv run mra ingest")));
}

// ---------- Connect ----------
async function renderConnect(main) {
  const [conn, desktop] = await Promise.all([api("/api/connection"), api("/api/connection/desktop")]);
  const feedback = h("div");
  const input = h("input", { type: "password", placeholder: "sk-ant-…", autocomplete: "off", spellcheck: "false", "aria-label": "Anthropic API key" });
  const say = (kind, text) => feedback.replaceChildren(h("div", { class: `status-banner ${kind}`, style: "margin-top:10px" }, text));
  const sources = { typed: `Using the key you typed (ends …${conn.hint}). It lives in this server's memory only.`, environment: `Using ANTHROPIC_API_KEY from .env (ends …${conn.hint}).`, default: "No key typed and none in .env. The SDK will try an `ant auth login` sign-in." };
  const save = async () => {
    try { await api("/api/connection", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: input.value }) }); input.value = ""; await refreshHeader(); nav(); }
    catch (e) { say("bad", e.message); }
  };
  const test = async () => { say("warn", "Checking…"); const r = await api("/api/connection/test", { method: "POST" }); say(r.ok ? "ok" : "bad", r.message); };
  const remove = async () => { await api("/api/connection", { method: "DELETE" }); await refreshHeader(); nav(); };
  const snippet = JSON.stringify(desktop.snippet, null, 2);
  const copy = h("button", { class: "secondary", type: "button", onclick: async () => { await navigator.clipboard.writeText(snippet); copy.textContent = "Copied"; } }, "Copy");
  main.append(h("div", { class: "two" },
    h("div", { class: "card" }, h("h2", {}, "Option A: your own API key"), h("p", { class: "sub" }, "Questions asked on the Ask page run on your Anthropic account and are counted on the Usage page."),
      h("div", { class: "status-banner ok" }, sources[conn.source]), input,
      h("div", { class: "row", style: "margin-top:10px" }, h("button", { type: "button", onclick: save }, "Use this key"), h("button", { class: "secondary", type: "button", onclick: test }, "Test connection"), conn.source === "typed" ? h("button", { class: "secondary", type: "button", onclick: remove }, "Remove typed key") : null),
      feedback, h("p", { class: "sub", style: "margin-top:12px" }, "The key is sent only to this local server and then to Anthropic. It is never stored in the database, never logged, and never shown again. Testing costs nothing (it only looks up the model).")),
    h("div", { class: "card" }, h("h2", {}, "Option B: Claude Desktop"), h("p", { class: "sub" }, "Claude Desktop runs the model on your Claude plan and calls this project's tools: " + desktop.tools.join(", ") + "."),
      h("ol", {}, h("li", {}, "Open ", h("code", {}, desktop.config_path), " (Claude Desktop → Settings → Developer → Edit Config)."), h("li", {}, "Add this server, save, and restart Claude Desktop."), h("li", {}, "Ask it about an NSE company; it will use the tools.")),
      h("pre", { class: "code" }, snippet), h("div", { class: "row" }, copy), h("p", { class: "sub", style: "margin-top:10px" }, desktop.note))));
}

// ---------- routing ----------
const routes = { ask: ["Ask", null], usage: ["Usage & cost", renderUsage], data: ["Data", renderData], connect: ["Connect", renderConnect] };
async function nav() {
  const name = routes[location.hash.slice(1)] ? location.hash.slice(1) : "ask";
  document.querySelectorAll("#nav a").forEach((a) => { const on = a.dataset.route === name; a.classList.toggle("active", on); on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"); });
  $("#page-title").textContent = routes[name][0]; document.title = routes[name][0] + " · Market Research Agent";
  const main = $("#main"); main.replaceChildren();
  if (name === "ask") { main.append(askView); return; }
  try { await routes[name][1](main); } catch (e) { main.append(h("div", { class: "status-banner bad" }, "Could not load: " + e.message)); }
}
window.addEventListener("hashchange", nav);
nav(); refreshHeader();
