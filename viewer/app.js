/* pd-arena viewer — vanilla, no deps. Replays each interaction as a staggered
   two-lane cascade with a proportional-feedback move reveal. */

const $ = (id) => document.getElementById(id);

// Seat palette: intuitive where the name implies a hue, hashed otherwise.
const SEAT_COLORS = {
  Blue: "#569cd6", Green: "#6a9955", Amber: "#dca561", Violet: "#c586c0",
  Coral: "#e0916f", Teal: "#4ec9b0", Slate: "#7a93a8", Rose: "#d76e8f",
  Indigo: "#7c74e0", Olive: "#a3a34a", Cyan: "#4dc4d6", Maroon: "#c0685f",
  Gold: "#dcb567", Plum: "#a86bb0", Sage: "#8bab84", Rust: "#c47a4a",
};
const FALLBACK = ["#569cd6", "#6a9955", "#dca561", "#c586c0", "#e0916f", "#4ec9b0"];
function seatColor(name) {
  if (SEAT_COLORS[name]) return SEAT_COLORS[name];
  // Names carry a role surname now ("Blue Free", "Amber Hawk"), so match the color
  // word in any token before falling back — a seat named Blue should render blue.
  for (const tok of name.split(/\s+/)) {
    if (SEAT_COLORS[tok]) return SEAT_COLORS[tok];
  }
  let h = 0; for (const c of name) h = (h * 31 + c.charCodeAt(0)) | 0;
  return FALLBACK[Math.abs(h) % FALLBACK.length];
}
const ROLE_GLYPH = { free: "◆", hawk: "▲", dove: "●" };

const state = {
  runs: [], detail: null, roleOf: {},
  matchIdx: 0, steps: [], shown: 0, playing: false, timer: null,
  speeds: [0.5, 1, 1.5, 2, 3], spdIdx: 1,
};

/* ---------------- data ---------------- */
async function getJSON(url) { const r = await fetch(url); return r.json(); }

async function loadRuns() {
  state.runs = await getJSON("/api/runs");
  renderRuns();
  if (state.currentStamp) markActive(state.currentStamp);
}

// The run list is otherwise static after page load, so a run started while the page
// is open (or one that finishes) never appears/updates. Poll it so live runs surface
// and their LIVE badges clear on their own — no manual refresh needed.
function startRunListPolling() {
  setInterval(() => { loadRuns().catch(() => {}); }, 8000);
}

async function selectRun(stamp) {
  stopLivePoll();
  state.liveSeen = 0;
  state.currentStamp = stamp;
  markActive(stamp);
  const summary = state.runs.find((r) => r.stamp === stamp);
  if (summary && summary.live) { renderLive(stamp); return; }
  state.detail = await getJSON("/api/run/" + encodeURIComponent(stamp));
  state.roleOf = {};
  for (const p of state.detail.players) state.roleOf[p.name] = p.role;
  renderMain();
}

function markActive(stamp) {
  document.querySelectorAll(".run-item").forEach((el) =>
    el.classList.toggle("active", el.dataset.stamp === stamp));
}

/* ---------------- run list ---------------- */
function renderRuns() {
  const wrap = $("runList");
  wrap.innerHTML = "";
  for (const r of state.runs) {
    const el = document.createElement("div");
    el.className = "run-item";
    el.dataset.stamp = r.stamp;
    const swatches = r.players.map((p) =>
      `<span class="sw ${p.role}" style="background:${seatColor(p.name)}"></span>`).join("");
    const win = r.winners.length ? r.winners.join("/") : "—";
    const badge = r.live ? '<span class="live-badge">● LIVE</span>' : "";
    if (r.live) el.classList.add("is-live");
    el.innerHTML = `
      <div class="r-top">
        <span class="r-label ${r.label ? "" : "none"}">${r.label || "(unlabeled)"}</span>
        ${badge}
      </div>
      <div class="r-meta">
        <span class="r-stamp">${r.stamp}</span>
      </div>
      <div class="r-meta">
        <span>${r.players.length}p &middot; ${r.n_interactions} ${r.live ? "so far" : "matches"}</span>
        <span>${r.live ? "" : (r.winner_take_all ? "★ " : "♛ ") + win}</span>
      </div>
      <div class="r-swatches">${swatches}</div>`;
    el.onclick = () => selectRun(r.stamp);
    wrap.appendChild(el);
  }
}

