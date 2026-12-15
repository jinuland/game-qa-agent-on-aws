/* QA 대화 콘솔 (데모). 화면의 모든 요청은 로컬 서버(/api)를 거쳐 Lambda qa-kb-ops로 간다. */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const NODE_HOURLY = 0.831;                                   // g4dn.xlarge Windows, 서울
const PRICE = { input_tokens: 4, output_tokens: 20, cache_creation_input_tokens: 5, cache_read_input_tokens: 0.2 };  // 대화 모델(Opus 5.5) 100만 토큰당 달러
const KIND = { file: ["문", "파일"], text: ["글", "설명 글"], image: ["그", "이미지"], figma: ["F", "Figma"] };
const STATUS_KO = { draft: "초안", approved: "승인", needs_recheck: "재검증 필요", retired: "폐기", excluded: "제외" };
const BASIS_KO = { observed: "확인함", doc: "기획", inferred: "추론" };
const DIFF_KO = { added: "더함", updated: "바뀜", restored: "되살림", excluded: "제외", needs_recheck: "재검증 필요", drafts_affected: "영향 받는 초안" };
const ASK = {
  add_source: (i) => [`대화에 적힌 글을 입력으로 넣을까요?`, `${i.title || "제목 없음"}\n${(i.text || "").slice(0, 400)}`],
  set_source: (i) => [`입력 ${srcTitle(i.source_id)}을(를) ${i.enabled ? "켤" : "끌"}까요?`, i.enabled ? "" : "끄는 것은 지우는 것이 아닙니다. 다시 빌드하면 이 입력에서만 나온 항목이 제외됩니다."],
  build_kb: () => ["켜 둔 입력으로 KB를 다시 빌드할까요?", ""],
  start_play: () => ["Windows QA 노드를 켜고 게임을 올릴까요?", `켜져 있는 동안 시간당 약 $${NODE_HOURLY.toFixed(2)}이 듭니다. 켜지는 데 3~5분 걸립니다.`],
  stop_play: () => ["게임을 끄고 노드를 중지할까요?", ""],
};
const STARTERS = ["지금 입력과 KB 상태를 알려 줘", "테스트가 없는 규칙은 뭐가 있어?", "일시 정지 규칙을 설명해 줘", "게임을 올려 줘"];

const S = {
  game: null, user: "qa", session: null, events: [], state: "idle", pending: [], usage: {}, sending: false, polling: false,
  sources: [], build: null, onto: null, play: { state: "off" }, tab: "onto", view: "map", sel: null, fresh: new Set(), knownTests: null,
  shotUrl: {}, attach: [], openDiff: null, buildWatch: false, follow: false, playing: null,
};

/* ---------- 서버 ---------- */
async function api(action, params = {}) {
  const r = await fetch("/api/call", { method: "POST", headers: { "Content-Type": "application/json", "X-QA-Console": "1" },
    body: JSON.stringify({ action, game: S.game, ...params }) });
  const j = await r.json().catch(() => ({ error: `서버 응답을 읽지 못했습니다 (${r.status})` }));
  if (j && j.error) throw new Error(typeof j.error === "string" && !j.response ? j.error : JSON.stringify(j).slice(0, 400));
  return j;
}
function toast(text, bad = false) {
  const t = $("#toast");
  t.textContent = text; t.className = "toast" + (bad ? " bad" : ""); t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), bad ? 7000 : 3000);
}
const fail = (what) => (e) => toast(`${what}: ${e.message}`, true);
function ask(title, body, yes = "확인") {
  return new Promise((res) => {
    const d = $("#ask");
    $("#ask-title").textContent = title; $("#ask-body").textContent = body; $("#ask-yes").textContent = yes;
    d.onclose = () => res(d.returnValue === "yes");
    d.showModal();
  });
}
const hhmm = (iso) => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false }); };
const size = (n) => (n == null ? "" : n < 1024 ? `${n}B` : n < 1048576 ? `${Math.round(n / 1024)}KB` : `${(n / 1048576).toFixed(1)}MB`);
const srcTitle = (id) => { const s = S.sources.find((x) => x.id === id); return s ? `"${s.title}"` : id; };

/* ---------- 입력 ---------- */
async function loadSources() {
  S.sources = (await api("source_list")).sources || [];
  renderSources();
}
function buildSig() {
  const b = S.build;
  return b && b.state === "done" ? (b.sources || []).map((s) => `${s.id}@${s.version}`).sort().join(",") : null;
}
function wantSig() {
  return S.sources.filter((s) => s.enabled && s.kind !== "figma").map((s) => `${s.id}@${s.rev}`).sort().join(",");
}
function renderSources() {
  const built = new Set(S.build && S.build.state === "done" ? (S.build.sources || []).map((s) => `${s.id}@${s.version}`) : []);
  const ul = $("#sources");
  ul.innerHTML = S.sources.map((s) => {
    const ex = s.extract || {};
    const inBuild = built.has(`${s.id}@${s.rev}`);
    let tag = "";
    if (s.kind === "figma") tag = `<span class="tag">토큰 연결 전</span>`;
    else if (ex.status === "failed") tag = `<span class="tag fail" title="${esc(ex.error)}">읽기 실패</span>`;
    else if (s.enabled && !inBuild) tag = `<span class="tag new">빌드 전</span>`;
    else if (!s.enabled && inBuild) tag = `<span class="tag new">아직 KB에 있음</span>`;
    else if (s.enabled && ex.counts) tag = `<span class="tag done">규칙 ${ex.counts.rules ?? 0}</span>`;
    const meta = [KIND[s.kind]?.[1], s.rev > 1 ? `${s.rev}판` : "", size(s.size), s.added_by].filter(Boolean).join(", ");
    return `<li class="${s.enabled ? "" : "off"} ${S.sel === "source:" + s.id ? "sel" : ""}" data-id="${esc(s.id)}">
      <span class="kind ${esc(s.kind)}" aria-hidden="true">${KIND[s.kind]?.[0] || "?"}</span>
      <div><div class="s-title" tabindex="0" role="button">${esc(s.title)}</div><div class="s-meta">${tag}${esc(meta)}</div></div>
      <label class="switch" title="${s.enabled ? "빌드에 넣음" : "빌드에서 뺌"}"><input type="checkbox" ${s.enabled ? "checked" : ""} ${s.kind === "figma" ? "disabled" : ""} aria-label="${esc(s.title)} 빌드에 넣기"><i></i></label>
    </li>`;
  }).join("");
  $("#sources-empty").hidden = S.sources.length > 0;
  const on = S.sources.filter((s) => s.enabled).length;
  $("#inputs-sub").textContent = S.sources.length ? `${S.sources.length}개 중 ${on}개 켜짐` : "";
  renderBuild();
}
$("#sources").addEventListener("change", async (e) => {
  const li = e.target.closest("li"); if (!li) return;
  try { await api("source_set", { source_id: li.dataset.id, enabled: e.target.checked }); } catch (err) { fail("입력을 바꾸지 못했습니다")(err); }
  await loadSources().catch(() => {});
});
$("#sources").addEventListener("click", (e) => { const t = e.target.closest(".s-title"); if (t) select("source:" + t.closest("li").dataset.id); });
$("#sources").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches(".s-title")) e.target.click(); });

