// Pracovňa používa rovnakú databázu a poradie fotiek ako knižnica.
const studio = (() => {
  let mode = "local", row = null, index = 0, total = 0, version = 0, focusId;
  let statusData, stamp, uploadStamp, frozen = false, saving, hardware;
  const fields = () => $$("#results [data-field]");
  const isHome = () => $("#tab-home").classList.contains("active");
  const goto = name => $(`#tabs [data-tab="${name}"]`).click();
  const uploading = () => !!statusData?.upload.batch?.active || ["running", "waiting_rate", "waiting_user"].includes(statusData?.upload.state);
  const dirty = () => row ? fields().filter(el => el.value !== el.dataset.saved) : [];
  const text = (id, value) => {
    const el = $("#" + id);
    if (el.textContent !== value) el.textContent = value;
  };
  function showMode(next) {
    mode = next;
    for (const button of $$("[data-mode]")) button.setAttribute("aria-pressed", String(mode === button.dataset.mode));
    text("modeHelp", mode === "local"
      ? "Prečíta ŠPZ, určí krajinu, rozpozná auto a nájde duplicity."
      : "AI preverí auto aj detail ŠPZ. Bez zhody oboch výsledkov fotka počká na kontrolu.");
    controls();
  }
  async function devices() {
    try {
      hardware = await api("GET", "/api/automation/hardware");
      const {pc, vehicle} = hardware;
      text("whereRun", pc.gpu ? "GPU + CPU" : pc.ready ? "Procesor" : pc.available ? "Automaticky" : "Procesor");
      const compute = pc.gpu ? pc.device : pc.ready ? "Procesor" : pc.gpu_name || "Procesor";
      text("specs", [compute + (pc.vram_mb ? " · " + Math.round(pc.vram_mb/1024) + " GB" : ""),
        `Vlákna procesora · ${pc.cpu_count}  /  Načítanie fotiek · ${pc.workers}`,
        pc.reason, vehicle.ready ? `Autá · ${vehicle.model}${vehicle.device === "auto" ? "" : " · " + vehicle.device}` : vehicle.error,
        statusData?.job?.result?.model ? "Posledná kontrola AI · " + statusData.job.result.model : "",
        "Výkon sa prispôsobí dostupnej pamäti a hardvéru."].filter(Boolean).join("\n"));
    } catch { text("specs", "Údaje o počítači sa nepodarilo načítať."); }
  }
  function controls() {
    const blocked = frozen || statusData?.busy || uploading();
    const locked = !row || ["uploading", "check", "done"].includes(row.upload_status) ||
      (row.upload_status === "queued" && statusData?.upload.batch?.active);
    const excluded = row?.review === "skip" || row?.upload_status === "skipped";
    for (const id of ["addPhotos", "addFolder", "processAll", "emptyPick", "localMode", "aiMode"]) $("#" + id).disabled = !!blocked;
    $("#publishRecursive").disabled = !!blocked;
    $("#addFolder").disabled = !!blocked || statusData?.upload.state === "paused";
    $("#previousPhoto").disabled = frozen || index === 0;
    $("#nextPhoto").disabled = frozen || index + 1 >= total;
    $("#processAll").hidden = total < 2;
    $("#process").disabled = !!(blocked || locked || excluded);
    $("#process span").textContent = statusData?.busy ? "Spracúvam…" : !row ? "Vybrať a spracovať fotky" : mode === "ai" ? "Spracovať s AI" : "Spracovať fotku";
    if (!row) $("#process").disabled = !!blocked;
    for (const el of fields()) el.disabled = !!(frozen || locked || statusData?.busy);
    $("#savePhoto").disabled = !!(frozen || locked || statusData?.busy || !dirty().length);
    if (!row) return;
    const pending = row.upload_status === "queued";
    const review = ["check","failed"].includes(row.upload_status);
    const duplicate = CFG.upload.skip_duplicates && ["exact","similar"].includes(row.dup_kind);
    const complete = $("#w_plate").value.trim() && $("#w_plate_country").value;
    const active = row.upload_status === "uploading";
    const done = row.upload_status === "done";
    const needsScan = ["new", "error"].includes(row.stage);
    const many = (statusData?.stats.queued || 0) > 1;
    const action = $("#preparePhoto");
    action.disabled = !!(blocked || (!review && (done || excluded || duplicate || needsScan || !complete)));
    action.textContent = done ? "Nahrané" : review ? "Overiť nahrávanie" : pending
      ? (many || CFG.upload.auto_submit ? "Prejsť na nahrávanie" : "Vyplniť na PlatesMania")
      : row.review === "ok" ? "Zaradiť na nahrávanie" : "Schváliť a zaradiť";
    text("nextHint", done ? "Táto fotka už bola nahraná." : active ? "Skontrolujte samostatné okno PlatesMania."
      : review ? row.upload_error || "Skontrolujte stav fotky na webe." : excluded ? "Fotka je preskočená. Môžete ju vrátiť v knižnici."
      : duplicate ? `Pravdepodobná kópia fotky #${row.dup_of}. Skontrolujte ju v knižnici.`
      : needsScan ? row.error || "Najprv spracujte fotku."
      : !complete ? "Na zaradenie treba ŠPZ a krajinu."
      : pending ? (many || CFG.upload.auto_submit ? "Skontrolujte poradie a režim odosielania." : "Fotku odošlete až po kontrole na webe.")
      : "Zaradením sa fotka ešte neodošle.");
  }
  function options(r, detail) {
    const box = $("#suggestions");
    box.replaceChildren();
    function offer(label, values) {
      const b = document.createElement("button");
      b.textContent = label;
      b.onclick = () => {
        for (const [k,v] of Object.entries(values)) if (!$("#w_" + k).disabled) $("#w_" + k).value = v;
        controls();
      };
      box.appendChild(b);
    }
    if (r.plate_alt && r.plate_alt !== r.plate) offer("Iná ŠPZ · " + r.plate_alt, {plate: r.plate_alt});
    if (detail.country_alt) offer("Iná krajina · " + detail.country_alt, {plate_country: detail.country_alt});
    const ai = detail.ai;
    if (ai?.make && !detail.shorter && (ai.make !== r.make || (ai.model && ai.model !== r.model))) {
      offer(`AI · ${ai.make} ${ai.model || ""}`, {make: ai.make, model: ai.model || ""});
    }
    const local = detail.local;
    if (local?.make && local.model && r.model && (local.model !== r.model || local.make !== r.make))
      offer(`Lokálne · ${local.make} ${local.model}`, {make:local.make, model:local.model});
    const agree = ai && r.plate && r.plate === ai.plate && r.plate_country === ai.country && !r.plate_alt;
    const car = ai?.model && local?.model && ai.model === r.model && local.model === r.model && ai.make === r.make && local.make === r.make;
    $("#matched").hidden = !agree;
    text("matched", car ? "Zhodná ŠPZ, krajina aj auto" : "AI potvrdila ŠPZ a krajinu");
    if (!r.make || !r.model) {
      for (const v of detail.local?.alternatives?.slice(0, 3) || []) {
        if (v.make && (!r.make || r.make === v.make) && v.model)
          offer(`${v.make} ${v.model}`, {make: v.make, model: v.model});
      }
    }
    box.hidden = !box.childElementCount;
    if (!box.hidden) box.prepend("Návrhy na overenie ");
  }
  function render(r, detail) {
    row = r;
    text("position", r ? `${index + 1} / ${total}` : "0 / 0");
    text("libraryCount", String(total));
    text("currentFile", r ? r.src_path.split(/[\\/]/).pop() : "Náhľad");
    $("#photo").hidden = $("#zoomPhoto").hidden = $("#results").hidden = !r;
    $("#emptyPhoto").hidden = !!r;
    $("#matched").hidden = true;
    $("#cropPanel").hidden = !r?.bbox;
    $("#readPlate").hidden = !r?.plate;
    $("#wash").style.backgroundImage = r ? `url("/api/photos/${r.id}/thumb")` : "";
    if (r) {
      const src = `/api/photos/${r.id}/image?max=1600`;
      if ($("#photo").getAttribute("src") !== src) $("#photo").src = src;
      if (r.bbox) $("#crop").src = `/api/photos/${r.id}/plate?v=${encodeURIComponent(r.bbox)}`;
      text("quality", r.plate_alt ? "Overiť" : r.plate_conf != null ? (r.plate_conf < 1 && r.plate_conf >= .995 ? "> 99 %" : Math.round(r.plate_conf * 100) + " %") : "Ručne");
      $("#quality").classList.toggle("uncertain", !!r.plate_alt || r.plate_conf < CFG.recognition.min_plate_conf);
      for (const el of fields()) {
        el.value = r[el.dataset.field] || "";
        el.dataset.saved = el.value;
      }
      text("rowStatus", r.upload_status === "done" ? "Nahrané" : r.upload_status === "queued" ? "V poradí"
        : r.review === "ok" ? "Schválené" : r.review === "skip" ? "Preskočené" : r.stage === "analyzed" ? "Na kontrolu" : "Na spracovanie");
      text("dateSource", r.date_src === "file" ? "· podľa súboru, overte ho" : r.date_src === "exif" ? "· z fotky" : "");
      $("#holdReason").hidden = r.review !== "pending" || r.upload_status !== "none" || !r.upload_error;
      text("holdReason", r.upload_error || "");
      options(r, detail);
    }
    controls();
  }
  async function open(id, at) {
    const n = ++version;
    const target = id || focusId;
    focusId = undefined;
    const pos = target ? (await api("GET", "/api/automation/focus?pid=" + target)).index : at ?? index;
    const res = await api("GET", `/api/photos?size=1&page=${pos}`);
    const r = res.rows[0];
    const detail = r ? await api("GET", "/api/automation/result/" + r.id) : {};
    if (n !== version || dirty().length) return;
    if (!r && res.total && pos) return open(null, 0);
    index = pos;
    total = res.total;
    render(r, detail);
  }
  async function save() {
    if (saving) return saving;
    if (!row || !dirty().length) return true;
    const updates = {};
    for (const el of dirty()) {
      if (!el.reportValidity()) return false;
      updates[el.dataset.field] = el.value || null;
    }
    frozen = true;
    controls();
    saving = (async () => {
      try {
        row = await api("PATCH", "/api/photos/" + row.id, updates);
        for (const el of fields()) {
          el.value = row[el.dataset.field] || "";
          el.dataset.saved = el.value;
        }
        return true;
      } catch { return false; }
      finally { frozen = false; saving = null; controls(); }
    })();
    return saving;
  }
  async function run(source, publish = false) {
    if (frozen || !await save()) return;
    frozen = true;
    controls();
    try {
      if (source === "files" || source === "folder") {
        const picked = await api("POST", "/api/pick-" + source);
        if (!picked[source]?.length) return;
        source = picked;
      }
      const options = publish ? {publish:true, recursive:$("#publishRecursive").checked} : {};
      await api("POST", "/api/automation", {mode, ...source, ...options});
      $("#overview").hidden = true;
    } catch (e) { if (!e.status) toast("Spojenie s aplikáciou zlyhalo."); }
    finally { frozen = false; controls(); }
  }
  async function prepare() {
    if (!await save()) return;
    if (["failed", "check"].includes(row.upload_status)) return goto("upload");
    if (row.upload_status === "queued") {
      const current = await api("GET", "/api/status");
      if (current.upload.auto_submit || CFG.upload.auto_submit || current.stats.queued !== 1) return goto("upload");
      if (confirm(`Pripojiť fotku k formuláru na ${CFG.upload.base_url}? Web môže súbor spracovať už pri výbere. Odoslanie potvrdíte na webe.`)) {
        await up(current.upload.state === "paused" ? "resume" : "start", {manual_id: row.id});
      }
      return;
    }
    if (row.review !== "ok") row = await api("PATCH", "/api/photos/" + row.id, {review:"ok"});
    const result = await up("enqueue", {mode:"ids", ids:[row.id]});
    if (!result.updated) toast("Skontrolujte stav fotky a duplicity v knižnici.");
    await open();
  }
  function showHeld() {
    $("#view").value = "held";
    $("#search").value = "";
    selected.clear();
    page = 0;
    goto("review");
  }
  function batchStatus(s) {
    const job = s.job, result = job?.result, u = s.upload;
    const batch = result?.approved ? u.batch : null;
    const held = s.stats.held || 0;
    $("#heldPhotos").hidden = !held;
    text("heldPhotos", `Na kontrolu · ${held}`);
    $("#batchInfo").hidden = !result?.publish || job.state !== "done" || !result.approved && !result.review;
    if ($("#batchInfo").hidden) return;
    const count = (result.review || 0) + (batch?.review || 0);
    const check = batch?.check || 0;
    const remaining = batch?.remaining || 0;
    const done = batch?.done || 0;
    text("batchTitle", batch?.stopped ? "Nahrávanie zastavené" : batch?.paused ? "Nahrávanie pozastavené"
      : batch?.active ? "Nahrávam priečinok na PlatesMania" : "Priečinok spracovaný");
    text("batchFigures", [`Nahrané ${done}`, `Na kontrolu ${count}`, remaining && `Čaká ${remaining}`,
      check && `Overiť odoslanie ${check}`, result.skipped && `Vynechané ${result.skipped}`].filter(Boolean).join("  ·  "));
    $("#batchBar").hidden = !batch?.active;
    $("#batchBar").max = batch?.total || 1;
    $("#batchBar").value = Math.max(0, (batch?.total || 0) - remaining);
    $("#batchReview").hidden = !count || !held;
    $("#batchCheck").hidden = !check || !s.stats.upload_check;
  }
  function status(s) {
    const u = s.upload, j = s.job;
    statusData = s;
    batchStatus(s);
    const active = uploading() || u.state === "error" || u.state === "paused";
    $("#activeUpload").hidden = !active;
    $("#activeStop").hidden = !uploading() && u.state !== "paused";
    $("#activePause").hidden = !u.batch?.active;
    text("activePause", u.state === "paused" ? "Pokračovať" : "Pozastaviť");
    text("activeStop", u.batch?.active ? "Zastaviť dávku" : "Zastaviť nahrávanie");
    if (active) {
      text("activeTitle", u.state === "waiting_user" ? "Formulár čaká na vašu kontrolu" : STATE_SK[u.state]);
      text("activeText", u.state === "waiting_rate" && u.next_in != null ? "Ďalšia fotka o " + fmtSec(u.next_in) : u.message);
    }
    const key = [j?.id, j?.state].join("/");
    const uploadKey = [u.current_id, s.stats.queued, s.stats.uploaded, s.stats.upload_failed, s.stats.upload_check, s.stats.held, u.batch?.active].join("/");
    if (key !== stamp || uploadStamp !== uploadKey) {
      const finished = j && j.state !== "running" && key !== stamp;
      if (isHome() && stamp !== undefined && !dirty().length && !saving)
        open(finished ? j.result?.first : undefined);
      if (finished && j.result?.mode) devices();
      if (key !== stamp) {
        const report = $("#overview"), warnings = j?.result?.warnings || [];
        report.hidden = !j?.result?.mode || j.state === "running" ||
          (j.result.publish && j.state === "done" && (j.result.approved || j.result.review) && !warnings.length);
        const one = j?.result?.processed === 1 && !j.result.errors && !j.result.skipped && j.state === "done";
        const summary = one && !j.result.publish ? (j.result.ai ? "Posledné spracovanie s AI" : "Posledné lokálne spracovanie")
          + " · " + (j.elapsed ? fmtSec(j.elapsed).trim() : "menej ako sekunda") : j?.message;
        report.textContent = [summary, ...warnings].join("\n");
        report.classList.toggle("attention", !!warnings.length || j?.state === "error" || !!j?.result?.errors);
      }
      stamp = key;
      uploadStamp = uploadKey;
    }
    controls();
  }
  function init() {
    for (const b of $$("[data-mode]")) b.onclick = () => showMode(b.dataset.mode);
    $("#whereRun").onclick = e => {
      $("#specs").hidden = !$("#specs").hidden;
      e.currentTarget.setAttribute("aria-expanded", String(!$("#specs").hidden));
      if (!$("#specs").hidden) devices();
    };
    $("#addPhotos").onclick = $("#emptyPick").onclick = () => run("files");
    $("#addFolder").onclick = () => run("folder", true);
    $("#heldPhotos").onclick = $("#batchReview").onclick = showHeld;
    $("#batchCheck").onclick = () => goto("upload");
    $("#activePause").onclick = () => up(statusData.upload.state === "paused" ? "resume" : "pause");
    $("#previousPhoto").onclick = async () => { if (await save()) open(null, index - 1); };
    $("#nextPhoto").onclick = async () => { if (await save()) open(null, index + 1); };
    $("#library").onclick = () => goto("review");
    $("#photo").onclick = $("#zoomPhoto").onclick = () => row && openModal(row);
    $("#photo").onerror = () => toast("Fotka sa nedá načítať. Skontrolujte umiestnenie súboru.");
    $("#process").onclick = () => run(row ? {ids:[row.id]} : "files");
    $("#processAll").onclick = () => run({incomplete:true});
    $("#savePhoto").onclick = async () => { if (await save()) { toast("Uložené"); open(); } };
    $("#preparePhoto").onclick = prepare;
    $("#activeOpen").onclick = () => goto("upload");
    $("#activeStop").onclick = () => up("stop");
    for (const el of fields()) el.addEventListener("input", controls);
    window.addEventListener("beforeunload", e => {
      if (dirty().length) { e.preventDefault(); e.returnValue = true; }
    });
    showMode(mode);
    loadMakes();
    devices();
    open();
  }
  return {init, status, open, save, focus(id) { focusId = id; goto("home"); }};
})();
