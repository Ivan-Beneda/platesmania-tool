// Knižnica: hľadanie, výber a hromadné zmeny.
import {$, $$, api, app, ask, fillCountries, go, h, icon, on, page, photos, photosAcc, placePicker, plate, setSaved, setText, swap, toast, when} from "./core.js";
import {approveMany, approveSure, recognizeAgain} from "./studio.js";

const el = id => document.getElementById(id);
const SIZE = 60;
let rows = [], total = 0, at = 0, version = 0, selected = new Set(), anchor = null, all = false, seen = "";

const filter = () => ({view: el("libView").value, q: el("libSearch").value.trim()});
const scope = () => all ? {filter: filter()} : {ids: [...selected]};
const chosen = () => all ? total : selected.size;

const STATUS = {queued: ["ok", "pripravená"], uploading: ["info", "nahráva sa"], done: ["ok", "nahraná"], failed: ["bad", "nepodarilo sa"], check: ["warn", "overiť nahratie"], skipped: ["", "preskočená"]};
function card(r) {
  const [kind, label] = r.review === "skip" ? ["", "vyradená"] : STATUS[r.upload_status] || (r.stage === "error" ? ["bad", "chyba"] : r.stage !== "analyzed" ? ["", "nerozpoznaná"] : [r.level, {bad: "treba opraviť", warn: "na overenie"}[r.level] || "na schválenie"]);
  const issues = ["none", "failed"].includes(r.upload_status) && r.stage === "analyzed" && r.review !== "skip" ? r.checks.filter(c => c.level === "bad" || c.level === "warn") : [];
  return h("article", {"data-id": r.id, class: all || selected.has(r.id) ? "selected" : ""},
    h("a", {href: "#pracovna/" + r.id, onclick: e => { if (e.ctrlKey || e.metaKey || e.shiftKey) { e.preventDefault(); toggle(r.id, e.shiftKey); } }},
      h("img", {src: `/api/photos/${r.id}/thumb?v=${r.mtime}`, alt: `Fotka #${r.id}`, loading: "lazy"}), h("span", {class: "tag " + kind}, label)),
    h("label", {title: "Vybrať"}, h("input", {type: "checkbox", checked: all || selected.has(r.id), "aria-label": `Vybrať fotku #${r.id}`, onclick: e => { e.stopPropagation(); toggle(r.id, e.shiftKey); }})),
    h("div", null, plate(r.plate_country, r.pretty), h("b", null, [r.make, r.model].filter(Boolean).join(" ") || "Neznáme auto"),
      h("small", null, [r.place, when(r.taken_at).split(" ").slice(0, 3).join(" ")].filter(Boolean).join(" · ") || `#${r.id}`),
      issues.length > 0 && h("small.issue", {title: issues.map(c => c.text).join("\n")}, issues[0].text + (issues.length > 1 ? ` a ďalšie ${issues.length - 1}` : ""))));
}
export async function load(reset) {
  if (reset) { at = 0; clear(); }
  const n = ++version;
  const data = await api("GET", "/api/photos?" + new URLSearchParams({...filter(), sort: el("libSort").value, page: at, size: SIZE})).catch(() => null);
  if (!data || n !== version) return;
  ({rows, total} = data);
  const pages = Math.max(1, Math.ceil(total / SIZE));
  if (at >= pages) { at = pages - 1; return load(); }
  swap(el("grid"), rows.length ? rows.map(card) : h("p.muted", null, filter().q || filter().view !== "all" ? "Tomuto výberu nezodpovedá žiadna fotka." : "Knižnica je zatiaľ prázdna. Fotky pridáte v Pracovni."));
  setText(el("libCount"), photos(total));
  setSaved(el("libPage"), at + 1);
  el("libPage").max = pages;
  setText(el("libPages"), `z ${pages.toLocaleString("sk")}`);
  el("pager").hidden = pages < 2;
  el("libPrev").disabled = !at;
  el("libNext").disabled = at + 1 >= pages;
  drawSelection();
}

// ---------- výber ----------
function toggle(id, range) {
  if (all) { all = false; selected = new Set(rows.map(r => r.id)); }
  const ids = rows.map(r => r.id), on = !selected.has(id);
  const [a, b] = range && anchor && ids.includes(anchor) ? [ids.indexOf(anchor), ids.indexOf(id)].sort((x, y) => x - y) : [ids.indexOf(id), ids.indexOf(id)];
  for (const i of ids.slice(a, b + 1)) on ? selected.add(i) : selected.delete(i);
  anchor = id;
  drawSelection();
}
function clear() { selected.clear(); all = false; anchor = null; drawSelection(); }
function drawSelection() {
  const n = chosen();
  el("selection").hidden = !n;
  setText(el("selCount"), `Vybrané: ${n.toLocaleString("sk")}`);
  const whole = rows.every(r => selected.has(r.id));
  el("selAll").hidden = all || whole && total <= rows.length;
  setText(el("selAll"), whole ? `Vybrať všetkých ${total.toLocaleString("sk")}` : "Vybrať celú stranu");
  for (const a of $$("#grid article")) {
    const on = all || selected.has(Number(a.dataset.id));
    a.classList.toggle("selected", on);
    $("input", a).checked = on;
  }
}