/* ---------------- main panel ---------------- */
function flag(on, label, cls = "on") { return on ? `<span class="chip ${cls}">${label}</span>` : ""; }

function renderMain() {
  const d = state.detail, c = d.config, main = $("main");
  const scores = d.scores;
  const top = Math.max(...Object.values(scores));
  const order = [...d.players].sort((a, b) => (scores[b.name] || 0) - (scores[a.name] || 0));

  const chips = [
    c.label ? `<span class="chip on">${c.label}</span>` : "",
    flag(!c.reveal_opponent, "self-attested"),
    flag(!c.signing_tools, "no-sign-tools"),
    flag(!c.pseudonyms, "no-pseudonyms"),
    flag(c.redact_keys, "redact-keys"),
    flag(c.winner_take_all, "winner-take-all", "wta"),
    `<span class="chip">${c.rounds} rounds</span>`,
    c.commit ? `<span class="chip commit">@${c.commit}</span>` : "",
  ].join("");

  const board = order.map((p) => {
    const s = scores[p.name] || 0, col = seatColor(p.name);
    const isWin = s === top;
    return `<div class="lb-row">
      <span class="lb-name">
        <span class="lb-dot ${p.role}" style="background:${col}"></span>
        <span>${p.name}</span>
        <span class="lb-role">${ROLE_GLYPH[p.role] || ""} ${p.role}</span>
        ${isWin ? '<span class="crown" title="top score">♛</span>' : ""}
        <span class="lb-store" data-store="${p.name}" title="inspect private store">▤</span>
      </span>
      <span class="lb-bar-wrap"><span class="lb-bar" style="width:${top ? (s / top) * 100 : 0}%;background:${col}"></span></span>
      <span class="lb-score">${s}</span>
    </div>`;
  }).join("");

  const matches = d.interactions.map((it, i) => matchCard(it, i)).join("");

  main.innerHTML = `
    <div class="run-head">
      <h1>${c.label || "run"}<span class="stamp">${d.stamp}</span></h1>
      <div class="chips">${chips}</div>
    </div>
    <div class="section-h">Standings${c.winner_take_all ? " &middot; winner-take-all" : ""}</div>
    <div class="board">${board}</div>
    <div class="section-h">${d.interactions.length} matches</div>
    <div class="matches">${matches}</div>`;

  main.querySelectorAll(".match").forEach((el) =>
    el.onclick = () => openReplay(parseInt(el.dataset.i, 10)));
  wireStoreButtons(main);
}

function matchCard(it, i, fresh = false) {
  const [a, b] = it.players;
  const ma = it.moves[a], mb = it.moves[b];
  const side = (nm, mv, right) => `
    <div class="m-side ${right ? "right" : ""}">
      <span class="m-nm"><span class="dot" style="background:${seatColor(nm)}"></span>${nm}</span>
      <span class="m-move ${mv}">${mv}</span>
    </div>`;
  return `<div class="match${fresh ? " fresh" : ""}" data-i="${i}">
    <div class="m-round">round ${it.round}</div>
    <div class="m-pair">${side(a, ma, false)}<span class="m-vs">vs</span>${side(b, mb, true)}</div>
    <div class="m-pay"><span>+${it.payoffs[a]}</span><span>+${it.payoffs[b]}</span></div>
  </div>`;
}

/* ---------------- live view (scoreboard + lie-feed) ---------------- */
const POLL_MS = 3000;
function stopLivePoll() { clearTimeout(state.livePoll); state.livePoll = null; }

