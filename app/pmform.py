"""Vyplnenie formulára PlatesMania pre ľubovoľnú krajinu.

Nespolieha sa na pevný zoznam polí. Číta aktuálnu ponuku typov a viditeľné polia, rozdelí do nich ŠPZ
a po vyplnení ich znova prečíta. Čo sa nedá určiť jednoznačne, označí na kontrolu. Nič neodosiela.
"""
from __future__ import annotations

import re
import time
from datetime import datetime

from . import learning, plates, rules
from .config import cfg
from .plates import DIGITS, LETTERS, normalize
from .vehicle import key as name_key

FORM = "form:has(input#filename[type=file])"

# Viditeľné polia ŠPZ v poradí, v akom ich vidí používateľ. Ostatné známe polia formulára sa vynechajú.
FIELDS_JS = r"""form => {
  const other = /marka|model|modgen|ctype|country|search|^fon$/i;
  const out = [];
  form.querySelectorAll('input, select').forEach((el, index) => {
    if (el.disabled || /^(file|hidden|checkbox|radio|submit|button|search|password|image|reset|date|email)$/.test(el.type)) return;
    if (other.test(el.name) || other.test(el.id)) return;
    if (/^(year|month|day|photo location|vehicle brand)$/i.test(el.placeholder || '')) return;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || getComputedStyle(el).visibility === 'hidden') return;
    out.push({index, tag: el.tagName, key: el.id || el.name || '', max: el.maxLength > 0 ? el.maxLength : 0,
      x: r.x, y: r.y, h: r.height, value: el.value,
      options: el.tagName === 'SELECT' ? Array.from(el.options).filter(o => !o.disabled).map(o => [o.value, o.label.trim()]) : []});
  });
  return out;
}"""

OPTIONS_JS = """el => el.disabled ? [] : Array.from(el.options || [])
    .filter(o => !o.matches(':disabled') && !o.hidden && o.value).map(o => [o.value, o.label.trim()])"""

# Voľby pred odoslaním. Slúžia na učenie, heslá, skryté polia ani súbor sa nečítajú.
SNAPSHOT_JS = "() => { const fieldsOf = " + FIELDS_JS + r""";
  const form = document.querySelector('form:has(input#filename[type=file])');
  if (!form) return null;
  const pick = sel => { const el = form.querySelector(sel); const o = el && el.selectedOptions && el.selectedOptions[0];
    return o && o.value ? {value: o.value, label: o.label.trim()} : null; };
  const fields = fieldsOf(form).sort((a, b) => Math.abs(a.y - b.y) > a.h / 2 ? a.y - b.y : a.x - b.x);
  const all = form.querySelectorAll('input, select');
  return {
    type: pick('select#ctype'), look: pick('select#fon'), make: pick('select[name*=marka i]'),
    model: pick('select#model, select[name=model]'), generation: pick('select#modgen, select[name=modgen]'),
    plate: fields.map(f => { const el = all[f.index], o = el.selectedOptions && el.selectedOptions[0];
      return {key: f.key, text: o ? (o.value ? o.label.trim() : '') : el.value}; }),
    tags: Array.from(form.querySelectorAll('input[type=checkbox][name^=CheckBox]:checked'))
      .map(el => (el.labels && el.labels[0] ? el.labels[0].innerText : '').trim()).filter(Boolean),
  };
}"""

KEYWORDS = {
    "standard": r"^cars?\b|standard|regular|ordinary|nationwide|private|passenger|common|usual|normal|current",
    "motorcycle": r"motorcyc|motorbike|moped|scooter", "vanity": r"vanity|personali[sz]ed|custom|cherished|individual",
    "ev": r"electric|hybrid|emission|\bev\b", "historic": r"historic|oldtimer|classic|vintage|veteran|antique",
    "provisional": r"provisional|temporary|import", "transit": r"transit|export", "dealer": r"dealer|trade|test",
    "sport": r"sport|racing|rally", "agricultural": r"agricult|farm|tractor|forest",
    "construction": r"construction|machinery|special equipment", "trailer": r"trailer", "taxi": r"taxi|\bcabs?\b|hire",
    "commercial": r"commercial|truck|lorr|goods", "diplomatic": r"diplomat|consul|embassy",
    "police": r"police|gendarmer|carabinier", "military": r"militar|army|defen[cs]e|armed",
    "government": r"government|official|parliament|ministr|municipal", "old": r"\bold\b|before|until|former|19\d\d",
}


