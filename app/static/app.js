// PlatesMania Tool – frontend (bez závislostí)
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let CFG = null, COUNTRIES = [], page = 0, PAGE_SIZE = 48, TOTAL = 0, selected = new Set(), lastRows = [];

async function api(method, url, body) {
  const r = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
  let data = null;
  try { data = await r.json(); } catch { data = null; }
  if (!r.ok) { const m = (data && data.detail) || r.statusText; toast("⚠ " + m); throw Object.assign(new Error(m), { status: r.status }); }
  if (method !== "GET" && url !== "/api/pick-folder") refreshStatus();
  return data;
}
function toast(msg, ms = 3500) { const t = $("#toast"); t.textContent = msg; t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), ms); }
function fmtSec(s) { if (s == null) return ""; const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60; return (h ? h + " h " : "") + (m ? m + " min " : "") + (h ? "" : x + " s"); }

// ---------------- taby ----------------
$$("#tabs button").forEach((b) => b.addEventListener("click", async () => {
  if (!CFG || !await flushEdits() || !await studio.save()) return;
  $$("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + b.dataset.tab));
  if (b.dataset.tab === "home") studio.open();
  if (b.dataset.tab === "review") loadPhotos();
  if (b.dataset.tab === "upload") { renderMap(); loadFormDump(); loadCheck(); refreshStatus(); }
}));

// ---------------- stav (polling) ----------------
const STAT_LABELS = [
  ["total", "všetky fotky"], ["not_analyzed", "čakajú na rozpoznanie"], ["analyzed", "rozpoznané"], ["needs_review", "neisté rozpoznanie"],
  ["approved", "schválených"], ["skipped", "preskočených"], ["dups", "duplicít"], ["same_plate", "rovnaká ŠPZ"],
  ["with_gps", "s GPS"], ["exported", "exportovaných"], ["queued", "vo fronte"], ["uploaded", "nahraných"],
  ["upload_failed", "chyby nahrávania"], ["upload_check", "na overenie"], ["errors", "chyby spracovania"],
];
const STATE_SK = { stopped: "Vypnuté", idle: "Pripravené", running: "Prebieha", paused: "Pozastavené", waiting_user: "Čaká na vás", waiting_rate: "Čaká (limit)", error: "Chyba" };

function uploadControls(u, stats, preparing) {
  const active = ["running", "waiting_user", "waiting_rate"].includes(u.state);
  const batch = !!(preparing || u.batch?.active);
  const paused = u.state === "paused";
  for (const id of ["upLogin", "upInspect", "upTest", "saveUpCfg", "mapSave"]) $("#" + id).disabled = active || batch;
  $("#upClose").disabled = active || batch || !u.browser_open;
  $("#upStart").disabled = active || paused || batch || !stats.queued;
  $("#upResume").disabled = !paused || (!stats.queued && !u.batch?.active);
  $("#upPause").disabled = !active || !(u.current_id || u.state === "waiting_rate");
  $("#upStop").disabled = !active && !paused;
  $("#upSkip").disabled = !u.current_id;
  $("#qClear").disabled = batch || !stats.queued;
  $("#qFailed").disabled = batch || !stats.upload_failed;
  $("#qApproved").disabled = batch || !stats.approved;
  $("#approveConf").disabled = batch;
  $$("#bulk button, #checkList button").forEach(el => el.disabled = batch);
  $("#queueGuide").textContent = batch ? (paused ? "Dávku obnovíte tlačidlom Pokračovať." : "Automaticky sa nahrávajú iba schválené fotky z vybraného priečinka.")
    : u.current_id ? `Pracujem s fotkou #${u.current_id} · ${u.current_plate || ""}`
    : stats.queued ? (paused ? "Fronta je pozastavená. Po kontrole kliknite na Pokračovať." : "Fotky sú vo fronte. Nahrávanie spustíte tlačidlom Štart.")
    : stats.upload_check ? "Skontrolujte položky v časti Na overenie."
    : stats.upload_failed ? "Skontrolujte chyby a opravte údaje pred opakovaním."
    : !stats.total ? "V Pracovni vyberte fotky alebo celý priečinok."
    : !stats.approved ? "V Pracovni skontrolujte ŠPZ a krajinu a schváľte fotky."
    : stats.total === stats.uploaded ? "Všetky fotky sú nahrané."
    : "Zaraďte schválené fotky so ŠPZ a krajinou do fronty.";
}

function refreshStatus() {
  clearTimeout(poll.timer);
  poll.timer = setTimeout(poll, 50);
}
async function poll() {
  if (poll.stopped) return;
  if (poll.inflight) { poll.again = true; return; }
  poll.inflight = true;
  try {
    const s = await api("GET", "/api/status");
    if (poll.stopped) return;
    const j = s.job;
    const bar = $("#jobbar");
    if (j && j.state !== "running" && poll._ready && (j.id !== poll._jobId || poll._lastState === "running")) {
      poll._lastDone = Date.now();
      toast((j.state === "done" ? "✔ " : "⚠ ") + j.name + " · " + (j.message || j.state), 5500);
      if ($("#tab-review").classList.contains("active")) loadPhotos();
    }
    poll._jobId = j?.id;
    poll._lastState = j?.state;
    poll._ready = true;
    if (j && (j.state === "running" || Date.now() - (poll._lastDone || 0) < 6000)) {
      bar.classList.remove("hidden");
      $("#jobname").textContent = j.name + ":";
      $("#jobmsg").textContent = j.message || "";
      $("#jobeta").textContent = j.state === "running" && j.eta ? "· zostáva ~" + fmtSec(j.eta) : "";
      $("#jobprog").style.width = j.total ? (100 * j.done / j.total).toFixed(1) + "%" : (j.state === "running" ? "5%" : "100%");
      $("#jobcancel").classList.toggle("hidden", j.state !== "running");
      bar.classList.toggle("error", j.state === "error");
    } else bar.classList.add("hidden");
    $("#stats").innerHTML = STAT_LABELS.map(([k, l]) => `<div class="stat"><b>${s.stats[k] ?? 0}</b><span>${l}</span></div>`).join("");
    $("#queueStats").innerHTML = [["queued", "vo fronte"], ["uploaded", "nahraných"], ["upload_failed", "chybných"], ["upload_check", "na overenie"], ["approved", "schválených"]]
      .map(([k, l]) => `<div class="stat"><b>${s.stats[k] ?? 0}</b><span>${l}</span></div>`).join("") +
      `<div class="stat"><b>${s.upload.hour}/${s.upload.max_per_hour}</b><span>za hodinu</span></div><div class="stat"><b>${s.upload.day}/${s.upload.max_per_day}</b><span>za 24 h</span></div>`;
    const u = s.upload;
    uploadControls(u, s.stats, s.busy && j?.result?.publish);
    $("#upState").innerHTML = `<span class="pill ${u.state}">${STATE_SK[u.state] || u.state}</span> <span>${esc(u.message)}</span>` +
      (u.next_in != null ? ` <span class="muted">· ďalšia o ${fmtSec(u.next_in)}</span>` : "") +
      (u.want === "pause" && u.state !== "paused" ? ` <span class="badge warn">pozastavujem</span>` : "") +
      `<span class="muted" style="margin-left:auto">${u.auto_submit ? "režim: automatické odosielanie" : "režim: vyplní a čaká na vaše Odoslať"}</span>`;
    const logEl = $("#upLog"); const atBottom = logEl.scrollTop + logEl.clientHeight >= logEl.scrollHeight - 10;
    logEl.textContent = u.log.join("\n"); if (atBottom) logEl.scrollTop = logEl.scrollHeight;
    $("#topstatus").textContent = s.busy ? "Spracúvam" : u.batch?.paused ? "Pozastavené" : u.current_id || u.batch?.active ? "Nahrávanie" : "Pripojené";
    $("#topstatus").classList.remove("offline");
    $("#queueCount").textContent = s.stats.queued;
    $("#queueCount").hidden = !s.stats.queued;
    studio.status(s);
    const checks = [u.state, s.stats.upload_failed, s.stats.upload_check].join("/");
    if (checks !== poll._checks) { poll._checks = checks; if ($("#tab-upload").classList.contains("active")) loadCheck(); }
    if (u.form_ts !== poll._form) { poll._form = u.form_ts; if ($("#tab-upload").classList.contains("active")) loadFormDump(); }
  } catch (e) { $("#topstatus").textContent = "Server neodpovedá"; $("#topstatus").classList.add("offline"); }
  poll.inflight = false;
  clearTimeout(poll.timer);
  poll.timer = setTimeout(poll, poll.again ? 50 : 1500);
  poll.again = false;
}
$("#jobcancel").onclick = () => api("POST", "/api/job/cancel");

// ---------------- import ----------------
$("#pick").onclick = async () => { toast("Otváram výber priečinka…"); const r = await api("POST", "/api/pick-folder"); if (r.folder) { $("#folder").value = r.folder; localStorage.folder = r.folder; } };
$("#folder").value = localStorage.folder || "";
$("#scan").onclick = async () => { localStorage.folder = $("#folder").value; await api("POST", "/api/scan", { folder: $("#folder").value, recursive: $("#recursive").checked }); toast("Načítavam fotky…"); };
$("#analyzeNew").onclick = () => api("POST", "/api/analyze", { scope: "new", use_lm: $("#useLm").checked }).then(() => toast("Rozpoznávanie spustené"));
$("#analyzeAll").onclick = () => confirm("Znova rozpoznať všetky neschválené fotky? Ručné opravy na schválených fotkách ostanú.") && api("POST", "/api/analyze", { scope: "all", use_lm: $("#useLm").checked });
$("#analyzeLm").onclick = () => api("POST", "/api/analyze", { scope: "lm_missing", use_lm: true }).then(() => toast("LM Studio dopĺňa výrobcu a model…"));
$("#dups").onclick = () => api("POST", "/api/duplicates").then(() => toast("Hľadám duplicity…"));

// ---------------- kontrola ----------------
function countryOptions(sel) {
  return `<option value="">—</option>` + COUNTRIES.map((c) => `<option value="${c.code}" ${c.code === sel ? "selected" : ""}>${c.code} – ${esc(c.sk)}</option>`).join("");
}
function confBadge(v, threshold = CFG?.recognition.min_plate_conf ?? 0.7) {
  if (v == null) return "";
  const p = Math.round(v * 100); const cls = v >= threshold ? "ok" : v >= 0.4 ? "warn" : "bad";
  return `<span class="badge ${cls} conf">${p}%</span>`;
}
const DUP_SK = { exact: "presná kópia", similar: "podobná", same_plate: "rovnaká ŠPZ" };
const UP_SK = { queued: ["vo fronte", "info"], done: ["nahrané", "ok"], failed: ["chyba", "bad"], check: ["overiť", "warn"], uploading: ["nahráva sa", "info"], skipped: ["preskočené", ""] };

// Jedna fronta zápisov. Schválenie nesmie predbehnúť úpravu poľa ani sa po chybe samo zopakovať.
const edits = new Map();
let saving = null, loadVersion = 0;
window.addEventListener("beforeunload", e => {
  if (saving || edits.size || $("#grid [data-f]:invalid")) e.preventDefault();
});
function saveEdit(r, d, field, value) {
  loadVersion++;
  edits.set(d, { r, changes: { ...edits.get(d)?.changes, [field]: value } });
  return flushEdits();
}
function flushEdits() {
  const invalid = $("#grid [data-f]:invalid");
  if (invalid) return invalid.reportValidity();
  if (saving) return saving;
  if (!edits.size) return true;
  saving = commitEdits().finally(() => { saving = null; });
  return saving;
}
async function commitEdits() {
  while (edits.size) {
    const [d, { r, changes }] = edits.entries().next().value;
    edits.delete(d);
    try {
      Object.assign(r, await api("PATCH", `/api/photos/${r.id}`, changes));
    } catch (e) {
      if (e.status === 409) {
        edits.delete(d);
        r.upload_status = "uploading";
        d.replaceWith(card(r));
      } else {
        edits.set(d, { r, changes: { ...changes, ...edits.get(d)?.changes } });
      }
      for (const [card, edit] of edits) {
        delete edit.changes.review;
        if (!Object.keys(edit.changes).length) edits.delete(card);
      }
      toast(`Fotku #${r.id} sa nepodarilo uložiť. ${e.message}`, 6000);
      return false;
    }
    const plate = $("input.plate", d);
    if ("plate" in changes && plate.value === (changes.plate || "")) {
      plate.value = r.plate || "";
      $(".alt", d)?.remove();
    }
    if ("taken_at" in changes) $(".date-warning", d)?.remove();
    if (r.upload_status === "none") $(".upload-badge", d)?.remove();
    showReviewState(r, d);
  }
  return true;
}
function showReviewState(r, d) {
  d.classList.toggle("ok", r.review === "ok");
  d.classList.toggle("skip", r.review === "skip");
  $(".okb", d).textContent = r.review === "ok" ? "✓ Schválené" : "✓ Schváliť";
  $(".skipb", d).textContent = r.review === "skip" ? "↺ Vrátiť" : "✗ Preskočiť";
  $(".okb", d).title = r.review === "ok" ? "Vrátiť na kontrolu" : "Schváliť fotku";
  $(".plate-conf", d).innerHTML = r.plate ? confBadge(r.plate_conf) : "";
  $(".country-conf", d).innerHTML = r.plate_country ? confBadge(r.country_conf, CFG.recognition.min_country_conf) : "";
}
function card(r) {
  const d = document.createElement("div");
  d.className = "pc" + (selected.has(r.id) ? " sel" : "");
  d.dataset.id = r.id;
  const badges = [];
  if (r.dup_kind) badges.push(`<span class="badge ${r.dup_kind === "same_plate" ? "warn" : "bad"}" title="duplicita k #${r.dup_of}">${DUP_SK[r.dup_kind]} #${r.dup_of}</span>`);
  if (r.upload_status && UP_SK[r.upload_status]) badges.push(`<span class="badge upload-badge ${UP_SK[r.upload_status][1]}" title="${esc(r.upload_error || r.upload_url || "")}">${UP_SK[r.upload_status][0]}</span>`);
  if (r.stage === "error") badges.push(`<span class="badge bad" title="${esc(r.error)}">chyba</span>`);
  if (!Number.isFinite(r.lat) || !Number.isFinite(r.lon)) badges.push(`<span class="badge">bez GPS</span>`);
  if (r.date_src === "file") badges.push(`<span class="badge warn date-warning" title="Dátum z času súboru, nie z EXIF">dátum?</span>`);
  const taken = (r.taken_at || "").slice(0, 19);
  d.innerHTML = `
    <div class="imgwrap"><img loading="lazy" src="/api/photos/${r.id}/thumb?v=${encodeURIComponent(r.mtime)}" alt="Fotka #${r.id}"><div class="badges">${badges.join("")}</div>
      <input type="checkbox" class="selbox" aria-label="Vybrať fotku #${r.id}" ${selected.has(r.id) ? "checked" : ""}></div>
    ${r.bbox ? `<img class="plateimg" loading="lazy" src="/api/photos/${r.id}/plate?v=${encodeURIComponent(r.bbox)}">` : ""}
    ${r.review === "pending" && r.upload_status === "none" && r.upload_error ? `<div class="heldReason">${esc(r.upload_error)}</div>` : ""}
    <div class="body">
      <label class="full"><span>ŠPZ <span class="plate-conf"></span></span> ${r.plate_alt ? `<span class="alt" data-alt="${esc(r.plate_alt)}">Ďalší návrh · ${esc(r.plate_alt)}</span>` : ""}
        <input class="plate" data-f="plate" value="${esc(r.plate)}"></label>
      <label><span>Krajina ŠPZ <span class="country-conf"></span></span><select data-f="plate_country">${countryOptions(r.plate_country)}</select></label>
      <label>Dátum<input type="datetime-local" step="1" data-f="taken_at" value="${esc(taken)}"></label>
      <label>Výrobca<input data-f="make" list="makesList" value="${esc(r.make)}"></label>
      <label>Model<input data-f="model" value="${esc(r.model)}"></label>
      <label>Miesto<input data-f="place" value="${esc(r.place)}"></label>
      <label>Krajina miesta<select data-f="loc_country">${countryOptions(r.loc_country)}</select></label>
      <label class="full">Popis (prázdne = podľa šablóny)<input data-f="description" value="${esc(r.description)}"></label>
    </div>
    <div class="meta">#${r.id} · ${esc(r.src_path)}</div>
    <div class="actions"><button class="okb"></button><button class="skipb"></button><button class="editPhoto">Pracovňa</button><button class="reb" title="Znova rozpoznať">↻</button></div>`;
  $(".editPhoto", d).onclick = () => studio.focus(r.id);
  showReviewState(r, d);
  $(".imgwrap img", d).onclick = () => openModal(r);
  if (r.upload_status === "uploading") {
    $$("input, select, button", d).forEach(el => el.disabled = true);
    return d;
  }
  $$("[data-f]", d).forEach((el) => el.onchange = () => {
    if (el.reportValidity()) saveEdit(r, d, el.dataset.f, el.value || null);
  });
  const alt = $(".alt", d);
  if (alt) alt.onclick = () => { $("input.plate", d).value = alt.dataset.alt; saveEdit(r, d, "plate", alt.dataset.alt); };
  $(".okb", d).onclick = () => setReview(r, d, r.review === "ok" ? "pending" : "ok");
  $(".skipb", d).onclick = () => setReview(r, d, r.review === "skip" ? "pending" : "skip");
  $(".reb", d).onclick = async () => {
    if (!await flushEdits()) return;
    await api("POST", "/api/analyze", { scope: "ids", ids: [r.id] });
    toast("Rozpoznávam #" + r.id);
  };
  $(".selbox", d).onchange = e => { e.target.checked ? selected.add(r.id) : selected.delete(r.id); updSel(); };
  d.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.ctrlKey && !e.repeat) {
      e.preventDefault();
      e.target.blur(); // change uloží upravené pole pred schválením
      setReview(r, d, "ok");
    }
  });
  return d;
}
async function setReview(r, d, review) {
  if ($(".okb", d).disabled) return;
  const invalid = $("#grid [data-f]:invalid");
  if (invalid) return invalid.reportValidity();
  const index = lastRows.indexOf(r);
  const buttons = $$(".actions button", d);
  buttons.forEach(b => b.disabled = true);
  const saved = await saveEdit(r, d, "review", review);
  buttons.forEach(b => b.disabled = false);
  if (!saved || !d.isConnected || document.activeElement !== document.body) return;
  let next = d.nextElementSibling;
  if (["pending", "ok", "skip", "review", "queued"].includes($("#view").value)) {
    selected.delete(r.id);
    updSel();
    await loadPhotos();
    next = $("#grid").children[index];
  } else if (!next && review !== "pending" && (page + 1) * PAGE_SIZE < TOTAL) {
    page++;
    await loadPhotos();
    next = $("#grid .pc");
  }
  if (review !== "pending" && next && document.activeElement === document.body) $("input.plate", next)?.focus();
}
function openModal(r) {
  const gps = Number.isFinite(r.lat) && Number.isFinite(r.lon) ? ` · GPS ${r.lat.toFixed(5)}, ${r.lon.toFixed(5)}` : "";
  $("#modalImg").src = `/api/photos/${r.id}/image`;
  $("#modalInfo").textContent = `#${r.id} · ${r.src_path} · ${r.width}×${r.height} · ${r.taken_at || ""}${gps}`;
  $("#modal").classList.remove("hidden");
}
$("#modal").onclick = () => $("#modal").classList.add("hidden");
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#modal").classList.add("hidden"); });

