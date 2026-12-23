"""What's running in the places that `ai` can start a model."""

from collections.abc import Iterator
from typing import Any

from connect import ec2, local
from connect.catalog import places, served

PLACES = {"ec2": ec2, "local": local}  # the backends that this can start


def running(catalog: dict[str, Any], backend: str | None = None) -> Iterator[tuple[str, str]]:
    """Each model that's running, and where: those connected first."""
    look = [place for place in PLACES if backend in (None, place) and place in catalog["backends"]]
    for place in look:
        found = served(catalog["backends"][place]["base_url"])
        yield from ((n, place) for n in catalog["models"] if places(catalog, n).get(place) in found)
    if "ec2" in look and (name := ec2.running()) in catalog["models"]:
        yield name, "ec2"
