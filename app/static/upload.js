// Nahrávanie na PlatesMania: spustenie, priebeh, overenie výsledku a nastavenie odosielania.
import {$, $$, api, app, ask, configure, duration, fillCountries, go, h, icon, isUploading, on, page, photosAcc, plate, setSaved,
        setText, swap, toast, when} from "./core.js";
import {askFolder} from "./places.js";

const el = id => document.getElementById(id);
const command = (name, body = {}) => api("POST", "/api/upload/" + name, body);
const STATES = {running: "Prebieha", waiting_user: "Čaká na vás", waiting_rate: "Čaká", paused: "Pozastavené", error: "Chyba"};

const RISK = ["Podmienky PlatesMania (bod 11a) zakazujú používať web robotom alebo iným automatizovaným spôsobom bez súhlasu prevádzkovateľa. Web môže za to zablokovať účet.",
  "O písomný súhlas môžete požiadať na info@platesmania.com. Pri režime, kde na Upload klikáte vy, zostáva kontrola aj odoslanie vo vašich rukách."];

// ---------- spustenie ----------
/** Nahrá pripravené fotky alebo iba zadané. Ďalšie formuláre sa otvárajú samy. */
export async function start(only) {
  const s = app.status;
  if (s?.upload.state === "paused" && !only) return command("resume").catch(() => {});
  if (app.cfg.upload.auto_submit && !only && !await ask({title: `Automaticky odoslať ${photosAcc(s.stats.ready)}?`,
    text: "Fotky, pri ktorých sa vyplní celý formulár, odošle nástroj bez vašej kontroly.", ok: "Odoslať automaticky"})) return;
  try {
    if (!only) await api("POST", "/api/upload/enqueue", {mode: "approved"});
    await command("start", only ? {only} : {});
  } catch { /* dôvod už ukázalo hlásenie */ }
}

/** Ručné overenie neistého pokusu. */
export async function resolve(photo, done) {
  if (!done && photo.upload_status === "check" && !await ask({title: "Fotka na webe naozaj nie je?",
    text: "Pozrite si svoje fotky na PlatesMania. Ak by tam už bola, opakovaním vznikne duplicita a tá porušuje pravidlá webu.", ok: "Nie je tam, skúsiť znova"})) return false;
  try {
    const result = await api("POST", "/api/upload/resolve", {id: photo.id, done});
    if (result.learned) toast("Ďakujem. Takéto nahratie nabudúce rozpoznám sám.", "ok");
    return true;
  } catch { return false; }
}

async function consent() {
  if (app.cfg.upload.auto_accepted) return true;
  if (!await ask({title: "Automatické odosielanie", text: RISK, danger: true, ok: "Zapnúť",
    agree: "Rozumiem, že môžem prísť o účet, a riziko beriem na seba."})) return false;
  await configure({upload: {auto_accepted: new Date().toISOString().slice(0, 10)}});
  return true;
}
export async function autoFolder() {
  if (isUploading(app.status) || app.status?.busy) return toast("Najprv dokončite prebiehajúcu úlohu.", "warn");
  try {
    if (!await consent()) return;
    const {folder} = await api("POST", "/api/pick-folder");
    if (!folder) return;
    const places = await askFolder(folder, "Odošlú sa fotky s istou ŠPZ, krajinou aj autom. Ostatné nájdete na kontrole.");
    if (!places) return;
    await api("POST", "/api/automation", {mode: app.cfg.lmstudio.enabled ? "ai" : "local", folder, recursive: el("autoRecursive").checked, publish: true, ...(places.length ? {places} : {})});
    go("pracovna");
  } catch { /* dôvod už ukázalo hlásenie */ }
}