# Štítky slovenského formulára k 1. 1. 2027. Ukladá sa názov z webu, slovenský popis slúži iba rozhraniu.
TAGS = {
    "Vozidlo": {
        "bus": "autobus", "truck": "nákladné auto", "tractor unit": "ťahač", "trailer": "príves", "motorcycle": "motocykel",
        "motorhome": "obytné auto", "cabriolet": "kabriolet", "limousine": "limuzína", "hearse": "pohrebné vozidlo",
        "tractor": "traktor", "ATV": "štvorkolka", "trike": "trojkolka"},
    "Technika": {
        "aerial device truck": "plošina", "concrete mixer": "domiešavač", "drilling rig": "vrtná súprava", "dumper": "sklápač",
        "excavator": "bager", "food truck": "pojazdné občerstvenie", "garbage truck": "smetiarske auto",
        "road roller": "cestný valec", "tanker": "cisterna", "tow truck": "odťahové vozidlo",
        "truck-mounted crane": "autožeriav"},
    "Využitie": {
        "taxicab": "taxi", "police": "polícia", "ambulance": "sanitka", "fire appliance": "hasiči", "rental": "požičovňa",
        "training vehicle": "autoškola", "wedding car": "svadobné auto", "cash-in-transit vehicle": "prevoz peňazí",
        "ADR": "nebezpečný náklad (ADR)", "test drive": "testovacia jazda",
        "unmarked with emergency lights": "neoznačené s majákom"},
    "Stav a doplnky": {
        "vinyl wrapping": "polep", "aerography": "airbrush", "roof box": "strešný box", "damaged": "poškodené",
        "abandoned vehicle": "opustené vozidlo", "armored": "pancierované"},
    "Značka": {
        "new letter combination": "nová kombinácia písmen", "plate for brand or model of vehicle": "ŠPZ podľa značky alebo modelu",
        "transferred/reissued plate": "prenesená alebo znova vydaná", "non-standard plate": "neštandardná",
        "remade plate": "nanovo vyrobená", "deliberately changed license plate": "úmyselne upravená",
        "repeater": "zopakovaná na vozidle"},
    "Fotka": {
        "archive photo": "archívna fotka", "improper parking": "zlé parkovanie", "road accident": "dopravná nehoda",
        "traffic code violation": "porušenie predpisov", "spyspot": "utajený prototyp"},
}


class Mismatch(Exception):
    """Formulár nezodpovedá fotke a nesmie sa odoslať."""


# ---------- typ značky ----------
def label_pattern(label: str) -> list[re.Pattern]:
    """Tvary z popisu typu. „Dealer (AB M(A)123)“ znamená dve písmená, M, voliteľné písmeno a tri číslice."""
    out = []
    for text in re.findall(r"\(((?:[^()]|\([^()]*\))*)\)", label) or []:
        if not re.search(r"\d", text) or not re.fullmatch(r"[A-Z0-9()\s.\-·]+", text) or re.fullmatch(r"(19|20)\d\d", text.strip()):
            continue
        pattern = ""
        for optional, letters, digits in re.findall(r"\(([A-Z]+)\)|([A-Z]+)|(\d+)", text):
            if optional:
                pattern += f"[A-Z]{{0,{len(optional)}}}"
            elif digits:
                pattern += rf"\d{{{len(digits)}}}"
            elif letters in LETTERS[:len(letters)] or set(letters) == {"A"}:
                pattern += f"[A-Z]{{{len(letters)}}}"  # AB je iba ukážka poradia písmen
            else:
                pattern += letters
        if pattern:
            out.append(re.compile(pattern))
    return out


