// Spoločné časti rozhrania: prvky, volania servera, hlásenia, otázky a stav aplikácie.
export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

export const app = {cfg: null, options: null, status: null};
export const events = new EventTarget();
export const on = (name, fn) => events.addEventListener(name, e => fn(e.detail));
export const emit = (name, detail) => events.dispatchEvent(new CustomEvent(name, {detail}));

/** Nový prvok. Obsah sa vkladá vždy ako text, nikdy ako HTML. */
export function h(tag, props, ...content) {
  const [name, ...classes] = tag.split(".");
  const el = document.createElement(name);
  if (classes.length) el.className = classes.join(" ");
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.classList.add(...value.split(" ").filter(Boolean));
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...content.flat(3).filter(c => c != null && c !== false && c !== ""));
  return el;
}
export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}
export const setText = (el, text) => { if (el.textContent !== String(text)) el.textContent = text; };
/** Vymení iba tie časti obsahu, ktoré sa zmenili. Obnovenie stavu tak nepreruší kliknutie na tlačidlo, ktoré zostáva rovnaké. */
export function swap(el, ...content) {
  const next = document.createDocumentFragment(), old = [...el.childNodes];
  next.append(...content.flat(3).filter(c => c != null && c !== false && c !== ""));
  const items = [...next.childNodes];
  if (items.length !== old.length) el.replaceChildren(...items);
  else if (old.every((node, i) => node.isEqualNode(items[i]))) return false;
  else old.forEach((node, i) => node.isEqualNode(items[i]) || node.replaceWith(items[i]));
  return true;
}
/** Doplní uloženú hodnotu do poľa. Rozpísanú zmenu prepíše iba s force. */
export function setSaved(input, value, force) {
  if (!force && input.dataset.saved !== undefined && ![input.dataset.saved, String(value)].includes(input.value)) return;
  input.value = value;
  input.dataset.saved = input.value;
}

/** 1 fotka, 2 fotky, 5 fotiek */
export const count = (n, one, few, many) => `${n.toLocaleString("sk")} ${n === 1 ? one : n >= 2 && n <= 4 ? few : many}`;
export const photos = n => count(n, "fotka", "fotky", "fotiek");
export const photosAcc = n => count(n, "fotku", "fotky", "fotiek");
export function duration(s) {
  if (s == null) return "";
  const hours = Math.floor(s / 3600), minutes = Math.floor(s % 3600 / 60);
  return [hours && `${hours} h`, minutes && `${minutes} min`, !hours && (s % 60 || !minutes) && `${s % 60} s`].filter(Boolean).join(" ");
}
export function when(iso) {
  if (!iso) return "";
  const [date, time = ""] = iso.split("T"), [y, m, d] = date.split("-");
  return `${Number(d)}. ${Number(m)}. ${y}${time ? " " + time.slice(0, 5) : ""}`;
}
export const country = code => app.options.countries.find(c => c.code === code)?.sk || app.options.elsewhere[code] || code || "";

/** ŠPZ v podobe tabuľky s kódom krajiny. */
export const plate = (code, text) => h("span.plate", {title: country(code)}, h("i", null, code || "?"), h("b", null, text || "bez ŠPZ"));

// ---------- hlásenia a otázky ----------
export function toast(text, kind = "", action) {
  const box = $("#toasts");
  const el = h("div.toast", {class: kind, role: kind === "bad" ? "alert" : null}, h("span", null, text));
  const close = () => el.remove();
  if (action) el.append(h("button", {onclick: () => { close(); action.run(); }}, action.label));
  el.append(h("button.icon", {"aria-label": "Zavrieť", onclick: close}, icon("close")));
  while (box.childElementCount > 2) box.firstChild.remove();
  box.append(el);
  let timer = setTimeout(close, action || kind === "bad" ? 8000 : 4000);
  el.onmouseenter = () => clearTimeout(timer);
  el.onmouseleave = () => { timer = setTimeout(close, 2500); };
}