for (const [btn, form] of [["#add-text", "#form-text"], ["#add-figma", "#form-figma"]]) {
  $(btn).onclick = () => { $$(".add-form").forEach((f) => (f.hidden = f.id !== form.slice(1) || !f.hidden)); const f = $(form); if (!f.hidden) f.elements[0].focus(); };
}
$$(".add-form [data-cancel]").forEach((b) => (b.onclick = () => (b.closest("form").hidden = true)));
$("#form-text").onsubmit = async (e) => {
  e.preventDefault(); const f = e.target;
  try { await api("source_add", { kind: "text", title: f.title.value, text: f.text.value, added_by: S.user }); f.reset(); f.hidden = true; toast("입력으로 넣었습니다. 다시 빌드하면 KB에 반영됩니다."); await loadSources(); }
  catch (err) { fail("넣지 못했습니다")(err); }
};
$("#form-figma").onsubmit = async (e) => {
  e.preventDefault(); const f = e.target;
  try { await api("source_add", { kind: "figma", title: f.title.value, link: f.link.value, added_by: S.user }); f.reset(); f.hidden = true; toast("링크를 적어 두었습니다."); await loadSources(); }
  catch (err) { fail("적어 두지 못했습니다")(err); }
};
const TYPES = { md: "text/markdown", txt: "text/plain", csv: "text/csv", html: "text/html", pdf: "application/pdf" };
async function upload(files) {
  for (const f of files) {
    if (f.size > 20 * 1024 * 1024) { toast(`${f.name}: 20MB까지 올릴 수 있습니다.`, true); continue; }
    const ext = f.name.split(".").pop().toLowerCase();
    const q = new URLSearchParams({ game: S.game, filename: f.name, title: f.name.replace(/\.[^.]+$/, "") });
    toast(`${f.name} 올리는 중`);
    try {
      const r = await fetch("/api/upload?" + q, { method: "POST", headers: { "Content-Type": f.type || TYPES[ext] || "application/octet-stream", "X-QA-Console": "1" }, body: f });
      const j = await r.json(); if (j.error) throw new Error(j.error);
      toast(`${f.name}을(를) 입력으로 넣었습니다.`);
    } catch (err) { fail(`${f.name}을(를) 올리지 못했습니다`)(err); }
  }
  await loadSources().catch(() => {});
}
$("#add-file").onclick = () => $("#file").click();
$("#file").onchange = (e) => { upload([...e.target.files]); e.target.value = ""; };
const drop = $("#drop");
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); upload([...e.dataTransfer.files]); });

/* ---------- 빌드 ---------- */
async function loadBuild() {
  try { S.build = (await api("build_report")).build; } catch { S.build = null; }
  renderSources();
  if (S.build && S.build.state === "running") watchBuild();
}
async function watchBuild() {
  if (S.buildWatch) return;
  S.buildWatch = true; renderBuild();
  try {
    for (let i = 0; i < 30; i++) {
      const b = (await api("build_report", { wait_seconds: 20 })).build;
      S.build = b;
      if (b.state !== "running") break;
    }
    const d = (S.build && S.build.diff) || {};
    S.fresh = new Set([...(d.added || []), ...(d.restored || [])].map((x) => x.node));
    S.openDiff = null;
    await Promise.all([loadSources(), loadOntology()]);
    if (S.build.state === "done") toast(`빌드 ${S.build.id}이(가) 끝났습니다.`); else toast(`빌드가 실패했습니다: ${S.build.error || ""}`, true);
  } catch (err) { fail("빌드 결과를 읽지 못했습니다")(err); }
  S.buildWatch = false; renderBuild();
}
$("#build").onclick = async () => {
  try { await api("kb_build_start", { started_by: S.user }); S.build = { state: "running" }; watchBuild(); }
  catch (err) { fail("빌드를 시작하지 못했습니다")(err); }
};
function renderBuild() {
  const b = S.build, btn = $("#build"), running = S.buildWatch || (b && b.state === "running");
  const dirty = !running && S.sources.length > 0 && buildSig() !== wantSig();
  btn.disabled = running; btn.textContent = running ? "빌드하는 중" : "KB 다시 빌드";
  btn.classList.toggle("attn", dirty);
  const dEl = $("#dirty");
  dEl.hidden = !dirty; dEl.textContent = dirty ? "입력이 바뀌었습니다. 다시 빌드해야 KB에 반영됩니다." : "";
  const el = $("#build-report");
  if (!b || !b.id) { el.innerHTML = running ? `<p class="b-head">입력을 읽고 있습니다. 새 입력 하나에 10~40초가 걸립니다.</p>` : ""; renderFlow(); return; }
  if (b.state === "running") { el.innerHTML = `<p class="b-head"><b>${esc(b.id)}</b> 입력을 읽고 있습니다. 새 입력 하나에 10~40초가 걸립니다.</p>`; renderFlow(); return; }
  if (b.state === "failed") { el.innerHTML = `<p class="b-head"><b>${esc(b.id)}</b> 실패</p><p class="b-fail">${esc(b.error)}</p>`; renderFlow(); return; }
  const dc = b.diff_counts || {}, keys = Object.keys(DIFF_KO).filter((k) => dc[k]);
  const tok = b.tokens && b.tokens.input_tokens ? `, 새로 읽은 입력 ${b.extracted_now}개` : "";
  el.innerHTML = `<p class="b-head"><b>${esc(b.id)}</b> ${hhmm(b.finished_at)}에 끝남, ${b.seconds}초, 입력 ${(b.sources || []).length}개${tok}</p>` +
    (keys.length ? `<div class="diff">${keys.map((k) => `<button type="button" class="${k}" data-k="${k}" aria-expanded="${S.openDiff === k}">${DIFF_KO[k]} <b>${dc[k]}</b></button>`).join("")}</div>`
      : `<p class="b-head">바뀐 것이 없습니다${b.unchanged ? ` (그대로 ${b.unchanged}개)` : ""}.</p>`) +
    (S.openDiff && b.diff[S.openDiff] ? `<ul class="diff-list">${b.diff[S.openDiff].map((x) => `<li data-node="${esc(x.node)}"><small>${esc(TYPE_KO[x.node.split(":")[0]] || "")}</small>${esc(x.title)}</li>`).join("")}</ul>` : "") +
    (b.sources_failed || []).map((f) => `<p class="b-fail">${esc(f.title)}: ${esc(f.error)}</p>`).join("");
  renderFlow();
}
const TYPE_KO = { feature: "기능", rule: "규칙", entity: "요소", term: "용어", screen: "화면", scenario: "테스트", source: "입력" };
$("#build-report").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-k]"), li = e.target.closest("li[data-node]");
  if (b) { S.openDiff = S.openDiff === b.dataset.k ? null : b.dataset.k; renderBuild(); }
  if (li) select(li.dataset.node);
});

