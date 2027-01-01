"""Krajiny: mapovanie výstupu OCR modelu na ISO kódy, názvy a kódy PlatesMania."""
from __future__ import annotations

import re

# ISO2 -> (anglický názov, slovenský názov)
COUNTRIES: dict[str, tuple[str, str]] = {
    "AL": ("Albania", "Albánsko"), "AD": ("Andorra", "Andorra"), "AR": ("Argentina", "Argentína"),
    "AM": ("Armenia", "Arménsko"), "AU": ("Australia", "Austrália"), "AT": ("Austria", "Rakúsko"),
    "AZ": ("Azerbaijan", "Azerbajdžan"), "BH": ("Bahrain", "Bahrajn"), "BY": ("Belarus", "Bielorusko"),
    "BE": ("Belgium", "Belgicko"), "BA": ("Bosnia and Herzegovina", "Bosna a Hercegovina"),
    "BR": ("Brazil", "Brazília"), "BG": ("Bulgaria", "Bulharsko"), "KH": ("Cambodia", "Kambodža"),
    "CA": ("Canada", "Kanada"), "HR": ("Croatia", "Chorvátsko"), "CY": ("Cyprus", "Cyprus"),
    "CZ": ("Czech Republic", "Česko"), "DK": ("Denmark", "Dánsko"), "EE": ("Estonia", "Estónsko"),
    "FI": ("Finland", "Fínsko"), "FR": ("France", "Francúzsko"), "GE": ("Georgia", "Gruzínsko"),
    "DE": ("Germany", "Nemecko"), "GI": ("Gibraltar", "Gibraltár"), "GR": ("Greece", "Grécko"),
    "GG": ("Guernsey", "Guernsey"), "HU": ("Hungary", "Maďarsko"), "IS": ("Iceland", "Island"),
    "ID": ("Indonesia", "Indonézia"), "IE": ("Ireland", "Írsko"), "IL": ("Israel", "Izrael"),
    "IT": ("Italy", "Taliansko"), "LV": ("Latvia", "Lotyšsko"), "LI": ("Liechtenstein", "Lichtenštajnsko"),
    "LT": ("Lithuania", "Litva"), "LU": ("Luxembourg", "Luxembursko"), "MY": ("Malaysia", "Malajzia"),
    "MT": ("Malta", "Malta"), "MX": ("Mexico", "Mexiko"), "MD": ("Moldova", "Moldavsko"),
    "MC": ("Monaco", "Monako"), "ME": ("Montenegro", "Čierna Hora"), "NL": ("Netherlands", "Holandsko"),
    "NZ": ("New Zealand", "Nový Zéland"), "MK": ("North Macedonia", "Severné Macedónsko"),
    "NO": ("Norway", "Nórsko"), "PL": ("Poland", "Poľsko"), "PT": ("Portugal", "Portugalsko"),
    "QA": ("Qatar", "Katar"), "RO": ("Romania", "Rumunsko"), "SM": ("San Marino", "San Maríno"),
    "RS": ("Serbia", "Srbsko"), "SG": ("Singapore", "Singapur"), "SK": ("Slovakia", "Slovensko"),
    "SI": ("Slovenia", "Slovinsko"), "ES": ("Spain", "Španielsko"), "SE": ("Sweden", "Švédsko"),
    "CH": ("Switzerland", "Švajčiarsko"), "TH": ("Thailand", "Thajsko"), "TR": ("Turkey", "Turecko"),
    "US": ("United States", "USA"), "UA": ("Ukraine", "Ukrajina"), "GB": ("United Kingdom", "Veľká Británia"),
    "VN": ("Vietnam", "Vietnam"), "RU": ("Russia", "Rusko"), "KZ": ("Kazakhstan", "Kazachstan"),
    "UZ": ("Uzbekistan", "Uzbekistan"), "KG": ("Kyrgyzstan", "Kirgizsko"), "TJ": ("Tajikistan", "Tadžikistan"),
    "TM": ("Turkmenistan", "Turkménsko"), "XK": ("Kosovo", "Kosovo"), "JP": ("Japan", "Japonsko"),
    "CN": ("China", "Čína"), "KR": ("South Korea", "Južná Kórea"), "IN": ("India", "India"),
    "AE": ("United Arab Emirates", "SAE"), "SA": ("Saudi Arabia", "Saudská Arábia"), "EG": ("Egypt", "Egypt"),
    "MA": ("Morocco", "Maroko"), "TN": ("Tunisia", "Tunisko"), "DZ": ("Algeria", "Alžírsko"),
    "ZA": ("South Africa", "JAR"), "CL": ("Chile", "Čile"), "IM": ("Isle of Man", "Ostrov Man"),
    "JE": ("Jersey", "Jersey"), "FO": ("Faroe Islands", "Faerské ostrovy"),
}

