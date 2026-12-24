"""Trains a LoRA with AI Toolkit. servers/custom.py does the rest."""

import base64
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from huggingface_hub import hf_hub_download, snapshot_download

# The model was made to need few steps, and training undoes that. This keeps it out of the LoRA. Apache 2.0.
ADAPTER = {
    "repo_id": "ostris/zimage_turbo_training_adapter",
    "filename": "zimage_turbo_training_adapter_v2.safetensors",
    "revision": "654cd1bf8b3589d9442cb1c5e35221879e1af4f3",
}
PICTURES, MADE, LOG = Path("/tmp/pictures"), Path("/tmp/made"), Path("/tmp/log")
now = {"steps": 0, "running": False}


def load(model, revision):
    return snapshot_download(model, revision=revision), hf_hub_download(**ADAPTER)


def make(loaded, request):
    for folder in (PICTURES, MADE):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
    LOG.unlink(missing_ok=True)
    for number, example in enumerate(request["examples"]):
        (PICTURES / f"{number:03}.jpg").write_bytes(base64.b64decode(example["content"]))
        (PICTURES / f"{number:03}.txt").write_text(f"{request['begin']} {example['says']}".strip())
    config = Path("/tmp/config.json")
    config.write_text(json.dumps(settings(*loaded, request)))
    now.update(steps=request["steps"], running=True)
    try:
        with LOG.open("wb") as log:
            done = subprocess.run([sys.executable, "run.py", str(config)], stdout=log, stderr=log)
    finally:
        now["running"] = False
    if done.returncode:
        raise ValueError(f"the training stopped:\n{LOG.read_text(errors='replace')[-2000:]}")
    return b""


def look(name):
    files = {}
    for file in MADE.rglob("*"):
        if weights := re.fullmatch(r"lora(?:_(\d+))?\.safetensors", file.name):
            called = f"step-{int(weights[1] or now['steps']):05}.safetensors"
        elif picture := re.fullmatch(r"\d+__(\d+)_(\d+)\.jpg", file.name):
            called = f"step-{int(picture[1]):05}-{int(picture[2]) + 1}.jpg"
        else:
            continue
        if not now["running"] or time.time() - file.stat().st_mtime > 10:  # or it may be half written
            files[called] = file
    if name:
        return files[name].read_bytes() if name in files else None
    log = LOG.read_text(errors="replace")[-3000:] if LOG.exists() else ""
    steps = re.findall(r"lora: [^\r\n]*?(\d+)/\d+ \[", log)
    return {
        "step": int(steps[-1]) if steps else 0,
        "files": {called: file.stat().st_size for called, file in files.items()},
    }


def settings(model, adapter, request):
    process = {
        "type": "sd_trainer",
        "training_folder": str(MADE),
        "device": "cuda:0",
        "network": {"type": "lora", "linear": 16, "linear_alpha": 16},
        "save": {"dtype": "bf16", "save_every": request["save_every"], "max_step_saves_to_keep": 100},
        "datasets": [
            {
                "folder_path": str(PICTURES),
                "caption_ext": "txt",
                "caption_dropout_rate": 0.05,
                "cache_latents_to_disk": True,
                "resolution": [512, 768, 1024],
            }
        ],
        "train": {
            "batch_size": 1,
            "steps": request["steps"],
            "gradient_accumulation": 1,
            "train_unet": True,
            "train_text_encoder": False,
            "gradient_checkpointing": True,
            "noise_scheduler": "flowmatch",
            "timestep_type": "weighted",
            "optimizer": "adamw8bit",
            "lr": 1e-4,
            "dtype": "bf16",
        },
        "model": {"name_or_path": model, "arch": "zimage:turbo", "assistant_lora_path": adapter},
        "sample": {
            "sampler": "flowmatch",
            "sample_every": request["save_every"],
            "width": 1024,
            "height": 1024,
            "prompts": [f"{request['begin']} {what}" for what in request["try"]],
            "seed": 42,
            "walk_seed": False,
            "guidance_scale": 1,
            "sample_steps": 9,
        },
    }
    return {"job": "extension", "config": {"name": "lora", "process": [process]}}
