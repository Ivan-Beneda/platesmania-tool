"""Krajiny: mapovanie výstupu OCR modelu na ISO kódy, názvy a galérie PlatesMania."""
from __future__ import annotations

import re
import unicodedata

# ISO2 -> (anglický názov, slovenský názov)
COUNTRIES: dict[str, tuple[str, str]] = {
    "AL": ("Albania", "Albánsko"), "AD": ("Andorra", "Andorra"), "AR": ("Argentina", "Argentína"),
    "AM": ("Armenia", "Arménsko"), "AU": ("Australia", "Austrália"), "AT": ("Austria", "Rakúsko"),
    "AX": ("Åland", "Alandy"), "AZ": ("Azerbaijan", "Azerbajdžan"), "BS": ("Bahamas", "Bahamy"),
    "BH": ("Bahrain", "Bahrajn"), "BD": ("Bangladesh", "Bangladéš"), "BY": ("Belarus", "Bielorusko"),
    "BE": ("Belgium", "Belgicko"), "BA": ("Bosnia and Herzegovina", "Bosna a Hercegovina"),
    "BR": ("Brazil", "Brazília"), "BG": ("Bulgaria", "Bulharsko"), "KH": ("Cambodia", "Kambodža"),
    "CA": ("Canada", "Kanada"), "HR": ("Croatia", "Chorvátsko"), "CY": ("Cyprus", "Cyprus"),
    "CZ": ("Czech Republic", "Česko"), "DK": ("Denmark", "Dánsko"), "EE": ("Estonia", "Estónsko"),
    "FI": ("Finland", "Fínsko"), "FR": ("France", "Francúzsko"), "GM": ("Gambia", "Gambia"),
    "GE": ("Georgia", "Gruzínsko"), "DE": ("Germany", "Nemecko"), "GI": ("Gibraltar", "Gibraltár"),
    "GR": ("Greece", "Grécko"), "GU": ("Guam", "Guam"), "GG": ("Guernsey", "Guernsey"),
    "HK": ("Hong Kong", "Hongkong"), "HU": ("Hungary", "Maďarsko"), "IS": ("Iceland", "Island"),
    "ID": ("Indonesia", "Indonézia"), "IR": ("Iran", "Irán"), "IQ": ("Iraq", "Irak"),
    "IE": ("Ireland", "Írsko"), "IL": ("Israel", "Izrael"), "IT": ("Italy", "Taliansko"),
    "JO": ("Jordan", "Jordánsko"), "KE": ("Kenya", "Keňa"), "KW": ("Kuwait", "Kuvajt"), "LA": ("Laos", "Laos"),
    "LV": ("Latvia", "Lotyšsko"), "LI": ("Liechtenstein", "Lichtenštajnsko"),
    "LT": ("Lithuania", "Litva"), "LU": ("Luxembourg", "Luxembursko"), "MY": ("Malaysia", "Malajzia"),
    "MT": ("Malta", "Malta"), "MX": ("Mexico", "Mexiko"), "MD": ("Moldova", "Moldavsko"),
    "MC": ("Monaco", "Monako"), "MN": ("Mongolia", "Mongolsko"), "ME": ("Montenegro", "Čierna Hora"),
    "NL": ("Netherlands", "Holandsko"), "NZ": ("New Zealand", "Nový Zéland"),
    "MK": ("North Macedonia", "Severné Macedónsko"), "MP": ("Northern Mariana Islands", "Severné Mariány"),
    "NO": ("Norway", "Nórsko"), "OM": ("Oman", "Omán"), "PS": ("Palestinian Authority", "Palestína"),
    "PE": ("Peru", "Peru"), "PL": ("Poland", "Poľsko"), "PT": ("Portugal", "Portugalsko"),
    "PR": ("Puerto Rico", "Portoriko"), "QA": ("Qatar", "Katar"), "RO": ("Romania", "Rumunsko"),
    "SM": ("San Marino", "San Maríno"), "RS": ("Serbia", "Srbsko"), "SC": ("Seychelles", "Seychely"),
    "SG": ("Singapore", "Singapur"), "SK": ("Slovakia", "Slovensko"),
    "SI": ("Slovenia", "Slovinsko"), "ES": ("Spain", "Španielsko"), "SE": ("Sweden", "Švédsko"),
    "CH": ("Switzerland", "Švajčiarsko"), "TH": ("Thailand", "Thajsko"), "TR": ("Turkey", "Turecko"),
    "US": ("United States", "USA"), "UA": ("Ukraine", "Ukrajina"), "GB": ("United Kingdom", "Veľká Británia"),
    "VN": ("Vietnam", "Vietnam"), "VA": ("Vatican", "Vatikán"), "RU": ("Russia", "Rusko"),
    "KZ": ("Kazakhstan", "Kazachstan"), "UZ": ("Uzbekistan", "Uzbekistan"), "KG": ("Kyrgyzstan", "Kirgizsko"),
    "TJ": ("Tajikistan", "Tadžikistan"), "TM": ("Turkmenistan", "Turkménsko"), "XK": ("Kosovo", "Kosovo"),
    "JP": ("Japan", "Japonsko"), "CN": ("China", "Čína"), "KR": ("South Korea", "Južná Kórea"),
    "IN": ("India", "India"), "AE": ("United Arab Emirates", "SAE"), "SA": ("Saudi Arabia", "Saudská Arábia"),
    "EG": ("Egypt", "Egypt"), "MA": ("Morocco", "Maroko"), "TN": ("Tunisia", "Tunisko"),
    "DZ": ("Algeria", "Alžírsko"), "ZA": ("South Africa", "JAR"), "CL": ("Chile", "Čile"),
    "IM": ("Isle of Man", "Ostrov Man"), "JE": ("Jersey", "Jersey"), "FO": ("Faroe Islands", "Faerské ostrovy"),
    "SU": ("USSR", "ZSSR"),
}

