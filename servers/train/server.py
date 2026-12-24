"""Trains a LoRA with AI Toolkit. It's the same for every model: what's different about one is under
[train.toolkit] in its model.toml, which `ai train` sends with the examples. servers/custom.py does the rest."""

import base64
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from huggingface_hub import hf_hub_download, snapshot_download

# A file at Hugging Face: <maker>/<name>@<commit>/<file>
PUBLISHED = re.compile(r"([\w.-]+/[\w.-]+)@([0-9a-f]{40})/(.+)")
EXAMPLES, MADE, LOG = Path("/tmp/examples"), Path("/tmp/made"), Path("/tmp/log")
now = {"steps": 0, "running": False}


def load(model, revision):
    return snapshot_download(model, revision=revision)


def make(loaded, request):
    for folder in (EXAMPLES, MADE):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
    LOG.unlink(missing_ok=True)
    for number, example in enumerate(request["examples"]):
        (EXAMPLES / f"{number:03}{example['kind']}").write_bytes(base64.b64decode(example["content"]))
        (EXAMPLES / f"{number:03}.txt").write_text(f"{request['begin']} {example['says']}".strip())
    config = Path("/tmp/config.json")
    config.write_text(json.dumps(settings(loaded, request)))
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
        elif picture := re.fullmatch(r"\d+__(\d+)_(\d+)(\.\w+)", file.name):
            called = f"step-{int(picture[1]):05}-{int(picture[2]) + 1}{picture[3]}"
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


def settings(model, request):
    """What AI Toolkit reads: what suits most models, with what this model's model.toml says instead."""
    ours = {
        "network": {"type": "lora", "linear": 16, "linear_alpha": 16},
        "datasets": {
            "folder_path": str(EXAMPLES),
            "caption_ext": "txt",
            "caption_dropout_rate": 0.05,
            "cache_latents_to_disk": True,
            "resolution": [512, 768, 1024],
        },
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
        "model": {"name_or_path": model},
        "sample": {
            "sampler": "flowmatch",
            "sample_every": request["save_every"],
            "width": 1024,
            "height": 1024,
            "neg": "",  # what to avoid. Without it, a model that asks for this stops
            "prompts": [f"{request['begin']} {what}" for what in request["try"]],
            "seed": 42,
            "walk_seed": False,
        },
    }
    for part, changes in request["toolkit"].items():
        ours[part] = ours.get(part, {}) | {name: fetched(value) for name, value in changes.items()}
    process = ours | {
        "type": "sd_trainer",
        "training_folder": str(MADE),
        "device": "cuda:0",
        "save": {"dtype": "bf16", "save_every": request["save_every"], "max_step_saves_to_keep": 100},
        "datasets": [ours["datasets"]],
    }
    return {"job": "extension", "config": {"name": "lora", "process": [process]}}


def fetched(value):
    """If it's a file at Hugging Face, get it, and say where it is."""
    if found := isinstance(value, str) and PUBLISHED.fullmatch(value):
        return hf_hub_download(found[1], found[3], revision=found[2])
    return value
