# Lokálne modely

Pri rozpoznávaní ostávajú fotografie na počítači. Bez lokálnych váh je rozpoznanie vozidiel nedostupné. Samotné spustenie aplikácie ich nesťahuje. Model na hľadanie tvárí je súčasťou aplikácie.

## Inštalácia a prenos

Z koreňového priečinka aplikácie spustite `uv run --script tools/install_vehicle.py`. Inštalátor má vlastné prostredie. Prvé spustenie potrebuje internet, priestor na modely (približne 900 MB) aj dočasné závislosti a čas na výpočet katalógu. Kontroluje SHA-256 sťahovaných váh a neprepisuje existujúce modely.

Na prenos s aplikáciou stačia tieto tri súbory v `data/models` (spolu približne 300 MB), tento dokument, [licencia Apache](LICENSE-APACHE-2.0.txt) a model tvárí s [jeho licenciou](LICENSE-MIT-YuNet.txt).

- `vision_model_fp16.onnx` je obrazový enkóder SigLIP 2.
- `vehicle-names.npz` obsahuje názvy áut a ich číselné reprezentácie.
- `vehicle-117.onnx` je doplnkový klasifikátor ConvNeXt.

Súbory `text_model_fp16.onnx`, `tokenizer.json` a `vehicles.txt` využíva iba inštalátor pri príprave katalógu. Kód `tools/install_vehicle.py` a `vehicles.txt` uchovajte pre opätovnú inštaláciu.

## Modely a licencie

- [Google SigLIP 2 Base 224](https://huggingface.co/google/siglip2-base-patch16-224/tree/75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2) a [prevod do ONNX od ONNX Community](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/tree/dedd1e35000301332db9d8d769b3c0f9d5af72ad) používajú [Apache License 2.0](LICENSE-APACHE-2.0.txt). Oba enkódery sú pôvodné súbory FP16 z prevodu ONNX. Lokálne sa z troch textových opisov každého vozidla vypočítal priemer normalizovaných vektorov. Ručne zostavený katalóg má 574 modelov od 56 výrobcov a 13 pomocných popisov na odmietnutie neurčitých snímok.
- [European Dashcam Vehicle Classifier 117 od rdo1](https://huggingface.co/rdo1/euro-dashcam-vehicle-classifier-117/tree/14f72c36965d891642566debf5a1cda7e6481d5d) používa [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). **Len na nekomerčné použitie.** Autor ho opisuje ako výskumný model. Pôvodný klasifikátor ConvNeXt-Tiny sme previedli z PyTorch do ONNX s pevným vstupom 224 × 224 a pridali poradie tried. Natrénované váhy sa nezmenili.

- [YuNet z OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) (`face_detection_yunet_2023mar.onnx`, 232 589 B, SHA-256 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`) používa [licenciu MIT](LICENSE-MIT-YuNet.txt). Nájde tváre, ktoré sa na odosielanej kópii rozmažú. Nerozpoznáva, komu patria, a nič o nich neukladá okrem polohy na fotke.

## Ako čítať výsledky

Aplikácia vyberá výrezy podľa polohy ŠPZ. Skóre porovnáva slovenské aj zahraničné vozidlá v rámci jedného katalógu. Nie je meraním presnosti na celej zbierke. Pri nízkej istote sa môže doplniť len značka alebo zostať obe polia prázdne. Pri neistom výsledku SigLIP 2 sa kontroluje aj klasifikátor 117 európskych modelov. Výsledky oboch sietí sa nesčítavajú. Najmä menej bežné vozidlá, nákladné autá a motocykle skontrolujte ručne.
