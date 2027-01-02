// Pracovňa: kontrola jednej fotky po druhej. Úpravy sa ukladajú samy po opustení poľa.
import {$, $$, api, app, ask, configure, country, fillCountries, go, h, icon, isUploading, modelsOf, on, page, photos, photosAcc,
        placePicker, setText, swap, toast, when} from "./core.js";
import {askFolder, fillPlaces} from "./places.js";
import {autoFolder, resolve, start} from "./upload.js";

const el = id => document.getElementById(id);
const fields = () => $$("#panel [data-field]");
const edited = () => row ? fields().filter(input => input.value !== input.dataset.saved) : [];
const occupied = () => edited().length > 0 || !!editor || !!document.activeElement?.matches("#panel :is(input, textarea, select)");
const image = (p, whole) => `/api/photos/${p.id}/image?max=2000&edited=${!whole}&v=${p.v}`;

let view = "todo", row = null, strip = {items: [], start: 0, index: 0, total: 0};
let loading = 0, opening = 0, saves = 0, saving = null, acting = false, editor = "", draft = null, recent = [], follow = false, seen = "", stale = false;

// ---------- načítanie ----------
const bucket = r => r.review === "skip" || ["new", "scanned"].includes(r.stage) ? "all" : r.upload_status === "done" ? "uploaded"
  : ["check", "skipped"].includes(r.upload_status) || r.upload_status === "failed" && r.review === "ok" ? "attention"
  : r.review === "ok" ? "ready" : "todo";

/** Otvorí fotku v poradí. Ak v ňom už nie je, otvorí nasledujúcu. after preskočí na ďalšiu vždy. */
async function open(id, options) {
  opening++;
  try { await load(id, options); } finally { opening--; }
}
/** quiet iba obnoví poradie po zmene stavu. Nevymení fotku, na ktorej sa pracuje. */
async function load(id = row?.id || 0, {queue = view, after = false, quiet = false} = {}) {
  const version = ++loading, before = saves;
  const size = Math.ceil(el("pracovna").clientWidth / 90) + 5;
  const found = await api("GET", `/api/strip?view=${queue}&around=${id}&size=${size}`);
  if (version !== loading) return;
  const item = after ? found.items.find(i => i.id > id) || found.items.filter(i => i.id < id).at(-1) || found.items.at(-1)
    : found.items[found.index - found.start] || found.items.at(-1);
  const data = item ? await api("GET", "/api/photos/" + item.id) : null;
  const changed = data?.id !== row?.id;
  if (version !== loading) return;
  if (quiet && changed && row && occupied()) { stale = true; return; }
  // Čo používateľ stihol napísať počas načítania, patrí ešte k pôvodnej fotke. Po uložení sú načítané údaje staré.
  if (changed && !await flush() || version !== loading) return;
  if (before !== saves) return load(id, {queue, after, quiet});
  view = queue;
  strip = item ? {...found, index: found.start + found.items.indexOf(item)} : found;
  row = data;
  if (changed) editor = "";
  render(changed);
  const next = strip.items[strip.index - strip.start + 1];
  if (next && !next.waiting) new Image().src = image(next);
}

export async function enter(id) {
  if (id) {
    const wanted = await api("GET", "/api/photos/" + id, null, true).catch(() => null);
    if (wanted) view = bucket(wanted);
    else id = 0;
  }
  loadRecent();
  await open(id || row?.id);
}
export const leave = () => flush();

// ---------- ukladanie ----------
/** Uloží upravené polia naraz. Vráti false, ak sa nepodarilo a na fotke treba zostať. */
async function flush() {
  while (saving) await saving;
  const sent = edited().map(input => [input, input.value]);
  if (!sent.length) return true;
  const bad = sent.find(([input]) => !input.checkValidity());
  if (bad) return bad[0].reportValidity();
  const id = row.id, values = Object.fromEntries(sent.map(([input, value]) => [input.dataset.field, value.trim() || null]));
  saving = (async () => {
    try {
      const data = await api("PATCH", "/api/photos/" + id, values);
      saves++;
      for (const [input, value] of sent) { input.dataset.saved = value; input.classList.remove("bad"); }
      if (row?.id === id) { row = data; render(); }
      if (values.place) { loadRecent(); offerDay(id); }
      return true;
    } catch {
      for (const [input] of sent) input.classList.add("bad");
      return false;
    } finally { saving = null; }
  })();
  return saving;
}
async function change(method, url, body) {
  if (!row || !await flush()) return false;
  const id = row.id;
  try {
    const data = await api(method, `/api/photos/${id}${url}`, body);
    saves++;
    if (row?.id === id) { row = data; render(); }
    return true;
  } catch { return false; }
}
const patch = values => change("PATCH", "", values);