/* ---------- 온톨로지 ---------- */
async function loadOntology() {
  S.onto = await api("ontology");
  const ids = new Set(S.onto.scenarios.map((s) => s.id));
  if (S.knownTests) for (const id of ids) if (!S.knownTests.has(id)) S.fresh.add("scenario:" + id);
  S.knownTests = ids;
  renderOntology(); renderTests(); renderFlow();
}
const live = (i) => i.status !== "excluded" && i.status !== "retired";
function coverage(r) {
  if (r.status === "excluded") return "off";
  const sc = r.scenarios || [];
  return sc.some((s) => s.status === "approved") ? "ok" : sc.length ? "warn" : "none";
}
function graph() {
  const o = S.onto, nodes = new Map(), edges = [];
  const add = (id, col, label, extra = {}) => nodes.set(id, { id, col, label, ...extra });
  const link = (a, b) => { if (nodes.has(a) && nodes.has(b)) edges.push([a, b]); };
  S.sources.forEach((s) => add("source:" + s.id, 0, s.title, { off: !s.enabled, kind: s.kind, item: s }));
  const srcIdx = (i) => Math.min(...(i.sources || []).map((x) => S.sources.findIndex((s) => s.id === x.id)).filter((n) => n >= 0), 999);
  // 테스트가 있는 규칙과 그 기능을 위로 올린다 (연결된 것끼리 가까이 보이게)
  const rank = (r) => ({ ok: 0, warn: 1, none: 2, off: 3 }[coverage(r)]);
  const fRank = new Map();
  o.rules.forEach((r) => fRank.set(r.feature, Math.min(fRank.get(r.feature) ?? 9, rank(r))));
  const feats = [...o.features].sort((a, b) => (live(b) - live(a)) || (fRank.get("feature:" + a.id) ?? 9) - (fRank.get("feature:" + b.id) ?? 9) || srcIdx(a) - srcIdx(b));
  feats.forEach((f) => add("feature:" + f.id, 1, f.name, { off: !live(f), item: f }));
  const fOrder = new Map(feats.map((f, i) => ["feature:" + f.id, i]));
  const rules = [...o.rules].sort((a, b) => (fOrder.get(a.feature) ?? 999) - (fOrder.get(b.feature) ?? 999) || rank(a) - rank(b));
  rules.forEach((r) => add("rule:" + r.id, 2, r.title, { off: !live(r), mark: coverage(r), item: r }));
  const rOrder = new Map(rules.map((r, i) => ["rule:" + r.id, i]));
  const first = (list) => Math.min(...(list || []).map((v) => rOrder.get(v) ?? 999), 999);
  const tests = [...o.scenarios].sort((a, b) => first(a.verifies) - first(b.verifies));
  const linkedT = tests.filter((t) => first(t.verifies) < 999), restT = tests.filter((t) => first(t.verifies) === 999);
  [...linkedT, ...restT.slice(0, 6)].forEach((t) => add("scenario:" + t.id, 3, t.title || t.id, { mark: t.status === "approved" ? "ok" : t.status === "needs_recheck" ? "none" : "warn", item: t }));
  const scrRule = new Map();
  rules.forEach((r, i) => (r.screens || []).forEach((s) => { if (!scrRule.has(s)) scrRule.set(s, i); }));
  const screens = [...o.screens].filter(live).sort((a, b) => (scrRule.get("screen:" + a.id) ?? 999) - (scrRule.get("screen:" + b.id) ?? 999));
  const linkedS = screens.filter((s) => scrRule.has("screen:" + s.id)), restS = screens.filter((s) => !scrRule.has("screen:" + s.id));
  [...linkedS, ...restS.slice(0, 8)].forEach((s) => add("screen:" + s.id, 4, s.name || s.id, { design: !!s.design, item: s }));
  const more = { 3: restT.length - Math.min(restT.length, 6), 4: restS.length - Math.min(restS.length, 8) };
  for (const f of feats) (f.sources || []).forEach((x) => link("source:" + x.id, "feature:" + f.id));
  for (const r of rules) {
    (r.sources || []).forEach((x) => link("source:" + x.id, "rule:" + r.id));
    link(r.feature, "rule:" + r.id);
    (r.screens || []).forEach((s) => link("rule:" + r.id, s));
  }
  for (const t of tests) {
    (t.verifies || []).forEach((v) => link(v, "scenario:" + t.id));
    (t.passes_through || []).forEach((s) => link("scenario:" + t.id, s));
  }
  return { nodes, edges, more };
}
function trace(g, start) {
  const lit = new Set([start]), startType = start.split(":")[0];
  const walk = (dir) => {
    const q = [start];
    while (q.length) {
      const cur = q.shift(), ct = cur.split(":")[0];
      for (const [a, b] of g.edges) {
        const [from, to] = dir > 0 ? [a, b] : [b, a];
        if (from !== cur || lit.has(to)) continue;
        // 입력에서 내려갈 때는 그 입력에서 직접 나온 것만 따라간다 (기능을 거쳐 다른 입력의 규칙으로 번지지 않게)
        if (dir > 0 && ct === "feature" && cur !== start) continue;
        if (dir > 0 && startType !== "scenario" && ct === "scenario") continue;
        if (dir < 0 && ct === "feature" && cur !== start) continue;   // 규칙에서 올라갈 때는 그 규칙의 출처만 켠다
        lit.add(to); q.push(to);
      }
    }
  };
  walk(1); walk(-1);
  return lit;
}
const W = [1, 1, 1.6, 1.15, 0.95], COLS = ["입력", "기능", "규칙", "테스트", "화면"], ROW = 30, NH = 24, GAP = 22, TOP = 38;
function fit(text, px) {
  let w = 0, out = "";
  for (const ch of String(text)) {
    w += ch.charCodeAt(0) > 0x2e80 ? 11.6 : /[A-Z0-9]/.test(ch) ? 7.4 : 6.2;
    if (w > px) return out.trimEnd() + "…";
    out += ch;
  }
  return out;
}
let G = null;
function renderMap() {
  const svg = $("#map"), wrap = $("#map-wrap");
  G = graph();
  const width = Math.max(wrap.clientWidth - 2, 560), unit = (width - 20 - GAP * 4) / W.reduce((a, b) => a + b, 0);
  const xs = [], ws = W.map((w) => w * unit);
  ws.reduce((x, w, i) => { xs[i] = x; return x + w + GAP; }, 10);
  const count = [0, 0, 0, 0, 0], pos = new Map();
  for (const n of G.nodes.values()) pos.set(n.id, { x: xs[n.col], y: TOP + count[n.col]++ * ROW, w: ws[n.col] });
  const height = TOP + Math.max(...count, 3) * ROW + 28;
  const KC = { file: "var(--k-file)", text: "var(--k-text)", image: "var(--k-image)", figma: "var(--k-figma)" };
  let h = "";
  COLS.forEach((c, i) => { h += `<text class="col-h" x="${xs[i]}" y="20">${c}</text><text class="col-n" x="${xs[i] + c.length * 12 + 6}" y="20">${count[i]}${G.more[i] ? `+${G.more[i]}` : ""}</text>`; });
  for (const [a, b] of G.edges) {
    const p = pos.get(a), q = pos.get(b), far = G.nodes.get(b).col - G.nodes.get(a).col > 1;
    const x1 = p.x + p.w, y1 = p.y + NH / 2, x2 = q.x, y2 = q.y + NH / 2, mx = (x1 + x2) / 2;
    h += `<path class="edge${far ? " far" : ""}" data-a="${esc(a)}" data-b="${esc(b)}" d="M${x1} ${y1}C${mx} ${y1} ${mx} ${y2} ${x2} ${y2}"/>`;
  }
  for (const n of G.nodes.values()) {
    const p = pos.get(n.id), pad = n.mark || n.col === 0 ? 20 : 8;
    const cls = ["node", n.off && "off", n.design && "design", S.fresh.has(n.id) && "fresh", S.sel === n.id && "sel"].filter(Boolean).join(" ");
    h += `<g class="${cls}" data-id="${esc(n.id)}" tabindex="0" role="button" aria-label="${esc(COLS[n.col] + " " + n.label)}"><title>${esc(n.label)}</title>
      <rect x="${p.x}" y="${p.y}" width="${p.w}" height="${NH}"/>` +
      (n.col === 0 ? `<rect class="kbar" x="${p.x + 6}" y="${p.y + 6}" width="6" height="${NH - 12}" style="fill:${n.off ? "#b4bcc8" : KC[n.kind]};stroke:none"/>` : "") +
      (n.mark ? `<circle class="mark ${n.mark}" cx="${p.x + 11}" cy="${p.y + NH / 2}" r="${n.mark === "none" ? 3.2 : 4.2}"/>` : "") +
      `<text x="${p.x + pad}" y="${p.y + 16}">${esc(fit(n.label, p.w - pad - 6))}</text></g>`;
  }
  for (const i of [3, 4]) if (G.more[i]) h += `<text class="col-n" x="${xs[i]}" y="${TOP + count[i] * ROW + 12}">외 ${G.more[i]}개</text>`;
  if (!G.nodes.size) h += `<text class="col-n" x="12" y="60">아직 아무것도 없습니다. 입력을 넣고 KB를 빌드하면 여기에 연결이 그려집니다.</text>`;
  svg.setAttribute("width", width); svg.setAttribute("height", height); svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.innerHTML = h;
  light(S.sel);
}
function light(id) {
  const svg = $("#map");
  if (!G || !id || !G.nodes.has(id)) { svg.classList.remove("tracing"); return; }
  const lit = trace(G, id);
  svg.classList.add("tracing");
  $$(".node", svg).forEach((n) => n.classList.toggle("lit", lit.has(n.dataset.id)));
  $$(".edge", svg).forEach((e) => e.classList.toggle("lit", lit.has(e.dataset.a) && lit.has(e.dataset.b)));
}
$("#map").addEventListener("mouseover", (e) => { const n = e.target.closest(".node"); if (n) light(n.dataset.id); });
$("#map").addEventListener("mouseout", (e) => { if (e.target.closest(".node")) light(S.sel); });
$("#map").addEventListener("click", (e) => { const n = e.target.closest(".node"); select(n ? n.dataset.id : null); });
$("#map").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches(".node")) select(e.target.dataset.id); });
new ResizeObserver(() => { if (S.onto && S.tab === "onto" && S.view === "map") renderMap(); }).observe($("#map-wrap"));