/** Otázka v okne aplikácie. Vráti true po potvrdení. agree pridá políčko, bez ktorého sa nedá pokračovať. */
export function ask({title, text, ok = "Pokračovať", cancel = "Zrušiť", danger, agree, content, wide}) {
  return new Promise(resolve => {
    const confirm = h("button.primary", {value: "ok", class: danger ? "danger" : ""}, ok);
    const box = agree && h("input", {type: "checkbox", onchange: () => { confirm.disabled = !box.checked; }});
    const dialog = h("dialog.ask", {class: wide ? "wide" : "", "aria-label": title}, h("form", {method: "dialog"}, h("h2", null, title),
      [text].flat().filter(Boolean).map(t => h("p", null, t)), content,
      agree && h("label.check", null, box, " " + agree),
      h("div.row", null, h("button", {type: "button", onclick: () => dialog.close("")}, cancel), confirm)));
    if (agree) confirm.disabled = true;
    dialog.onclose = () => { dialog.remove(); resolve(dialog.returnValue === "ok"); };
    document.body.append(dialog);
    dialog.showModal();
    (content ? $("input, select", dialog) : confirm).focus();
  });
}

// ---------- server ----------
export async function api(method, url, body, quiet = false) {
  let response;
  try {
    response = await fetch(url, {method, headers: body ? {"Content-Type": "application/json"} : {},
      body: body ? JSON.stringify(body) : undefined});
  } catch {
    if (!quiet) toast("Aplikácia neodpovedá. Skontrolujte, či je spustená.", "bad");
    throw Object.assign(new Error("offline"), {offline: true});
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const text = typeof data?.detail === "string" ? data.detail : "Požiadavka sa nepodarila.";
    if (!quiet) toast(text, "bad");
    throw Object.assign(new Error(text), {status: response.status});
  }
  if (method !== "GET") refresh();
  return data;
}
/** Uloží iba zmenené nastavenia, ostatné nechá bez zmeny. */
export async function configure(changes) {
  app.cfg = await api("PUT", "/api/config", changes);
  emit("config", app.cfg);
}

let timer, running = false, again = false, stopped = false;
export function refresh() {
  clearTimeout(timer);
  if (running) again = true;
  else timer = setTimeout(poll, 30);
}
export const stopPolling = () => { stopped = true; clearTimeout(timer); };
export const isUploading = s => !!s && (["running", "waiting_user", "waiting_rate"].includes(s.upload.state) || !!s.upload.batch?.active);

async function poll() {
  if (stopped) return;
  running = true;
  again = false;
  const connection = $("#connection");
  try {
    const status = await api("GET", "/api/status", null, true);
    if (app.options && status.version !== app.options.version) return location.reload();
    app.status = status;
    const text = [status.busy && "Rozpoznávam", isUploading(status) && "Nahrávam"].filter(Boolean).join(" · ") || "Pripravené";
    setText(connection, text);
    connection.className = "";
    emit("status", status);
  } catch (e) {
    if (!e.offline && !e.status) console.error(e);
    setText(connection, "Aplikácia nie je spustená");
    connection.className = "offline";
  } finally {
    running = false;
  }
  clearTimeout(timer);
  const active = app.status?.busy || isUploading(app.status);
  timer = setTimeout(poll, again ? 30 : active ? 700 : 1600);
}

// ---------- spoločné ponuky ----------
const NEAR = ["SK", "CZ", "PL", "HU", "AT", "DE", "UA"];
export function fillCountries(select, empty = "Vyberte") {
  const label = c => new Option(`${c.sk} (${c.code})`, c.code);
  const near = [...new Set([app.cfg.home_country, ...NEAR])].map(code => app.options.countries.find(c => c.code === code)).filter(Boolean);
  const value = select.value;
  select.replaceChildren(new Option(empty, ""), h("optgroup", {label: "Najčastejšie"}, near.map(label)),
    h("optgroup", {label: "Všetky krajiny"}, app.options.countries.filter(c => !near.includes(c)).map(label)));
  select.value = value;
}