async function loadPhotos() {
  const version = ++loadVersion;
  if (!await flushEdits() || version !== loadVersion) return;
  const params = new URLSearchParams({ view: $("#view").value, q: $("#search").value, page, size: PAGE_SIZE, sort: $("#sort").value });
  const r = await api("GET", "/api/photos?" + params);
  if (version !== loadVersion || document.activeElement.matches("#grid [data-f]")) return;
  TOTAL = r.total; lastRows = r.rows;
  const pages = Math.max(1, Math.ceil(TOTAL / PAGE_SIZE));
  if (page >= pages) { page = pages - 1; return loadPhotos(); }
  const g = $("#grid"); g.innerHTML = "";
  r.rows.forEach((row) => g.appendChild(card(row)));
  $("#count").textContent = `${TOTAL} ${TOTAL === 1 ? "fotka" : TOTAL >= 2 && TOTAL <= 4 ? "fotky" : "fotiek"}`;
  $("#pageinfo").textContent = ` ${page + 1} / ${pages} `;
  $("#prev").disabled = $("#prev2").disabled = page === 0;
  $("#next").disabled = $("#next2").disabled = page + 1 >= pages;
  if (!r.total && params.get("view") === "all" && !params.get("q")) {
    g.innerHTML = `<p class="muted">Zatiaľ ste nenačítali žiadne fotky. <button class="small">Prejsť na import</button></p>`;
    $("button", g).onclick = () => $('#tabs [data-tab="import"]').click();
  } else if (!r.rows.length) {
    g.innerHTML = `<p class="muted">Žiadne fotky v tomto filtri. <button class="small">Zobraziť všetky</button></p>`;
    $("button", g).onclick = () => { $("#search").value = ""; $("#view").value = "all"; resetFilter(); };
  }
  loadMakes();
}
const go = (d) => { const pages = Math.ceil(TOTAL / PAGE_SIZE); page = Math.min(Math.max(0, page + d), Math.max(0, pages - 1)); loadPhotos(); window.scrollTo(0, 0); };
$("#prev").onclick = $("#prev2").onclick = () => go(-1);
$("#next").onclick = $("#next2").onclick = () => go(1);
let searchTimer;
function resetFilter(delay = 0) {
  clearTimeout(searchTimer);
  loadVersion++;
  page = 0;
  selected.clear();
  updSel();
  $("#bulkScope").value = "sel";
  searchTimer = setTimeout(loadPhotos, delay);
}
$("#view").onchange = () => resetFilter();
$("#sort").onchange = () => { page = 0; loadPhotos(); };
$("#search").oninput = () => resetFilter(300);
$("#approveConf").onclick = async () => {
  if (!await flushEdits() || !confirm("Schváliť spoľahlivo rozpoznané fotky vrátane tých mimo aktuálneho filtra? Presné a podobné kópie sa vynechajú.")) return;
  const r = await api("POST", "/api/photos/approve-confident");
  toast(`Počet schválených fotiek – ${r.updated}`);
  resetFilter();
};