function renderOntology() {
  if (!S.onto) return;
  const o = S.onto, liveRules = o.rules.filter(live), noTest = liveRules.filter((r) => coverage(r) === "none").length;
  $("#counts").innerHTML = [["기능", o.features.filter(live).length], ["규칙", liveRules.length], ["테스트 없는 규칙", noTest], ["게임 요소", o.entities.filter(live).length],
    ["용어", o.terms.filter(live).length], ["화면", o.screens.filter(live).length]].map(([k, v]) => `<span>${k}<b>${v}</b></span>`).join("");
  $("#n-onto").textContent = liveRules.length || "";
  $("#map-wrap").hidden = S.view !== "map"; $("#onto-list").hidden = S.view !== "list";
  $$(".seg button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.view === S.view));
  if (S.view === "map") renderMap(); else renderList();
  renderDetail();
}
function renderList() {
  const o = S.onto, by = new Map();
  o.rules.forEach((r) => { if (!by.has(r.feature)) by.set(r.feature, []); by.get(r.feature).push(r); });
  let h = "";
  for (const f of o.features) {
    const rs = by.get("feature:" + f.id) || [];
    h += `<h3>${esc(f.name)}<small>${live(f) ? `규칙 ${rs.filter(live).length}` : "제외"}</small></h3>` + rs.map((r) => {
      const c = coverage(r);
      return `<div class="rule ${c === "off" ? "off" : ""}" data-node="rule:${esc(r.id)}"><i class="dot ${c}"></i><div><b>${esc(r.title)}</b><p>${esc(r.condition ? r.condition + " → " : "")}${esc(r.expected)}</p></div></div>`;
    }).join("");
  }
  const ents = o.entities.filter(live), terms = o.terms.filter(live);
  if (ents.length) h += `<h3>게임 요소<small>${ents.length}</small></h3><dl class="terms">${ents.map((e) => `<dt>${esc(e.name)}</dt><dd>${esc([e.kind, e.description].filter(Boolean).join(", "))}</dd>`).join("")}</dl>`;
  if (terms.length) h += `<h3>용어<small>${terms.length}</small></h3><dl class="terms">${terms.map((t) => `<dt>${esc(t.name)}</dt><dd>${esc([(t.aliases || []).join(", "), t.description].filter(Boolean).join(" · "))}</dd>`).join("")}</dl>`;
  const scr = o.screens.filter(live);
  if (scr.length) h += `<h3>화면<small>${scr.length}</small></h3><div>${scr.map((s) => `<button type="button" class="chip" data-node="screen:${esc(s.id)}">${esc(s.name || s.id)}${s.design ? " (기획)" : ""}</button>`).join("")}</div>`;
  $("#onto-list").innerHTML = h || `<p class="empty">아직 아무것도 없습니다. 입력을 넣고 KB를 빌드하세요.</p>`;
}
$("#onto-list").addEventListener("click", (e) => { const n = e.target.closest("[data-node]"); if (n) select(n.dataset.node); });
$$(".seg button").forEach((b) => (b.onclick = () => { S.view = b.dataset.view; renderOntology(); }));

function find(id) {
  if (!id) return null;
  const [type, key] = [id.slice(0, id.indexOf(":")), id.slice(id.indexOf(":") + 1)];
  if (type === "source") return S.sources.find((s) => s.id === key);
  const list = { feature: "features", rule: "rules", entity: "entities", term: "terms", screen: "screens", scenario: "scenarios" }[type];
  return list && S.onto ? S.onto[list].find((x) => x.id === key) : null;
}
const chip = (node, label) => `<button type="button" class="chip" data-node="${esc(node)}">${esc(label)}</button>`;
const srcChips = (i) => (i.sources || []).map((s) => chip("source:" + s.id, (s.title || s.id) + (s.at ? ` (${s.at})` : ""))).join("") || "사람이나 실행이 만든 항목";
function renderDetail() {
  const el = $("#detail"), id = S.sel, i = find(id);
  if (!i || id.startsWith("scenario:")) { el.hidden = true; return; }
  const type = id.split(":")[0];
  let h = `<button type="button" class="x" aria-label="닫기">×</button>`;
  if (type === "rule") {
    const f = find(i.feature), c = coverage(i);
    h += `<p class="d-kind">규칙 ${esc(i.id)} <span class="badge ${i.status}">${STATUS_KO[i.status] || i.status}</span></p><h3>${esc(i.title)}</h3><dl>
      ${i.condition ? `<dt>조건</dt><dd>${esc(i.condition)}</dd>` : ""}<dt>기대 결과</dt><dd>${esc(i.expected)}</dd>
      <dt>기능</dt><dd>${f ? chip(i.feature, f.name) : esc(i.feature_name || "")}</dd>
      <dt>화면</dt><dd>${(i.screens || []).map((s) => chip(s, (find(s) || {}).name || s)).join("") || esc((i.screen_names || []).join(", ") || "연결된 화면 없음")}</dd>
      <dt>출처 입력</dt><dd>${srcChips(i)}</dd>
      <dt>테스트</dt><dd>${(i.scenarios || []).map((s) => chip("scenario:" + s.id, `${s.id} ${STATUS_KO[s.status] || ""}`)).join("") || (c === "off" ? "빌드에서 제외됨" : "아직 없음")}</dd></dl>
      <div class="d-actions"><button type="button" class="btn small" data-say="규칙 rule:${esc(i.id)}(${esc(i.title)})을 설명해 줘.">대화에서 묻기</button>
      <button type="button" class="btn small primary" data-say="규칙 rule:${esc(i.id)}(${esc(i.title)})을 검증하는 테스트를 게임에서 확인하면서 만들자.">이 규칙으로 테스트 만들기</button></div>`;
  } else if (type === "feature") {
    const rs = S.onto.rules.filter((r) => r.feature === id);
    h += `<p class="d-kind">기능 ${esc(i.id)} <span class="badge ${i.status}">${STATUS_KO[i.status] || i.status}</span></p><h3>${esc(i.name)}</h3><dl>
      ${i.description ? `<dt>설명</dt><dd>${esc(i.description)}</dd>` : ""}<dt>출처 입력</dt><dd>${srcChips(i)}</dd>
      <dt>규칙</dt><dd>${rs.map((r) => chip("rule:" + r.id, r.title)).join("") || "없음"}</dd></dl>
      <div class="d-actions"><button type="button" class="btn small" data-say="${esc(i.name)} 기능의 규칙 중에 테스트가 없는 것을 알려 줘.">대화에서 묻기</button></div>`;
  } else if (type === "source") {
    const mine = (x) => (x.sources || []).some((s) => s.id === i.id);
    const nf = S.onto ? S.onto.features.filter(mine).length : 0, nr = S.onto ? S.onto.rules.filter(mine).length : 0, ex = i.extract || {};
    h += `<p class="d-kind">입력 ${esc(i.id)}, ${KIND[i.kind]?.[1] || ""}${i.rev > 1 ? `, ${i.rev}판` : ""}</p><h3>${esc(i.title)}</h3><dl>
      <dt>넣은 사람</dt><dd>${esc(i.added_by || "")} ${hhmm(i.added_at)}</dd>
      ${i.link ? `<dt>링크</dt><dd>${esc(i.link)}</dd>` : ""}${i.preview ? `<dt>내용</dt><dd>${esc(i.preview)}${i.size > 200 ? "…" : ""}</dd>` : ""}
      <dt>빌드</dt><dd>${i.kind === "figma" ? "읽기 전용 토큰을 연결하기 전에는 빌드에 들어가지 않습니다." : i.enabled ? "켜짐" : "꺼짐 (원본은 그대로 있습니다)"}</dd>
      <dt>여기서 나온 것</dt><dd>${ex.status === "failed" ? `<span class="b-fail">${esc(ex.error)}</span>` : `기능 ${nf}, 규칙 ${nr}`}</dd></dl>`;
  } else {
    const kindKo = type === "screen" ? (i.design ? "화면 (기획에만 있음)" : "화면 (실행에서 본 것)") : TYPE_KO[type];
    h += `<p class="d-kind">${esc(kindKo)} ${esc(i.id)}</p><h3>${esc(i.name || i.id)}</h3><dl>
      ${i.description ? `<dt>설명</dt><dd>${esc(i.description)}</dd>` : ""}
      ${(i.elements || []).length ? `<dt>보이는 것</dt><dd>${esc(i.elements.map((e) => (typeof e === "string" ? e : e.name || JSON.stringify(e))).join(", "))}</dd>` : ""}
      ${i.sources ? `<dt>출처 입력</dt><dd>${srcChips(i)}</dd>` : ""}</dl>`;
  }
  el.innerHTML = h; el.hidden = false;
}
$("#detail").addEventListener("click", (e) => {
  if (e.target.closest(".x")) return select(null);
  const n = e.target.closest("[data-node]"), say = e.target.closest("[data-say]");
  if (n) select(n.dataset.node);
  if (say) { const m = $("#msg"); m.value = say.dataset.say; m.focus(); grow(); }
});
async function select(id) {
  if (id && !find(id)) { await Promise.all([loadSources(), loadOntology()]).catch(() => {}); if (!find(id)) return toast(`${id}을(를) 찾지 못했습니다.`, true); }
  S.sel = id;
  const type = id ? id.split(":")[0] : null;
  if (type === "scenario") { setTab("tests"); const d = $(`.tc[data-id="${CSS.escape(id.slice(9))}"]`); if (d) { d.open = true; d.scrollIntoView({ block: "nearest" }); } light(id); return; }
  if (id) { setTab("onto"); if ((type === "entity" || type === "term") && S.view === "map") S.view = "list"; }
  renderOntology();
  $$("#sources li").forEach((li) => li.classList.toggle("sel", "source:" + li.dataset.id === id));
  if (id && S.view === "map") { const n = $(`#map .node[data-id="${CSS.escape(id)}"]`); if (n) n.scrollIntoView({ block: "nearest", inline: "nearest" }); }
}

/* ---------- 테스트 ---------- */
function renderTests() {
  const el = $("#tab-tests"), list = S.onto ? S.onto.scenarios : [], open = new Set($$(".tc[open]", el).map((d) => d.dataset.id));
  const drafts = list.filter((s) => s.status === "draft").length;
  $("#n-tests").textContent = list.length || "";
  el.innerHTML = `<p class="tests-note">대화에서 저장한 테스트는 초안으로 들어옵니다. 승인은 사람이 여기서 합니다. 초안 ${drafts}개, 전체 ${list.length}개.</p>` + list.map((s) => {
    const steps = s.steps || [];
    return `<details class="tc ${S.fresh.has("scenario:" + s.id) ? "fresh" : ""}" data-id="${esc(s.id)}" ${open.has(s.id) ? "open" : ""}>
      <summary><span class="tc-id">${esc(s.id)}</span><span class="tc-title">${esc(s.title || "")}</span><span class="badge ${s.status}">${STATUS_KO[s.status] || s.status}</span></summary>
      <div class="tc-body">
        <p class="tc-meta">${[s.origin === "chat" ? "대화에서 만듦" : s.author === "agent" ? "에이전트가 만듦" : s.author === "human" ? "사람이 만듦" : "", s.area, `스텝 ${steps.length}개`, hhmm(s.updated_at)].filter(Boolean).join(", ")}</p>
        ${s.recheck_reason ? `<p class="b-fail">${esc(s.recheck_reason)}</p>` : ""}
        ${s.precondition ? `<p class="tc-meta">사전 조건: ${esc(s.precondition)}</p>` : ""}
        <ol class="steps">${steps.map((st) => `<li><div><div>${esc(st.action)}</div><div class="exp">${esc(st.expected)}</div>${st.evidence ? `<div class="ev">근거 ${esc(typeof st.evidence === "string" ? st.evidence : JSON.stringify(st.evidence))}</div>` : ""}</div>${st.basis ? `<span class="badge ${esc(st.basis)}">${BASIS_KO[st.basis] || esc(st.basis)}</span>` : ""}</li>`).join("")}</ol>
        ${(s.verifies || []).length ? `<p class="tc-meta" style="margin-top:8px">검증하는 것: ${s.verifies.map((v) => chip(v, (find(v) || {}).title || (find(v) || {}).name || v)).join("")}</p>` : ""}
        ${s.status === "draft" ? `<div class="tc-actions"><button type="button" class="btn small primary" data-review="approve">승인</button><button type="button" class="btn small danger" data-review="reject">반려</button></div>` : ""}
      </div></details>`;
  }).join("") || `<p class="empty">아직 테스트가 없습니다. 대화에서 게임에 지시해 본 뒤 "테스트로 저장하자"고 말하면 초안이 여기에 생깁니다.</p>`;
}
$("#tab-tests").addEventListener("click", async (e) => {
  const n = e.target.closest("[data-node]"), rv = e.target.closest("[data-review]");
  if (n) return select(n.dataset.node);
  if (!rv) return;
  const id = rv.closest(".tc").dataset.id, approve = rv.dataset.review === "approve";
  if (!(await ask(`${id}을(를) ${approve ? "승인" : "반려"}할까요?`, approve ? "승인하면 정식 테스트가 되어 실행 대상에 들어갑니다." : "반려하면 폐기 상태가 됩니다. 기록은 남습니다.", approve ? "승인" : "반려"))) return;
  try { await api("review", { type: "scenario", id, decision: rv.dataset.review, reason: "QA 대화 콘솔에서 검토" }); toast(approve ? "승인했습니다." : "반려했습니다."); await loadOntology(); }
  catch (err) { fail("검토를 저장하지 못했습니다")(err); }
});

/* ---------- 게임 ---------- */
const PLAY_KO = { off: "꺼짐", starting: "켜는 중", live: "켜짐", stopping: "끄는 중", done: "꺼짐", failed: "실패" };
async function loadPlay() {
  try { S.play = await api("play_status"); } catch { return; }
  if (S.play.state === "done") S.play.state = "off";
  renderPlay();
  clearTimeout(loadPlay.t);
  if (["starting", "live", "stopping"].includes(S.play.state)) loadPlay.t = setTimeout(loadPlay, 8000);
}
async function shot(key) {
  if (!key) return null;
  if (!S.shotUrl[key]) Object.assign(S.shotUrl, (await api("shot_urls", { keys: [key] })).urls || {});
  return S.shotUrl[key];
}
/* 실시간 화면: 노드가 0.3초쯤마다 S3에 올리는 화면을 받아 온다. 화면이 그대로면 서버가 304를 준다. */
const F = { on: false, etag: null, url: null, age: 0, fail: 0, timer: null, busy: false, got: [] };   // got: 최근 5초에 새로 받은 프레임의 시각
const liveOn = () => S.play.state === "live" && !!S.play.feed && !!S.play.session_id;
async function grabFrame(fresh = false) {
  const r = await fetch(`/api/frame?game=${encodeURIComponent(S.game)}&sid=${encodeURIComponent(S.play.session_id)}`,
    { headers: { "X-QA-Console": "1", ...(F.etag && !fresh ? { "If-None-Match": F.etag } : {}) }, cache: "no-store" });
  if (r.status !== 200 && r.status !== 304) throw new Error("화면 " + r.status);
  F.age = +r.headers.get("X-Frame-Age") || 0;
  if (r.status === 304) return null;
  F.etag = r.headers.get("ETag");
  return r.blob();
}
function showFrame(blob) {
  const img = $("#screen-img"), old = F.url;
  F.url = URL.createObjectURL(blob); img.src = F.url; img.hidden = false; img.dataset.key = "live";
  if (old) setTimeout(() => URL.revokeObjectURL(old), 1500);
}
function renderLive() {
  const stale = F.age > 12 || F.fail > 3;   // 노드는 화면이 그대로여도 5초마다 올린다
  $("#screen").className = "screen " + (stale ? "stale" : "live");
  $("#screen-cap").textContent = stale ? `화면이 멈췄습니다 (${Math.round(F.age)}초 전)` : S.playing ? "실시간, 에이전트가 조작하는 중" : "실시간";
}
async function frameTick() {
  clearTimeout(F.timer);
  if (!liveOn()) { F.on = false; F.etag = null; return; }
  F.on = true;
  const visible = S.tab === "game" && !document.hidden;
  if (visible && !F.busy) {
    F.busy = true;
    try { const b = await grabFrame(); if (b) { showFrame(b); F.got.push(Date.now()); F.got = F.got.filter((t) => t > Date.now() - 5000); } F.fail = 0; } catch { F.fail++; }
    F.busy = false;
    if (liveOn()) renderLive();
  }
  F.timer = setTimeout(frameTick, visible ? 250 : 2000);
}
document.addEventListener("visibilitychange", () => { if (F.on) frameTick(); });
/* 대화에 붙일 지금 화면 (노드가 올린 가장 최근 프레임 그대로, 1280px JPEG) */
async function screenImage() {
  const b = await grabFrame(true);
  const data = await new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.onerror = rej; fr.readAsDataURL(b); });
  return { media_type: "image/jpeg", data: data.slice(data.indexOf(",") + 1) };
}
async function renderPlay() {
  const p = S.play, st = p.state || "off";
  const pill = $("#game-state"); pill.textContent = PLAY_KO[st] || st; pill.className = "pill " + st;
  const mins = p.started_at && st !== "off" ? Math.max(0, Math.round((Date.now() - new Date(p.started_at)) / 60000)) : 0;
  $("#game-sub").textContent = st === "off" ? "" : `${mins}분째, 노드 요금 약 $${((mins / 60) * NODE_HOURLY).toFixed(2)}`;
  $("#n-game").textContent = st === "live" ? "켜짐" : st === "starting" ? "켜는 중" : "";
  $("#game-start").hidden = st !== "off"; $("#game-stop").hidden = !["starting", "live"].includes(st);
  $("#screen-empty").textContent = { off: `게임이 꺼져 있습니다. 올리면 Windows QA 노드가 켜지고 ${S.game}이(가) 실행됩니다. 켜져 있는 동안 시간당 약 $${NODE_HOURLY.toFixed(2)}이 듭니다.`,
    starting: "노드를 켜고 게임을 실행하는 중입니다. 보통 3~5분 걸립니다.", stopping: "게임을 끄고 결과를 정리하는 중입니다. 끝나면 노드가 중지됩니다." }[st] || "";
  const img = $("#screen-img");
  $("#with-screen").hidden = $("#screen-actions").hidden = !liveOn();
  if (!liveOn()) $("#dcv-note").hidden = true;
  if (liveOn()) { if (!F.on) frameTick(); }
  else {
    $("#screen").className = "screen";
    const url = st === "off" ? null : await shot(p.last_shot).catch(() => null);
    if (url) { if (img.dataset.key !== p.last_shot) { img.src = url; img.dataset.key = p.last_shot; } img.hidden = false; $("#screen-cap").textContent = "가장 최근 화면"; }
    else { img.hidden = true; $("#screen-cap").textContent = ""; }
  }
  $("#plays").innerHTML = (p.plays || []).slice().reverse().map((x) => `<li><time>${hhmm(x.at)}</time><span>${esc(x.instruction)}</span></li>`).join("") ||
    `<li class="none">${st === "live" ? "대화에서 지시해 보세요. 예: \"메인 메뉴에서 Story Mode를 눌러 봐.\"" : "게임이 켜지면 대화에서 지시한 내용이 여기에 쌓입니다."}</li>`;
  renderFlow();
}
$("#game-start").onclick = async () => {
  if (!(await ask("Windows QA 노드를 켜고 게임을 올릴까요?", `켜져 있는 동안 시간당 약 $${NODE_HOURLY.toFixed(2)}이 듭니다. 지시가 20분 동안 없으면 스스로 꺼집니다.`, "게임 올리기"))) return;
  try { await api("start_play", { started_by: S.user }); toast("게임을 올리는 중입니다."); loadPlay(); } catch (err) { fail("게임을 올리지 못했습니다")(err); }
};
$("#game-stop").onclick = async () => {
  if (!(await ask("게임을 끄고 노드를 중지할까요?", "지금까지 보낸 지시의 결과는 남습니다.", "끄기"))) return;
  try { await api("stop_play"); toast("게임을 끄는 중입니다."); loadPlay(); } catch (err) { fail("끄지 못했습니다")(err); }
};

