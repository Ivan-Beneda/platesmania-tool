# PlatesMania Tool

Miestna aplikácia pre Windows, ktorá z vašich fotiek áut prečíta ŠPZ, rozpozná auto, pripraví kópiu podľa pravidiel [PlatesMania](https://platesmania.com) a vyplní formulár na nahratie. Funguje pre všetky krajiny, ktoré web ponúka. Nepotrebuje platené služby a **obsah pôvodných fotiek nikdy nemení ani ich nemaže**.

## Spustenie vo Windows 10 a 11 (x64)

1. Stiahnite si inštalátor z [najnovšieho vydania](https://github.com/Ivan-Beneda/platesmania-tool/releases/latest) a kliknite na **Nainštalovať a spustiť**. Prvá inštalácia potrebuje internet, niekoľko minút a niekoľko GB voľného miesta. Balík nemá digitálny podpis vydavateľa, kontrolný súčet SHA-256 nájdete pri vydaní.
2. Nabudúce použite ikonu **PlatesMania Tool**. Aplikácia sa otvorí v prehliadači na [miestnej adrese](http://127.0.0.1:8765/).
3. Zatvorenie karty aplikáciu nevypne. Použite **Nastavenia → Ukončiť aplikáciu**.

**Aktualizácia.** Ukončite spustenú aplikáciu a otvorte nový inštalátor. Knižnica, nastavenia aj prihlásenie zostanú zachované. Databáza z verzie 1.0 sa pri prvom spustení doplní sama a jej kópia zostane v `data/photos-pred-1.1.db`. Čo sa zmenilo, nájdete v [zozname zmien](CHANGELOG.md).

**Zdrojová verzia** sa spúšťa súborom `start.bat` a má vlastnú knižnicu. Ak po aktualizácii ešte beží staršia verzia, pri spustení sa ukončí sama.

## Ako sa používa

**1. Pridajte fotky.** Potiahnite ich do okna alebo použite **Pridať fotky**. Vybrať môžete jednotlivé fotky, celý priečinok alebo priečinok, ktorý bude aplikácia sledovať. Nové fotky zo sledovaného priečinka sa pridajú a rozpoznajú samy. Pri priečinku sa aplikácia opýta, kde ste fotili. Odpoveď platí pre všetky fotky bez GPS a pri podpriečinkoch ako `2026-05 Viedeň` ju navrhne sama.

**2. Skontrolujte ich.** Fotky, pri ktorých niet čo overovať, sa pripravia samy. Ostatné nájdete v poradí **Na kontrolu**:

- Náhľad ukazuje kópiu presne tak, ako sa odošle, teda po oreze a rozmazaní tvárí.
- Zoznam pod údajmi povie, čo chýba alebo porušuje pravidlá webu. Každá položka má tlačidlo na opravu.
- Úpravy sa ukladajú samy. `Ctrl + Enter` fotku schváli a otvorí ďalšiu, šípky prechádzajú medzi fotkami.
- **Popis na PlatesMania** je váš vlastný text. Miesto fotenia sa k nemu pripojí samo, lebo ho web v popise vyžaduje. Pod poľom vidíte celý text, ktorý sa odošle.
- Miesto zadané pri jednej fotke môžete jedným kliknutím použiť pre všetky z toho istého dňa.

**3. Nahrajte ich.** Tlačidlo **Nahrať** otvorí samostatné okno webu. Pri prvom použití sa v ňom prihlásite. Nástroj vyberie galériu, typ aj vzhľad značky, rozdelí ŠPZ do polí, vyplní auto, miesto, dátum a štítky a zvýrazní, čo treba overiť. Skontrolujete formulár a kliknete na **Upload**. Ďalší formulár sa otvorí sám. Odoslaný súbor sa volá podľa ŠPZ, napríklad `KK418BH.jpg`. Nahrávanie môžete kedykoľvek pozastaviť a pokračovať neskôr.

Keď nástroj stránku po nahratí ešte nepozná, opýta sa, či sa fotka nahrala. Odpoveď si zapamätá a nabudúce sa už nepýta. Rovnako si zapamätá typ značky, vzhľad tabuľky a názvy áut, ktoré na webe zvolíte. Naučené údaje nájdete a zmažete v **Nastaveniach**.

## Veľký archív

Aplikácia je pripravená na tisíce fotiek naraz.

- **Miesto naraz.** Ak vám v archíve chýba miesto, Pracovňa ponúkne **Doplniť naraz**. Fotky rozdelí podľa dní alebo priečinkov s ukážkami a miesto zadáte pre každú skupinu iba raz. Navrhne ho podľa názvu priečinka alebo iných fotiek z toho dňa.
- **Spoločný popis.** V Knižnici vyberte fotky a cez **Upraviť údaje** im zadajte rovnaký popis, miesto, dátum alebo auto.
- **Všetko súbežne.** Hotové fotky môžete kontrolovať a nahrávať, kým sa ostatné ešte rozpoznávajú. Isté fotky sa schvaľujú priebežne.
- **Pokračovanie.** Rozpoznávanie môžete zastaviť alebo vypnúť počítač. Po spustení ho dokončí tlačidlo **Pokračovať**.
- **Tempo.** Pri automatickom odosielaní nastavíte odstup a limity aj počas nahrávania. Aplikácia odhadne, ako dlho potrvá nahratie pripravených fotiek.

## Čo nástroj stráži

Kontroly vychádzajú z [pravidiel webu](https://platesmania.com/rules) v znení z 18. 12. 2026.

| Pravidlo | Čo nástroj urobí |
| --- | --- |
| Pomer strán 1:1, 5:4, 4:3, 7:5, 3:2 alebo 16:9 na šírku (5.5) | Navrhne orez, ktorý zachová celú ŠPZ aj auto. Výrez môžete upraviť. |
| Najmenej 640 × 480, JPG do 6 MB (5.5) | Prevedie HEIC, PNG, WebP aj TIFF a zmenší veľký súbor. |
| Rozmazané tváre (4.7) | Nájde ich a rozmaže. Ďalšie miesto označíte myšou. |
| Bez cudzích vodoznakov, iba vlastné fotky (4.3, 16.17) | Rozpozná vodoznak Bazoša a takú fotku neodošle. Upozorní na fotky bez údajov z fotoaparátu. |
| Auto aspoň na devätine záberu (6.5) | Ponúkne priblíženie. |
| Miesto fotenia v popise, aspoň región a krajina (14.1) | Prečíta ho z GPS alebo vás oň požiada a doplní ho do popisu. |
| Najviac dve fotky rovnakého auta, žiadne opakovanie (7.1, 7.6) | Upozorní na rovnakú ŠPZ a zastaví duplicity. |

Kontroly pomáhajú, ale nezaručujú prijatie fotky. Za obsah zodpovedá ten, kto ju nahráva.

## Automatické odosielanie

Predvolene klikáte na Upload vy. V časti **Nahrávanie** môžete odosielanie prenechať nástroju alebo mu dať celý priečinok. [Podmienky PlatesMania](https://platesmania.com/tos) v bode 11(a) však zakazujú používať web robotom alebo iným automatizovaným spôsobom. **Bez súhlasu prevádzkovateľa vám za to môžu zablokovať účet.** Nástroj si preto pred zapnutím vyžiada potvrdenie. O súhlas môžete požiadať na info@platesmania.com.

Automaticky sa odošle iba fotka, pri ktorej sa zhodujú všetky podklady: bežná ŠPZ prečítaná s istotou aspoň 90 %, krajina aspoň 80 %, výrobca aj model aspoň 90 %, žiadna duplicita a splnené pravidlá webu. Prvú fotku z každej novej krajiny odosielate vždy sami. Platia nastavené odstupy a limity. CAPTCHA ani prihlásenie nástroj neobchádza, počká na vás. Fotka, ktorej nahratie web nepotvrdí, čaká v časti **Vyriešiť** a sama sa neopakuje.

## Ďalšie časti

- **Knižnica** – hľadanie, filtre, hromadné zmeny, schválenie a odobratie fotiek. Viac fotiek označíte s klávesom `Shift`.
- **Nástroje** – export kópií pomenovaných podľa ŠPZ s popisom a súhrnom `export.csv`, napríklad pre iný web. Premenovanie pôvodných súborov podľa ŠPZ s možnosťou vrátiť názvy, opakované rozpoznanie a hľadanie duplicít.
- **Nastavenia** – automatizácia, úpravy fotiek, rozpoznávanie, LM Studio a naučené údaje.

## Kontrola cez AI (voliteľné)

Prepínač **Kontrola cez AI** v Pracovni použije obrazový model v [LM Studiu](https://lmstudio.ai) na vašom počítači. Model nezávisle prečíta ŠPZ a určí auto. Keď sa výsledky líšia, nástroj nič neprepíše a ponúkne obe možnosti. V LM Studiu majte stiahnutý model s podporou obrázkov a verziu s rozhraním `/api/v1/models`. Server aj model sa spustia samy. Pri chybe sa pokračuje bez AI.

## Výkon a prenos na iný počítač

Inštalátor aj `start.bat` vyberú verziu pre NVIDIA CUDA, DirectML alebo procesor. Inštaláciu overí `start.bat --check`. Verziu môžete určiť premennou `PLATESMANIA_RUNTIME` s hodnotou `cpu`, `directml` alebo `cuda`.

Pri prenose zdrojovej verzie ponechajte všetky súbory z Gitu a [modely](data/models/MODELS.md). Prostredie `.venv` vznikne na novom počítači. Chýbajúce modely áut doplní `uv run --script tools/install_vehicle.py`. Doplnkový európsky model má licenciu **CC BY-NC 4.0, iba na nekomerčné použitie**.

## Údaje a súkromie

Všetko zostáva vo vašom počítači. Na internet sa odošle iba fotka, ktorú nahráte. Nainštalovaná aplikácia má údaje v priečinku `%LOCALAPPDATA%\Programs\PlatesManiaTool`, zdrojová verzia vo svojom:

- `data/photos.db` – knižnica, stav fotiek a naučené údaje
- `data/browser-profile` – prihlásenie v okne na nahrávanie
- `data/inbox` – kópie fotiek potiahnutých do okna
- `data/export` – exportované kópie
- `config.json` – nastavenia

Ak fotka nepotrebuje úpravu, odošle sa presne pôvodný súbor. Do upravenej kópie sa z údajov fotoaparátu zapíše iba dátum, miesto a typ prístroja.

## Testy

Používajú dočasné údaje a miestnu náhradu webu. Nepotrebujú spustenú aplikáciu ani prihlásenie. Všetky naraz spustí `.venv\Scripts\python.exe tests\run_all.py` a výpis uloží do `dist/testy.log`. Jednotlivo:

- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` – jednotlivé časti a celé nahrávanie v prehliadači
- `.venv\Scripts\python.exe tests\ui_smoke_test.py` a to isté s `--slow` – celé rozhranie od pridania fotiek po nahratie, aj pri pomalých odpovediach
- `.venv\Scripts\python.exe tests\batch_flow_test.py` a to isté s `--ai` – automatické nahratie priečinka
- `.venv\Scripts\python.exe tests\uploader_mock_test.py` – všeobecný formulár podľa vlastných polí
- `.venv\Scripts\python.exe tests\e2e_test.py` – skutočné modely na čítanie ŠPZ

## Zostavenie vydania

Na Windows spustite `tools\release.bat`. Prebehnú všetky testy, `tools\build_release.py` vytvorí v priečinku `dist` inštalátor s kontrolným súčtom a `tools\verify_release.py` ho vyskúša: nainštaluje ho do dočasného priečinka, prečíta skúšobnú ŠPZ, spustí aplikáciu a všetko po sebe zmaže.

Zostavenie používa kompilátor .NET Framework a overený [balík uv](https://pypi.org/project/uv/0.14.0/). Fotky, nastavenia, prihlásenie ani databáza sa do balíka nedostanú.