function updSel() {
  $("#selcount").textContent = `${selected.size} vybraných`;
  $$("#grid .pc").forEach(d => {
    const checked = selected.has(Number(d.dataset.id));
    $(".selbox", d).checked = checked;
    d.classList.toggle("sel", checked);
  });
}
$("#selAll").onclick = () => { lastRows.filter(r => r.upload_status !== "uploading").forEach(r => selected.add(r.id)); updSel(); };
$("#selNone").onclick = () => { selected.clear(); updSel(); };
async function bulkScope(allowFilter = false) {
  if (!await flushEdits()) return;
  if ($("#bulkScope").value === "filter") {
    if (!allowFilter) return toast("Táto akcia funguje iba pre vybrané fotky.");
    return { filter: { view: $("#view").value, q: $("#search").value } };
  }
  if (!selected.size) return toast("Najprv vyberte fotky zaškrtnutím políčka na fotke.");
  return { ids: [...selected] };
}
async function bulkSet(set, label) {
  const sc = await bulkScope(true);
  if (!sc) return;
  if (sc.filter) {
    const params = new URLSearchParams({ ...sc.filter, size: 1 });
    const { total } = await api("GET", "/api/photos?" + params);
    if (!total) return toast("V tomto filtri nie sú žiadne fotky.");
    if (sc.filter.view !== $("#view").value || sc.filter.q !== $("#search").value ||
        !confirm(`Zmeniť ${label} pre všetky fotky v aktuálnom filtri (${total})?`)) return;
  }
  const r = await api("POST", "/api/photos/bulk", { ...sc, set });
  toast(`Počet upravených fotiek – ${r.updated}`);
  if ($("#view").value !== "all" || $("#search").value) { selected.clear(); updSel(); }
  loadPhotos();
}
$("#bulkSave").onclick = () => {
  const set = {};
  for (const k of ["place", "region", "loc_country", "plate_country", "lat", "lon", "taken_at", "make"]) {
    const input = $("#b_" + k);
    if (!input.reportValidity()) return;
    if (input.value.trim()) set[k] = input.type === "number" ? input.valueAsNumber : input.value.trim();
  }
  if (("lat" in set) !== ("lon" in set)) return toast("Vyplňte obe súradnice GPS.");
  if (!Object.keys(set).length) return toast("Vyplňte aspoň jedno pole.");
  bulkSet(set, Object.keys(set).map(k => $("#b_" + k).parentElement.firstChild.textContent.trim()).join(", "));
};
$("#bulkOk").onclick = () => bulkSet({ review: "ok" }, "stav na schválené");
$("#bulkSkip").onclick = () => bulkSet({ review: "skip" }, "stav na preskočené");
$("#bulkPending").onclick = () => bulkSet({ review: "pending" }, "stav na neskontrolované");
$("#bulkQueue").onclick = async () => {
  const sc = await bulkScope();
  if (!sc) return;
  const r = await api("POST", "/api/upload/enqueue", { mode: "ids", ids: sc.ids });
  toast(`Zaradené do fronty ${r.updated} z ${sc.ids.length}.` + (r.updated < sc.ids.length ?
    " Skontrolujte schválenie, ŠPZ, krajinu, duplicity a stav nahrávania." : ""));
  loadPhotos();
};
$("#bulkReanalyze").onclick = async () => {
  const sc = await bulkScope();
  if (!sc) return;
  await api("POST", "/api/analyze", { scope: "ids", ids: sc.ids });
  toast("Rozpoznávam vybrané fotky…");
};