async function move(step) {
  const item = strip.items[strip.index - strip.start + step];
  if (item && await flush()) open(item.id);
}
/** Schválenie, vyradenie a podobné kroky, po ktorých nasleduje ďalšia fotka. */
async function act(fn) {
  if (!row || acting || !await flush()) return;
  acting = true;
  el("actions").inert = true;
  try { await fn(row); } catch { /* dôvod už ukázalo hlásenie */ }
  finally { acting = false; el("actions").inert = false; }
}
/** Hromadné schválenie. Pri confident zostanú na kontrole aj fotky, pri ktorých treba niečo overiť. */
export async function approveMany(body, empty) {
  const {updated, left, reasons} = await api("POST", "/api/photos/approve", body);
  const why = reasons?.length ? ` Na kontrole zostáva ${photos(left)}, napríklad #${reasons[0].id} (${reasons[0].text.toLowerCase()}).` : "";
  toast(updated ? `Schválené fotky: ${updated.toLocaleString("sk")}.${why}` : empty + why, updated ? "ok" : "warn");
}
export const approveSure = () => approveMany({filter: {view: "todo"}, confident: true}, "Žiadna fotka nie je celkom istá.");
const undo = id => ({label: "Vrátiť späť", run: async () => {
  await api("PATCH", "/api/photos/" + id, {review: "pending"});
  if (await flush()) open(id, {queue: "todo"});
}});
const approve = () => act(async ({id, pretty, checks}) => {
  const problem = checks.find(c => c.level === "bad");
  if (problem) return toast(`${problem.text}. ${problem.hint}`, "warn");
  await api("POST", `/api/photos/${id}/approve`);
  toast(`Schválená ${pretty}`, "ok", undo(id));
  await open(id, {after: true});
});
const uploadOne = () => act(async ({id, upload_status}) => {
  if (upload_status !== "queued") await api("POST", `/api/photos/${id}/approve`);
  await open(id, {queue: "ready"});
  await start([id]);
});
const discard = () => act(async ({id}) => {
  await api("PATCH", "/api/photos/" + id, {review: "skip"});
  toast(`Fotka #${id} je vyradená`, "", undo(id));
  await open(id, {after: true});
});

// ---------- zobrazenie ----------
function render(changed) {
  for (const b of $$("#queues button")) b.setAttribute("aria-pressed", String(b.dataset.view === view));
  el("desk").hidden = el("strip").hidden = !row;
  el("blank").hidden = !!row;
  if (page() === "pracovna") history.replaceState(null, "", "#pracovna" + (row ? "/" + row.id : ""));
  if (!row) return blank();
  for (const input of fields()) {
    if (!changed && input.value !== input.dataset.saved) continue;  // Rozpísaná úprava zostáva.
    const name = input.dataset.field;
    input.value = (name === "plate" ? row.pretty : name === "taken_at" ? (row.taken_at || "").slice(0, 16) : row[name]) || "";
    input.dataset.saved = input.value;
    input.classList.remove("bad");
  }
  if (changed) $("#fields").scrollTop = 0;
  drawPhoto();
  drawData();
  drawNotice();
  drawChecks();
  drawActions();
  drawStrip();
}

function drawPhoto() {
  const whole = !!editor, stage = el("stage"), photo = el("photo"), src = image(row, whole);
  const [w, height] = whole ? [row.width, row.height] : row.final;
  if (photo.getAttribute("src") !== src) {
    stage.classList.add("loading");
    stage.classList.remove("missing");
    photo.src = src;
  }
  if (w && height) stage.style.setProperty("--ratio", w / height);
  const cut = row.crop_view?.box;
  setText(el("photoInfo"), !w ? "" : whole ? `Originál ${row.width} × ${row.height}`
    : `${w} × ${height}` + (cut ? ` · orez z ${row.width} × ${row.height}` : ""));
  el("viewTools").hidden = !!editor;
  el("cropTools").hidden = editor !== "crop";
  el("blurTools").hidden = editor !== "blur";
  const locked = isLocked();
  for (const id of ["cropEdit", "cropCar", "blurEdit"]) el(id).disabled = locked || !row.width;
  el("cropCar").disabled ||= !row.bbox;
  stage.dataset.editor = editor;
  drawCrop();
  drawBlurs();
  el("prevPhoto").disabled = strip.index <= 0;
  el("nextPhoto").disabled = strip.index >= strip.total - 1;
}