/* ---------- 탭과 진행 단계 ---------- */
function setTab(t) {
  S.tab = t;
  $$(".tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === t));
  for (const k of ["onto", "tests", "game"]) $("#tab-" + k).hidden = k !== t;
  if (t === "onto" && S.onto) renderOntology();
  if (t === "game") { loadPlay(); if (F.on) frameTick(); }
}
$$(".tabs button").forEach((b) => (b.onclick = () => setTab(b.dataset.tab)));
function renderFlow() {
  const set = (step, text, cls) => { $("#flow-" + step).textContent = text; $(`#flow [data-step="${step}"]`).className = cls || ""; };
  const on = S.sources.filter((s) => s.enabled).length;
  set("input", `${on}개 켜짐`, on ? "done" : "");
  const b = S.build, running = S.buildWatch || (b && b.state === "running"), dirty = S.sources.length && buildSig() !== wantSig();
  set("build", running ? "빌드하는 중" : dirty ? "다시 빌드 필요" : b && b.id ? `${b.id} 반영됨` : "없음", running ? "now" : dirty ? "alert" : b && b.id ? "done" : "");
  const asked = S.events.filter((e) => e.kind === "user").length;
  set("chat", S.state === "running" ? "답하는 중" : S.state === "waiting" ? "확인 기다림" : asked ? `${asked}번 말함` : "시작 전", S.state === "running" ? "now" : S.state === "waiting" ? "alert" : asked ? "done" : "");
  const ps = S.play.state || "off";
  set("play", PLAY_KO[ps] || ps, ps === "live" ? "now" : ["starting", "stopping"].includes(ps) ? "alert" : "");
  const sc = S.onto ? S.onto.scenarios : [], d = sc.filter((s) => s.status === "draft").length, a = sc.filter((s) => s.status === "approved").length;
  set("test", `초안 ${d}, 승인 ${a}`, sc.length ? "done" : "");
  const cost = Object.entries(PRICE).reduce((t, [k, p]) => t + ((S.usage[k] || 0) * p) / 1e6, 0);
  $("#cost").textContent = cost ? `이 대화 $${cost.toFixed(2)}` : "";
}

/* ---------- 대화 ---------- */
const REF = /\b((?:rule|feature|screen|scenario|entity|term|source):[A-Za-z0-9_\-]+)|\b(SC-[0-9a-f]{6}|TC-\d+|src-[0-9a-f]{6}|[rfetd]-[0-9a-f]{6})\b/g;
const BARE = { SC: "scenario", TC: "scenario", src: "source", r: "rule", f: "feature", e: "entity", t: "term", d: "screen" };
function inline(t) {
  return esc(t.replace(/`((?:[a-z]+:)?[A-Za-z]+-[0-9A-Za-z\-]+)`/g, "$1"))
    .replace(REF, (m, full, bare) => `<button type="button" class="ref" data-node="${full || BARE[bare.split("-")[0]] + ":" + bare}">${m}</button>`)
    .replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
}
function md(src) {
  const L = String(src || "").split("\n"); let h = "", i = 0;
  const isBlock = (l) => /^\s*$/.test(l) || /^#{1,4}\s/.test(l) || /^\s*\|.*\|\s*$/.test(l) || /^\s*[-*•]\s+/.test(l) || /^\s*\d+[.)]\s+/.test(l);
  while (i < L.length) {
    const l = L[i];
    if (/^\s*$/.test(l)) { i++; continue; }
    if (/^#{1,4}\s/.test(l)) { h += `<h4>${inline(l.replace(/^#+\s/, ""))}</h4>`; i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(l)) {
      const rows = [];
      while (i < L.length && /^\s*\|.*\|\s*$/.test(L[i])) { if (!/^\s*\|[\s:|-]+\|\s*$/.test(L[i])) rows.push(L[i].trim().slice(1, -1).split("|").map((c) => c.trim())); i++; }
      h += `<table>${rows.map((r, n) => `<tr>${r.map((c) => (n ? `<td>${inline(c)}</td>` : `<th>${inline(c)}</th>`)).join("")}</tr>`).join("")}</table>`; continue;
    }
    const ul = /^\s*[-*•]\s+/, ol = /^\s*\d+[.)]\s+/;
    if (ul.test(l) || ol.test(l)) {
      const re = ul.test(l) ? ul : ol, tag = re === ul ? "ul" : "ol", from = re === ol ? ` start="${parseInt(l, 10) || 1}"` : ""; let items = "";
      while (i < L.length && re.test(L[i])) { items += `<li>${inline(L[i].replace(re, ""))}</li>`; i++; }
      h += `<${tag}${from}>${items}</${tag}>`; continue;
    }
    const p = [];
    while (i < L.length && !isBlock(L[i])) p.push(inline(L[i++]));
    h += `<p>${p.join("<br>")}</p>`;
  }
  return h;
}
function argLine(name, input = {}) {
  const i = input || {};
  const pick = i.query || i.instruction || i.title || i.source_id || i.run_id || i.id || i.op || i.type || "";
  if (name === "graph_query") return [i.op, i.node || i.from || ""].filter(Boolean).join(" ");
  if (name === "register_draft") return (i.item && (i.item.title || i.item.id)) || i.type || "";
  return String(pick);
}
const pretty = (t) => { try { return JSON.stringify(JSON.parse(t), null, 1); } catch { return t; } };
function renderEvent(e) {
  const log = $("#log");
  if (e.kind === "user") {
    log.insertAdjacentHTML("beforeend", `<div class="msg user">${e.images ? `<small>이미지 ${e.images}장</small>` : ""}${esc(e.text)}</div>`);
  } else if (e.kind === "agent") {
    if (e.text && e.text.trim()) log.insertAdjacentHTML("beforeend", `<div class="msg agent">${md(e.text)}</div>`);
  } else if (e.kind === "tool") {
    const d = document.createElement("div");   // 확인 카드는 접힌 상세 밖에 둔다
    d.className = "tool"; d.dataset.id = e.id; d.dataset.name = e.name;
    d.innerHTML = `<details><summary><i class="t-ico"></i><span class="t-name">${esc(e.label)}</span><span class="t-arg">${esc(argLine(e.name, e.input))}</span></summary>
      <div class="t-body"><div><div class="t-lab">보낸 값</div><pre>${esc(JSON.stringify(e.input || {}, null, 1))}</pre></div><div class="t-res"></div></div></details>`;
    d._input = e.input || {};
    log.append(d);
    if (e.name === "play") S.playing = e.id;
    if (S.follow && (e.name === "play" || e.name === "start_play") && S.tab !== "game") setTab("game");   // 지시하면 게임 화면을 앞으로
  } else if (e.kind === "result") {
    const d = $(`.tool[data-id="${CSS.escape(e.tool_use_id || "")}"]`);
    if (S.playing === e.tool_use_id) S.playing = null;
    if (d) {
      d.classList.remove("ask"); d.classList.add(e.is_error ? "err" : "done");
      $(".confirm", d)?.remove();
      $(".t-res", d).innerHTML = `<div class="t-lab">받은 값</div><pre>${esc(pretty(e.text))}</pre>`;
      if (/^(play|play_result)$/.test(d.dataset.name)) showShots(d, e.text);
      if (/^(register_draft|build_report|add_source|set_source|start_play|stop_play|play)$/.test(d.dataset.name)) refreshSoon();
    }
  } else if (e.kind === "confirm") {
    const d = $(`.tool[data-id="${CSS.escape(e.tool_use_id || "")}"]`);
    if (d) { $(".confirm", d)?.remove(); d.classList.remove("ask"); if (e.result === "deny") { d.classList.add("denied"); $(".t-arg", d).textContent = "취소함"; } }
  } else if (e.kind === "notice" || e.kind === "error") {
    log.insertAdjacentHTML("beforeend", `<div class="msg ${e.kind}">${esc(e.kind === "error" ? "오류: " + e.text : e.text)}</div>`);
  }
}
async function showShots(toolEl, text) {
  const keys = [...new Set(String(text).match(/runs\/[\w\-./]+?\.png/g) || [])].slice(-2);
  if (!keys.length) return;
  try {
    const urls = (await api("shot_urls", { keys })).urls || {};
    Object.assign(S.shotUrl, urls);
    const box = document.createElement("div"); box.className = "shots";
    box.innerHTML = keys.filter((k) => urls[k]).map((k) => `<img src="${esc(urls[k])}" alt="지시 뒤의 게임 화면" loading="lazy">`).join("");
    toolEl.after(box); scrollLog();
  } catch { /* 그림은 없어도 된다 */ }
}
$("#log").addEventListener("click", (e) => {
  const r = e.target.closest(".ref"), img = e.target.closest(".shots img"), c = e.target.closest("[data-confirm]");
  if (r) select(r.dataset.node);
  if (img) { const d = document.createElement("dialog"); d.className = "zoom"; d.innerHTML = `<img src="${esc(img.src)}" alt="게임 화면">`; d.onclick = () => d.close(); d.onclose = () => d.remove(); document.body.append(d); d.showModal(); }
  if (c) confirmTool(c.closest(".tool").dataset.id, c.dataset.confirm === "yes");
});
function renderPending() {
  for (const id of S.pending) {
    const d = $(`.tool[data-id="${CSS.escape(id)}"]`);
    if (!d || $(".confirm", d) || d.classList.contains("done")) continue;
    const [q, body] = (ASK[d.dataset.name] || (() => [`${$(".t-name", d).textContent}을(를) 실행할까요?`, ""]))(d._input || {});
    d.classList.add("ask");
    d.insertAdjacentHTML("beforeend", `<div class="confirm"><p>${esc(q)}</p>${body ? `<blockquote>${esc(body)}</blockquote>` : ""}
      <div class="form-actions"><button type="button" class="btn primary small" data-confirm="yes">실행</button><button type="button" class="btn small" data-confirm="no">취소</button></div></div>`);
  }
}
async function confirmTool(id, allow) {
  const d = $(`.tool[data-id="${CSS.escape(id)}"]`);
  $$(".confirm button", d).forEach((b) => (b.disabled = true));
  S.follow = true;
  try { await api("chat_confirm", { session_id: S.session, tool_use_id: id, allow }); S.pending = S.pending.filter((x) => x !== id); S.state = "running"; setStatus(); poll(); }
  catch (err) { fail("확인을 보내지 못했습니다")(err); $$(".confirm button", d).forEach((b) => (b.disabled = false)); }
}
function scrollLog() { const l = $("#log"); l.scrollTop = l.scrollHeight; }
function setStatus() {
  const run = S.state === "running" || S.sending;
  $("#status").textContent = S.sending ? "보내는 중" : S.state === "running" ? "답하는 중" : S.state === "waiting" ? "위의 확인을 기다리고 있습니다" : "";
  $("#stop").hidden = S.state !== "running"; $("#send").disabled = run || S.state === "waiting";
  $("#starters").hidden = S.events.length > 0 || S.sending;
  $("#chat-sub").textContent = S.session ? "" : "지식을 묻고, 게임에 지시하고, 테스트로 저장합니다";
  renderFlow();
}
async function poll() {
  if (S.polling || !S.session) return;
  S.polling = true;
  try {
    for (;;) {
      const r = await api("chat_events", { session_id: S.session, since: S.events.length });
      const atBottom = (() => { const l = $("#log"); return l.scrollHeight - l.scrollTop - l.clientHeight < 80; })();
      r.events.forEach((e) => { S.events.push(e); renderEvent(e); });
      S.usage = r.usage || {}; S.pending = r.pending || [];
      const last = S.events[S.events.length - 1];
      // 방금 보낸 말이나 확인이 마지막이면 에이전트가 아직 시작하지 않은 것이다
      const settled = r.state === "idle" && !(last && (last.kind === "user" || last.kind === "confirm"));
      const was = S.state;
      S.state = r.state === "waiting" ? "waiting" : settled ? "idle" : "running";
      renderPending();
      if ((r.events.length && atBottom) || S.pending.length) scrollLog();
      setStatus();
      if (S.state !== "running") { if (was === "running" || r.events.length) refreshSoon(); break; }
      await new Promise((res) => setTimeout(res, 1500));
    }
  } catch (err) { fail("대화를 읽지 못했습니다")(err); S.state = "idle"; setStatus(); }
  S.polling = false;
}
function refreshSoon() {
  clearTimeout(refreshSoon.t);
  refreshSoon.t = setTimeout(() => { loadSources().then(loadBuild).catch(() => {}); loadOntology().catch(() => {}); loadPlay(); }, 600);
}
async function send(text) {
  text = text.trim();
  if (!text || S.sending || S.state !== "idle") return;
  S.sending = true; setStatus();
  try {
    if (!S.session) {
      const r = await api("chat_start", { user: S.user });
      S.session = r.session_id; localStorage.setItem("qa-chat-" + S.game, S.session);
    }
    const images = S.attach.map((a) => ({ media_type: a.media_type, data: a.data }));
    if (liveOn() && $("#with-screen").getAttribute("aria-pressed") === "true") {
      try { images.unshift(await screenImage()); } catch { toast("게임 화면을 붙이지 못해 글만 보냅니다.", true); }
    }
    S.follow = true;
    await api("chat_send", { session_id: S.session, text, images });
    $("#msg").value = ""; S.attach = []; renderAttach(); grow();
    S.state = "running";
  } catch (err) { fail("보내지 못했습니다")(err); }
  S.sending = false; setStatus(); scrollLog(); poll();
}
$("#composer").onsubmit = (e) => { e.preventDefault(); send($("#msg").value); };
$("#msg").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($("#msg").value); } });
function grow() { const m = $("#msg"); m.style.height = "auto"; m.style.height = Math.min(m.scrollHeight, 160) + "px"; }
$("#msg").addEventListener("input", grow);
$("#stop").onclick = () => api("chat_interrupt", { session_id: S.session }).catch(fail("멈추지 못했습니다"));
$("#new-chat").onclick = () => { localStorage.removeItem("qa-chat-" + S.game); resetChat(); };
$("#starters").innerHTML = STARTERS.map((s) => `<button type="button">${esc(s)}</button>`).join("");
$("#starters").addEventListener("click", (e) => { if (e.target.tagName === "BUTTON") send(e.target.textContent); });
function resetChat() { S.session = null; S.events = []; S.state = "idle"; S.pending = []; S.usage = {}; S.follow = false; S.playing = null; $("#log").innerHTML = ""; setStatus(); }