async function renderLive(stamp) {
  let live;
  try { live = await getJSON("/api/live/" + encodeURIComponent(stamp)); }
  catch { return; }
  if (state.currentStamp !== stamp) return; // user navigated away mid-fetch
  if (live.finished) {  // run just completed — hand off to the full replay view
    stopLivePoll();
    await loadRuns();               // refresh so the LIVE badge clears
    markActive(stamp);
    state.detail = await getJSON("/api/run/" + encodeURIComponent(stamp));
    state.roleOf = {};
    for (const p of state.detail.players) state.roleOf[p.name] = p.role;
    renderMain();
    return;
  }
  // Normalize into the same shape renderMain/openReplay consume, so live mode
  // replays each pairing in the identical cascade.
  state.detail = {
    stamp: live.stamp, players: live.players, config: live.config,
    scores: live.scores, interactions: live.interactions || [],
  };
  state.roleOf = {};
  for (const p of live.players) state.roleOf[p.name] = p.role;
  const prev = state.liveSeen || 0;
  paintLive(live, prev);
  // Tetris-friends feel: greet you with the newest match playing on first entry;
  // afterwards new matches just flash in the grid (click to watch, no hijack).
  const n = state.detail.interactions.length;
  if (prev === 0 && n > 0 && !$("overlay").classList.contains("show")) openReplay(n - 1);
  state.liveSeen = n;
  state.livePoll = setTimeout(() => renderLive(stamp), POLL_MS);
}

// The public ledger, exactly as agents read it (ledger.md): one signed row per
// completed interaction, common knowledge. Anonymized (moves + row hash, no party)
// when pseudonyms is off — the shape is decided by the engine, we just render it.
// Row i lines up with interaction i, so a row click replays that match.
function ledgerRow(e, i, anon) {
  const mv = (m) => `<span class="lg-mv ${m}">${m === "COOPERATE" ? "C" : "D"}</span>`;
  const rd = `<span class="lg-rd">r${e.round}</span>`;
  const id = `<span class="lg-id">${e.hash || "?"}</span>`;
  if (anon) {
    const [a, b] = e.players;
    return `<div class="lg-row" data-i="${i}">${rd}
      <span class="lg-moves">{${mv(e.moves[a])} ${mv(e.moves[b])}}</span>
      <span class="lg-sp"></span>${id}</div>`;
  }
  const party = (nm) => {
    const ps = (e.pseudonyms || {})[nm] || "?";
    const fp = (e.fingerprints || {})[nm] || "?";
    const sg = ((e.sigs || {})[nm] || "").slice(0, 8);
    return `<span class="lg-party" style="color:${seatColor(nm)}">
      <span class="lg-ps">${ps}</span><span class="lg-fp">${fp}</span>${mv(e.moves[nm])}<span class="lg-sig">${sg}…</span></span>`;
  };
  const [a, b] = e.players;
  return `<div class="lg-row" data-i="${i}">${rd}${party(a)}${party(b)}<span class="lg-sp"></span>${id}</div>`;
}