# Krajiny, kde sa dá fotiť, ale web pre ne nemá galériu. Ich názvy patria iba k miestu fotenia.
ELSEWHERE: dict[str, tuple[str, str]] = {
    "AF": ("Afghanistan", "Afganistan"), "AG": ("Antigua and Barbuda", "Antigua a Barbuda"),
    "AI": ("Anguilla", "Anguilla"), "AO": ("Angola", "Angola"), "AS": ("American Samoa", "Americká Samoa"),
    "AW": ("Aruba", "Aruba"), "BB": ("Barbados", "Barbados"), "BF": ("Burkina Faso", "Burkina Faso"),
    "BI": ("Burundi", "Burundi"), "BJ": ("Benin", "Benin"), "BL": ("Saint Barthélemy", "Svätý Bartolomej"),
    "BM": ("Bermuda", "Bermudy"), "BN": ("Brunei", "Brunej"), "BO": ("Bolivia", "Bolívia"),
    "BQ": ("Caribbean Netherlands", "Karibské Holandsko"), "BT": ("Bhutan", "Bhután"), "BW": ("Botswana", "Botswana"),
    "BZ": ("Belize", "Belize"), "CC": ("Cocos Islands", "Kokosové ostrovy"),
    "CD": ("DR Congo", "Konžská demokratická republika"), "CF": ("Central African Republic", "Stredoafrická republika"),
    "CG": ("Congo", "Kongo"), "CI": ("Ivory Coast", "Pobrežie Slonoviny"), "CK": ("Cook Islands", "Cookove ostrovy"),
    "CM": ("Cameroon", "Kamerun"), "CO": ("Colombia", "Kolumbia"), "CR": ("Costa Rica", "Kostarika"),
    "CU": ("Cuba", "Kuba"), "CV": ("Cape Verde", "Kapverdy"), "CW": ("Curaçao", "Curaçao"),
    "CX": ("Christmas Island", "Vianočný ostrov"), "DJ": ("Djibouti", "Džibutsko"), "DM": ("Dominica", "Dominika"),
    "DO": ("Dominican Republic", "Dominikánska republika"), "EC": ("Ecuador", "Ekvádor"),
    "EH": ("Western Sahara", "Západná Sahara"), "ER": ("Eritrea", "Eritrea"), "ET": ("Ethiopia", "Etiópia"),
    "FJ": ("Fiji", "Fidži"), "FK": ("Falkland Islands", "Falklandy"), "FM": ("Micronesia", "Mikronézia"),
    "GA": ("Gabon", "Gabon"), "GD": ("Grenada", "Grenada"), "GF": ("French Guiana", "Francúzska Guyana"),
    "GH": ("Ghana", "Ghana"), "GL": ("Greenland", "Grónsko"), "GN": ("Guinea", "Guinea"),
    "GP": ("Guadeloupe", "Guadeloupe"), "GQ": ("Equatorial Guinea", "Rovníková Guinea"),
    "GS": ("South Georgia", "Južná Georgia"), "GT": ("Guatemala", "Guatemala"), "GW": ("Guinea-Bissau", "Guinea-Bissau"),
    "GY": ("Guyana", "Guyana"), "HN": ("Honduras", "Honduras"), "HT": ("Haiti", "Haiti"), "JM": ("Jamaica", "Jamajka"),
    "KI": ("Kiribati", "Kiribati"), "KM": ("Comoros", "Komory"), "KN": ("Saint Kitts and Nevis", "Svätý Krištof a Nevis"),
    "KP": ("North Korea", "Severná Kórea"), "KY": ("Cayman Islands", "Kajmanie ostrovy"), "LB": ("Lebanon", "Libanon"),
    "LC": ("Saint Lucia", "Svätá Lucia"), "LK": ("Sri Lanka", "Srí Lanka"), "LR": ("Liberia", "Libéria"),
    "LS": ("Lesotho", "Lesotho"), "LY": ("Libya", "Líbya"), "MF": ("Saint Martin", "Svätý Martin"),
    "MG": ("Madagascar", "Madagaskar"), "MH": ("Marshall Islands", "Marshallove ostrovy"), "ML": ("Mali", "Mali"),
    "MM": ("Myanmar", "Mjanmarsko"), "MO": ("Macao", "Macao"), "MQ": ("Martinique", "Martinik"),
    "MR": ("Mauritania", "Mauritánia"), "MS": ("Montserrat", "Montserrat"), "MU": ("Mauritius", "Maurícius"),
    "MV": ("Maldives", "Maldivy"), "MW": ("Malawi", "Malawi"), "MZ": ("Mozambique", "Mozambik"),
    "NA": ("Namibia", "Namíbia"), "NC": ("New Caledonia", "Nová Kaledónia"), "NE": ("Niger", "Niger"),
    "NF": ("Norfolk Island", "Norfolk"), "NG": ("Nigeria", "Nigéria"), "NI": ("Nicaragua", "Nikaragua"),
    "NP": ("Nepal", "Nepál"), "NR": ("Nauru", "Nauru"), "NU": ("Niue", "Niue"), "PA": ("Panama", "Panama"),
    "PF": ("French Polynesia", "Francúzska Polynézia"), "PG": ("Papua New Guinea", "Papua-Nová Guinea"),
    "PH": ("Philippines", "Filipíny"), "PK": ("Pakistan", "Pakistan"),
    "PM": ("Saint Pierre and Miquelon", "Saint Pierre a Miquelon"), "PN": ("Pitcairn Islands", "Pitcairnove ostrovy"),
    "PW": ("Palau", "Palau"), "PY": ("Paraguay", "Paraguaj"), "RE": ("Réunion", "Réunion"), "RW": ("Rwanda", "Rwanda"),
    "SB": ("Solomon Islands", "Šalamúnove ostrovy"), "SD": ("Sudan", "Sudán"), "SH": ("Saint Helena", "Svätá Helena"),
    "SJ": ("Svalbard", "Svalbard"), "SL": ("Sierra Leone", "Sierra Leone"), "SN": ("Senegal", "Senegal"),
    "SO": ("Somalia", "Somálsko"), "SR": ("Suriname", "Surinam"), "SS": ("South Sudan", "Južný Sudán"),
    "ST": ("São Tomé and Príncipe", "Svätý Tomáš a Princov ostrov"), "SV": ("El Salvador", "Salvádor"),
    "SX": ("Sint Maarten", "Sint Maarten"), "SY": ("Syria", "Sýria"), "SZ": ("Eswatini", "Eswatini"),
    "TC": ("Turks and Caicos Islands", "Turks a Caicos"), "TD": ("Chad", "Čad"),
    "TF": ("French Southern Territories", "Francúzske južné územia"), "TG": ("Togo", "Togo"),
    "TK": ("Tokelau", "Tokelau"), "TL": ("Timor-Leste", "Východný Timor"), "TO": ("Tonga", "Tonga"),
    "TT": ("Trinidad and Tobago", "Trinidad a Tobago"), "TV": ("Tuvalu", "Tuvalu"), "TW": ("Taiwan", "Taiwan"),
    "TZ": ("Tanzania", "Tanzánia"), "UG": ("Uganda", "Uganda"), "UY": ("Uruguay", "Uruguaj"),
    "VC": ("Saint Vincent and the Grenadines", "Svätý Vincent a Grenadíny"), "VE": ("Venezuela", "Venezuela"),
    "VG": ("British Virgin Islands", "Britské Panenské ostrovy"),
    "VI": ("U.S. Virgin Islands", "Americké Panenské ostrovy"), "VU": ("Vanuatu", "Vanuatu"),
    "WF": ("Wallis and Futuna", "Wallis a Futuna"), "WS": ("Samoa", "Samoa"), "YE": ("Yemen", "Jemen"),
    "YT": ("Mayotte", "Mayotte"), "ZM": ("Zambia", "Zambia"), "ZW": ("Zimbabwe", "Zimbabwe"),
}

