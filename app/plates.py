"""Tvary ŠPZ: určenie krajiny a typu, oprava zameniteľných znakov a rozdelenie na časti.

Zápis tvaru: L písmeno, D číslica, X oboje, 'AB' presné znaky, „|“ medzi znakmi sú možnosti.
Medzera oddeľuje časti tabuľky. Čísla udávajú dĺžku časti, napr. L1-3 D4.
Číslo za hviezdičkou mení váhu druhu. Vyhradený začiatok s váhou 1.01 má prednosť pred bežnou značkou.
Tvary sú pomôcka pri rozhodovaní. O dostupných typoch a poliach rozhoduje formulár webu.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import product

from . import countries

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGITS = "0123456789"

KINDS = {
    "standard": "Bežná", "motorcycle": "Motocykel", "vanity": "Na želanie", "ev": "Elektromobil",
    "historic": "Historické vozidlo", "sport": "Športové vozidlo", "provisional": "Dočasná alebo dovozová",
    "transit": "Vývozná alebo tranzitná", "dealer": "Skúšobná alebo predajcu", "trailer": "Príves",
    "agricultural": "Poľnohospodárska", "construction": "Stavebný alebo pracovný stroj", "taxi": "Taxi",
    "commercial": "Úžitkové vozidlo", "diplomatic": "Diplomatická", "police": "Policajná",
    "military": "Vojenská", "government": "Úradná", "old": "Starší vzor", "other": "Iná",
}

# Ako často sa druh vyskytuje oproti bežnej značke. Na želanie sedí takmer každý text, preto má najmenšiu váhu.
_WEIGHT = {"standard": 1.0, "ev": .8, "old": .4, "vanity": .04}
_SPECIAL = .5

FORMATS = {
    "SK": "standard: @ D3 L2; ev: 'EL|EV' D3 L2; trailer*1.01: @ D3 'Y' L1; diplomatic: 'EE|ZZ|CD|CC|CH' D5;"
          "provisional: 'C' L0-1 D5 / 'C' D3 L2;"
          "transit: @ 'V' L0-1 D3 / 'V' L0-1 D3 L2; dealer: @ 'M' L0-1 D3 / 'M' L0-1 D3 L2;"
          "historic: @ 'H' L0-1 D3 / 'H' L0-1 D3 L2; sport: @ 'S' L0-1 D3 / 'S' L0-1 D3 L2;"
          "agricultural: @ 'F' L0-1 D3 / 'F' L0-1 D3 L2; military: D7;"
          "vanity: L2 X5",
    "CZ": "standard: D1 @ X1 D4 / D1 @ L2 D3; motorcycle: D1 @ D4; ev: 'EL' X3-6; historic: D2 'V' D4 / D2 'V' X1 D3;"
          "agricultural: L1 D2 D4; old: L2-3 D4; vanity: X8",
    "AT": "standard: L1-2 D1-5 L1-3; vanity*.3: L1-2 L1-5 D1-4",
    "DE": "standard: L1-3 L1-2 D1-4; ev: L1-3 L1-2 D1-4 'E'; historic: L1-3 L1-2 D1-4 'H';"
          "dealer: L1-3 '06' D2-4; provisional: L1-3 '03|04' D2-4; transit: L1-3 D2-4 L1; government: L1-3 D1-5",
    "PL": "standard: L2-3 D5 / L2-3 D4 L1 / L2-3 D3 L2 / L2 D1 L1 D3 / L2 D1 L2 D2 / L3 L1 D3 / L3 D2 L2 / L3 D1 L1 D2 /"
          "L3 D2 L1 D1 / L3 D1 L2 D1 / L3 L2 D2 / L3 L1 D2 L1 / L3 L1 D1 L2; motorcycle: L2-3 D4 / L2-3 D3 L1;"
          "vanity: L1 D1 X3-5; historic: L2-3 D2 L1 / L2-3 D3",
    "HU": "standard: L2 L2 D3 / L3 D3; provisional: 'E|V|P|Z' D5; diplomatic: 'DT|CK' D5; vanity: L4 D2 / L5 D1",
    "CH": "standard: @ D1-6; dealer: @ D1-6 'U'",
    "UA": "standard: L2 D4 L2; old: D5 L2; provisional: D2 L2 D4",
    "RO": "standard: @ D2-3 L3; provisional: @ D3-6; diplomatic: 'CD|TC|CO' D6",
    "SI": "standard: @ L2 D3 / @ D3 L2 / @ D2 L3 / @ L1 D1 D2 L1 / @ D1 L1 D1 L2 / @ D4 / @ D1 L2 D2 / @ L1 D3 L1 /"
          "@ L1 D1 L1 D2; vanity: @ X3-6",
    "HR": "standard: @ D3-4 L1-2; vanity: @ L4-7 / @ X5",
    "IT": "standard: L2 D3 L2; motorcycle: L2 D5; diplomatic: 'CC|CD' D4 L2; old: L2 D6 / L2 L1 D5",
    "FR": "standard: L2 D3 L2; provisional*1.01: 'WW' D3 L2; dealer: 'W' D3 L2; old: D1-4 L2-3 D2",
    "ES": "standard: D4 L3; motorcycle: 'C' D4 L3; agricultural: 'E' D4 L3; historic: 'H' D4 L3; trailer: 'R' D4 L3;"
          "provisional: 'P|S|V' D4 L3; old: L1-2 D4 L1-2; old*.03: L1-2 D5-6",
    "PT": "standard: L2 D2 L2; old: D2 D2 L2 / L2 D2 D2 / D2 L2 D2",
    "NL": "standard: L2 D2 D2 / D2 D2 L2 / D2 L2 D2 / L2 D2 L2 / L2 L2 D2 / D2 L2 L2 / D2 L3 D1 / D1 L3 D2 / L2 D3 L1 /"
          "L1 D3 L2 / L3 D2 L1 / L1 D2 L3 / D1 L2 D3 / D3 L2 D1",
    "BE": "standard: D1 L3 D3; old: D3 L3 / L3 D3; historic: 'O' L3 D3; motorcycle: 'M' L3 D3; taxi: 'T' L3 D3;"
          "dealer: 'Z' L3 D3; trailer: 'Q' L3 D3; vanity: X3-8",
    "LU": "standard: L2 D4 / D4-5; old: L2 D3 / L1 D4; provisional: D4",
    "GB": "standard: L2 D2 L3; old: L1 D1-3 L3 / L3 D1-3 L1 / L3 D1-4 / L2 D1-4 / D1-4 L1-3 / L1 D1-4",
    "IE": "standard: D2-3 @ D1-6",
    "DK": "standard: L2 D5; motorcycle: L2 D4-5; vanity: X2-7",
    "NO": "standard: L2 D5; ev*1.01: 'EL|EK|EV|EB|EC|ED|EE|EF|EH|EJ|EN|EP|ER' D5; motorcycle: L2 D4; vanity: X2-7",
    "SE": "standard: L3 D2 X1; vanity: X2-7",
    "FI": "standard: L2-3 D1-3; diplomatic: 'CD|C' D1-4; vanity: X2-7",
    "AX": "standard: L3 D1-4 / L2 D1-4",
    "IS": "standard: L2 X1 D2; vanity: X2-6",
    "EE": "standard: D3 L3; motorcycle: D2 L2",
    "LV": "standard: L2 D1-4; taxi*1.01: 'TX|TQ|EX' D4; vanity: X2-8",
    "LT": "standard: L3 D3; ev: 'E' L1 D4; taxi: 'T' D5; motorcycle: D3 L2; vanity: X1-6",
    "BY": "standard: D4 L2 D1; ev: 'E' D3 L2 D1; commercial: L2 D4 D1",
    "MD": "standard: L3 D3; old: L1-3 L2 D3; taxi: 'T' L2 D3",
    "BG": "standard: @ D4 L2; ev: 'EA|EV' D4 L2; diplomatic: 'C|CT|CC' D4",
    "RS": "standard: L2 D3-5 L2; taxi*1.01: L2 D3-5 'TX'",
    "ME": "standard: @ L2 D3; vanity: @ X3-5",
    "MK": "standard: L2 D4 L2; old: L2 D3 L2",
    "BA": "standard: L1 D2 L1 D3; taxi: 'TA' D6; old: D3 L1 D3",
    "AL": "standard: L2 D3 L2; old: L2 D4 L1",
    "XK": "standard: D2 D3 L2",
    "GR": "standard: L3 D4; motorcycle: L3 D1-3",
    "CY": "standard: L3 D3; old: L2 D3",
    "MT": "standard: L3 D3; vanity: X2-9",
    "TR": "standard: D2 L1 D4-5 / D2 L2 D3-4 / D2 L3 D2-3",
    "GE": "standard: L2 D3 L2; old: L3 D3",
    "AM": "standard: D2 L2 D3; old: D3 L2 D2",
    "AZ": "standard: D2 L2 D3",
    "RU": "standard: L1 D3 L2 D2-3; taxi: L2 D3 D2-3; motorcycle: D4 L2 D2-3; trailer: L2 D4 D2-3",
    "SU": "standard: L1 D4 L2; old: D4 L3",
    "KZ": "standard: D3 L3 D2 / D3 L2 D2; old: L1 D3 L3 / L1 D3 L2",
    "KG": "standard: D2 D3 L3; old: L1 D4 L1-2",
    "UZ": "standard: D2 L1 D3 L2; commercial: D2 D3 L3",
    "TJ": "standard: D4 L2 D2", "TM": "standard: L2 D4 L2",
    "AD": "standard: L1 D4", "MC": "standard: L1 D3 / D4 / D3 L1", "SM": "standard: L1 D4; old: L2 D3 / L1 D3",
    "LI": "standard: 'FL' D1-5", "VA": "standard: 'CV|SCV' D1-5", "FO": "standard: L2 D3",
    "GI": "standard: 'G' D4 L1-2; old: 'G' D1-5", "GG": "standard: D1-5", "JE": "standard: 'J' D1-6",
    "IM": "standard: L3 D1-3 L1 / L3 D1-4; old: 'MAN|MN' D1-4 L0-1",
    "AE": "standard: L1-2 D1-5 / D1-2 D2-5", "SA": "standard: D1-4 L3 / L3 D1-4", "QA": "standard: D3-6",
    "BH": "standard: D3-6", "KW": "standard: D1-2 D1-5", "OM": "standard: D1-5 L1-2", "IL": "standard: D7-8",
    "PS": "standard: D1 D4 L1; old: D7", "JO": "standard: D1-2 D1-5", "IQ": "standard: D2 L1 D5; old: D5-7",
    "IR": "standard: D2 D3 D2", "IN": "standard: L2 D1-2 L0-3 D1-4; standard*.5: D2 'BH' D4 L1-2",
    "BD": "standard: D2 D4", "TH": "standard: D1-5", "LA": "standard: D4", "KH": "standard: D1 L1-2 D4",
    "MY": "standard: L1-3 D1-4 L0-1", "SG": "standard: L1-3 D1-4 L1", "ID": "standard: L1-2 D1-4 L0-3",
    "VN": "standard: D2 L1-2 D4-5 / D2 L1 D1 D4-5", "JP": "standard: D2-3 D1-4", "CN": "standard: L1 X5-6",
    "HK": "standard: L2 D1-4; vanity: X1-8", "KR": "standard: D2-3 D4", "MN": "standard: D4",
    "EG": "standard: D3-4", "MA": "standard: D1-5 L0-1 D1-2", "TN": "standard: D2-3 D1-4",
    "DZ": "standard: D5-6 D3 D2", "KE": "standard: 'K' L2 D3 L1", "GM": "standard: L2-3 D4 L1",
    "SC": "standard: 'S' D1-5", "ZA": "standard: L2 D2 L2 L2 / L3 D3 L2 / L2 D1-6",
    "US": "standard*.5: X5-8; vanity: X1-8",
    "CA": "standard: L4 D3 / L1 D2 L3 / L3 D3-4 / D3 L3 / L2 D3 L1; standard*.3: X5-7",
    "MX": "standard: L3 D3-4 / L3 D2-3 L1 / L1 D2-3 L3; commercial: L2 D5 / L2 D4 L1",
    "BR": "standard: L3 D1 X1 D2", "AR": "standard: L2 D3 L2 / L3 D3; motorcycle: L1 D3 L3 / D3 L3",
    "CL": "standard: L4 D2 / L2 D4", "PE": "standard: L1 X2 D3", "BS": "standard: L1-2 D3-5",
    "PR": "standard: L3 D3", "GU": "standard: L2 D4", "MP": "standard: L3 D3",
    "AU": "standard: L3 D2 L1 / L3 D3 / D3 L3 / D1 L2 D1 L2 / D1 L3 D3 / L1 D3 L3 / L2 D2 L2 / D3 L2 D1 / D1 L1 D2 L2;"
          "vanity: X2-7",
    "NZ": "standard: L3 D1-3 / L2 D1-4; vanity: X1-6",
}

# Krajiny, kde web triedi značky podľa štátu alebo regiónu, ktorý nie je súčasťou čísla.
REGIONAL = frozenset("US CA AU MX AE BR AR FR IT CN JP TH IN MY ZA".split())

# Platné začiatky (znak @ v zápise). Pri SK aj nová séria bez okresov, zatiaľ A?.
CODES = {
    "SK": "BA BB BC BD BE BI BJ BK BL BN BR BS BT BY CA DK DS DT GA GL HC HE IL KA KC KE KI KK KM KN KS LC LE LL LM LV "
          "MA MI ML MT MY NC NI NM NO NR NT NZ PB PD PE PK PN PO PP PS PT PU PV RA RK RS RV SA SB SC SE SI SK SL SN SO "
          "SP SV TA TB TC TE TN TO TR TS TT TV VK VT ZA ZC ZH ZI ZL ZM ZV "
          + " ".join("A" + ch for ch in LETTERS),
    "CZ": "A B C E H J K L M P S T U Z",
    "CH": "AG AI AR BE BL BS FR GE GL GR JU LU NE NW OW SG SH SO SZ TG TI UR VD VS ZG ZH",
    "RO": "AB AG AR B BC BH BN BR BT BV BZ CJ CL CS CT CV DB DJ GJ GL GR HD HR IF IL IS MH MM MS NT OT PH SB SJ SM SV "
          "TL TM TR VL VN VS",
    "SI": "CE GO KK KP KR LJ MB MS NM PO SG",
    "HR": "BJ BM CK DA DE DJ DU GS IM KA KC KR KT KZ MA NA NG OG OS PU PZ RI SB SI SK SL ST VK VT VU VZ ZD ZG ZU",
    "IE": "C CE CN CW D DL G KE KK KY L LD LH LK LM LS MH MN MO OY RN SO T TN TS W WD WH WW WX",
    "BG": "A B BH BP BT C CA CB CC CH CM CO E EB EH H K KH M OB P PA PB PK PP T TX X Y",
    "ME": "AN BA BD BP BR CT DG GS HN KL KO MK NK PG PL PT PV RO SN TV TZ UL ZB",
}

# Písmená používané na bežných značkách. Ostatné krajiny bez obmedzenia.
_ONLY = {
    "ES": "BCDFGHJKLMNPRSTVWXYZ", "GR": "ABEHIKMNOPTXYZ", "BG": "ABCEHKMOPTXY", "RU": "ABCEHKMOPTXY",
    "UA": "ABCEHIKMOPTXYZ", "BY": "ABCEHIKMOPTX", "CZ": "ABCDEFHIJKLMNPRSTUVXYZ", "FR": "ABCDEFGHJKLMNPQRSTVWXYZ",
    "IT": "ABCDEFGHJKLMNPRSTVWXYZ", "SE": "ABCDEFGHJKLMNOPRSTUWXYZ", "AL": "ABCDEFGHJKLMNPRSTUVWXYZ",
    "RS": "ABCDEFGHIJKLMNOPRSTUVZ", "TR": "ABCDEFGHIJKLMNOPRSTUVYZ",
}

# Vizuálne zameniteľné znaky. Číslo udáva, nakoľko je zámena pravdepodobná bez ďalšieho dôkazu.
_PAIRS = {("O", "0"): .25, ("I", "1"): .25, ("B", "8"): .22, ("S", "5"): .22, ("Z", "2"): .2, ("G", "6"): .2,
          ("Q", "0"): .12, ("D", "0"): .1, ("L", "1"): .05, ("T", "7"): .05, ("A", "4"): .05,
          ("O", "Q"): .1, ("O", "D"): .08, ("V", "Y"): .03, ("I", "J"): .03, ("U", "V"): .05}
_SWAP: dict[str, dict[str, float]] = {}
for (_a, _b), _p in _PAIRS.items():
    _SWAP.setdefault(_a, {})[_b] = _p
    _SWAP.setdefault(_b, {})[_a] = _p

_CYRILLIC = str.maketrans("АВЕКМНОРСТУХІЈЅ", "ABEKMHOPCTYXIJS")
_TOKEN = re.compile(r"'([^']+)'|(@)|([LDX])(\d+)(?:-(\d+))?")


@dataclass(frozen=True)
class Shape:
    """Jeden konkrétny tvar s pevnými dĺžkami častí."""
    kind: str
    weight: float
    groups: tuple[tuple[str, ...], ...]  # časti zložené z povolených znakov na jednotlivých miestach
    codes: frozenset = frozenset()
    code_at: int = -1

    @property
    def length(self) -> int:
        return sum(len(g) for g in self.groups)


@dataclass
class Reading:
    """Výklad textu podľa tvarov jednej krajiny."""
    text: str
    kind: str = "other"
    groups: list[str] = field(default_factory=list)
    score: float = 0.0
    changed: bool = False


def normalize(text: str | None) -> str:
    """Veľké písmená a číslice bez oddeľovačov. Cyrilika so zhodným tvarom sa zapíše latinkou."""
    return "".join(ch for ch in (text or "").upper().translate(_CYRILLIC) if ch.isalnum())


def split_typed(text: str | None) -> list[str]:
    """Časti, ktoré používateľ oddelil medzerou, pomlčkou alebo bodkou."""
    return [p for p in (normalize(part) for part in re.split(r"[\s\-–—.·:/|]+", text or "")) if p]


def _classes(iso: str) -> dict[str, str]:
    letters = _ONLY.get(iso, LETTERS)
    return {"L": letters, "D": DIGITS, "X": letters + DIGITS}


@lru_cache(maxsize=None)
def shapes(iso: str) -> tuple[Shape, ...]:
    out = []
    for part in FORMATS.get(iso, "").split(";"):
        kind, _, variants = part.partition(":")
        kind, _, factor = kind.strip().partition("*")
        if not kind:
            continue
        weight = float(factor) if factor else _WEIGHT.get(kind, _SPECIAL)
        # Značky na želanie môžu obsahovať aj písmená mimo bežnej série.
        classes = _classes("" if kind == "vanity" else iso)
        for variant in variants.split("/"):
            options = []
            for literal, code, cls, low, high in _TOKEN.findall(variant):
                if literal:
                    options.append([("=", tuple(v)) for v in literal.split("|")])
                elif code:
                    lengths = sorted({len(c) for c in CODES[iso].split()})
                    options.append([("@", (LETTERS,) * n) for n in lengths])
                else:
                    options.append([("", (classes[cls],) * n) for n in range(int(low), int(high or low) + 1)])
            for combo in product(*options):
                combo = [item for item in combo if item[1]]
                at = next((i for i, (mark, _) in enumerate(combo) if mark == "@"), -1)
                codes = frozenset(CODES[iso].split()) if at >= 0 else frozenset()
                out.append(Shape(kind, weight, tuple(g for _, g in combo), codes, at))
    return tuple(out)


def _swap_cost(char: str, allowed: str, probs: dict[str, float]) -> tuple[str, float]:
    """Najpravdepodobnejší povolený znak na tomto mieste a cena zámeny."""
    if char in allowed:
        return char, 1.0
    top = max(probs.get(char, 0.0), 1e-6)
    best = ("", 0.0)
    for other in allowed:
        cost = _SWAP.get(char, {}).get(other, 0.0)
        if other in probs:
            cost = max(cost, min(1.0, 1.5 * probs[other] / top))
        if cost > best[1]:
            best = (other, cost)
    return best


def read(iso: str | None, text: str, chars: list | None = None) -> Reading:
    """Najlepší výklad textu v krajine. chars je rozdelenie pravdepodobnosti znakov [[["C", .99], …], …]."""
    text = normalize(text)
    iso = (iso or "").upper()
    probs = [dict(map(tuple, row)) for row in (chars or [])[:len(text)]]
    probs += [{}] * (len(text) - len(probs))
    best = Reading(text)
    for shape in shapes(iso):
        if shape.length != len(text):
            continue
        score, out, pos = shape.weight, [], 0
        for n, group in enumerate(shape.groups):
            piece = ""
            for allowed in group:
                char, cost = _swap_cost(text[pos], allowed, probs[pos])
                score *= cost
                piece += char
                pos += 1
                if score <= best.score:
                    break
            if score <= best.score:
                break
            if n == shape.code_at and piece not in shape.codes:
                score *= .15
            out.append(piece)
        if score > best.score and len(out) == len(shape.groups):
            fixed = "".join(out)
            best = Reading(fixed, shape.kind, out, score, fixed != text)
    if not best.groups:
        best.groups = [text] if text else []
    return best


def matches(iso: str | None, text: str | None, kind: str | None = None) -> bool:
    """Sedí text bez opráv na niektorý tvar? Značky na želanie sa nepočítajú, lebo sedí takmer všetko."""
    text = normalize(text)
    result = read(iso, text)
    if not text or result.changed or not result.score:
        return False
    if kind:
        return result.kind == kind
    return result.kind != "vanity"


def standard(iso: str | None, text: str | None) -> bool:
    """Bežná značka s platným začiatkom. Iba takú smie automatika odoslať bez kontroly."""
    result = read(iso, text or "")
    return not result.changed and result.kind == "standard" and result.score >= .5


def choose_country(regions: dict[str, float], text: str, chars=None, location: str | None = None,
                   home: str | None = None) -> tuple[str | None, float]:
    """Spojí odhad modelu, tvar značky a miesto fotenia. Vráti krajinu a jej podiel medzi kandidátmi."""
    location, home = (location or "").upper() or None, (home or "").upper() or None
    unknown = max(0.0, regions.get("", 0.0))
    scores = {}
    for iso in {*regions, location, home} - {"", None}:
        if iso not in countries.COUNTRIES:
            continue
        p = regions.get(iso, 0.0)
        if iso == location and iso not in regions:
            p = max(p, unknown * .5)  # Model túto krajinu nepozná, miesto fotenia ju napovedá.
        fit = read(iso, text, chars).score if iso in FORMATS else .25
        prior = 4.0 if iso == location else 2.0 if iso == home and not location else 1.0
        scores[iso] = (p + .002) * (min(1.0, fit) + .05) * prior
    total = sum(scores.values()) + .01
    if not scores:
        return None, 0.0
    iso = max(scores, key=scores.get)
    return iso, round(scores[iso] / total, 4)


def example(shape: str) -> str:
    """Ukážka tvaru, napr. LLDDD na AB123."""
    letters, digits = iter(LETTERS), iter("1234567890" * 2)
    return "".join(next(letters) if ch == "L" else next(digits) for ch in shape)


def signature(text: str | None) -> str:
    """Tvar bez konkrétnych znakov. ZV123AB -> LLDDDLL."""
    return "".join("D" if ch in DIGITS else "L" for ch in normalize(text))


def pretty(iso: str | None, text: str | None, typed: list[str] | None = None) -> str:
    """Čitateľný zápis po častiach, napr. CA 09901."""
    text = normalize(text)
    if typed and "".join(typed) == text:
        return " ".join(typed)
    result = read(iso, text)
    groups = result.groups if not result.changed and result.score else [text]
    lead = _lead((iso or "").upper(), groups, result.kind) if len(groups) > 1 else 0
    return f"{text[:lead]} {text[lead:]}" if lead else " ".join(groups)


def _lead(iso: str, groups: list[str], kind: str) -> int:
    """Počet znakov pred jedinou medzerou na tabuľke. 0 znamená medzeru medzi všetkými časťami."""
    if iso == "SK":
        return len(groups[0]) if len(groups[0]) > 1 or groups[1][0] in DIGITS else len(groups[0]) + len(groups[1])
    if iso == "PL":
        return len(groups[0])
    return {"CZ": 3, "SE": 3, "GB": 4}.get(iso, 0) if kind == "standard" else 0


def groupings(iso: str | None, text: str | None) -> list[list[str]]:
    """Všetky rozdelenia rovnako pravdepodobného tvaru, napr. B MA 1234 aj BM A 1234."""
    text = normalize(text)
    best = read(iso, text)
    if best.changed or not best.score:
        return []
    found = []
    for shape in shapes((iso or "").upper()):
        if shape.length != len(text) or shape.kind != best.kind or not math.isclose(shape.weight, best.score):
            continue
        pos, parts = 0, []
        for group in shape.groups:
            piece = text[pos:pos + len(group)]
            if any(ch not in allowed for ch, allowed in zip(piece, group)):
                break
            parts.append(piece)
            pos += len(group)
        else:
            if (shape.code_at < 0 or parts[shape.code_at] in shape.codes) and parts not in found:
                found.append(parts)
    return found