// ---------- priebeh ----------
let panelKey = "", dismissedError = "";
function drawPanel({upload: u, stats, busy, job}) {
  const batch = u.batch?.active, active = isUploading({upload: u}) || u.state === "paused";
  const show = active || u.question || u.state === "error" && u.message !== dismissedError;
  const wait = u.next_in != null ? `Ďalšia fotka o ${duration(u.next_in)}` : "";
  const key = show && JSON.stringify([u.state, u.message, u.todo, u.question, u.dialog, u.run, u.batch, u.want, u.current_id, wait]);
  if (key === panelKey) return;
  panelKey = key;
  for (const box of $$("[data-upload-panel]")) {
    box.hidden = !show;
    if (!show) { box.replaceChildren(); continue; }
    const button = (label, fn, cls = "") => h("button", {class: cls, onclick: e => { e.target.disabled = true; fn().catch(() => {}).finally(() => { e.target.disabled = false; }); }}, label);
    if (u.question) {
      box.className = "upload-panel question";
      const answer = done => () => command("answer", {done});
      swap(box, h("div", null, h("b", null, `Nahrala sa fotka ${u.question.plate || "#" + u.question.id}?`),
        h("p", null, `Web ukázal stránku „${u.question.title || u.question.url}“. Odpoveď si zapamätám a nabudúce sa už nepýtam.`)),
        h("div.row", null, button("Áno, nahrala sa", answer(true), "primary"), button("Nie", answer(false))));
      continue;
    }
    const position = u.run?.total > 1 ? `${Math.min(u.run.done + 1, u.run.total)} / ${u.run.total}` : batch ? `${u.batch.total - u.batch.remaining} / ${u.batch.total}` : "";
    const todo = u.todo.length > 0;
    const title = u.dialog ? "Web sa na niečo pýta. Odpovedzte v okne PlatesMania." : wait || (u.want === "pause" && u.state !== "paused" ? "Pozastavujem…" : u.want === "stop" && active ? "Zastavujem…" : u.message);
    box.className = `upload-panel ${u.state}`;
    swap(box, h("span.pill", null, STATES[u.state] || u.state), h("div", null,
      h("b", null, title), position && h("span.muted", null, ` ${position}`),
      todo && h("ul", null, u.todo.map(t => h("li", null, t)))),
      h("div.row", null,
        u.state === "paused" ? button("Pokračovať", () => command("resume"), "primary") : "",
        active && u.state !== "paused" && u.current_id ? button("Preskočiť", () => command("skip")) : "",
        active && u.state !== "paused" && (u.run || batch) ? button("Pozastaviť", () => command("pause")) : "",
        active ? button("Zastaviť", () => command("stop"))
          : h("button.icon", {"aria-label": "Zavrieť", onclick: () => { dismissedError = u.message; panelKey = ""; drawPanel(app.status); }}, icon("close"))));
  }
  const batchDone = u.batch && !u.batch.active && !busy && job?.result?.publish;
  if (batchDone && drawPanel.batch !== job.id) {
    drawPanel.batch = job.id;
    toast(u.message, u.batch.review || u.batch.check ? "warn" : "ok");
  }
}
let lastState = "";
function announce({upload: u}) {
  if (lastState && lastState !== u.state && u.state === "idle" && u.message.startsWith("Hotovo")) toast(u.message, "ok");
  lastState = u.state;
}

/** Približné trvanie v sekundách podľa odstupu a limitov automatického odosielania. */
function pace(n, {min_interval_s, max_per_hour, max_per_day}) {
  const step = min_interval_s + 6;  // Otvorenie a vyplnenie formulára trvá niekoľko sekúnd.
  const hour = Math.min(max_per_hour || Infinity, 3600 / step), day = Math.min(max_per_day || Infinity, 24 * hour);
  const days = Math.floor((n - 1) / day), rest = n - days * day;
  return Math.round(days * 86400 + (rest > hour ? rest / hour * 3600 : rest * step));
}
/** Dlhý čas stačí v dňoch a hodinách. */
const about = s => s >= 86400 ? `${Math.floor(s / 86400)} d ${Math.round(s % 86400 / 3600)} h` : duration(s >= 3600 ? Math.round(s / 60) * 60 : s);
function paceText({stats, upload: u}) {
  const n = stats.ready, {upload} = app.cfg;
  if (upload.auto_submit) return `Za poslednú hodinu ${u.hour} z ${u.max_per_hour || "∞"}, za deň ${u.day} z ${u.max_per_day || "∞"}.`
    + (n > 1 ? ` Pripravené fotky (${n.toLocaleString("sk")}) sa pri tomto tempe odošlú približne za ${about(pace(n, upload))}.` : "");
  return u.hour >= 5 ? `Za poslednú hodinu ste nahrali ${u.hour}.` + (n > 1 ? ` Pripravené fotky (${n.toLocaleString("sk")}) pri tomto tempe zaberú približne ${about(n / u.hour * 3600)}.` : "") : "";
}