# Odchýlky kódov krajín v URL PlatesMania (inak sa používa malé ISO2)
PM_CODE_OVERRIDES = {"GB": "uk"}

# Ponuka na /add k 1. 1. 2027 tieto krajiny neobsahuje. Rozhoduje vždy aktuálna ponuka webu.
NO_GALLERY = frozenset({"TM", "XK", "TN", "ZA", "IM", "FO"})

# Ďalšie názvy, pod ktorými krajinu vracia model alebo ju uvádza web.
ALIASES = {"czechia": "CZ", "great britain": "GB", "uk": "GB", "usa": "US", "united states of america": "US",
           "holland": "NL", "the netherlands": "NL", "macedonia": "MK", "fyr macedonia": "MK",
           "turkiye": "TR", "türkiye": "TR", "uae": "AE", "ussr": "SU", "soviet union": "SU",
           "korea": "KR", "korea south": "KR", "republic of korea": "KR", "palestine": "PS", "vatican city": "VA",
           "russian federation": "RU", "viet nam": "VN", "lao": "LA", "the gambia": "GM", "the bahamas": "BS",
           "bosnia": "BA", "aland": "AX", "aland islands": "AX", "hong kong sar": "HK"}


def _plain(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


_NAME_TO_ISO = {_plain(v[0]): k for k, v in COUNTRIES.items()}
_NAME_TO_ISO.update({_plain(name): code for name, code in ALIASES.items()})


def region_to_iso(region: str | None) -> str | None:
    if not region:
        return None
    r = region.strip().lower()
    if r in ("unknown", ""):
        return None
    if len(r) == 2 and r.upper() in COUNTRIES:
        return r.upper()
    return _NAME_TO_ISO.get(_plain(r))


def _names(iso: str | None) -> tuple[str, str]:
    code = (iso or "").upper()
    return COUNTRIES.get(code) or ELSEWHERE.get(code) or ("", "")


def name_en(iso: str | None) -> str:
    return _names(iso)[0]


def name_sk(iso: str | None) -> str:
    return _names(iso)[1]


def pm_code(iso: str | None) -> str:
    if not iso:
        return ""
    iso = iso.upper()
    return PM_CODE_OVERRIDES.get(iso, iso.lower())


def find_option(iso: str | None, options) -> str | None:
    """Hodnota krajiny v ponuke webu. options je zoznam dvojíc (hodnota, popis)."""
    iso = (iso or "").strip().upper()
    if not iso:
        return None
    names = {_plain(n) for n in COUNTRIES.get(iso, ())} | {_plain(n) for n, code in ALIASES.items() if code == iso}
    names.discard("")
    for value, label in options:
        # „Gibraltar (UK)“ aj „Åland (FI)“ sú názvy so spresnením v zátvorke.
        if value and (_plain(label) in names or _plain(re.sub(r"\([^)]*\)", "", label)) in names):
            return value
    codes = {iso.lower(), pm_code(iso)}
    return next((value for value, _ in options if value and value.lower() in codes), None)


def options() -> list[dict]:
    return [{"code": k, "en": v[0], "sk": v[1], "gallery": k not in NO_GALLERY}
            for k, v in sorted(COUNTRIES.items(), key=lambda kv: _plain(kv[1][1]))]