function drawData() {
  const locked = isLocked();
  for (const input of fields()) input.disabled = locked;
  setText(el("band"), row.plate_country || "?");
  const type = el("f_plate_type"), auto = `${app.options.kinds[row.kind]} (odhad)`;
  setText(type.options[0], row.plate_type ? "Určiť podľa tvaru" : auto);
  el("regionField").hidden = !app.options.regional.includes(row.plate_country) && !row.plate_region;
  const crop = el("plateCrop"), cropSrc = row.bbox ? `/api/photos/${row.id}/plate?v=${row.v}` : "";
  crop.hidden = !cropSrc;
  if (cropSrc && crop.getAttribute("src") !== cropSrc) crop.src = cropSrc;
  swap(el("models"), modelsOf(row.make).map(m => h("option", {value: m})));

  const chip = (label, text, fn, title) => h("button.chip", {onclick: fn, disabled: locked, title}, label && h("small", null, label), text);
  const percent = v => v >= .995 && v < 1 ? "nad 99 %" : Math.round(v * 100) + " %";
  const reading = !row.plate ? "" : row.plate_src === "manual" || row.plate_conf === 1 ? "ŠPZ potvrdená vami"
    : `Istota čítania ${percent(row.plate_conf || 0)}` + (row.country_conf && row.country_conf < 1 ? `, krajiny ${percent(row.country_conf)}` : "");
  swap(el("plateHints"), row.plate_alt && chip("Iné čítanie", row.plate_alt, () => patch({plate: row.plate_alt})),
    row.country_alt && row.country_alt !== row.plate_country &&
      chip("Podľa AI", country(row.country_alt), () => patch({plate_country: row.country_alt})),
    reading && h("small", null, reading));
  swap(el("carHints"), row.suggestions.length > 0 && [h("small", null, row.make ? "Mohlo by to byť aj" : "Návrhy"),
    row.suggestions.map(s => chip("", `${s.make} ${s.model}`.trim(), () => patch({make: s.make, model: s.model || null})))]);
  const where = [row.gps_src === "exif" && "Podľa GPS", row.region, row.loc_country && country(row.loc_country)].filter(Boolean).join(", ");
  swap(el("placeHints"), row.place ? where && h("small", null, where)
    : !locked && recent.map(p => chip("", p.place, () => setPlace(p), [p.region, country(p.loc_country)].filter(Boolean).join(", "))));
  setText(el("dateSource"), row.date_src === "file" ? "podľa súboru" : row.date_src === "exif" ? "z fotoaparátu" : "");
  // Miesto sa do popisu dopĺňa samo, preto ukáž celý text, ktorý sa odošle.
  swap(el("siteText"), row.details && row.details !== (row.description || "").trim() && h("small", null, `Do formulára pôjde: ${row.details}`));

  const names = Object.assign({}, ...Object.values(app.options.tags));
  setText(el("moreInfo"), [row.generation, ...row.tags.map(t => names[t] || t)].filter(Boolean).join(" · "));
  const free = tag => !row.tags.includes(tag);
  swap(el("tags"),
    row.tags.map(t => h("button.chip", {disabled: locked, title: "Odobrať štítok", onclick: () => patch({tags: row.tags.filter(x => x !== t)})}, names[t] || t, icon("close"))),
    h("select", {"aria-label": "Pridať štítok", disabled: locked, onchange: e => e.target.value && patch({tags: [...row.tags, e.target.value]})},
      h("option", {value: ""}, "Pridať štítok"),
      Object.entries(app.options.tags).map(([group, tags]) => h("optgroup", {label: group},
        Object.entries(tags).filter(([t]) => free(t)).map(([t, name]) => h("option", {value: t}, name))))));
  swap(el("fileInfo"), h("small", null, `#${row.id} · ${row.src_path}`), row.camera && h("small", null, row.camera.replace("|", " ")));
}

const isLocked = () => row.waiting || ["uploading", "done"].includes(row.upload_status);

function drawNotice() {
  const s = row.upload_status, busy = app.status?.busy, notice = el("notice");
  const button = (label, fn, cls) => h("button", {class: cls || "", onclick: fn}, label);
  const back = button("Vrátiť na kontrolu", () => act(async ({id}) => { await api("PATCH", "/api/photos/" + id, {review: "pending"}); await open(id, {queue: "todo"}); }));
  const again = button("Rozpoznať", () => recognize({ids: [row.id], refresh: true}));
  again.disabled = !!busy;
  const answer = done => async () => { if (await resolve(row, done)) await open(row.id, {queue: done ? "uploaded" : "ready"}); };
  const states = {
    waiting: ["info", "Fotka čaká na rozpoznanie."],
    uploading: ["info", "Fotka sa práve nahráva. Pokračujte v okne PlatesMania."],
    done: ["ok", `Nahraná ${when(row.uploaded_at)}`, row.upload_url?.startsWith("http") && h("a.button", {href: row.upload_url, target: "_blank", rel: "noreferrer"}, "Otvoriť na webe", icon("link"))],
    check: ["warn", ["Nahrala sa táto fotka?", h("small", null, row.upload_error)], button("Áno, nahrala sa", answer(true), "primary"), button("Nie", answer(false))],
    failed: ["bad", ["Nahratie sa nepodarilo.", h("small", null, row.upload_error)], button("Vrátiť do poradia", answer(false), "primary"), back],
    skipped: ["info", "Pri nahrávaní ste ju preskočili.", button("Vrátiť do poradia", answer(false), "primary"), back],
    skip: ["info", "Fotka je vyradená a nenahrá sa.", back],
    queued: ["ok", "Schválená, čaká na nahratie.", back],
    error: ["bad", ["Fotku sa nepodarilo spracovať.", h("small", null, row.error)], again],
    scanned: ["info", "Fotka ešte nie je rozpoznaná.", again],
    held: ["warn", ["Automatické nahrávanie ju nechalo na kontrolu.", h("small", null, row.upload_error)]],
  };
  const name = row.waiting ? "waiting" : states[s] && s !== "none" && !(s === "failed" && row.review === "pending") ? s
    : row.review === "skip" ? "skip" : row.stage === "error" ? "error" : row.stage !== "analyzed" ? "scanned"
    : row.review === "pending" && row.upload_error ? "held" : "";
  notice.hidden = !name;
  if (!name) return;
  const [kind, text, ...buttons] = states[name];
  notice.className = "note " + kind;
  swap(notice, h("div", null, text), buttons);
}