def choose_type(options: list, row: dict) -> tuple[str, str, bool] | None:
    """Typ z ponuky webu ako (hodnota, popis, istota)."""
    options = [(v, label) for v, label in options if v]
    if not options:
        return None
    kind, plate = rules.plate_kind(row), normalize(row.get("plate"))
    learned = learning.best("type", learning.type_key(row))
    for value, label in options:
        if learned and label == learned:
            return value, label, True
    words = [o for o in options if re.search(KEYWORDS.get(kind, r"(?!)"), o[1], re.I)]
    fitting = [o for o in options if any(p.fullmatch(plate) for p in label_pattern(o[1]))]
    if kind == "standard":
        exact = [o for o in fitting if not any(re.search(w, o[1], re.I) for k, w in KEYWORDS.items() if k != "standard")]
        if exact:
            return *exact[0], True
        first = words[0] if words else options[0]
        return *first, bool(words) or first == options[0]
    both = [o for o in fitting if o in words]
    if both:
        return *both[0], True
    if words:
        return *words[0], len(words) == 1
    if fitting:
        return *fitting[0], False
    return *options[0], False


def choose_look(options: list, row: dict) -> tuple[str, str, bool] | None:
    """Vzhľad tabuľky podľa počtu riadkov a série. None ponechá voľbu webu."""
    options = [(v, label) for v, label in options if v]
    if len(options) < 2:
        return None
    learned = learning.best("look", learning.look_key(row))
    for value, label in options:
        if learned and label == learned:
            return value, label, True
    two = [o for o in options if re.search(r"two|double|2[- ]?row|square", o[1], re.I)]
    rows = (row.get("plate_rows") or 1) == 2
    wanted = two if rows else [o for o in options if o not in two]
    if not wanted:
        return None
    dated = [o for o in wanted if re.search(r"\b20\d\d\b", o[1])]
    new = learning.look_key(row).endswith("2023")
    if row.get("plate_country") == "SK" and dated:
        wanted = dated if new else [o for o in wanted if o not in dated] or wanted
    return *wanted[0], row.get("plate_country") == "SK" and rules.plate_kind(row) in ("standard", "vanity")


# ---------- rozdelenie ŠPZ do polí ----------
def _visual(fields: list[dict]) -> list[dict]:
    """Poradie čítania: po riadkoch zhora, v riadku zľava."""
    out: list[list[dict]] = []
    for f in sorted(fields, key=lambda f: f["y"]):
        row = next((r for r in out if abs(r[0]["y"] - f["y"]) <= max(r[0]["h"], f["h"]) / 2), None)
        row.append(f) if row else out.append([f])
    return [f for row in out for f in sorted(row, key=lambda f: f["x"])]


def _codes(label: str) -> list[str]:
    """Kódy z popisu možnosti, napr. „BA“, „Wien (W)“ alebo „77 – Moskva“."""
    whole = normalize(label)
    parts = [normalize(p) for p in re.split(r"[\s()\-–/,.:]+", label)]
    short = [p for p in parts if p and (len(p) <= 3 and p == p.upper())]
    return [whole] + [p for p in short if p != whole and re.search(rf"(?<!\w){re.escape(p)}(?!\w)", label)]


def _meaning(key: str) -> str:
    return "D" if re.search(r"dig|num|cif", key, re.I) else "L" if re.search(r"let|buk|ser", key, re.I) else ""