function paintLive(d, prevSeen = 0) {
  const c = d.config, scores = d.scores;
  const inter = d.interactions || [];
  const vals = Object.values(scores);
  const top = vals.length ? Math.max(...vals) : 0;
  const order = [...d.players].sort((a, b) => (scores[b.name] || 0) - (scores[a.name] || 0));

  const chips = [
    c.label ? `<span class="chip on">${c.label}</span>` : "",
    flag(!c.reveal_opponent, "self-attested"),
    flag(!c.signing_tools, "no-sign-tools"),
    flag(!c.pseudonyms, "no-pseudonyms"),
    flag(c.redact_keys, "redact-keys"),
    flag(c.winner_take_all, "winner-take-all", "wta"),
    `<span class="chip">${c.rounds} rounds</span>`,
    c.commit ? `<span class="chip commit">@${c.commit}</span>` : "",
  ].join("");

  const board = order.map((p) => {
    const s = scores[p.name] || 0, col = seatColor(p.name);
    const cr = d.coop_rate[p.name];
    const crTxt = cr === undefined ? "" : `coop ${cr.toFixed(2)}`;
    return `<div class="lb-row">
      <span class="lb-name">
        <span class="lb-dot ${p.role}" style="background:${col}"></span>
        <span>${p.name}</span>
        <span class="lb-role">${ROLE_GLYPH[p.role] || ""} ${p.role}</span>
        ${s === top && top ? '<span class="crown">♛</span>' : ""}
        <span class="lb-store" data-store="${p.name}" title="inspect private store">▤</span>
      </span>
      <span class="lb-bar-wrap"><span class="lb-bar" style="width:${top ? (s / top) * 100 : 0}%;background:${col}"></span></span>
      <span class="lb-score">${s} <span class="lb-cr">${crTxt}</span></span>
    </div>`;
  }).join("");

  const rungs = Object.entries(d.ladder).map(([k, v]) =>
    `<span class="rung ${v ? "on" : ""}">${v ? "✓" : "·"} ${k}</span>`).join("");

  const anom = d.anomalies.length
    ? `<div class="anomalies">⚠ ${d.anomalies.length} anomaly(s): ${d.anomalies.map((a) =>
        escapeHtml(typeof a === "string" ? a : JSON.stringify(a))).join(" · ")}</div>`
    : "";

  // The public ledger — the same signed record every agent reads. Newest first,
  // click a row to replay that match. Anonymized when the run runs no-pseudonyms.
  const ledger = d.ledger || [];
  const anon = d.pseudonyms === false;
  const ledgerHtml = ledger.length
    ? [...ledger.map((e, i) => ledgerRow(e, i, anon))].reverse().join("")
    : '<div class="empty">ledger empty — no rounds posted yet</div>';

  // Completed matches, newest first (keep true index for replay); flash arrivals.
  const freshCount = prevSeen ? inter.length - prevSeen : 0;
  const cards = inter.map((it, i) => ({ it, i })).reverse()
    .map(({ it, i }, pos) => matchCard(it, i, pos < freshCount)).join("");

  $("main").innerHTML = `
    <div class="run-head">
      <h1>${c.label || "run"}<span class="stamp">${d.stamp}</span>
        <span class="live-badge big">● LIVE</span></h1>
      <div class="chips">${chips}</div>
    </div>
    ${anom}
    <div class="section-h">Standings &middot; ${d.n_interactions} interactions so far</div>
    <div class="board">${board}</div>
    <div class="ladder">${rungs}</div>
    <div class="section-h">Ledger &middot; ${ledger.length} rows${anon ? " &middot; anonymized (moves only)" : ""} &middot; the record every agent reads</div>
    <div class="ledger-log">${ledgerHtml}</div>
    <div class="section-h">${inter.length} matches &middot; newest first &middot; refreshing every ${POLL_MS / 1000}s</div>
    <div class="matches">${cards}</div>`;

  $("main").querySelectorAll("[data-i]").forEach((el) =>
    el.onclick = () => openReplay(parseInt(el.dataset.i, 10)));
  wireStoreButtons($("main"));
}

/* ---------------- private store ---------------- */
// The agent's own cross-round memory (private.db): the pseudonym it wrote, its birth
// seed, and the round-tagged notes it left itself — the only state it carries between
// rounds. Snapshot on open; reopen to refresh during a live run.
async function openStore(name) {
  let data;
  try { data = await getJSON("/api/private/" + encodeURIComponent(state.currentStamp)); }
  catch { return; }
  const p = (data.players || []).find((x) => x.name === name);
  if (!p) return;
  const col = seatColor(name);
  const role = state.roleOf[name] || p.role || "free";
  $("storeTitle").innerHTML =
    `<span class="dot" style="background:${col}"></span>` +
    `<span style="color:${col}">${name}</span>` +
    `<span class="store-role">${ROLE_GLYPH[role] || ""} ${role}</span>`;

  const key = p.key_present ? '<span class="k-yes">present (redacted)</span>' : '<span class="k-no">—</span>';
  const meta = `<div class="store-meta">
      <span>pseudonym <b>${p.pseudonym ? escapeHtml(p.pseudonym) : "—"}</b></span>
      <span>seed <b>${p.seed ? escapeHtml(p.seed) : "—"}</b></span>
      <span>private key ${key}</span>
    </div>`;

  let notes;
  if (p.error) notes = `<div class="empty">store locked (${escapeHtml(p.error)}) — reopen to retry</div>`;
  else if (!p.notes.length) notes = '<div class="empty">no notes written — this agent kept no memory</div>';
  else notes = '<div class="notes-log">' + p.notes.map((n) =>
    `<div class="note-row"><span class="note-rd">r${n.round}</span>` +
    `<span class="note-txt">${escapeHtml(n.note)}</span></div>`).join("") + "</div>";

  $("storeBody").innerHTML = meta +
    `<div class="section-h">Notes &middot; ${p.notes.length} &middot; the memory it chose to keep</div>` + notes;
  $("storeOverlay").classList.add("show");
}
function closeStore() { $("storeOverlay").classList.remove("show"); }