// Keď sa prvý problém nezmestí na obrazovku, pripomenie ho riadok nad tlačidlami.
const watchProblem = new IntersectionObserver(([entry]) => { el("problem").hidden = entry.intersectionRatio > .5; }, {threshold: [0, .5, 1]});
const GO = {plate: "Opraviť", plate_country: "Vybrať", plate_type: "Zmeniť", make: "Doplniť", model: "Doplniť", place: "Doplniť",
            crop: "Upraviť orez", zoom: "Priblížiť auto", faces: ""};
function drawChecks() {
  const list = el("checks"), hint = el("problem");
  const settled = row.waiting || row.stage === "new" || ["done", "uploading", "check"].includes(row.upload_status);
  const fix = name => name === "crop" ? edit("crop") : name === "zoom" ? change("POST", "/crop", {zoom: true}) : focus(name);
  const mine = c => c.level === "ok" && row.dismissed.includes(c.id);
  const shown = settled ? [] : row.checks.filter(c => c.level !== "ok" || mine(c));
  const names = {bad: "close", warn: "warn", info: "info", ok: "check"};
  const open = shown.some(c => c.level === "bad" || c.level === "warn");
  const changed = swap(list, !open && !settled && h("li.ok", null, icon("check"), h("div", null, h("b", null, "Fotka je pripravená"))),
    shown.map(c => h("li", {class: c.level}, icon(names[c.level]),
      h("div", null, h("b", null, c.text), c.hint && h("small", null, c.hint)),
      c.fix === "faces" ? h("button.small", {onclick: () => patch({keep_faces: !row.keep_faces})}, row.keep_faces ? "Rozmazať" : "Nerozmazať")
        : GO[c.fix] && h("button.small", {onclick: () => fix(c.fix)}, GO[c.fix]),
      c.level !== "ok" && c.dismiss && h("button.small", {onclick: () => patch({dismissed: [...row.dismissed, c.id]})}, c.dismiss),
      c.id === "duplicate" && h("button.small", {onclick: () => go("pracovna", row.dup_of)}, `Ukázať #${row.dup_of}`),
      mine(c) && h("button.small", {onclick: () => patch({dismissed: row.dismissed.filter(x => x !== c.id)})}, "Zrušiť")))
  );
  if (!changed) return;
  const problems = shown.filter(c => c.level === "bad" || c.level === "warn");
  watchProblem.disconnect();
  hint.hidden = true;
  if (!problems.length) return;
  setText(hint, problems[0].text + (problems.length > 1 ? ` a ešte ${problems.length - 1}` : ""));
  hint.className = problems[0].level;
  watchProblem.observe($(".bad, .warn", list));
}

function drawActions() {
  const open = !row.waiting && ["none", "failed", "skipped"].includes(row.upload_status);
  const queued = row.upload_status === "queued", problem = row.checks.find(c => c.level === "bad");
  const uploading = isUploading(app.status);
  el("actions").hidden = !open && !queued;
  el("approve").hidden = queued;
  el("approve").disabled = !!problem;
  el("approve").title = problem ? `Najprv vyriešte: ${problem.text}` : "Ctrl + Enter";
  el("uploadOne").disabled = !!problem || uploading;
  el("uploadOne").title = uploading ? "Práve prebieha nahrávanie" : "Schváli fotku a hneď otvorí vyplnený formulár";
  el("skipPhoto").hidden = row.review === "skip";
}

function drawStrip() {
  const box = el("strip");
  const changed = swap(box, strip.items.map(i => {
    const state = i.waiting || i.stage === "scanned" ? "wait" : i.upload_status === "done" ? "done" : i.review === "ok" ? "ready"
      : i.review === "skip" ? "off" : i.stage === "error" ? "bad" : i.level;
    return h("button", {class: state, "aria-current": i.id === row.id && "true", title: `#${i.id} ${i.pretty || ""}`.trim(), onclick: async () => { if (await flush()) open(i.id); }},
      h("img", {src: `/api/photos/${i.id}/thumb?v=${i.mtime}`, alt: `Fotka #${i.id} ${i.pretty || ""}`, loading: "lazy", draggable: "false"}), h("i"));
  }), h("span", null, `${strip.index + 1} / ${strip.total}`));
  const current = $("[aria-current]", box);
  if (changed && current) box.scrollLeft = current.offsetLeft - (box.clientWidth - current.offsetWidth) / 2;
}