async function loadMakes() {
  const m = await api("GET", "/api/makes");
  const common = ["Škoda", "Volkswagen", "Audi", "BMW", "Mercedes-Benz", "Opel", "Ford", "Renault", "Peugeot", "Citroën", "Toyota", "Hyundai", "Kia", "Dacia", "Fiat", "Seat", "Cupra", "Volvo", "Mazda", "Nissan", "Honda", "Suzuki", "Tesla", "Porsche", "Land Rover", "Jeep", "Mitsubishi", "Subaru", "Lexus", "MAN", "Scania", "DAF", "Iveco"];
  const all = [...new Set([...Object.keys(m), ...common])];
  $("#makesList").innerHTML = all.map((x) => `<option value="${esc(x)}">`).join("");
}

// ---------------- export ----------------
function fillExportCfg() { ["output_dir", "subfolder_pattern", "filename_pattern", "description_template"].forEach((k) => ($("#e_" + k).value = CFG[k] || "")); }
$("#saveExportCfg").onclick = async () => { ["output_dir", "subfolder_pattern", "filename_pattern", "description_template"].forEach((k) => (CFG[k] = $("#e_" + k).value)); await saveCfg(); };
$("#doExport").onclick = async () => { await $("#saveExportCfg").onclick(); await api("POST", "/api/export", { only_approved: $("#e_only_ok").checked, include_dups: $("#e_dups").checked, overwrite: $("#e_overwrite").checked }); toast("Export spustený"); };