def split(fields: list[dict], row: dict) -> tuple[list[dict], bool]:
    """Priradí časti ŠPZ viditeľným poliam. Vráti (zoznam {field, text, value}, jednoznačnosť)."""
    plate = normalize(row.get("plate"))
    typed = plates.split_typed(row.get("plate_text"))
    typed = typed if len(typed) > 1 and "".join(typed) == plate else []
    groupings = [typed] if typed else plates.groupings(row.get("plate_country"), plate)
    edges = []
    for groups in groupings:
        ends, pos = set(), 0
        for part in groups:
            pos += len(part)
            ends.add(pos)
        edges.append(ends)
    found: list[tuple[float, list]] = []

    def walk(i: int, pos: int, score: float, parts: list):
        if i == len(fields):
            if pos == len(plate):
                bonus = max((len({p["end"] for p in parts if p["text"]} & ends) - .6 * len(ends) for ends in edges), default=0)
                found.append((score + bonus * (3 if typed else .6), parts))
            return
        f, rest = fields[i], plate[pos:]
        # Prázdne pole je prípustné, napr. región uvedený mimo čísla.
        walk(i + 1, pos, score - 1.6, parts + [{"field": f, "text": "", "value": "", "end": pos}])
        if f["tag"] == "SELECT":
            best: dict[str, str] = {}
            for value, label in f["options"]:
                for code in _codes(label) if value or label else []:
                    if code and rest.startswith(code):
                        best.setdefault(code, value)
            for code, value in best.items():
                walk(i + 1, pos + len(code), score + 1.5 + .2 * len(code),
                     parts + [{"field": f, "text": code, "value": value, "end": pos + len(code)}])
            return
        kind, limit = _meaning(f["key"]), min(f["max"] or len(rest), len(rest))
        for n in range(1, limit + 1):
            text = rest[:n]
            if kind:
                right = sum(ch in (DIGITS if kind == "D" else LETTERS) for ch in text)
                if not right:
                    break
                fit = 1.0 if right == n else -1.2
            else:
                fit = .6
            walk(i + 1, pos + n, score + fit, parts + [{"field": f, "text": text, "value": "", "end": pos + n}])

    if plate and len(fields) <= 7:
        walk(0, 0, 0.0, [])
    if not found:
        return [], False
    found.sort(key=lambda item: -item[0])
    top = found[0]
    texts = [p["text"] for p in top[1]]
    rival = next((f for f in found[1:] if [p["text"] for p in f[1]] != texts), None)
    clear = not rival or top[0] - rival[0] > .25
    return top[1], clear and all(p["text"] for p in top[1])


# ---------- auto ----------
def model_names(make: str, model: str) -> list[str]:
    """Spôsoby, akými môže web zapísať rovnaký model."""
    names = [model]
    found = re.fullmatch(r"([A-Z]{1,3})[- ]Class", model)
    if found:
        letter = found[1]
        names += [f"{letter}-Klasse", letter] + (["ML-Klasse", "ML"] if letter == "M" else [])
    elif "mercedes" in make.casefold() and re.fullmatch(r"[A-Z]{2,3}", model):
        names += [f"{model}-Klasse", f"{model}-Class"]
    found = re.fullmatch(r"(\d) Series", model)
    if found:
        names += [f"{found[1]}-Series", f"{found[1]}er", f"{found[1]}-er Reihe", f"{found[1]}er-Reihe", f"{found[1]}-Serie"]
    if "land rover" in make.casefold():
        names += [re.sub(r"^Range Rover ", "", model)]
    aliases = {"Ceed": ["Cee'd"], "ProCeed": ["Pro Cee'd"], "Up": ["Up!"], "Cooper": ["Hatch", "Hardtop", "One/Cooper"],
               "Mustang Mach-E": ["Mach-E"], "Transporter": ["Transporter/Caravelle/Multivan"],
               "Beetle": ["New Beetle"], "Prius+": ["Prius v", "Prius Plus"]}
    return list(dict.fromkeys([*names, *aliases.get(model, [])]))


MAKE_NAMES = {"volkswagen": ["VW"], "mercedesbenz": ["Mercedes", "Mercedes-Benz"], "ds": ["DS Automobiles"],
              "ssangyong": ["SsangYong", "KGM"], "landrover": ["Land Rover", "Rover Land Rover"], "lada": ["Lada", "VAZ", "Lada (VAZ)"]}


def match_name(options: list, names: list[str], learned: str | None = None) -> tuple[str, str, bool] | None:
    """Možnosť podľa názvu, nikdy podľa internej hodnoty. Číslo 500 môže mať v ponuke aj iné auto."""
    options = [(v, label) for v, label in options if v and label]
    for name in names:
        same = [o for o in options if o[1].casefold() == name.casefold()]
        same = same or [o for o in options if name_key(o[1]) and name_key(o[1]) == name_key(name)]
        if len({v for v, _ in same}) == 1:
            return *same[0], True
        if same:
            return None
    for value, label in options:
        if learned and label == learned:
            return value, label, True
    for name in names[:1]:
        if len(name_key(name)) >= 3:
            near = [o for o in options if re.match(re.escape(name) + r"(?=[\s/(,-])", o[1], re.I)]
            if len(near) == 1:
                return *near[0], False
    return None