function blank() {
  const s = app.status?.stats || {}, box = el("blank");
  const add = (label = "Vybrať fotky") => h("button", {class: s.ready ? "" : "primary", onclick: () => addPicked("files")}, icon("photos"), label);
  const text = (title, ...rest) => [h("h2", null, title), ...rest];
  if (!app.status) return;
  if (!s.total) {
    return swap(box, h("div.welcome", null, h("div.drop-zone", null, icon("photos"), h("h2", null, "Potiahnite sem fotky áut"),
      h("p", null, "Aplikácia prečíta ŠPZ, rozpozná auto a pripraví kópiu podľa pravidiel PlatesMania. Originály sa nemenia."),
      h("div.row", null, add(), h("button", {onclick: () => addPicked("folder")}, icon("folder"), "Vybrať priečinok"))),
      h("ol", null, [["Pridáte fotky", "ŠPZ, krajina, auto a miesto sa vyplnia samy."], ["Skontrolujete ich", "Neisté údaje sú označené. Schváliť ich môžete klávesmi Ctrl + Enter."],
        ["Nahráte", "Formulár na webe sa vyplní a na Upload kliknete vy."]].map(([a, b]) => h("li", null, h("b", null, a), h("span", null, b))))));
  }
  const parts = {
    todo: app.status.busy ? text("Pripravujem fotky…", h("p", null, "Prvé sa tu ukážu o chvíľu."))
      : s.ready ? text("Všetko je skontrolované", h("p", null, `Na nahratie čaká ${photos(s.ready)}.`), h("div.row", null, h("button.primary", {onclick: () => start()}, icon("upload"), `Nahrať ${photosAcc(s.ready)}`), add("Pridať ďalšie")))
      : text("Nič nečaká na kontrolu", h("div.row", null, add())),
    ready: text("Zatiaľ nič nie je pripravené", h("p", null, s.todo ? `Na kontrolu čaká ${photos(s.todo)}.` : "Pridajte fotky a schváľte ich."), h("div.row", null, s.todo ? h("button.primary", {onclick: () => open(0, {queue: "todo"})}, "Prejsť na kontrolu") : add())),
    attention: text("Netreba nič riešiť", h("p", null, "Sem sa dostanú fotky, pri ktorých sa nahratie nepodarilo alebo nie je isté.")),
    uploaded: text("Zatiaľ nie je nahraná žiadna fotka"),
    all: text("Knižnica je prázdna"),
  };
  swap(box, h("div", null, parts[view]));
}

// ---------- orez, rozmazanie a zväčšenie ----------
const clamp = (v, low, high) => Math.min(Math.max(v, low), high);
const ratioName = (w, height) => app.options.ratios.find(r => { const [a, b] = r.split(":"); return Math.abs(w * b - height * a) < Math.max(a, b); });

async function edit(mode) {
  if (!row || !await flush()) return;
  editor = mode;
  // Fotka v nepovolenom pomere potrebuje najprv návrh, ktorý sa dá upraviť.
  if (mode === "crop" && !row.crop_view?.box && !ratioName(row.width, row.height) && await change("POST", "/crop", {})) return;
  drawPhoto();
}
function drawCrop() {
  const box = el("cropBox");
  box.hidden = el("shade").hidden = editor !== "crop";
  if (box.hidden) { draft = null; return; }
  draft = {box: row.crop_view?.box || [0, 0, 1, 1], ratio: row.crop_view?.ratio || ratioName(row.width, row.height) || "4:3"};
  for (const b of $$("#ratios button")) b.setAttribute("aria-pressed", String(b.textContent === draft.ratio));
  el("cropOff").hidden = !ratioName(row.width, row.height);
  placeCrop(draft.box);
}
function placeCrop(box) {
  draft.box = box.map(v => clamp(v, 0, 1));
  const [x1, y1, x2, y2] = draft.box;
  for (const [name, v] of Object.entries({x1, y1, x2, y2})) el("stage").style.setProperty("--" + name, v * 100 + "%");
  setText(el("photoInfo"), `Výrez ${Math.round((x2 - x1) * row.width)} × ${Math.round((y2 - y1) * row.height)} z ${row.width} × ${row.height}`);
}
/** Sleduje ťahanie myšou alebo prstom. Posun je v podiele šírky a výšky fotky. */
function track(e, onmove, ondone) {
  if (e.button) return;
  e.preventDefault();
  const area = el("stage").getBoundingClientRect(), target = e.currentTarget, x = e.clientX, y = e.clientY;
  target.setPointerCapture(e.pointerId);
  const moving = ev => onmove((ev.clientX - x) / area.width, (ev.clientY - y) / area.height);
  const done = ev => {
    target.removeEventListener("pointermove", moving);
    target.removeEventListener("pointerup", done);
    target.removeEventListener("pointercancel", done);
    ondone(ev.type === "pointerup");
  };
  target.addEventListener("pointermove", moving);
  target.addEventListener("pointerup", done);
  target.addEventListener("pointercancel", done);
}
function resizeCrop(corner, [x1, y1, x2, y2], dx, dy) {
  const [a, b] = draft.ratio.split(":").map(Number), W = row.width, H = row.height;
  if (!corner) {
    const w = x2 - x1, height = y2 - y1, x = clamp(x1 + dx, 0, 1 - w), y = clamp(y1 + dy, 0, 1 - height);
    return placeCrop([x, y, x + w, y + height]);
  }
  const east = corner[1] === "e", south = corner[0] === "s", fx = east ? x1 : x2, fy = south ? y1 : y2;
  const limit = Math.min((east ? 1 - fx : fx) * W, (south ? 1 - fy : fy) * H * a / b);
  const wanted = Math.max((x2 - x1 + (east ? dx : -dx)) * W, (y2 - y1 + (south ? dy : -dy)) * H * a / b);
  const w = clamp(wanted, Math.min(limit, Math.max(640, 480 * a / b)), limit), sx = w / W, sy = w * b / a / H;
  placeCrop([east ? fx : fx - sx, south ? fy : fy - sy, east ? fx + sx : fx, south ? fy + sy : fy]);
}
const saveCrop = () => patch({crop: {box: draft.box, ratio: draft.ratio}});

