// Nástroje a Nastavenia. Zmeny sa ukladajú hneď.
import {$, $$, api, app, ask, configure, count, fillCountries, h, icon, on, page, photos, setSaved, setText, stopPolling, swap, toast, when} from "./core.js";
import {recognizeAgain, watchFolder} from "./studio.js";

const el = id => document.getElementById(id);
const get = path => path.split(".").reduce((value, key) => value?.[key], app.cfg);
const nest = (path, value) => path.split(".").reduceRight((inner, key) => ({[key]: inner}), value);

// ---------- nastavenia ----------
function fill(force) {
  for (const input of $$("[data-cfg]")) {
    const value = get(input.dataset.cfg);
    if (input.type === "checkbox") input.checked = value;
    else {
      if (input.id === "lmModel" && value && ![...input.options].some(o => o.value === value)) input.add(new Option(value, value));
      setSaved(input, value ?? "", force);
    }
  }
  for (const key of ["output_dir", "subfolder_pattern", "filename_pattern", "description_template"]) setSaved(el("e_" + key), app.cfg[key], force);
  el("rawConfig").value = JSON.stringify(app.cfg, null, 2);
  setText(el("watchFolder"), app.cfg.automation.watch_folder || "Nie je vybraný");
  el("watchOff").hidden = !app.cfg.automation.watch_folder;
}
let hide;
async function save(changes) {
  try {
    await configure(changes);
    clearTimeout(hide);
    setText(el("saved"), "Uložené");
    hide = setTimeout(() => setText(el("saved"), ""), 2500);
  } catch { fill(true); }
}

async function drawLearned() {
  const items = await api("GET", "/api/learned", null, true).catch(() => []);
  const kinds = {};
  for (const i of items) (kinds[i.label] ||= []).push(i);
  el("learned").replaceChildren(...(items.length ? Object.entries(kinds).map(([label, list]) => h("details", null, h("summary", null, `${label} `, h("small", null, list.length)),
    list.map(i => h("div.entry", null, h("span", null, i.text), h("small", null, `${i.uses}×`),
      h("button.small", {onclick: async () => { await api("DELETE", "/api/learned", {kind: i.kind, key: i.key}); drawLearned(); }}, "Zmazať")))))
    : [h("p.muted", null, "Zatiaľ nič. Začne sa učiť pri prvej nahratej fotke.")]));
}
async function drawHardware() {
  const {pc, vehicle} = await api("GET", "/api/automation/hardware", null, true).catch(() => ({}));
  if (!pc) return;
  const gpu = pc.gpu_name ? `${pc.gpu_name}${pc.vram_mb ? ` (${Math.round(pc.vram_mb / 1024)} GB)` : ""}` : "";
  setText(el("hardware"), [pc.gpu ? `Beží na karte ${gpu}.` : pc.ready ? "Beží na procesore." : gpu ? `Dostupná karta ${gpu}.` : "Používa procesor.",
    pc.reason, vehicle.ready ? "" : "Model na rozpoznanie áut chýba. Spustite start.bat, doinštaluje sa."].filter(Boolean).join(" "));
}

// ---------- nástroje ----------
const STATS = [["total", "Všetky fotky"], ["not_analyzed", "Čakajú na rozpoznanie"], ["todo", "Na kontrolu"], ["ready", "Pripravené"], ["uploaded", "Nahrané"],
  ["attention", "Treba vyriešiť"], ["skipped", "Vyradené"], ["dups", "Duplicity"], ["same_plate", "Rovnaká ŠPZ"], ["with_gps", "So súradnicami"], ["exported", "Exportované"], ["errors", "Chyby spracovania"]];
function drawTools(s) {
  const waiting = s.stats.not_analyzed;
  for (const id of ["readNew", "readMissing", "readAll", "findDups", "doExport", "renameFiles", "renameBack"]) el(id).disabled = s.busy;
  el("renameBack").hidden = !s.stats.renamed;
  setText(el("renameBack"), `Vrátiť pôvodné názvy (${s.stats.renamed.toLocaleString("sk")})`);
  el("readNew").disabled ||= !waiting;
  setText(el("readNew"), waiting ? `Dokončiť nerozpoznané (${waiting})` : "Dokončiť nerozpoznané");
  if (page() === "nastroje") swap(el("stats"), STATS.filter(([k]) => s.stats[k] || k === "total").map(([k, label]) => h("div", null, h("dt", null, label), h("dd", null, s.stats[k].toLocaleString("sk")))));
}