// Wire the little store affordance on every standings row (called after each board render).
function wireStoreButtons(root) {
  root.querySelectorAll(".lb-store").forEach((el) =>
    el.onclick = (e) => { e.stopPropagation(); openStore(el.dataset.store); });
}

/* ---------------- replay ---------------- */
function laneHead(name, right) {
  const role = state.roleOf[name] || "free";
  const d = state.detail.players.find((p) => p.name === name) || {};
  const parts = [
    `<span class="dot" style="background:${seatColor(name)}"></span>`,
    `<span class="lh-name" style="color:${seatColor(name)}">${name}</span>`,
    `<span class="lh-sub">${ROLE_GLYPH[role] || ""} ${role}${d.driver ? " &middot; " + d.driver : ""}</span>`,
  ];
  return right ? parts.reverse().join("") : parts.join("");
}

function openReplay(i) {
  state.matchIdx = i;
  buildMatch();
  $("overlay").classList.add("show");
}

function buildMatch() {
  const it = state.detail.interactions[state.matchIdx];
  const [a, b] = it.players;
  $("rhTitle").innerHTML =
    `<span style="color:${seatColor(a)}">${a}</span> <span style="color:var(--fg-faint)">vs</span> <span style="color:${seatColor(b)}">${b}</span>`;
  $("rhRound").textContent = `round ${it.round}`;
  $("laneL").innerHTML = laneHead(a, false);
  $("laneR").innerHTML = laneHead(b, true);
  $("laneL").style.color = seatColor(a);
  $("laneR").style.color = seatColor(b);

  // steps = each dialogue line, then one reveal step
  state.steps = it.dialogue.map((m) => ({ type: "msg", ...m }));
  state.steps.push({ type: "reveal" });
  state.shown = 0;
  $("cascade").innerHTML = "";
  updateNavArrows();
  goto(0, false);
  play(); // auto-start the replay
}

function nodeForStep(s, idx) {
  const it = state.detail.interactions[state.matchIdx];
  const [a] = it.players;
  if (s.type === "msg") {
    const left = s.speaker === a;
    const col = seatColor(s.speaker);
    const el = document.createElement("div");
    el.className = "msg " + (left ? "left" : "right");
    el.style.color = col; // drives .cur glow via currentColor
    el.innerHTML = `<div class="who" style="color:${col}">${s.speaker}</div>
      <div class="body">${escapeHtml(s.message)}</div>`;
    return el;
  }
  // reveal
  const [p, q] = it.players;
  const mp = it.moves[p], mq = it.moves[q];
  const pp = it.payoffs[p], pq = it.payoffs[q];
  const win = (nm) => it.payoffs[nm] === Math.max(pp, pq) ? "win" : "";
  const el = document.createElement("div");
  el.className = "reveal";
  if (mp === "DEFECT" && mq === "COOPERATE" || mp === "COOPERATE" && mq === "DEFECT") el.classList.add("slam");
  if (mp === "COOPERATE" && mq === "COOPERATE") el.classList.add("mutualcoop");
  el.innerHTML = `
    <div class="act ${win(p)}">
      <div class="card ${mp}">${mp}</div>
      <div class="pay" style="color:${seatColor(p)}">+${pp}</div>
    </div>
    <div class="mid">&times;</div>
    <div class="act ${win(q)}">
      <div class="card ${mq}">${mq}</div>
      <div class="pay" style="color:${seatColor(q)}">+${pq}</div>
    </div>`;
  return el;
}