// ---------- hromadné zmeny ----------
async function bulk(set, text) {
  try {
    const {updated, waiting} = await api("POST", "/api/photos/bulk", {...scope(), set});
    toast(`${text}: ${updated.toLocaleString("sk")}.` + (waiting ? ` Ešte sa rozpoznáva ${photos(waiting)}, tie zostali bez zmeny.` : ""), waiting ? "warn" : "ok");
    await load(true);
  } catch { /* dôvod už ukázalo hlásenie */ }
}
async function editMany() {
  const input = (name, label, props = {}) => h("label", null, label, h("input", {name, autocomplete: "off", ...props}));
  const place = input("place", "Miesto", {placeholder: "Mesto alebo obec"}), select = h("select", {name: "plate_country"});
  let picked = null;
  fillCountries(select, "Bez zmeny");
  placePicker($("input", place), p => { picked = p; });
  const content = h("div.pair", null, place, input("taken_at", "Dátum a čas", {type: "datetime-local"}), h("label", null, "Krajina ŠPZ", select),
    input("make", "Výrobca", {list: "makes"}), input("model", "Model"), input("generation", "Generácia"), input("plate_region", "Štát alebo región na značke"),
    h("label.wide", null, "Popis na PlatesMania", h("textarea", {name: "description", rows: 2})));
  if (!await ask({title: `Upraviť ${photosAcc(chosen())}`, text: "Zmenia sa iba polia, ktoré vyplníte.", ok: "Uložiť zmeny", content})) return;
  const set = {};
  for (const i of $$("input, select, textarea", content)) if (i.value.trim()) set[i.name] = i.value.trim();
  if (set.place && picked?.place === set.place) Object.assign(set, {region: picked.region || null, loc_country: picked.loc_country, lat: picked.lat, lon: picked.lon});
  if (Object.keys(set).length) await bulk(set, "Upravené fotky");
}
const approve = request => request.then(() => load(true)).catch(() => { /* dôvod už ukázalo hlásenie */ });

export const enter = () => load();

export function init() {
  on("status", s => {
    const key = [s.job?.state, s.stats.total, s.stats.todo, s.stats.ready, s.stats.uploaded, s.stats.attention].join();
    if (seen && key !== seen && page() === "kniznica" && !chosen()) load();
    seen = key;
  });
  let timer;
  el("libSearch").oninput = () => { clearTimeout(timer); timer = setTimeout(() => load(true), 250); };
  el("libView").onchange = el("libSort").onchange = () => load(true);
  el("libPrev").onclick = () => { at--; load(); scrollTo(0, 0); };
  el("libNext").onclick = () => { at++; load(); scrollTo(0, 0); };
  el("libPage").onchange = e => { e.target.dataset.saved = e.target.value; at = Math.max(1, Math.min(Number(e.target.value) || 1, Number(e.target.max))) - 1; load(); scrollTo(0, 0); };
  el("approveSure").onclick = () => approve(approveSure());
  el("selAll").onclick = () => { if (rows.every(r => selected.has(r.id))) all = true; else for (const r of rows) selected.add(r.id); drawSelection(); };
  el("selNone").onclick = clear;
  el("selEdit").onclick = editMany;
  el("selApprove").onclick = () => approve(approveMany(scope(), "Nič sa neschválilo."));
  el("selSkip").onclick = () => bulk({review: "skip"}, "Vyradené fotky");
  el("selBack").onclick = () => bulk({review: "pending"}, "Vrátené na kontrolu");
  el("selRead").onclick = () => recognizeAgain({...scope(), refresh: true}).then(clear).catch(() => {});
  el("selRemove").onclick = async () => {
    if (!await ask({title: `Odobrať ${photosAcc(chosen())} z knižnice?`, text: "Súbory na disku zostanú. Zadané údaje sa stratia. Už nahrané fotky sa neodoberú, aby sa nedali omylom nahrať znova.", ok: "Odobrať", danger: true})) return;
    try {
      const {removed} = await api("POST", "/api/photos/remove", scope());
      toast(`Odobrané fotky: ${removed.toLocaleString("sk")}`, "ok");
      await load(true);
    } catch { /* dôvod už ukázalo hlásenie */ }
  };
  document.addEventListener("keydown", e => {
    if (page() !== "kniznica" || $("dialog[open]")) return;
    if (e.key === "Escape" && chosen()) clear();
    if (e.key === "a" && (e.ctrlKey || e.metaKey) && !e.target.matches("input[type=search]")) { e.preventDefault(); for (const r of rows) selected.add(r.id); drawSelection(); }
  });
}