function drawBlurs() {
  const box = el("blurs"), found = row.keep_faces || !app.cfg.photo.blur_faces ? [] : row.faces;
  const place = ([x1, y1, x2, y2]) => `left:${x1 * 100}%;top:${y1 * 100}%;width:${(x2 - x1) * 100}%;height:${(y2 - y1) * 100}%`;
  box.replaceChildren(...(editor !== "blur" ? [] : [...found.map(b => h("div.face", {style: place(b)})),
    ...row.blur.map((b, i) => h("div", {style: place(b)}, h("button.round", {"aria-label": "Zrušiť rozmazanie", title: "Zrušiť", onpointerdown: e => e.stopPropagation(),
      onclick: () => patch({blur: row.blur.filter((_, n) => n !== i)})}, icon("close"))))]));
  el("facesToggle").hidden = !row.faces.length || !app.cfg.photo.blur_faces;
  el("faces").checked = !row.keep_faces;
}
function drawArea(e) {
  if (editor !== "blur") return;
  const area = el("stage").getBoundingClientRect(), x = (e.clientX - area.left) / area.width, y = (e.clientY - area.top) / area.height;
  const mark = h("div"), box = () => [Math.min(x, now[0]), Math.min(y, now[1]), Math.max(x, now[0]), Math.max(y, now[1])];
  let now = [x, y];
  el("blurs").append(mark);
  track(e, (dx, dy) => {
    now = [clamp(x + dx, 0, 1), clamp(y + dy, 0, 1)];
    const [x1, y1, x2, y2] = box();
    mark.style.cssText = `left:${x1 * 100}%;top:${y1 * 100}%;width:${(x2 - x1) * 100}%;height:${(y2 - y1) * 100}%`;
  }, async ok => {
    const [x1, y1, x2, y2] = box();
    if (!ok || x2 - x1 < .008 || y2 - y1 < .008 || !await patch({blur: [...row.blur, [x1, y1, x2, y2]]})) mark.remove();
  });
}

function zoom() {
  const dialog = el("zoom"), img = $("img", dialog);
  let scale = 1, x = 0, y = 0;
  const show = () => { img.style.transform = `translate(${x}px, ${y}px) scale(${scale})`; };
  img.src = `/api/photos/${row.id}/image?max=4000&edited=${!editor}&v=${row.v}`;
  setText($("span", dialog), `#${row.id} ${row.pretty || ""} · kolieskom myši priblížite, potiahnutím posuniete`);
  show();
  dialog.onwheel = e => {
    e.preventDefault();
    const next = clamp(scale * Math.exp(-e.deltaY / 400), 1, 12), cx = e.clientX - innerWidth / 2, cy = e.clientY - innerHeight / 2;
    x = next === 1 ? 0 : cx - (cx - x) * next / scale;
    y = next === 1 ? 0 : cy - (cy - y) * next / scale;
    scale = next;
    show();
  };
  let moved = 0;
  img.onpointerdown = e => {
    const from = [e.clientX - x, e.clientY - y];
    moved = 0;
    img.setPointerCapture(e.pointerId);
    img.onpointermove = ev => { moved += Math.abs(ev.movementX) + Math.abs(ev.movementY); if (scale > 1) { x = ev.clientX - from[0]; y = ev.clientY - from[1]; show(); } };
    img.onpointerup = img.onpointercancel = () => { img.onpointermove = null; };
  };
  dialog.onclick = e => { if (e.target !== img || moved < 4 && scale === 1) dialog.close(); };
  dialog.showModal();
}

// ---------- pridávanie a rozpoznávanie ----------
const later = [];
async function recognize(source) {
  const mode = app.cfg.lmstudio.enabled ? "ai" : "local";
  if (app.status?.busy && (source.files || source.folder)) {
    later.push(source);
    return toast("Pridám ich hneď po dokončení aktuálnej úlohy.");
  }
  await api("POST", "/api/automation", {mode, ...source});
  if (source.files || source.folder) follow = true;
}
export const recognizeAgain = recognize;

/** Zapne sledovanie priečinka. Fotky, ktoré v ňom už sú, pridá iba na želanie. */
export async function watchFolder() {
  el("addMenu").open = false;
  try {
    const {folder} = await api("POST", "/api/pick-folder");
    if (!folder) return;
    await configure({automation: {watch_folder: folder}});
    toast("Nové fotky z priečinka sa budú pridávať samy.", "ok");
    if (await ask({title: "Pridať aj fotky, ktoré tam už sú?", text: folder, ok: "Pridať všetky", cancel: "Iba nové"})) await addFolder(folder);
  } catch { /* dôvod už ukázalo hlásenie */ }
}