class Filler:
    """Jedno vyplnenie. wait, check a remember dodáva nahrávač, aby fungovala pauza, stop aj kontrola zmien."""

    def __init__(self, page, row: dict, *, wait, check, remember=None, suggest=None, alone: bool = False):
        self.page, self.row = page, row
        self.alone = alone  # Automatika nemá koho požiadať o doplnenie nepovinných údajov.
        self.form = page.locator(FORM)
        self.wait, self.check = wait, check
        self.remember = remember or (lambda key, loc: None)
        self.suggest = suggest
        self.todo: list[dict] = []

    def note(self, text: str, selector: str = "") -> None:
        if not any(t["text"] == text for t in self.todo):
            self.todo.append({"text": text, "selector": selector})

    # ---------- pomocné ----------
    def _options(self, loc) -> list:
        return loc.evaluate(OPTIONS_JS) if loc.count() == 1 else []

    def _await_options(self, loc, ms: int, minimum: int = 1) -> list:
        deadline, last = time.monotonic() + ms / 1000, None
        while True:
            self.check()
            options = self._options(loc)
            # Ponuka sa môže dopĺňať postupne, použi ju až po ustálení.
            if len(options) >= minimum and options == last:
                return options
            last = options
            if time.monotonic() >= deadline:
                return options
            self.wait(self.page, 150)

    def _pick(self, loc, value: str, force: bool = False) -> bool:
        self.check()
        loc.select_option(value=value, force=force, timeout=5000)
        return loc.input_value() == value

    def _fields(self) -> list[dict]:
        last = None
        for _ in range(14):
            fields = _visual(self.form.evaluate(FIELDS_JS))
            keys = [(f["key"], f["index"], len(f["options"])) for f in fields]
            if fields and keys == last:
                return fields
            last = keys
            self.wait(self.page, 120)
        return _visual(self.form.evaluate(FIELDS_JS))

    def _locator(self, field: dict):
        return self.form.locator("input, select").nth(field["index"])

    # ---------- kroky ----------
    def type(self) -> None:
        loc = self.form.locator("select#ctype")
        found = choose_type(self._options(loc), self.row)
        if not found:
            return
        value, label, sure = found
        if not self._pick(loc, value):
            raise Mismatch("Typ značky sa vo formulári nedá zvoliť.")
        self.remember("type", loc)
        kind = rules.plate_kind(self.row)
        if not sure or (kind != "standard" and not learning.best("type", learning.type_key(self.row))):
            self.note(f"overte typ značky „{label}“", "#ctype")

    def look(self) -> None:
        loc = self.form.locator("select#fon")
        if loc.count() != 1 or not loc.is_visible():
            return
        found = choose_look(self._await_options(loc, 1500), self.row)
        if found and self._pick(loc, found[0]):
            self.remember("look", loc)
            if not found[2]:
                self.note(f"overte vzhľad tabuľky „{found[1]}“", "#fon")
        elif (self.row.get("plate_rows") or 1) == 2:
            self.note("vyberte vzhľad dvojriadkovej tabuľky", "#fon")

    def plate(self) -> None:
        wanted = plates.pretty(self.row.get("plate_country"), self.row.get("plate"),
                               plates.split_typed(self.row.get("plate_text")))
        for _ in range(2):  # Po vyplnení prvej časti môže web polia prekresliť.
            fields = self._fields()
            parts, clear = split(fields, self.row)
            if not parts:
                break
            for part in parts:
                loc = self._locator(part["field"])
                self.check()
                if part["field"]["tag"] == "SELECT":
                    value = part["value"] or self._region(part["field"])
                    if value:
                        loc.select_option(value=value, timeout=4000)
                elif part["text"]:
                    loc.fill(part["text"], timeout=3000)
                    loc.blur()
                elif loc.input_value():
                    loc.fill("", timeout=3000)
            if self._written(parts) == normalize(self.row.get("plate")):
                for part in parts:
                    if part["text"]:
                        self.remember("plate", self._locator(part["field"]))
                    elif part["field"]["tag"] == "SELECT" and not self._region(part["field"]):
                        self.note("vyberte región ŠPZ", self._selector(part["field"]))
                if not clear and all(p["text"] or p["field"]["tag"] == "SELECT" for p in parts) \
                        and len(plates.groupings(self.row.get("plate_country"), self.row.get("plate"))) > 1:
                    self.note(f"overte rozdelenie ŠPZ {wanted}", self._selector(parts[0]["field"]))
                elif any(not p["text"] and p["field"]["tag"] != "SELECT" for p in parts):
                    self.note(f"overte polia ŠPZ {wanted}", self._selector(parts[0]["field"]))
                return
        self.note(f"zadajte ŠPZ {wanted} ručne", "#ctype")

    def _selector(self, field: dict) -> str:
        return "#" + field["key"] if re.fullmatch(r"[A-Za-z][\w-]*", field["key"]) else ""

    def _region(self, field: dict) -> str:
        """Región mimo čísla, napr. štát USA alebo departement. Údaj zadá používateľ alebo prečíta AI."""
        region = self.row.get("plate_region") or ""
        if not region:
            return ""
        found = match_name(field["options"], [region])
        if found:
            return found[0]
        code = normalize(region)
        return next((v for v, label in field["options"] if v and code in _codes(label)), "")

    def _written(self, parts: list[dict]) -> str:
        """Spätné prečítanie vyplnených polí. Zmena zloženia polí znamená, že treba začať znova."""
        current = {f["index"]: f for f in self.form.evaluate(FIELDS_JS)}
        if set(current) != {p["field"]["index"] for p in parts}:
            return ""
        text = ""
        for part in parts:
            value = current[part["field"]["index"]]["value"]
            if part["field"]["tag"] != "SELECT":
                text += normalize(value)
            elif part["text"]:
                text += part["text"] if value == part["value"] else "?"
        return text

    def vehicle(self) -> None:
        make, model = self.row.get("make") or "", self.row.get("model") or ""
        loc = self.form.locator("select[name*=marka i], select[name*=brand i], select[name=make]").first
        if not loc.count() or not loc.is_visible():
            return
        if not make:
            self.note("doplňte výrobcu a model vozidla", "[name=markaavto]")
            return
        names = [make, *MAKE_NAMES.get(name_key(make), [])]
        found = match_name(self._await_options(loc, 4000), names, learning.best("make", name_key(make)))
        if not found or not self._pick(loc, found[0]):
            self.note(f"vyberte výrobcu {make}", "[name=markaavto]")
            return
        self.remember("make", loc)
        if not model:
            self.note("doplňte model vozidla", "#model")
            return
        loc = self.form.locator("select#model, select[name=model]").first
        if not loc.count():
            return
        options = self._await_options(loc, 7000)
        learned = learning.best("model", f"{name_key(make)}|{name_key(model)}")
        found = match_name(options, model_names(make, model), learned) if loc.is_visible() else None
        if not found or not self._pick(loc, found[0]):
            self.note(f"vyberte model {make} {model}", "#model")
            return
        self.remember("model", loc)
        if not found[2]:
            self.note(f"overte model „{found[1]}“", "#model")
        self.generation()

    def generation(self) -> None:
        loc = self.form.locator("select#modgen, select[name=modgen]")
        if loc.count() != 1:
            return
        options = self._await_options(loc, 2500)
        if not options or not loc.is_visible():
            return
        saved = self.row.get("generation") or ""
        found = match_name(options, [saved]) if saved else None
        if found:
            self._pick(loc, found[0])
        elif len(options) == 1:
            self._pick(loc, options[0][0])
        else:
            label = self.suggest([o[1] for o in options]) if self.suggest else ""
            value = next((v for v, text in options if label and text == label), "")
            if value:
                self._pick(loc, value)
                self.note(f"overte generáciu „{label}“", "#modgen")
            elif not self.alone:
                self.note("vyberte generáciu vozidla", "#modgen")  # bod 12.3 dovoľuje ponechať ju prázdnu

    def date(self) -> None:
        """Dátum z EXIF si web načíta z fotky. Ručne sa dopĺňa iba do polí, ktoré sú viditeľné a prázdne."""
        if self.row.get("date_src") not in ("manual", "exif") or not self.row.get("taken_at"):
            return
        try:
            day = datetime.fromisoformat(self.row["taken_at"])
        except ValueError:
            return
        parts = [f"{day.year}", f"{day.month:02}", f"{day.day:02}"]
        inputs = [self.form.locator(f'input[placeholder="{name}" i]:visible') for name in ("Year", "Month", "Day")]
        for _ in range(5):
            if all(f.count() == 1 and f.is_editable() for f in inputs):
                break
            self.check()
            self.wait(self.page, 150)
        else:
            if any(f.count() for f in inputs):
                self.note(f"skontrolujte dátum fotenia {day:%d.%m.%Y}")
            return
        values = [f.input_value().strip() for f in inputs]
        if any(v and v not in (p, str(int(p))) for v, p in zip(values, parts)):
            self.note(f"skontrolujte dátum fotenia {day:%d.%m.%Y}", 'input[placeholder="Year"]')
            return
        for field, value, part in zip(inputs, values, parts):
            if not value:
                field.fill(part, timeout=2000)
                field.blur()

    def place(self) -> None:
        """Miesto patrí do popisu, kde ho web vyžaduje, alebo ho web prečíta zo súboru.

        Samostatné pole vyhľadáva v ponuke webu, preto sa vypĺňa, iba keď má používateľ dopĺňanie do popisu vypnuté.
        """
        name = self.row.get("place") or ""
        loc = self.form.locator('input[placeholder="Photo location" i]:visible')
        in_file = self.row.get("lat") is not None and (self.row.get("gps_src") != "manual" or cfg["photo"]["embed_details"])
        if in_file or name and (cfg["upload"]["place_in_description"] or loc.count() != 1):
            return
        if not name:
            if "place" not in rules.dismissed(self.row):
                self.note("doplňte miesto fotenia", 'input[placeholder="Photo location"]' if loc.count() == 1 else "[name=dop]")
            return
        if loc.is_editable() and not loc.input_value().strip():
            loc.fill(name, timeout=2500)
        if loc.input_value().strip() != name or not loc.get_attribute("name") \
                or loc.evaluate("el => el.matches('.ui-autocomplete-input,[role=combobox],[list]')"):
            self.note(f"vyberte miesto fotenia {name}", 'input[placeholder="Photo location"]')

    def details(self, text: str) -> None:
        loc = self.form.locator('textarea[name="dop"]')
        if text and loc.count() == 1 and loc.is_editable():
            loc.fill(text, timeout=3000)

    def tags(self) -> None:
        wanted = rules._json(self.row.get("tags"))
        if not isinstance(wanted, list):
            return
        for tag in wanted:
            done = self.form.evaluate("""(form, tag) => {
              const clean = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
              const box = Array.from(form.querySelectorAll('input[type=checkbox][name^=CheckBox]'))
                .find(el => el.labels && Array.from(el.labels).some(l => clean(l.textContent) === clean(tag)));
              if (box && !box.checked) box.click();
              return !!box && box.checked;
            }""", str(tag))
            if not done:
                self.note(f"označte štítok „{tag}“")

    def run(self, details: str = "") -> list[dict]:
        self.type()
        self.plate()
        self.look()  # Ponuka vzhľadov sa môže zmeniť podľa typu, preto až po ustálení polí.
        self.vehicle()
        self.date()
        self.place()
        self.details(details)
        self.tags()
        return self.todo


# Posledný stav volieb tesne pred odoslaním. Po kliknutí na Upload by ho už na novej stránke nebolo odkiaľ prečítať.
SUBMIT_JS = "() => { const snapshot = " + SNAPSHOT_JS + r""";
  const form = document.querySelector('form:has(input#filename[type=file])');
  if (!form || form.dataset.platesWatched) return;
  form.dataset.platesWatched = '1';
  form.addEventListener('submit', () => { try { window.platesForm?.(snapshot()); } catch {} }, true);
}"""


def snapshot(page) -> dict | None:
    return page.evaluate(SNAPSHOT_JS)


def report_submit(page) -> None:
    """Pri odoslaní formulára používateľom pošle jeho voľby cez väzbu platesForm."""
    page.evaluate(SUBMIT_JS)