/* 대화에 붙이는 이미지: 길이를 줄여 보낸다 (세션 요청은 2MiB까지) */
function shrink(file) {
  return new Promise((res, rej) => {
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      const k = Math.min(1, 1568 / Math.max(img.width, img.height)), c = document.createElement("canvas");
      c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); URL.revokeObjectURL(url);
      const data = c.toDataURL("image/jpeg", 0.85);
      res({ media_type: "image/jpeg", data: data.slice(data.indexOf(",") + 1), preview: data });
    };
    img.onerror = rej; img.src = url;
  });
}
async function attach(files) {
  for (const f of files) { if (!f.type.startsWith("image/") || S.attach.length >= 2) continue; try { S.attach.push(await shrink(f)); } catch { toast("이미지를 읽지 못했습니다.", true); } }
  renderAttach();
}
function renderAttach() { $("#attached").innerHTML = S.attach.map((a, i) => `<figure><img src="${a.preview}" alt="붙인 이미지"><button type="button" data-i="${i}" aria-label="빼기">×</button></figure>`).join(""); }
$("#attached").addEventListener("click", (e) => { if (e.target.dataset.i != null) { S.attach.splice(+e.target.dataset.i, 1); renderAttach(); } });
$("#attach").onclick = () => $("#attach-file").click();
$("#with-screen").onclick = (e) => e.currentTarget.setAttribute("aria-pressed", e.currentTarget.getAttribute("aria-pressed") !== "true");
/* 사람이 직접 조작: 서버가 Systems Manager 포트 포워딩을 열고, 새 탭에서 DCV 웹 화면을 연다 */
$("#dcv-open").onclick = async (e) => {
  const b = e.currentTarget, note = $("#dcv-note");
  b.disabled = true; note.hidden = false; note.className = "dcv-note"; note.textContent = "노드의 DCV에 연결하는 중입니다.";
  try {
    const r = await fetch("/api/tunnel", { method: "POST", headers: { "Content-Type": "application/json", "X-QA-Console": "1" }, body: JSON.stringify({ action: "start" }) }).then((x) => x.json());
    if (r.error) throw new Error(r.error);
    note.innerHTML = `연결됐습니다. <a href="${esc(r.url)}" target="_blank" rel="noopener">DCV 화면 열기</a>. 처음에는 브라우저가 인증서 경고를 보여 줍니다(노드가 스스로 만든 인증서). 노드의 Windows 계정으로 로그인하면 게임 화면을 직접 조작할 수 있습니다.`;
    window.open(r.url, "_blank", "noopener");
  } catch (err) { note.className = "dcv-note bad"; note.textContent = err.message; }
  b.disabled = false;
};
$("#screen-ask").onclick = () => {
  if (S.state !== "idle" || S.sending) return toast("답이 끝난 뒤에 보낼 수 있습니다.");
  $("#with-screen").setAttribute("aria-pressed", "true");
  send("지금 게임 화면을 보고, 이 화면에 걸린 규칙 가운데 테스트가 없는 것을 골라 테스트 후보를 뽑아 줘.");
};
$("#attach-file").onchange = (e) => { attach([...e.target.files]); e.target.value = ""; };
$("#msg").addEventListener("paste", (e) => { const f = [...(e.clipboardData?.files || [])]; if (f.length) { e.preventDefault(); attach(f); } });

/* ---------- 시작 ---------- */
async function loadGame(game) {
  S.game = game; S.sel = null; S.fresh = new Set(); S.knownTests = null; S.onto = null; S.build = null; S.sources = []; S.play = { state: "off" };
  localStorage.setItem("qa-game", game);
  resetChat();
  try { await loadSources(); await loadBuild(); await loadOntology(); } catch (err) { fail("불러오지 못했습니다")(err); }
  loadPlay();
  const saved = localStorage.getItem("qa-chat-" + game);
  if (saved) { S.session = saved; S.polling = false; try { await poll(); scrollLog(); } catch { resetChat(); } }
  setStatus();
}
(async function init() {
  let me = { user: "qa", games: ["supertuxkart"] };
  try { me = await (await fetch("/api/whoami")).json(); } catch { /* 기본값으로 */ }
  S.user = me.user; $("#user").textContent = me.user;
  const sel = $("#game"), saved = localStorage.getItem("qa-game");
  sel.innerHTML = me.games.map((g) => `<option>${esc(g)}</option>`).join("");
  sel.value = me.games.includes(saved) ? saved : me.games[0];
  sel.onchange = () => loadGame(sel.value);
  loadGame(sel.value);
})();