async function addFolder(folder) {
  const places = await askFolder(folder);
  if (places) await recognize({folder, recursive: true, ...(places.length ? {places} : {})});
}
async function addPicked(kind) {
  el("addMenu").open = false;
  if (!await flush()) return;
  toast("Otváram okno na výber…");
  const picked = await api("POST", "/api/pick-" + kind);
  if (picked.folder) await addFolder(picked.folder);
  else if (picked.files?.length) await recognize({files: picked.files});
}
async function addDropped(list, entries) {
  if (entries.some(entry => entry?.isDirectory)) return toast("Priečinok pridajte cez Pridať fotky, aby sa jeho fotky nekopírovali.", "warn");
  const files = [...list].filter(f => f.type.startsWith("image/") || /\.(jpe?g|png|hei[cf]|webp|tiff?)$/i.test(f.name));
  if (!files.length) return toast("Toto nie sú fotky. Podporované sú JPG, PNG, HEIC, WebP a TIFF.", "warn");
  const saved = [];
  for (const [i, file] of files.entries()) {
    if (files.length > 3 && i % 10 === 0) toast(`Ukladám ${i + 1} z ${files.length}…`);
    const response = await fetch(`/api/inbox?name=${encodeURIComponent(file.name)}&modified=${file.lastModified}`, {method: "POST", body: file}).catch(() => null);
    const data = await response?.json().catch(() => null);
    if (response?.ok) saved.push(data.file);
    else toast(`${file.name}: ${data?.detail || "súbor sa nepodarilo uložiť."}`, "bad");
  }
  if (saved.length) await recognize({files: saved});
}

async function loadRecent() {
  recent = await api("GET", "/api/places/recent", null, true).catch(() => recent);
  if (row && !row.place) drawData();
}
async function setPlace(p) {
  const input = el("f_place"), id = row.id;
  input.value = input.dataset.saved = p.place;
  if (await patch({place: p.place, region: p.region || null, loc_country: p.loc_country || null, lat: p.lat, lon: p.lon})) offerDay(id);
}
/** Ponúkne rovnaké miesto pre ostatné fotky z toho istého dňa. */
async function offerDay(id) {
  const same = await api("GET", `/api/photos/${id}/same-day`, null, true).catch(() => null);
  if (!same?.count) return;
  toast(`Z rovnakého dňa bez miesta: ${photos(same.count)}`, "", {label: `Použiť ${same.place}`, run: async () => {
    const {updated} = await api("POST", `/api/photos/${id}/same-day`);
    toast(`Miesto doplnené: ${photos(updated)}`, "ok");
  }});
}
function focus(name) {
  const input = el("f_" + name);
  input.scrollIntoView({block: "center"});
  input.focus();
  input.select?.();
}

// ---------- spojenie so stavom aplikácie ----------
let tipsKey = "", ignored = 1;  // Pri jednej fotke netreba hromadné doplnenie, pole je hneď vedľa nej.
/** Čo sa dá vybaviť naraz pre viac fotiek. */
function drawTips({busy, stats}) {
  const unread = busy ? 0 : stats.unread, noplace = stats.noplace > ignored ? stats.noplace : 0;
  const key = [unread, noplace].join();
  if (key === tipsKey) return;
  tipsKey = key;
  const tip = (text, label, fn, hide) => h("div", null, h("span", null, text), h("button.small", {onclick: fn}, label),
    hide && h("button.icon", {"aria-label": "Skryť", title: "Skryť", onclick: hide}, icon("close")));
  el("tips").hidden = !unread && !noplace;
  el("tips").replaceChildren(...[
    unread && tip(`Na rozpoznanie čaká ${photos(unread)}.`, "Pokračovať", () => recognize({scope: "new"}).catch(() => {})),
    noplace && tip(`Bez miesta: ${photos(noplace)}.`, "Doplniť naraz", async () => { if (await flush()) fillPlaces({label: "Schváliť isté", run: () => approveSure().catch(() => {})}); },
      () => { ignored = noplace; tipsKey = ""; drawTips(app.status); })].filter(Boolean));
}
function watch(s) {
  for (const b of $$("#queues button")) {
    const n = s.stats[{uploaded: "uploaded", all: "total"}[b.dataset.view] || b.dataset.view];
    setText($("b", b), n ? n.toLocaleString("sk") : "");
    b.classList.toggle("alert", b.dataset.view === "attention" && n > 0);
  }
  const ready = el("uploadReady");
  ready.hidden = !s.stats.ready || isUploading(s);
  setText($("span", ready), `Nahrať ${photosAcc(s.stats.ready)}`);
  if (!s.busy && later.length) recognize(later.shift()).catch(() => {});
  drawTips(s);
  const first = s.job?.result?.first;
  const {job, stats} = s;
  const key = [job?.id, job?.state, job?.result?.processed, stats.total, stats.todo, stats.ready, stats.attention, stats.uploaded, stats.noplace, s.upload.current_id, s.upload.state].join();
  if (key === seen && !stale) return;
  const initial = !seen;
  seen = key;
  if (initial || page() !== "pracovna" || acting) return;  // Prvú fotku otvára enter().
  if (follow && first && (s.job.result.processed || !s.busy)) {
    follow = false;
    if (!edited().length) return open(first, {queue: "todo"});
  }
  // Kým sa otvára iná fotka alebo sa píše, poradie sa neobnovuje. Dobehne to pri najbližšom zistení stavu.
  stale = opening > 0 || !!row && occupied();
  if (!stale) load(row?.id, {quiet: true}).catch(() => {});
  else if (row) drawActions();
}