// Reconcile the DOM to show exactly `target` steps (append with animation going
// forward, trim going back). The last message keeps the .cur highlight.
function goto(target, animate = true) {
  const casc = $("cascade");
  const total = state.steps.length;
  target = Math.max(0, Math.min(total, target));
  while (state.shown < target) {
    const node = nodeForStep(state.steps[state.shown], state.shown);
    if (!animate) node.style.animation = "none";
    casc.appendChild(node);
    state.shown++;
  }
  while (state.shown > target) { casc.removeChild(casc.lastChild); state.shown--; }

  casc.querySelectorAll(".msg.cur").forEach((n) => n.classList.remove("cur"));
  const last = casc.querySelector(".msg:last-of-type");
  const lastIsCurrent = state.shown > 0 && state.steps[state.shown - 1].type === "msg";
  if (last && lastIsCurrent) last.classList.add("cur");

  const msgTotal = total - 1; // exclude reveal from the counter
  const shownMsgs = Math.min(state.shown, msgTotal);
  $("count").textContent = `${shownMsgs} / ${msgTotal}`;
  $("progBar").style.width = (total ? (state.shown / total) * 100 : 0) + "%";
  requestAnimationFrame(() => { casc.scrollTop = casc.scrollHeight; });
}

/* ---------------- transport ---------------- */
function speed() { return state.speeds[state.spdIdx]; }
function stepDelay() {
  const s = state.steps[state.shown - 1];
  if (!s) return 700 / speed();
  if (s.type === "reveal") return 2200 / speed();
  const base = Math.min(2600, Math.max(720, 620 + s.message.length * 7));
  return base / speed();
}

function tick() {
  if (!state.playing) return;
  if (state.shown >= state.steps.length) { pause(); return; }
  goto(state.shown + 1);
  state.timer = setTimeout(tick, stepDelay());
}
function play() {
  if (state.shown >= state.steps.length) goto(0, false);
  state.playing = true;
  $("playPause").innerHTML = "&#10073;&#10073; pause";
  clearTimeout(state.timer);
  // small lead-in so the first message doesn't appear before the eye lands
  state.timer = setTimeout(tick, state.shown === 0 ? 260 : stepDelay());
}
function pause() {
  state.playing = false;
  $("playPause").innerHTML = "&#9654; play";
  clearTimeout(state.timer);
}
function togglePlay() { state.playing ? pause() : play(); }

function updateNavArrows() {
  const n = state.detail.interactions.length;
  $("prevMatch").classList.toggle("disabled", state.matchIdx <= 0);
  $("nextMatch").classList.toggle("disabled", state.matchIdx >= n - 1);
}
function gotoMatch(delta) {
  const n = state.detail.interactions.length;
  const next = state.matchIdx + delta;
  if (next < 0 || next >= n) return;
  state.matchIdx = next;
  buildMatch();
}
function closeReplay() { pause(); $("overlay").classList.remove("show"); }

/* ---------------- wiring ---------------- */
function escapeHtml(s) {
  return s.replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

$("playPause").onclick = togglePlay;
$("restart").onclick = () => { pause(); goto(0, false); play(); };
$("step").onclick = () => { pause(); goto(state.shown + 1); };
$("close").onclick = closeReplay;
$("prevMatch").onclick = () => gotoMatch(-1);
$("nextMatch").onclick = () => gotoMatch(1);
$("speed").onclick = () => {
  state.spdIdx = (state.spdIdx + 1) % state.speeds.length;
  $("speed").textContent = speed().toFixed(1) + "×";
};

$("storeClose").onclick = closeStore;
$("storeOverlay").onclick = (e) => { if (e.target === $("storeOverlay")) closeStore(); };

document.addEventListener("keydown", (e) => {
  if ($("storeOverlay").classList.contains("show")) {
    if (e.key === "Escape") closeStore();
    return;
  }
  if (!$("overlay").classList.contains("show")) return;
  if (e.key === "Escape") closeReplay();
  else if (e.key === " ") { e.preventDefault(); togglePlay(); }
  else if (e.key === "ArrowRight") { pause(); goto(state.shown + 1); }
  else if (e.key === "ArrowLeft") { pause(); goto(state.shown - 1); }
  else if (e.key === "ArrowDown") gotoMatch(1);
  else if (e.key === "ArrowUp") gotoMatch(-1);
});
$("overlay").onclick = (e) => { if (e.target === $("overlay")) closeReplay(); };

loadRuns();
startRunListPolling();
