import {$, $$, api, app, duration, emit, h, loadMakes, on, page, photosAcc, refresh, setText, toast} from "./core.js";
import * as work from "./studio.js";
import * as library from "./library.js";
import * as upload from "./upload.js";
import * as settings from "./settings.js";

const pages = {pracovna: work, kniznica: library, nahravanie: upload, nastroje: settings, nastavenia: settings};
let current = "";

async function show() {
  const name = pages[page()] ? page() : "pracovna";
  if (name !== current && current && await pages[current].leave?.() === false) {
    history.replaceState(null, "", "#" + current);  // Neplatnú úpravu treba najprv opraviť.
    return;
  }
  current = name;
  for (const el of $$(".page")) el.hidden = el.id !== name;
  for (const a of $$("#tabs a")) a.toggleAttribute("aria-current", a.hash === "#" + name);
  document.body.dataset.page = name;
  await pages[name].enter?.(Number(location.hash.split("/")[1]) || 0, name);
}

// ---------- priebeh úlohy ----------
let lastJob = "";
function showJob({job, busy}) {
  const key = job ? `${job.id}/${job.state}` : "";
  const finished = lastJob && key !== lastJob && job && job.state !== "running";
  $("#job").hidden = !busy;
  if (busy) {
    setText($("#jobName"), job.name);
    setText($("#jobText"), job.message);
    setText($("#jobEta"), job.eta ? `Zostáva ${duration(job.eta)}` : "");
    const bar = $("#jobBar");
    if (job.total) { bar.max = job.total; bar.value = job.done; } else bar.removeAttribute("value");
  }
  if (finished) {
    const {warnings = [], approved, publish} = job.result, ready = app.status.stats.ready;
    toast([job.message, ...warnings].join(". ") || job.name, job.state === "error" || warnings.length ? "warn" : job.state === "done" ? "ok" : "",
      approved && !publish && ready && {label: `Nahrať ${photosAcc(ready)}`, run: () => upload.start()});
    emit("job", job);
  }
  lastJob = key || "none";
}

function showTitle({upload: u, job, busy, stats}) {
  const text = u.question ? "● Nahrala sa fotka?" : u.state === "waiting_user" ? "● Formulár čaká na vás"
    : busy && job.total ? `${job.done}/${job.total} Rozpoznávam` : stats.todo ? `(${stats.todo}) Na kontrolu` : "";
  document.title = (text ? text + " · " : "") + "PlatesMania Tool";
}

(async function init() {
  try {
    [app.options, app.cfg] = await Promise.all([api("GET", "/api/options"), api("GET", "/api/config")]);
  } catch {
    $("main").replaceChildren(h("div.card", null, h("h2", null, "Aplikácia neodpovedá"),
      h("p", null, "Spustite ju ikonou PlatesMania Tool a obnovte stránku."), h("button", {onclick: () => location.reload()}, "Obnoviť")));
    return;
  }
  $("#jobCancel").onclick = () => api("POST", "/api/job/cancel");
  on("status", status => { showJob(status); showTitle(status); });
  for (const module of new Set(Object.values(pages))) module.init();
  loadMakes();
  on("job", loadMakes);
  window.addEventListener("hashchange", show);
  refresh();
  if (!location.hash) history.replaceState(null, "", "#pracovna");
  await show();
  document.body.dataset.ready = "1";
})();