// ---------------- nahrávanie ----------------
const up = (cmd, body) => api("POST", "/api/upload/" + cmd, body || {});
$("#upLogin").onclick = () => up("login").then(() => toast("Otváram prehliadač…"));
$("#upClose").onclick = () => up("close");
$("#goReview").onclick = () => {
  $("#view").value = "all"; $("#search").value = ""; page = 0;
  $('[data-tab="review"]').click();
};
$("#upInspect").onclick = () => up("inspect", { country: $("#inspectCountry").value }).then(() => toast("Otváram formulár bez fotky…"));
$("#upTest").onclick = async () => {
  if (!$("#testId").reportValidity()) return;
  const id = $("#testId").value;
  const photo = await api("GET", id ? "/api/photos/" + id : "/api/upload/sample");
  if (!photo?.id || !photo.plate || !photo.plate_country) return toast("Vyberte fotku s vyplnenou ŠPZ a krajinou.");
  if (confirm(`Pripojiť fotku #${photo.id} (${photo.plate_country} · ${photo.plate}) k formuláru na ${CFG.upload.base_url}? Stránka môže súbor spracovať už pri výbere. Aplikácia neklikne na Odoslať.`)) {
    await up("test_fill", { photo_id: photo.id });
  }
};
function startQueue(command) {
  if ($("#u_auto_submit").checked !== CFG.upload.auto_submit) return toast("Najprv uložte zvolený režim odosielania.");
  if (!CFG.upload.auto_submit || confirm(`Spustiť automatické odosielanie fotiek z fronty na ${CFG.upload.base_url}?`)) return up(command);
}
$("#upStart").onclick = () => startQueue("start");
$("#upResume").onclick = () => startQueue("resume");
$("#upPause").onclick = () => up("pause");
$("#upStop").onclick = () => up("stop");
$("#upSkip").onclick = () => up("skip");
$("#qApproved").onclick = async () => {
  const r = await api("POST", "/api/upload/enqueue", { mode: "approved" });
  toast(r.updated ? `Počet fotiek pridaných do fronty – ${r.updated}` : "Žiadne nové fotky. Skontrolujte schválenie, ŠPZ, krajinu a duplicity.");
};
$("#qFailed").onclick = async () => { const r = await api("POST", "/api/upload/enqueue", { mode: "failed" }); toast(`Znova zaradených ${r.updated}`); };
$("#qClear").onclick = async () => { if (!confirm("Vyprázdniť frontu? (nahrané ostanú nahrané)")) return; const r = await api("POST", "/api/upload/enqueue", { mode: "unqueue" }); toast(`Z fronty odobraných ${r.updated}`); };

