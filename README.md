# PlatesMania Tool

Lokálny nástroj na hromadné spracovanie fotiek ŠPZ a ich nahrávanie na PlatesMania.
Beží na bežnom notebooku, **bez platených API** (voliteľne s LM Studiom). Originály fotiek sa **nikdy nemenia ani nemažú**.

## Spustenie vo Windows 10 a 11 (x64)

1. **[Stiahnite si inštalátor pre Windows](https://github.com/Ivan-Beneda/platesmania-tool/releases/download/v1.0.0/PlatesMania-Tool-1.0.0-Windows-x64.exe)** alebo otvorte [všetky vydania](https://github.com/Ivan-Beneda/platesmania-tool/releases).
2. Spustite súbor `.exe` a kliknite na **Nainštalovať a spustiť**. Inštalátor si pripraví Python, modely a prehliadač. Pri prvom spustení potrebuje internet, niekoľko minút a niekoľko GB voľného miesta. Balík nemá digitálny podpis vydavateľa. Kontrolný súčet SHA-256 nájdete pri vydaní.
3. Nabudúce použite ikonu **PlatesMania Tool** v ponuke Štart alebo na ploche. Aplikácia sa otvorí v predvolenom prehliadači na [miestnej adrese](http://127.0.0.1:8765/). Zatvorenie karty server nevypne. Použite **Nastavenia → Ukončiť aplikáciu**.

Program sa inštaluje do `%LOCALAPPDATA%\Programs\PlatesManiaTool`. Pri aktualizácii najskôr ukončite bežiacu aplikáciu. Inštalátor zachová nastavenia a databázu v tomto priečinku. Samostatne spustená zdrojová verzia má vlastné dáta. Používajte vždy jednu inštaláciu.

## Automatické nahrávanie priečinka

1. V **Pracovni** vyberte **Lokálne** alebo **Lokálne + AI**. Vypnite *Zahrnúť podpriečinky*, ak ich chcete vynechať.
2. Kliknite na **Vybrať priečinok a nahrať na PlatesMania**. Potvrdením výberu priečinka povoľujete automatické odoslanie spoľahlivo rozpoznaných fotiek na PlatesMania. Ak stránka vyžiada prihlásenie alebo CAPTCHA, dokončite ho v samostatnom okne.
3. **Na kontrolu** ukáže odložené fotky s vysvetlením. Ak web nepotvrdí pokus o odoslanie, skontrolujte záznam v časti **Nahrávanie → Na overenie**. Takáto fotka sa sama druhýkrát neodošle.

Spracovanie sa týka iba nevybavených fotiek z výberu. Preskočí už schválené, ručne zaradené, odoslané, preskočené a nepotvrdené položky. Nastavenie bežného ručného poradia ostane nezmenené. **Pozastaviť** zachová výber. **Zastaviť dávku** vráti zvyšok na kontrolu. Aplikácia dodržiava časové odstupy aj hodinový a denný limit.

Na automatické schválenie sa vyžaduje jedna bežná slovenská alebo česká ŠPZ, čítanie aspoň 90 %, krajina aspoň 80 % a zhodný výrobca aj model s lokálnym skóre aspoň 90 %. Vyššie nastavené hranice majú prednosť. V režime s AI musí druhý model potvrdiť všetky štyri údaje so skóre aspoň 90 %. Pri nedostupnej AI ostanú fotky na kontrolu. Duplicity, rozpory, značky na želanie, ďalšie krajiny a nejednoznačné formuláre vyžadujú kontrolu. Skóre modelov nezaručuje bezchybné výsledky.

## Pracovňa

1. Vyberte **Lokálne** alebo **Lokálne + AI**. Lokálne spracovanie prečíta ŠPZ, odhadne krajinu, výrobcu a model auta a označí duplicity. Rozšírený režim navyše požiada miestny obrazový model o nezávislú kontrolu fotky a zväčšeného výrezu ŠPZ.
2. Ak už vidíte svoju fotku, kliknite na **Spracovať fotku** alebo **Spracovať s AI**. Tlačidlo **Pridať fotky** spustí spracovanie bez odosielania. Na samotné načítanie priečinka bez nahrávania použite **Import**.
3. **Doplniť všetky** spracuje nedokončené fotky v knižnici. Režim s AI preverí aj lokálne odhady. Automatizácia zachová ručné úpravy a už schválené hodnoty. Do prázdnych polí môže doplniť návrhy. Pri nezhode skontrolujte druhý odhad pod formulárom. Návrhy na porovnanie sú dostupné počas poslednej úlohy, uložené polia zostávajú v databáze.
4. Overte ŠPZ podľa detailu pod fotkou a skontrolujte auto a krajinu. Pri neistom výsledku vyberte návrh alebo dopíšte údaj. Dátum a GPS sa čítajú z EXIF, miesto sa určí offline podľa GPS. Keď dátum pochádza z času súboru, overte ho v časti **Dátum, miesto a popis**.
5. **Schváliť a zaradiť** pripraví fotku v miestnom poradí. Ak čaká jediná fotka a odosielanie je ručné, po potvrdení **Vyplniť na PlatesMania** pripojí fotku k formuláru. Web môže súbor spracovať už pri výbere. Pred odoslaním skontrolujte údaje v samostatnom okne, predovšetkým typ a vzhľad značky na želanie.

## Ďalšie možnosti

1. **Knižnica** – predvolene uvidíte všetky fotky. Filter „⚠ Neisté rozpoznanie“ obmedzí zoznam na neisté prípady. Pod fotkou je zväčšený výrez ŠPZ.
   Porovnajte ŠPZ s výrezom, overte krajinu, doplňte výrobcu a model. Ak vidíte „dátum?“, dátum pochádza z času súboru. Zmeny sa ukladajú po opustení poľa. `Ctrl+Enter` schváli fotku a prejde na ďalšiu. *✓ Schváliť isté* schváli fotky s vysokou istotou aj mimo aktuálneho filtra.
   **Hromadná úprava** nastaví miesto, GPS, dátum, krajinu… pre vybrané fotky alebo pre celý filter (napr. hľadanie podľa názvu priečinka + filter „Bez GPS“).
2. **Export** – premenované kópie (šablóna napr. `{date}_{country}_{plate}_{make}_{model}_{id}`), popis v EXIF aj v `.txt`, súhrn v `export.csv`. Fotky nad 6 MB a HEIC/PNG sa skonvertujú na JPG.
3. **Nahrávanie**
   1. *Otvoriť prehliadač a prihlásiť sa* – prihláste sa sami, relácia sa zapamätá.
   2. *Preskúmať formulár* otvorí galériu podľa krajiny ŠPZ alebo ručnej voľby. Fotku nepripojí. Predvolené mapovanie rozdeľuje bežné slovenské a české ŠPZ aj slovenské značky na želanie. Mapovanie upravujte iba vtedy, keď sa formulár líši.
   3. Voliteľné *Skúšobné vyplnenie* pripojí po potvrdení konkrétnu fotku k formuláru. Stránka môže súbor spracovať už pri výbere. Aplikácia pri skúške neklikne na Odoslať a fotku neoznačí ako nahranú. Pri skúške preto neodosielajte formulár ručne.
   4. *Zaradiť všetky schválené* → *▶ Štart*. Do fronty sa dostanú schválené fotky so ŠPZ a krajinou. Presné a podobné kópie sa predvolene vynechajú. Kým je fronta prázdna, Štart je vypnutý.
   - Predvolene nástroj vyplní formulár a počká, kým ho skontrolujete a kliknete na *Odoslať* v samostatnom prehliadači.
   - Ak zapnete *Automaticky odosielať*, nástroj rešpektuje nastavené odstupy a limity (predvolene 90 s, najviac 30/h a 150/deň). Pri neznámom formáte, značke na želanie, ručne zadanom dátume, mieste či chýbajúcich údajoch môže byť potrebná ručná kontrola.
   - Ak sa objaví CAPTCHA alebo overenie Cloudflare, nástroj pípne, pozastaví sa a počká, kým ho vyriešite ručne.
   - Ak sa nahratie nepotvrdí alebo sa aplikácia počas odosielania vypne, fotka ostane v „Na overenie“. Skontrolujte ju v galérii. Zvoľte *Nahrala sa* alebo *Znova do fronty*. Frontu obnovíte tlačidlom *Pokračovať* alebo *Štart*.

## LM Studio (voliteľné)
V LM Studiu majte stiahnutý model s podporou obrázkov a verziu s rozhraním `/api/v1/models`. Predvolená adresa je `http://127.0.0.1:1234/v1`. Pracovňa používa iba miestne spojenie. Cez príkaz `lms` vie spustiť server a načítať dostupný miestny model GGUF podľa voľnej pamäte. Automaticky načítaný model sa po 10 minútach nečinnosti uvoľní. Už bežiace modely aplikácia nevypína.

Ak príprava zlyhá, aplikácia v Pracovni ukáže upozornenie a pokračuje lokálne. V prípade potreby otvorte obrazový model aj server ručne a použite **Nastavenia → Otestovať spojenie**. Prepínač v nastaveniach určuje predvoľbu pri samostatnom rozpoznávaní v časti Import.

## Výkon a prenos na iný počítač

Inštalátor aj spúšťač zdrojovej verzie `start.bat` vyberú na 64-bitovom Windows podľa ovládača CUDA, DirectML alebo CPU. Pracovňa pri príprave overí akceleráciu a prispôsobí počet súbežne načítavaných obrázkov dostupným vláknam procesora a voľnej RAM. Podrobnosti otvoríte kliknutím na údaj o hardvéri vedľa nadpisu Automatizácia. Na overenie zdrojovej inštalácie slúži `start.bat --check`. Po vypnutí zdrojovej verzie môžete pred spustením nastaviť premennú `PLATESMANIA_RUNTIME` na `cpu`, `directml` alebo `cuda`.

Pri prenose ponechajte zdrojové súbory vrátane `tools`, `pyproject.toml`, `uv.lock`, `.python-version`, `start.bat` a [modely vozidiel](data/models/MODELS.md). Prostredie `.venv` vznikne na novom počítači. Nezdieľajte osobnú databázu, nastavenia ani prihlásený profil. Prvá inštalácia závislostí a modelov ŠPZ vyžaduje internet. Ak chýbajú modely áut, použite `uv run --script tools/install_vehicle.py`. Doplnkový európsky model má licenciu **CC BY-NC 4.0 pre nekomerčné použitie**. Katalóg nepokrýva všetky vozidlá.

## Dáta
- `data/photos.db` – všetok stav (SQLite), `data/browser-profile` – prihlásenie do prehliadača, `data/export` – kópie.
- `config.json` – všetky nastavenia (aj mapovanie formulára).

## Testy
Testy používajú oddelené dáta. Nevyžadujú spustený server ani prihlásenie na PlatesMania.

- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` – automatizácia, lokálne modely, ochrana údajov a formuláre pre SK a CZ
- `.venv\Scripts\python.exe tests/e2e_test.py` – syntetická ŠPZ, skutočný model OCR, GPS, duplicity a export
- `.venv\Scripts\python.exe tests/uploader_mock_test.py` – skúška ručného aj automatického nahrávania proti miestnemu formuláru
- `.venv\Scripts\python.exe tests/ui_smoke_test.py` – rozhranie vo vlastnom testovacom prehliadači
- `.venv\Scripts\python.exe tests/batch_flow_test.py` a rovnaký príkaz s `--ai` – oba režimy s testovacou galériou a simulovanými predikciami

## Zostavenie vydania

V zdrojovom priečinku na Windows spustite `.venv\Scripts\python.exe tools\build_release.py`. Skript používa kompilátor .NET Framework, načíta overený [balík uv](https://pypi.org/project/uv/0.14.0/) a vytvorí inštalátor aj kontrolný súčet v `dist`. Licencie uv sú v inštalácii pod `licenses\uv`. Katalóg sa pripravuje podľa [dokumentácie modelov](data/models/MODELS.md). Fotky, osobné nastavenia, relácie ani databáza do balíka nepatria.

> Dodržiavajte pravidlá PlatesMania (kvalita fotiek, duplicity, limity). Nástroj neobchádza žiadne overenia ani CAPTCHA.
