"""Runs ACE-Step with the Diffusers library. servers/custom.py does the rest."""

import io

import soundfile
import torch
from diffusers import AceStepPipeline

# What a request can also set, by the names that Diffusers has for them.
OPTIONS = ("bpm", "keyscale", "timesignature", "num_inference_steps", "shift", "vocal_language")


def load(model, revision):
    pipeline = AceStepPipeline.from_pretrained(model, revision=revision, torch_dtype=torch.bfloat16)
    pipeline.to("cuda")
    pipeline.vae.enable_tiling()  # so that a long one fits
    return pipeline


def make(pipeline, request):
    seconds = float(request.get("seconds", 60))
    if not 5 <= seconds <= 600:
        raise ValueError("it can make from 5 to 600 seconds")
    made = pipeline(
        prompt=request["input"],
        lyrics=request.get("lyrics") or "[Instrumental]",
        audio_duration=seconds,
        generator=torch.Generator("cuda").manual_seed(int(request.get("seed", 0))),
        **{name: request[name] for name in OPTIONS if name in request},
    )
    wav = io.BytesIO()
    soundfile.write(wav, made.audios[0].T.float().cpu().numpy(), pipeline.sample_rate, format="WAV")
    return wav.getvalue()