const UP_KEYS = ["min_interval_s", "max_per_hour", "max_per_day", "browser_channel", "submit_selector", "success_selector", "success_url_regex", "error_selector", "add_path"];
function fillUpCfg() {
  UP_KEYS.forEach((k) => ($("#u_" + k).value = CFG.upload[k] ?? ""));
  $("#u_auto_submit").checked = !!CFG.upload.auto_submit; $("#u_skip_duplicates").checked = !!CFG.upload.skip_duplicates;
}
function readUpCfg() {
  UP_KEYS.forEach((k) => { const v = $("#u_" + k).value; CFG.upload[k] = ["min_interval_s", "max_per_hour", "max_per_day"].includes(k) ? Number(v) : v; });
  CFG.upload.auto_submit = $("#u_auto_submit").checked; CFG.upload.skip_duplicates = $("#u_skip_duplicates").checked;
}
$("#saveUpCfg").onclick = async () => {
  for (const el of $$('#tab-upload input[id^="u_"][type=number]')) if (!el.reportValidity()) return;
  readUpCfg();
  if (CFG.upload.auto_submit && !confirm("Zapnúť automatické odosielanie? Odporúčame najprv overiť „Skúšobné vyplnenie“ a niekoľko fotiek odoslať ručne. Dodržiavajte pravidlá PlatesMania.")) { CFG.upload.auto_submit = false; $("#u_auto_submit").checked = false; }
  await saveCfg();
};