/** Hľadanie miesta pri písaní. onpick dostane miesto aj so súradnicami. recent vráti miesta, ktoré sa ponúknu v prázdnom poli. */
export function placePicker(input, onpick, recent = () => []) {
  let list = null, items = [], active = -1, wait, version = 0, hurry = false;
  const close = () => { list?.remove(); list = null; active = -1; input.setAttribute("aria-expanded", "false"); };
  const pick = item => { close(); version++; input.value = item.place; onpick(item); };
  const mark = n => {
    active = (n + items.length) % items.length;
    [...list.children].forEach((el, i) => el.setAttribute("aria-selected", String(i === active)));
    list.children[active].scrollIntoView({block: "nearest"});
  };
  const show = found => {
    close();
    items = found;
    if (!items.length) return;
    list = h("ul.places", {role: "listbox"}, items.map(item => h("li", {role: "option", onmousedown: e => { e.preventDefault(); pick(item); }},
      h("b", null, item.place), h("small", null, [item.region, item.country_name || country(item.loc_country)].filter(Boolean).join(", ")))));
    // Ponuka sa kreslí nad ostatným obsahom, aby ju neodrezal posuvný panel ani okno.
    const r = input.getBoundingClientRect(), width = Math.max(r.width, 260), below = innerHeight - r.bottom, up = below < 220 && r.top > below;
    list.style.cssText = `left:${Math.min(r.left, innerWidth - width - 8)}px;width:${width}px;max-height:${Math.min(300, (up ? r.top : below) - 12)}px;`
      + (up ? `bottom:${innerHeight - r.top + 4}px` : `top:${r.bottom + 4}px`);
    input.after(list);
    input.setAttribute("aria-expanded", "true");
  };
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-expanded", "false");
  // Posledné miesta ukáž po kliknutí alebo príchode klávesom Tab, nie hneď po otvorení okna.
  const offer = () => { if (!list && !input.value.trim()) show(recent()); };
  input.addEventListener("click", offer);
  input.addEventListener("keyup", e => { if (e.key === "Tab") offer(); });
  input.addEventListener("input", () => {
    clearTimeout(wait);
    wait = 0;
    hurry = false;
    const n = ++version, text = input.value.trim();
    if (text.length < 2) return text ? close() : show(recent());
    wait = setTimeout(async () => {
      const found = await api("GET", "/api/places?q=" + encodeURIComponent(text), null, true).catch(() => []);
      if (n !== version || document.activeElement !== input) return;
      wait = 0;
      if (!hurry) return show(found);
      close();
      found.length ? pick(found[0]) : input.dispatchEvent(new Event("change"));
    }, 120);
  });
  input.addEventListener("keydown", e => {
    if (!list && wait && e.key === "Enter" && !e.ctrlKey) {
      // Enter skôr, než prišli výsledky, platí pre prvý z nich.
      hurry = true;
      e.preventDefault();
      e.stopPropagation();
    }
    if (!list && e.key === "ArrowDown") offer();
    if (!list) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); mark(active + (e.key === "ArrowDown" ? 1 : active < 0 ? 0 : -1)); }
    else if (e.key === "Enter" && !e.ctrlKey && (active >= 0 || input.value.trim())) { e.preventDefault(); e.stopPropagation(); pick(items[Math.max(active, 0)]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
  });
  input.addEventListener("blur", () => { version++; close(); });
  document.addEventListener("scroll", e => { if (list && !list.contains(e.target)) close(); }, true);
}

let makes = {};
export async function loadMakes() {
  makes = await api("GET", "/api/makes", null, true).catch(() => makes);
  $("#makes").replaceChildren(...Object.keys(makes).sort((a, b) => a.localeCompare(b, "sk")).map(m => h("option", {value: m})));
}
export const modelsOf = make => makes[make] || [];

// ---------- stránky ----------
export const page = () => (location.hash.slice(1).split("/")[0] || "pracovna");
export function go(name, id) { location.hash = name + (id ? "/" + id : ""); }