# Odchýlky kódov krajín v URL PlatesMania (inak sa používa malé ISO2)
PM_CODE_OVERRIDES = {"GB": "uk"}

_NAME_TO_ISO = {v[0].lower(): k for k, v in COUNTRIES.items()}
_NAME_TO_ISO.update({"czechia": "CZ", "great britain": "GB", "uk": "GB", "usa": "US", "holland": "NL",
                     "macedonia": "MK", "turkiye": "TR", "türkiye": "TR"})


def region_to_iso(region: str | None) -> str | None:
    if not region:
        return None
    r = region.strip().lower()
    if r in ("unknown", ""):
        return None
    if len(r) == 2 and r.upper() in COUNTRIES:
        return r.upper()
    return _NAME_TO_ISO.get(r)


def name_en(iso: str | None) -> str:
    return COUNTRIES.get((iso or "").upper(), ("", ""))[0]


def name_sk(iso: str | None) -> str:
    return COUNTRIES.get((iso or "").upper(), ("", ""))[1]


def pm_code(iso: str | None) -> str:
    if not iso:
        return ""
    iso = iso.upper()
    return PM_CODE_OVERRIDES.get(iso, iso.lower())


# Typické formáty ŠPZ – použité ako pomocná kontrola (formát sedí s krajinou, kde bola fotka urobená)
PLATE_FORMATS = {
    "SK": [r"^[A-Z]{2}\d{3}[A-Z]{2}$", r"^[A-Z]{2}[A-Z0-9]{5}$"],
    "CZ": [r"^\d[A-Z]\d{5}$", r"^\d[A-Z][A-Z0-9]\d{4}$"],
    "PL": [r"^[A-Z]{2,3}[A-Z0-9]{4,5}$"],
    "HU": [r"^[A-Z]{3}\d{3}$", r"^[A-Z]{4}\d{3}$"],
    "AT": [r"^[A-Z]{1,2}\d{1,5}[A-Z]{1,3}$"],
    "DE": [r"^[A-Z]{1,3}[A-Z]{1,2}\d{1,4}[EH]?$"],
    "UA": [r"^[A-Z]{2}\d{4}[A-Z]{2}$"],
    "RO": [r"^[A-Z]{1,2}\d{2,3}[A-Z]{3}$"],
    "IT": [r"^[A-Z]{2}\d{3}[A-Z]{2}$"],
    "FR": [r"^[A-Z]{2}\d{3}[A-Z]{2}$"],
    "ES": [r"^\d{4}[A-Z]{3}$"],
    "SI": [r"^[A-Z]{2}[A-Z0-9]{4,6}$"],
    "HR": [r"^[A-Z]{2}\d{3,4}[A-Z]{1,2}$"],
    "NL": [r"^[A-Z0-9]{6}$"],
    "GB": [r"^[A-Z]{2}\d{2}[A-Z]{3}$"],
}


def plate_matches(iso: str | None, plate: str | None) -> bool:
    if not iso or not plate:
        return False
    return any(re.match(p, plate) for p in PLATE_FORMATS.get(iso.upper(), []))


def options() -> list[dict]:
    return [{"code": k, "en": v[0], "sk": v[1]} for k, v in sorted(COUNTRIES.items(), key=lambda kv: kv[1][1])]