const TYPES = ["file", "text", "type", "select", "checkbox", "click", "wait", "wait_for"];
function renderMap() {
  const tb = $("#mapTable tbody"); tb.innerHTML = "";
  CFG.upload.fields.forEach((f, i) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><input data-k="key" value="${esc(f.key)}"></td>
      <td><select data-k="type">${TYPES.map((t) => `<option ${t === f.type ? "selected" : ""}>${t}</option>`).join("")}</select></td>
      <td><input data-k="selector" value="${esc(f.selector)}"></td>
      <td><input data-k="value" value="${esc(f.value ?? (f.ms ?? ""))}"></td>
      <td><input type="checkbox" data-k="required" ${f.required ? "checked" : ""}></td>
      <td><input type="checkbox" data-k="enabled" ${f.enabled !== false ? "checked" : ""}></td>
      <td><button class="small" data-up>↑</button><button class="small danger" data-del>✕</button></td>`;
    $$("[data-k]", tr).forEach((el) => el.addEventListener("change", () => {
      const k = el.dataset.k; f[k] = el.type === "checkbox" ? el.checked : el.value;
      if (k === "value" && f.type === "wait") f.ms = Number(el.value) || 1000;
    }));
    $("[data-del]", tr).onclick = () => { CFG.upload.fields.splice(i, 1); renderMap(); };
    $("[data-up]", tr).onclick = () => { if (i > 0) { const a = CFG.upload.fields; [a[i - 1], a[i]] = [a[i], a[i - 1]]; renderMap(); } };
    tb.appendChild(tr);
  });
}
$("#mapAdd").onclick = () => { CFG.upload.fields.push({ key: "nove", type: "text", selector: "", value: "", required: false }); renderMap(); };
$("#mapSave").onclick = $("#saveUpCfg").onclick;

async function loadFormDump() {
  const d = await api("GET", "/api/upload/form");
  if (!d || !d.fields) return;
  if (!d.fields.some(f => f.type === "file")) {
    $("#formDump").textContent = "Posledná kontrola nenašla pole na fotku. Kliknite na Preskúmať formulár.";
    return;
  }
  const keys = CFG.upload.fields.map((f) => f.key);
  $("#formDump").innerHTML = `<p>Stránka: ${esc(d.url)} · ${esc(d.title)} · preskúmané ${esc(d.ts || "")}</p>
    <table class="dump"><thead><tr><th>Prvok</th><th>name / id</th><th>Popis v okolí</th><th>Možnosti</th><th>Selektor</th><th>Použiť pre</th></tr></thead><tbody>` +
    d.fields.filter(f => f.type !== "hidden" && f.selector).sort((a, b) => Number(b.visible) - Number(a.visible)).map((f, i) => `<tr>
      <td>${esc(f.tag)}${f.type ? " · " + esc(f.type) : ""}${f.visible ? "" : " <span class='badge'>skryté</span>"}</td>
      <td>${esc(f.name)}${f.id ? " / #" + esc(f.id) : ""}${f.placeholder ? "<br><i>" + esc(f.placeholder) + "</i>" : ""}${f.text ? "<br>„" + esc(f.text) + "“" : ""}</td>
      <td>${esc(f.label)}</td>
      <td>${f.option_count ? f.option_count + ": " + esc(f.options.join(", ")) : ""}</td>
      <td><code>${esc(f.selector)}</code></td>
      <td>${f.selector ? `<select data-sel="${esc(f.selector)}" data-tag="${esc(f.tag)}" data-type="${esc(f.type)}"><option value="">—</option>${keys.map((k) => `<option>${esc(k)}</option>`).join("")}<option value="__submit">tlačidlo odoslania</option></select>` : ""}</td></tr>`).join("") +
    `</tbody></table><p class="muted small">Po priradení kliknite „Uložiť mapovanie“.</p>`;
  $$("#formDump select[data-sel]").forEach((s) => s.onchange = () => {
    if (s.value === "__submit") { $("#u_submit_selector").value = s.dataset.sel; return; }
    const f = CFG.upload.fields.find((x) => x.key === s.value); if (!f) return;
    f.selector = s.dataset.sel;
    if (s.dataset.tag === "select") f.type = "select"; else if (s.dataset.type === "file") f.type = "file"; else if (s.dataset.tag === "textarea" || s.dataset.tag === "input") f.type = f.type === "select" ? "text" : f.type;
    renderMap(); toast(`Pole „${f.key}“ → ${f.selector}`);
  });
}

async function loadCheck() {
  const r = await api("GET", "/api/photos?view=failed&size=100");
  const el = $("#checkList");
  if (!r.rows.length) { el.innerHTML = `<p class="muted">Nič na overenie.</p>`; return; }
  el.innerHTML = "";
  r.rows.forEach((p) => {
    const d = document.createElement("div"); d.className = "checkitem";
    d.innerHTML = `<b>#${p.id} ${esc(p.plate)}</b> <span class="badge ${p.upload_status === "check" ? "warn" : "bad"}">${p.upload_status === "check" ? "overiť" : "chyba"}</span> <span class="muted small" style="flex:1">${esc(p.upload_error || "")}</span>
      ${p.upload_status === "check" ? `<button class="small" data-d="1">Nahrala sa</button>` : ""}<button class="small" data-d="0">Znova do fronty</button>`;
    $$("button", d).forEach((b) => b.onclick = async () => {
      const done = b.dataset.d === "1";
      if (!done && p.upload_status === "check" && !confirm(`Overili ste, že sa fotka #${p.id} na PlatesMania nenahrala? Opakovaním môže vzniknúť duplicita.`)) return;
      await api("POST", "/api/upload/resolve", { id: p.id, done });
      loadCheck();
    });
    el.appendChild(d);
  });
}

