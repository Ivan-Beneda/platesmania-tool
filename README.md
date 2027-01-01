# PlatesMania Tool

Lokálny nástroj na hromadné spracovanie fotiek ŠPZ a ich nahrávanie na PlatesMania.
Beží na bežnom notebooku, **bez platených API** (voliteľne s LM Studiom). Originály fotiek sa **nikdy nemenia ani nemažú**.

## Spustenie
Dvakrát kliknite na **`start.bat`**. Pri prvom spustení sa doinštaluje Python prostredie a prehliadač (niekoľko minút).
Otvorí sa [miestne rozhranie](http://127.0.0.1:8765/). Pri opätovnom spustení sa otvorí tá istá aplikácia. Zatvorenie karty server nevypne. Použite **Nastavenia → Ukončiť aplikáciu**.

## Pracovňa

1. Vyberte **Lokálne** alebo **Lokálne + AI**. Lokálne spracovanie prečíta ŠPZ, odhadne krajinu, výrobcu a model auta a označí duplicity. Rozšírený režim navyše požiada miestny obrazový model o nezávislú kontrolu fotky a zväčšeného výrezu ŠPZ.
2. Ak už vidíte svoju fotku, kliknite na **Spracovať fotku** alebo **Spracovať s AI**. Tlačidlá **Pridať fotky** a **Priečinok** spustia spracovanie hneď po výbere. Priečinok zahŕňa aj podpriečinky. V časti *Import* môžete načítať len najvyššiu úroveň a spúšťať jednotlivé kroky samostatne.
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

Spúšťajte aplikáciu cez `start.bat`. Na 64-bitovom Windows vyberie podľa ovládača CUDA, DirectML alebo CPU. Pracovňa pri príprave overí akceleráciu a prispôsobí počet súbežne načítavaných obrázkov dostupným vláknam procesora a voľnej RAM. Podrobnosti otvoríte kliknutím na údaj o hardvéri vedľa nadpisu Automatizácia. Na overenie inštalácie slúži `start.bat --check`. Po vypnutí aplikácie môžete pred spustením nastaviť premennú `PLATESMANIA_RUNTIME` na `cpu`, `directml` alebo `cuda`.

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

> Dodržiavajte pravidlá PlatesMania (kvalita fotiek, duplicity, limity). Nástroj neobchádza žiadne overenia ani CAPTCHA.