// ---------- stránka Nahrávanie ----------
const isHere = () => page() === "nahravanie";
let listKey = "";
async function drawLists(force) {
  const s = app.status?.stats || {};
  const key = [s.attention, s.uploaded, s.upload_failed, app.status?.upload.state].join();
  if (!isHere() || !force && key === listKey) return;
  listKey = key;
  const [problems, history] = await Promise.all([api("GET", "/api/photos?view=attention&size=60&sort=new", null, true),
    api("GET", "/api/upload/history?limit=40", null, true)]).catch(() => []);
  if (!problems) return;
  const again = async () => { listKey = ""; await drawLists(true); };
  swap(el("problems"), (problems.rows.length ? problems.rows.map(p => h("div.entry", null,
    h("a", {href: "#pracovna/" + p.id}, h("img", {src: `/api/photos/${p.id}/thumb?v=${p.mtime}`, alt: `Fotka #${p.id}`, loading: "lazy"})),
    h("div", null, plate(p.plate_country, p.pretty), h("small", null, p.upload_error || "")),
    h("div.row", null, p.upload_status === "check" && h("button.small", {onclick: async () => { if (await resolve(p, true)) again(); }}, "Nahrala sa"),
      h("button.small", {onclick: async () => { if (await resolve(p, false)) again(); }}, p.upload_status === "check" ? "Nenahrala sa" : "Skúsiť znova"))))
    : [h("p.muted", null, "Všetko je v poriadku.")]));
  const names = {done: ["ok", "nahraná"], check: ["warn", "overiť"], failed: ["bad", "nepodarilo sa"], skipped: ["", "preskočená"], review: ["warn", "na kontrolu"]};
  swap(el("history"), (history.length ? history.map(e => h("div.entry", null,
    h("time", null, when(e.ts)), h("span", {class: "tag " + (names[e.status]?.[0] || "")}, names[e.status]?.[1] || e.status),
    e.photo_id ? h("a", {href: "#pracovna/" + e.photo_id}, e.pretty || "#" + e.photo_id) : h("span", null, "odobraná fotka"),
    /^https?:/.test(e.message || "") ? h("a", {href: e.message.split(" ")[0], target: "_blank", rel: "noreferrer", "aria-label": "Otvoriť na webe", title: "Otvoriť na webe"}, icon("link")) : h("small", null, e.status === "done" ? "" : e.message)))
    : [h("p.muted", null, "Zatiaľ nič.")]));
}

function drawMode(force) {
  const u = app.cfg.upload;
  for (const r of $$("[name=mode]")) r.checked = (r.value === "auto") === u.auto_submit;
  el("limits").hidden = !u.auto_submit;
  el("autoRisk").hidden = !u.auto_submit;
  setText(el("autoRisk"), `Automatické odosielanie ste zapli na vlastné riziko (potvrdené ${when(u.auto_accepted)}). Bez súhlasu PlatesMania môže viesť k zablokovaniu účtu.`);
  for (const k of ["min_interval_s", "max_per_hour", "max_per_day", "browser_channel", "submit_selector", "success_selector", "success_url_regex", "error_selector", "add_path"]) setSaved(el("u_" + k), u[k], force);
  el("u_skip_duplicates").checked = u.skip_duplicates;
}
function drawStatus(s) {
  const u = s.upload, active = isUploading(s);
  drawPanel(s);
  announce(s);
  const mark = el("uploadMark");
  mark.hidden = !u.question && u.state !== "waiting_user" && !s.stats.attention;
  setText(mark, u.question || u.state === "waiting_user" ? "!" : s.stats.attention);
  for (const id of ["upLogin", "upTest", "upInspect", "autoFolder2"]) el(id).disabled = active || s.busy && id === "autoFolder2";
  el("upClose").hidden = !u.browser_open;
  el("upClose").disabled = active;
  el("upStart").hidden = active || u.state === "paused" || !s.stats.ready;
  setText($("span", el("upStart")), `Nahrať ${photosAcc(s.stats.ready)}`);
  setText(el("limitInfo"), paceText(s));
  const log = el("log"), bottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
  setText(log, u.log.join("\n") || "Tu uvidíte priebeh nahrávania.");
  if (bottom) log.scrollTop = log.scrollHeight;
  drawLists();
}

