# Zmeny

## 1.1.0

### Nahrávanie
- Formulár sa vypĺňa podľa skutočných polí stránky pre všetky krajiny, ktoré web ponúka. Predtým boli pripravené iba Slovensko a Česko.
- Typ a vzhľad značky sa vyberie aj pre dovozové, vývozné, historické, elektrické, dvojriadkové a ďalšie značky.
- Úspešné nahratie nástroj rozpozná sám. Neznámu stránku si zapamätá podľa vašej odpovede a nabudúce sa nepýta.
- Zapamätá si voľby, ktoré na webe urobíte, a opravené údaje uloží do knižnice.
- Otázky a upozornenia webu sa už samy nezatvárajú. Predtým prehliadač každé potvrdenie odmietol skôr, než ste ho uvideli.
- Vlastný popis sa odošle do poľa na webe a pripojí sa k nemu miesto fotenia, ktoré web vyžaduje (bod 14.1).
- Odoslaný súbor sa volá podľa ŠPZ.
- Nahrávať sa dá aj počas rozpoznávania ďalších fotiek. Tempo automatiky sa mení za behu a pri pripravených fotkách je odhad času.
- Zatvorenie okna pred odoslaním vráti fotku do poradia namiesto neistého stavu.
- Pomocník priamo v okne webu ukazuje ŠPZ, poradie a zoznam toho, čo treba overiť.

### Rozpoznávanie
- ŠPZ sa číta z viacerých výrezov a malé tabuľky sa hľadajú znova zblízka. Zmizli polovičné čítania na okraji výrezu.
- Krajinu určuje model spolu s tvarom značky a miestom fotenia. Zameniteľné znaky (O a 0, I a 1) sa opravia podľa tvaru.
- Odhad AI už neprepíše odlišný výsledok miestneho modelu, ponúkne sa ako druhá možnosť.
- Druhá fotka rovnakej ŠPZ prevezme údaje o aute z prvej.

### Pravidlá webu
- Orez na povolený pomer strán, rozmazanie tvárí, kontrola rozlíšenia, veľkosti auta, duplicít a vodoznaku.
- Ručne zadané miesto a dátum sa zapíšu do odosielanej kópie.

### Veľký archív
- Jedno miesto pre celý priečinok už pri pridávaní, dodatočne podľa dní alebo priečinkov. Návrh podľa názvu priečinka a iných fotiek z toho dňa.
- Isté fotky sa schvaľujú priebežne, nie až na konci úlohy.
- Prerušené načítanie aj rozpoznávanie sa dá dokončiť jedným tlačidlom.
- Hromadné zmeny, schválenie a odobratie fungujú aj počas rozpoznávania a pri 15 000 fotkách trvajú najviac pár sekúnd.
- Premenovanie pôvodných súborov podľa ŠPZ s návratom k pôvodným názvom. Exportované kópie majú názov podľa ŠPZ predvolene.

### Automatizácia
- Sledovaný priečinok.
- Automatické schválenie fotiek, pri ktorých niet čo overovať.
- Automatické odosielanie vyžaduje potvrdenie rizika.

### Rozhranie
- Nová Pracovňa s poradím na kontrolu, náhľadom odosielanej kópie, pásom fotiek a skratkami.
- Pridávanie potiahnutím do okna, vyhľadávanie miest, hromadné zmeny a odobratie z knižnice.
- Svetlý aj tmavý vzhľad podľa nastavenia počítača.
- Hotové fotky môžete upravovať, kým sa ostatné ešte rozpoznávajú.

### Opravy
- Nová verzia po spustení sama ukončí staršiu, ktorá ešte beží. Rozrobenú prácu pri tom nepreruší.
- Uspatá grafická karta v notebooku sa stihne prebudiť. Predtým mohlo celé rozpoznávanie bežať pomaly na procesore.
- Fotky otočené na výšku mali v databáze prehodenú šírku a výšku.
- Presunutý súbor si zachová údaje aj stav nahratia.
- Poškodené nastavenia sa odložia namiesto prepísania.
- Aplikácia odmieta požiadavky z cudzích stránok aj pri podvrhnutej doméne.