export function init() {
  fillCountries(el("f_plate_country"));
  el("f_plate_type").replaceChildren(new Option("", ""), ...Object.entries(app.options.kinds).map(([k, name]) => new Option(name, k)));
  el("ratios").replaceChildren(...app.options.ratios.map(r => h("button", {onclick: () => change("POST", "/crop", {ratio: r})}, r)));
  el("aiMode").checked = app.cfg.lmstudio.enabled;
  on("config", cfg => { el("aiMode").checked = cfg.lmstudio.enabled; fillCountries(el("f_plate_country")); if (row) render(); });
  el("aiMode").onchange = e => configure({lmstudio: {enabled: e.target.checked}})
    .then(() => toast(e.target.checked ? "Ďalšie fotky overí aj AI cez LM Studio." : "Fotky sa rozpoznajú bez AI."))
    .catch(() => { e.target.checked = app.cfg.lmstudio.enabled; });
  on("status", watch);
  on("status", s => { if (!row && page() === "pracovna") blank(); });

  for (const b of $$("#queues button")) b.onclick = async () => { if (await flush()) { editor = ""; open(0, {queue: b.dataset.view}); } };
  el("addFiles").onclick = () => addPicked("files");
  el("addFolder").onclick = () => addPicked("folder");
  el("watchAdd").onclick = watchFolder;
  el("autoFolder").onclick = () => { el("addMenu").open = false; autoFolder(); };
  el("uploadReady").onclick = async () => { if (await flush()) start(); };
  document.addEventListener("click", e => { for (const m of $$("details.menu[open]")) if (!m.contains(e.target)) m.open = false; });

  for (const input of fields()) {
    input.dataset.saved = "";
    input.addEventListener("change", () => flush());
  }
  el("f_make").addEventListener("change", e => {
    const model = el("f_model");
    if (model.value && modelsOf(row.make).includes(model.value) && !modelsOf(e.target.value).includes(model.value)) model.value = "";
  }, true);
  el("f_make").addEventListener("input", e => el("models").replaceChildren(...modelsOf(e.target.value).map(m => h("option", {value: m}))));
  el("f_generation").addEventListener("focus", async () => {
    const names = await api("GET", `/api/generations?${new URLSearchParams({make: row.make || "", model: row.model || ""})}`, null, true).catch(() => []);
    el("generations").replaceChildren(...names.map(n => h("option", {value: n})));
  });
  placePicker(el("f_place"), setPlace);

  el("photo").onload = () => el("stage").classList.remove("loading");
  el("photo").onerror = () => { el("stage").classList.remove("loading"); el("stage").classList.add("missing"); };
  el("photo").onclick = () => { if (!editor) zoom(); };
  el("zoomOpen").onclick = zoom;
  el("prevPhoto").onclick = () => move(-1);
  el("nextPhoto").onclick = () => move(1);
  el("cropEdit").onclick = () => edit("crop");
  el("blurEdit").onclick = () => edit("blur");
  el("cropCar").onclick = () => change("POST", "/crop", {zoom: true});
  el("cropAuto").onclick = () => change("POST", "/crop", {});
  el("cropOff").onclick = () => patch({crop: {mode: "off"}});
  el("cropDone").onclick = el("blurDone").onclick = () => edit("");
  el("faces").onchange = e => patch({keep_faces: !e.target.checked});
  el("cropBox").onpointerdown = e => {
    const corner = e.target.dataset.h || "", from = [...draft.box];
    track(e, (dx, dy) => resizeCrop(corner, from, dx, dy), ok => ok && String(from) !== String(draft.box) ? saveCrop() : placeCrop(from));
  };
  el("blurs").onpointerdown = drawArea;
  el("problem").onclick = () => $(".bad, .warn", el("checks"))?.scrollIntoView({block: "start", behavior: "smooth"});
  el("skipPhoto").onclick = discard;
  el("uploadOne").onclick = uploadOne;
  el("approve").onclick = approve;

  document.addEventListener("keydown", e => {
    if (page() !== "pracovna" || $("dialog[open]")) return;
    const typing = e.target.matches("input:not([type=checkbox]), select, textarea");
    if (e.key === "Enter" && e.ctrlKey && !e.repeat) { e.preventDefault(); if (!el("actions").hidden && !el("approve").hidden) approve(); }
    else if (e.key === "Enter" && e.target.matches("#panel input")) flush();
    else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && (!typing || e.altKey)) { e.preventDefault(); move(e.key === "ArrowRight" ? 1 : -1); }
    else if (e.key === "Escape" && editor) edit("");
  });

  let depth = 0;
  const dragging = e => e.dataTransfer?.types.includes("Files");
  document.addEventListener("dragenter", e => { if (dragging(e)) { depth++; el("drop").hidden = false; } });
  document.addEventListener("dragleave", e => { if (dragging(e) && --depth <= 0) { depth = 0; el("drop").hidden = true; } });
  document.addEventListener("dragover", e => { if (dragging(e)) e.preventDefault(); });
  document.addEventListener("drop", e => {
    if (!dragging(e)) return;
    e.preventDefault();
    depth = 0;
    el("drop").hidden = true;
    addDropped(e.dataTransfer.files, [...e.dataTransfer.items].map(i => i.webkitGetAsEntry?.())).catch(() => {});
  });
  window.addEventListener("beforeunload", e => { if (edited().length) { flush(); e.preventDefault(); } });
}
