# Lokálne rozpoznávanie vozidiel

Pri rozpoznávaní ostávajú fotografie na počítači. Bez lokálnych váh je funkcia vozidiel nedostupná. Samotné spustenie aplikácie ich nesťahuje.

## Inštalácia a prenos

Z koreňového priečinka aplikácie spustite `uv run --script tools/install_vehicle.py`. Inštalátor má vlastné prostredie. Prvé spustenie potrebuje internet, priestor na modely (približne 900 MB) aj dočasné závislosti a čas na výpočet katalógu. Kontroluje SHA-256 sťahovaných váh a neprepisuje existujúce modely.

Na prenos s aplikáciou stačia tieto tri súbory v `data/models` (spolu približne 300 MB), tento dokument a [licencia Apache](LICENSE-APACHE-2.0.txt).

- `vision_model_fp16.onnx` je obrazový enkóder SigLIP 2.
- `vehicle-names.npz` obsahuje názvy áut a ich číselné reprezentácie.
- `vehicle-117.onnx` je doplnkový klasifikátor ConvNeXt.

Súbory `text_model_fp16.onnx`, `tokenizer.json` a `vehicles.txt` využíva iba inštalátor pri príprave katalógu. Kód `tools/install_vehicle.py` a `vehicles.txt` uchovajte pre opätovnú inštaláciu.

## Modely a licencie

- [Google SigLIP 2 Base 224](https://huggingface.co/google/siglip2-base-patch16-224/tree/75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2) a [prevod do ONNX od ONNX Community](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/tree/dedd1e35000301332db9d8d769b3c0f9d5af72ad) používajú [Apache License 2.0](LICENSE-APACHE-2.0.txt). Oba enkódery sú pôvodné súbory FP16 z prevodu ONNX. Lokálne sa z troch textových opisov každého vozidla vypočítal priemer normalizovaných vektorov. Ručne zostavený katalóg má 574 modelov od 56 výrobcov a 13 pomocných popisov na odmietnutie neurčitých snímok.
- [European Dashcam Vehicle Classifier 117 od rdo1](https://huggingface.co/rdo1/euro-dashcam-vehicle-classifier-117/tree/14f72c36965d891642566debf5a1cda7e6481d5d) používa [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). **Len na nekomerčné použitie.** Autor ho opisuje ako výskumný model. Pôvodný klasifikátor ConvNeXt-Tiny sme previedli z PyTorch do ONNX s pevným vstupom 224 × 224 a pridali poradie tried. Natrénované váhy sa nezmenili.

## Ako čítať výsledky

Aplikácia vyberá výrezy podľa polohy ŠPZ. Skóre porovnáva slovenské aj zahraničné vozidlá v rámci jedného katalógu. Nie je meraním presnosti na celej zbierke. Pri nízkej istote sa môže doplniť len značka alebo zostať obe polia prázdne. Pri neistom výsledku SigLIP 2 sa kontroluje aj klasifikátor 117 európskych modelov. Výsledky oboch sietí sa nesčítavajú. Najmä menej bežné vozidlá, nákladné autá a motocykle skontrolujte ručne.