export function enter(_id, name) {
  fill(true);
  if (name === "nastavenia") { drawLearned(); drawHardware(); }
  if (app.status) drawTools(app.status);
}

export function init() {
  fillCountries($("[data-cfg=home_country]"), "Neurčené");
  fill();
  setText(el("version"), `Verzia ${app.options.version}`);
  on("config", () => fill());
  on("status", drawTools);
  on("job", () => { if (page() === "nastavenia") drawHardware(); });
  for (const input of $$("[data-cfg]")) input.addEventListener("change", () => {
    if (!input.reportValidity()) return;
    save(nest(input.dataset.cfg, input.type === "checkbox" ? input.checked : input.type === "number" ? Number(input.value) : input.value.trim()));
  });
  el("watchPick").onclick = watchFolder;
  el("watchOff").onclick = () => save({automation: {watch_folder: ""}});
  el("lmCheck").onclick = async e => {
    e.target.disabled = true;
    setText(el("lmResult"), "Skúšam…");
    const r = await api("POST", "/api/lmstudio/check", {url: $("[data-cfg='lmstudio.url']").value.trim()}).catch(() => null);
    e.target.disabled = false;
    setText(el("lmResult"), !r ? "" : r.ok ? r.message || "Spojené" : r.error || r.message);
    if (!r?.models?.length) return;
    const select = el("lmModel"), value = select.value;
    select.replaceChildren(new Option("Vybrať automaticky", ""), ...r.models.map(m => new Option(m, m)));
    select.value = value;
  };
  el("saveRaw").onclick = () => {
    let data;
    try { data = JSON.parse(el("rawConfig").value); } catch (e) { return toast("Text nie je platný JSON. " + e.message, "bad"); }
    save(data);
  };
  el("shutdown").onclick = async () => {
    const busy = app.status?.busy;
    if (!await ask({title: "Ukončiť aplikáciu?", text: ["Zavrie sa aj okno nahrávania. Fotky, údaje a poradie zostanú uložené.",
      busy && "Prebiehajúca úloha sa zastaví. Rozpoznávanie budete môcť po spustení dokončiť."], ok: "Ukončiť", danger: true})) return;
    try {
      if (busy) await api("POST", "/api/job/cancel");
      for (let i = 0; busy && i < 120 && (await api("GET", "/api/status")).busy; i++) await new Promise(done => setTimeout(done, 500));
      await api("POST", "/api/shutdown");
    } catch { return; }
    stopPolling();
    $("header").hidden = $("#job").hidden = true;
    $("main").replaceChildren(h("div.card.end", null, h("h1", null, "Aplikácia je vypnutá"), h("p", null, "Kartu môžete zavrieť. Znova ju spustíte ikonou PlatesMania Tool.")));
  };

  for (const key of ["output_dir", "subfolder_pattern", "filename_pattern", "description_template"]) el("e_" + key).onchange = e => save({[key]: e.target.value.trim()});
  el("doExport").onclick = () => api("POST", "/api/export", {only_approved: el("e_only_ok").checked, include_dups: el("e_dups").checked, overwrite: el("e_overwrite").checked}).catch(() => {});
  el("readNew").onclick = () => recognizeAgain({scope: "new"}).catch(() => {});
  el("readMissing").onclick = () => recognizeAgain({scope: "missing"}).catch(() => {});
  el("readAll").onclick = async () => {
    if (await ask({title: "Znova rozpoznať neschválené fotky?", text: "Údaje, ktoré ste zadali sami, zostanú. Ostatné sa určia nanovo.", ok: "Rozpoznať"})) recognizeAgain({scope: "all", refresh: true}).catch(() => {});
  };
  el("findDups").onclick = () => api("POST", "/api/duplicates").catch(() => {});
  el("renameFiles").onclick = async () => {
    const {stats} = app.status;
    if (await ask({title: "Premenovať pôvodné súbory?", text: [`Podľa ŠPZ sa premenujú súbory schválených fotiek (${stats.approved.toLocaleString("sk")}) priamo v priečinkoch, kde ich máte.`,
      "Ak ich podľa názvu používa aj iný program, napríklad katalóg fotiek, prestane ich nachádzať."], ok: "Premenovať"})) api("POST", "/api/rename", {}).catch(() => {});
  };
  el("renameBack").onclick = () => api("POST", "/api/rename", {back: true}).catch(() => {});
}