// ---------- vlastné polia ----------
const TYPES = {text: "text", type: "písať po znakoch", select: "zoznam", checkbox: "políčko", file: "súbor", click: "klik", wait: "čakať (ms)", wait_for: "čakať na prvok"};
let map = [];
function drawMap() {
  $("#mapTable tbody").replaceChildren(...map.map((f, i) => {
    const input = (key, value, props) => h("td", null, h("input", {value: value ?? "", "aria-label": key, onchange: e => {
      f[key] = e.target.value;
      if (key === "value" && f.type === "wait") f.ms = Number(e.target.value) || 1000;
    }, ...props}));
    const check = (key, on) => h("td", null, h("input", {type: "checkbox", checked: on, "aria-label": key, onchange: e => { f[key] = e.target.checked; }}));
    return h("tr", null, input("key", f.key), h("td", null, h("select", {"aria-label": "type", onchange: e => { f.type = e.target.value; }},
      Object.entries(TYPES).map(([k, name]) => h("option", {value: k, selected: k === f.type}, name)))),
      input("selector", f.selector), input("value", f.value ?? f.ms), check("required", f.required), check("enabled", f.enabled !== false),
      h("td", null, h("button.small", {onclick: () => { map.splice(i, 1); drawMap(); }}, "Odobrať")));
  }));
}
async function drawForm() {
  const d = await api("GET", "/api/upload/form", null, true).catch(() => null);
  if (!d?.fields) return el("formDump").replaceChildren(h("p.muted", null, "Formulár ste zatiaľ nepreskúmali."));
  el("formDump").replaceChildren(h("p.muted", null, `${d.url} · ${when(d.ts)} · ${d.fields.length} prvkov`), h("table", null,
    h("thead", null, h("tr", null, ["Prvok", "Popis", "Možnosti", "Selektor"].map(t => h("th", null, t)))),
    h("tbody", null, d.fields.filter(f => f.selector).sort((a, b) => b.visible - a.visible).map(f => h("tr", null,
      h("td", null, [f.tag, f.type].filter(Boolean).join(" "), f.visible ? "" : h("small", null, " skryté")),
      h("td", null, f.label || f.placeholder || f.text), h("td", null, f.option_count ? `${f.option_count}: ${f.options.slice(0, 8).join(", ")}` : ""),
      h("td", null, h("code", null, f.selector)))))));
}

export function enter() {
  drawMode(true);
  map = structuredClone(app.cfg.upload.fields);
  drawMap();
  drawForm();
  return drawLists(true);
}

export function init() {
  drawMode();
  on("status", drawStatus);
  on("config", () => drawMode());
  let form;
  on("status", s => { if (form !== undefined && form !== s.upload.form_ts && isHere()) drawForm(); form = s.upload.form_ts; });
  fillCountries(el("inspectCountry"), "Podľa fotky");
  for (const r of $$("[name=mode]")) r.onchange = async () => {
    try {
      const auto = r.value === "auto";
      if (auto && !await consent()) return drawMode();
      await configure({upload: {auto_submit: auto}});
    } catch { drawMode(); }
  };
  for (const input of $$("#limits input, #u_browser_channel, #u_skip_duplicates")) input.onchange = async () => {
    if (!input.reportValidity()) return;
    const value = input.type === "checkbox" ? input.checked : input.type === "number" ? Number(input.value) : input.value;
    await configure({upload: {[input.id.slice(2)]: value}}).then(() => toast("Uložené", "ok")).catch(() => drawMode(true));
  };
  el("upStart").onclick = () => start();
  el("upLogin").onclick = () => command("login").then(() => toast("Otváram okno na prihlásenie…")).catch(() => {});
  el("upClose").onclick = () => command("close").catch(() => {});
  el("autoFolder2").onclick = autoFolder;
  el("upTest").onclick = async () => {
    try {
      const id = Number(el("testId").value), photo = id ? await api("GET", "/api/photos/" + id) : await api("GET", "/api/upload/sample");
      if (!photo?.id || !photo.plate || !photo.plate_country) return toast("Vyberte fotku s vyplnenou ŠPZ a krajinou.", "warn");
      if (await ask({title: `Skúšobne vyplniť ${photo.plate}?`, text: "Fotka sa pripojí k formuláru na webe. Web ju môže spracovať už pri výbere, nástroj však na Upload neklikne.", ok: "Vyplniť"}))
        await command("test_fill", {photo_id: photo.id});
    } catch { /* dôvod už ukázalo hlásenie */ }
  };
  el("upInspect").onclick = () => command("inspect", {country: el("inspectCountry").value || null}).catch(() => {});
  el("mapAdd").onclick = () => { map.push({key: "nove", type: "text", selector: "", value: "", required: false}); drawMap(); };
  el("mapSave").onclick = () => {
    const values = Object.fromEntries(["submit_selector", "success_selector", "success_url_regex", "error_selector", "add_path"].map(k => [k, el("u_" + k).value]));
    configure({upload: {...values, fields: map}}).then(() => toast("Polia sú uložené", "ok")).catch(() => {});
  };
}
