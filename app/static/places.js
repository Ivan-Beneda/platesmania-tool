// Jedno miesto pre viac fotiek: pri pridávaní priečinka aj dodatočne podľa dní alebo priečinkov.
import {api, ask, h, photos, placePicker, toast, when} from "./core.js";

let recent = [];  // Pri ďalšom dni býva miesto často rovnaké, preto sa naposledy použité ponúknu hneď.
const remember = p => { recent = [p, ...recent.filter(r => r.place !== p.place || r.loc_country !== p.loc_country)].slice(0, 6); };
const loadRecent = async () => { recent = await api("GET", "/api/places/recent", null, true).catch(() => recent); };

/** Pole, ktoré si k vybranému miestu pamätá aj región, krajinu a súradnice. */
function field(label, start, props = {}) {
  const input = h("input", {autocomplete: "off", placeholder: "Mesto alebo obec", value: start?.place, ...props});
  let picked = start;
  placePicker(input, p => { picked = p; remember(p); }, () => recent);
  return {
    box: h("label", null, label, input),
    value() {
      const text = input.value.trim();
      if (!text || picked?.place !== text) return text ? {place: text} : null;
      return Object.fromEntries(["place", "region", "loc_country", "lat", "lon"].map(k => [k, picked[k] ?? null]));
    }};
}
/** Skupiny fotiek s vlastným miestom. describe vráti, čo sa o skupine ukáže. */
function table(groups, describe) {
  const rows = groups.map(g => [g, field("", g.place, {"aria-label": "Miesto"})]);
  return {el: h("div.groups", null, rows.map(([g, f]) => h("div.group", null, describe(g), f.box))),
    items: common => rows.map(([g, f]) => ({key: g.key, ...(f.value() || common)})).filter(i => i.place)};
}

/** Čo sa pridá a kde to bolo odfotené. Vráti miesta pre priečinky, alebo null, ak si to používateľ rozmyslel. */
export async function askFolder(folder, text = "") {
  const [info] = await Promise.all([api("POST", "/api/folder", {folder}), loadRecent()]);
  if (!info.total) return toast("V priečinku nie sú fotky JPG, PNG, HEIC, WebP ani TIFF.", "warn"), null;
  if (!info.fresh) return toast("Všetky fotky z tohto priečinka už v knižnici máte."), null;
  const several = info.groups.length > 1;
  const common = field("Kde ste fotili?", several ? info.place : info.groups[0].place);
  const list = several && table(info.groups, g => h("div", null, h("b", {title: g.key}, g.name === "." ? "Priamo v priečinku" : g.name), h("small", null, photos(g.count))));
  const content = h("div.stack", null, common.box, h("p.muted", null, "Platí pre fotky bez GPS. Miesto môžete doplniť aj neskôr."),
    list && h("details", {open: info.groups.some(g => g.place)}, h("summary", null, `Iné miesto pre podpriečinky (${info.groups.length})`), list.el));
  const known = info.total - info.fresh;
  if (!await ask({title: `Pridať ${photos(info.fresh)}?`, text: [info.folder, known && `Ďalších ${known.toLocaleString("sk")} už v knižnici máte.`, text],
    ok: "Pridať", content, wide: several})) return null;
  const all = common.value();
  return [...(all ? [{key: info.folder, ...all}] : []), ...(list ? list.items(null) : [])];
}

const day = key => key ? new Date(key + "T12:00").toLocaleDateString("sk", {weekday: "long", day: "numeric", month: "long", year: "numeric"}) : "Bez dátumu z fotoaparátu";
const range = ({from, to}) => !from ? "" : from === to ? when(from)
  : `${from.slice(0, 4) === to.slice(0, 4) ? when(from).replace(/ \d{4}$/, "") : when(from)} – ${when(to)}`;

/** Doplnenie miesta fotkám, ktoré ho nemajú. Jeden riadok platí pre celý deň alebo priečinok. next ponúkne ďalší krok. */
export async function fillPlaces(next) {
  const content = h("div.stack");
  let by = "", list, common;
  const draw = async wanted => {
    const data = await api("GET", "/api/places/missing?by=" + wanted);
    by = data.by;
    const tab = (name, label) => h("button", {type: "button", "aria-pressed": String(by === name), onclick: () => draw(name).catch(() => {})}, label);
    common = field("Rovnaké miesto pre všetky nevyplnené");
    list = table(data.groups, g => [h("span.samples", null, g.samples.map(id => h("img", {src: `/api/photos/${id}/thumb`, alt: "", loading: "lazy"}))),
      h("div", null, h("b", {title: g.key}, by === "day" ? day(g.key) : g.key.split(/[\\/]/).at(-1)),
        h("small", null, [photos(g.count), by === "folder" && range(g)].filter(Boolean).join(" · ")))]);
    content.replaceChildren(h("div.row", null, h("div.segmented", {role: "group", "aria-label": "Rozdeliť fotky"}, tab("day", "Podľa dní"), tab("folder", "Podľa priečinkov")),
      h("span.muted", null, `Bez miesta: ${photos(data.total)}`)), list.el, data.groups.length > 1 && common.box || "");
    return data.total;
  };
  try {
    await loadRecent();
    if (!await draw("")) return toast("Všetky fotky už miesto majú.", "ok");
    if (!await ask({title: "Kde ste fotili?", text: "Predvyplnené miesta sú návrhy podľa názvu priečinka alebo iných fotiek z toho dňa.", ok: "Uložiť", content, wide: true})) return;
    const items = list.items(common.value());
    if (!items.length) return toast("Nevyplnili ste žiadne miesto.", "warn");
    const {updated} = await api("POST", "/api/places/missing", {by, items});
    toast(`Miesto doplnené: ${photos(updated)}`, "ok", next);
  } catch { /* dôvod už ukázalo hlásenie */ }
}
