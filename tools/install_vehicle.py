# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#     "requests>=2.32", "numpy>=2.2", "onnxruntime==1.24.4", "tokenizers==0.22.2",
#     "torch==2.9.1", "torchvision==0.24.1", "onnx==1.20.1",
# ]
# ///
"""uv run --script tools/install_vehicle.py

Voliteľná inštalácia mimo prostredia aplikácie. Nečíta fotografie ani databázu.
Zdroje, licencie a zoznam súborov na prenos sú v data/models/MODELS.md.
"""
import hashlib
import io
import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
import requests

ROOT = Path(__file__).resolve().parents[1] / "data" / "models"
EURO = "https://huggingface.co/rdo1/euro-dashcam-vehicle-classifier-117"
EURO_REV = "14f72c36965d891642566debf5a1cda7e6481d5d"
EURO_SHA = "3ad9786653536c26cc404b0f2dbda344168ccc49d1cdfee0ee3e02b9cf9b90fc"
SIG = "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX"
SIG_REV = "dedd1e35000301332db9d8d769b3c0f9d5af72ad"
FILES = {
    "onnx/vision_model_fp16.onnx": "a1959f7bd3993a607e48839f6d01e25b876fe76afda301b028b78eef68aabd95",
    "onnx/text_model_fp16.onnx": "711da56ada0a4aa11c7dd3320df741081a3cae4f0ae1b5e5c6d5b294738d0eb0",
    "tokenizer.json": "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322",
}


def fetch(url, digest):
    print("Sťahujem", url, flush=True)
    response = requests.get(url, timeout=(15, 180))
    response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest() != digest:
        raise ValueError(f"Nesúhlasí SHA-256 súboru {url}")
    return response.content


def asset(name):
    target = ROOT / Path(name).name
    if not target.exists():
        data = fetch(f"{SIG}/resolve/{SIG_REV}/{name}", FILES[name])
        with target.open("xb") as f:
            f.write(data)
    with target.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != FILES[name]:
            raise ValueError(f"Nesúhlasí SHA-256 súboru {target}")
    return target


def european_model():
    import onnx
    import torch
    import torchvision

    target = ROOT / "vehicle-117.onnx"
    if not target.exists():
        data = fetch(f"{EURO}/resolve/{EURO_REV}/model.pt", EURO_SHA)
        checkpoint = torch.load(io.BytesIO(data), map_location="cpu", weights_only=True)
        classes = checkpoint["classes"]
        if len(classes) != 117 or any("|" not in name for name in classes):
            raise ValueError("Chybný zoznam tried vozidiel.")
        model = torchvision.models.convnext_tiny(weights=None, num_classes=len(classes))
        model.load_state_dict(checkpoint["state_dict"], strict=True)
        model.eval()
        buffer = io.BytesIO()
        torch.onnx.export(model, torch.zeros(1, 3, 224, 224), buffer, input_names=["images"],
                          output_names=["logits"], opset_version=17, dynamo=False)
        graph = onnx.load_model_from_string(buffer.getvalue())
        onnx.helper.set_model_props(graph, {
            "source": EURO, "revision": EURO_REV, "author": "rdo1", "source_sha256": EURO_SHA,
            "license": "CC BY-NC 4.0", "license_url": "https://creativecommons.org/licenses/by-nc/4.0/",
            "classes": json.dumps(classes, ensure_ascii=False),
            "description": "European Dashcam Vehicle Classifier 117 by rdo1. Converted from PyTorch to ONNX, opset 17, fixed 224x224 input, embedded labels. No changes to learned weights.",
        })
        onnx.checker.check_model(graph)
        with target.open("xb") as f:
            f.write(graph.SerializeToString())
    session = ort.InferenceSession(str(target), providers=["CPUExecutionProvider"])
    out = session.run(["logits"], {"images": np.zeros((1, 3, 224, 224), np.float32)})[0]
    if out.shape != (1, 117) or not np.isfinite(out).all():
        raise ValueError(f"Chybný model {target}")
    print("ConvNeXt 117 OK", flush=True)


def session(path):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 6
    # Fúzia LayerNorm v niektorých verziách ONNX Runtime poškodzuje FP16 graf na CPU.
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def labels():
    pairs = []
    for line in (ROOT / "vehicles.txt").read_text(encoding="utf-8").splitlines():
        make, *models = line.split("|")
        pairs.extend((make, model) for model in models)
    rejects = ["bus", "delivery truck", "motorcycle", "tractor", "truck", "lorry", "bicycle",
               "license plate close up", "street with no vehicle", "empty road", "person", "blank image", "car"]
    pairs.extend(("", name) for name in rejects)
    return np.array(pairs)


def encode(pairs):
    from tokenizers import Tokenizer

    text = session(asset("onnx/text_model_fp16.onnx"))
    tokenizer = Tokenizer.from_file(str(asset("tokenizer.json")))
    vectors = []
    for phrase in ("a photo of a {}.", "the front of a {} car.", "the rear of a {} car."):
        prompts = [phrase.format(f"{make} {model}").lower() if make else f"a photo of a {model}."
                   for make, model in pairs]
        ids = np.array([item.ids for item in tokenizer.encode_batch(prompts)], dtype=np.int64)
        emb = [text.run(["pooler_output"], {"input_ids": ids[i:i+32]})[0] for i in range(0, len(ids), 32)]
        vectors.append(unit(np.concatenate(emb)))
        print(f"Rozšírený katalóg {len(vectors)}/3", flush=True)
    return unit(np.mean(vectors, axis=0))


def siglip():
    target = ROOT / "vehicle-names.npz"
    names = labels()
    if not target.exists():
        vectors = encode(names)
        if not np.isfinite(vectors).all():
            raise ValueError("Chybné hodnoty v katalógu vozidiel.")
        with target.open("xb") as f:
            np.savez(f, names=names, vectors=vectors)
    with np.load(target, allow_pickle=False) as data:
        if not np.array_equal(data["names"], names) or data["vectors"].shape != (len(names), 768):
            raise ValueError("Nesúhlasí zoznam alebo rozmer vektorov modelov.")
        np.testing.assert_allclose(np.linalg.norm(data["vectors"], axis=1), 1, atol=1e-4)
    vision = session(asset("onnx/vision_model_fp16.onnx"))
    out = vision.run(["pooler_output"], {"pixel_values": np.zeros((1, 3, 224, 224), np.float32)})[0]
    if out.shape != (1, 768) or not np.isfinite(out).all():
        raise ValueError("Chybný obrazový model SigLIP 2.")
    print("SigLIP 2 OK", flush=True)


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    european_model()
    siglip()
