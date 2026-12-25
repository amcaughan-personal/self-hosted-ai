"""Where each model can run, and what's running now. Only this file knows which places `ai` can start
a model in: another one, such as a Kubernetes cluster, does what place.py says (or if it rents machines,
rented.py), and has a line in PLACES and a backend in config.toml."""

from collections.abc import Iterator
from typing import Any

from connect import local
from connect.catalog import Connection, api_key, served
from connect.ec2 import Ec2
from connect.options import usual
from connect.place import Place
from connect.runpod import Runpod

# By the name of the backend each starts. The first that can run a model is used, unless you say.
PLACES: dict[str, Place] = {"local": local, "ec2": Ec2(), "runpod": Runpod()}


def places(catalog: dict[str, Any], model: str) -> dict[str, str]:
    """The backends that have a model, and what each calls it. One that we can run ourselves is also in any
    place that has what it needs, under its own name."""
    entry = catalog["models"][model]
    found = {name: hosted["id"] for name, hosted in entry.get("hosted", {}).items()}
    for name, place in PLACES.items():
        if name in catalog["backends"] and "run" in entry and place.fits(entry["run"]):
            found.setdefault(name, model)
    return found


def resolve(catalog: dict[str, Any], model: str, backend: str | None = None) -> Connection:
    """The connection for a model on a backend (default: the first one the model lists)."""
    models, backends = catalog["models"], catalog["backends"]
    if model not in models:
        raise ValueError(f"no model {model!r} (have: {', '.join(models)})")
    found = places(catalog, model)
    if backend in PLACES and backend not in found and "run" in models[model]:
        needs = models[model]["run"].get("gpu_memory")
        if not needs:
            raise ValueError(f"{model} can't run on {backend}")
        raise ValueError(f"{model} needs a GPU with {needs} GB, which {backend} doesn't have")
    if not found:
        raise ValueError(f"nothing here can run {model}")
    backend = backend or next(iter(found))
    if backend not in found:
        raise ValueError(f"{model} isn't on {backend!r} (it's on: {', '.join(found)})")
    if backend not in backends:
        raise ValueError(f"no backend {backend!r} (have: {', '.join(backends)})")
    entry = backends[backend]
    context = models[model].get("context", 0)
    hosted = models[model].get("hosted", {}).get(backend, {})
    return Connection(
        model=model,
        backend=backend,
        base_url=entry["base_url"],
        model_id=found[backend],
        context=min(context, entry.get("context", context)),
        api_key=api_key(backend, entry.get("key")),
        settings=usual(models[model]),
        price=hosted.get("price", {}),
        limit=hosted.get("limit", Connection.limit),
        voice=models[model].get("prompt", {}).get("voice", ""),
    )


def running(catalog: dict[str, Any], backend: str | None = None) -> Iterator[tuple[str, str]]:
    """Each model that's running, and where: those connected first."""
    look = [name for name in PLACES if backend in (None, name) and name in catalog["backends"]]
    for name in look:
        found = served(catalog["backends"][name]["base_url"])
        yield from ((m, name) for m in catalog["models"] if places(catalog, m).get(name) in found)
    for name in look:
        if (up := PLACES[name].now(catalog)) and up.model in catalog["models"]:
            yield up.model, name


def price(catalog: dict[str, Any], model: str, backend: str) -> str:
    """What it costs to run a model there, or nothing if it's free or isn't known."""
    if by_token := catalog["models"][model].get("hosted", {}).get(backend, {}).get("price"):
        return f"${by_token['input']:.2f} in, ${by_token['output']:.2f} out/mil"
    needs = catalog["models"][model].get("run")
    return PLACES[backend].price(needs) if needs and backend in PLACES else ""


def about(backend: str) -> tuple[str, str]:
    """What to call a backend, and how soon a model is ready there."""
    return PLACES[backend].about() if backend in PLACES else (backend, "ready now")


def so_far(backend: str) -> str:
    """How long what's rented there has run, and its cost, or nothing if nothing is."""
    return PLACES[backend].so_far() if backend in PLACES else ""