// ---------------- nastavenia ----------------
function fillSettings() {
  $("#s_lm_enabled").checked = CFG.lmstudio.enabled; $("#s_lm_url").value = CFG.lmstudio.url;
  const ms = $("#s_lm_model"); if (CFG.lmstudio.model && ![...ms.options].some((o) => o.value === CFG.lmstudio.model)) ms.add(new Option(CFG.lmstudio.model, CFG.lmstudio.model));
  ms.value = CFG.lmstudio.model || "";
  $("#useLm").checked = CFG.lmstudio.enabled;
  $("#s_gpu").checked = CFG.recognition.use_gpu; $("#s_tiles").checked = CFG.recognition.tile_fallback;
  $("#s_min_plate_conf").value = CFG.recognition.min_plate_conf; $("#s_min_country_conf").value = CFG.recognition.min_country_conf;
  $("#s_phash").value = CFG.duplicates.phash_threshold; $("#s_max_mb").value = CFG.max_upload_mb;
  $("#rawConfig").value = JSON.stringify(CFG, null, 2);
}
$("#saveSettings").onclick = async () => {
  for (const el of $$('#tab-settings input[type=number]')) if (!el.reportValidity()) return;
  CFG.lmstudio.enabled = $("#s_lm_enabled").checked; CFG.lmstudio.url = $("#s_lm_url").value; CFG.lmstudio.model = $("#s_lm_model").value;
  CFG.recognition.use_gpu = $("#s_gpu").checked; CFG.recognition.tile_fallback = $("#s_tiles").checked;
  CFG.recognition.min_plate_conf = Number($("#s_min_plate_conf").value); CFG.recognition.min_country_conf = Number($("#s_min_country_conf").value);
  CFG.duplicates.phash_threshold = Number($("#s_phash").value); CFG.max_upload_mb = Number($("#s_max_mb").value);
  await saveCfg();
};
$("#lmCheck").onclick = async () => {
  const r = await api("POST", "/api/lmstudio/check", { url: $("#s_lm_url").value.trim() });
  $("#lmResult").textContent = r.ok ? `✔ spojené, modely: ${r.models.length}` : `✖ ${r.error}`;
  const ms = $("#s_lm_model"); const cur = ms.value; ms.innerHTML = `<option value="">(aktuálne načítaný)</option>` + r.models.map((m) => `<option>${esc(m)}</option>`).join(""); ms.value = cur;
};
$("#saveRaw").onclick = async () => {
  let edited;
  try { edited = JSON.parse($("#rawConfig").value); } catch (e) { return toast("Neplatný JSON: " + e.message); }
  if (edited?.upload?.auto_submit && !CFG.upload.auto_submit && !confirm("Zapnúť automatické odosielanie?")) return;
  await saveCfg(edited);
};

async function saveCfg(edited = CFG) {
  try { CFG = await api("PUT", "/api/config", edited); }
  catch (e) { CFG = await api("GET", "/api/config"); throw e; }
  fillAll();
  toast("Uložené ✔");
}
function fillAll() { fillExportCfg(); fillUpCfg(); fillSettings(); }

$("#shutdown").onclick = async () => {
  if (!confirm("Vypnúť miestny server a zavrieť okno nahrávania? Fotky a stav fronty ostanú uložené.")) return;
  await api("POST", "/api/shutdown");
  clearTimeout(poll.timer);
  poll.stopped = true;
  $("main").innerHTML = '<div class="card"><h2>Aplikácia je vypnutá</h2>Teraz môžete zavrieť kartu. Aplikáciu opäť spustíte cez ikonu PlatesMania Tool alebo súbor start.bat.</div>';
  $("header").classList.add("hidden");
  $("#jobbar").classList.add("hidden");
};

(async function init() {
  CFG = await api("GET", "/api/config");
  COUNTRIES = await api("GET", "/api/countries");
  $("#inspectCountry").innerHTML = countryOptions("");
  $("#inspectCountry").options[0].text = "Podľa fotky";
  $$(".countrysel").forEach((s) => (s.innerHTML = countryOptions("")));
  fillAll();
  studio.init();
  poll();
})();
