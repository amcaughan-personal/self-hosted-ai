#!/usr/bin/env python3
"""Copy one exact version of a model, or of a container image, to S3 or to a folder.

    servers/save_model.py openai/gpt-oss-20b@<commit> /mnt/drive/gpt-oss-20b
    servers/save_model.py docker:vllm/vllm-openai:v0.35.0@sha256:<digest> s3://bucket/vllm --frozen

Files are streamed, so this needs no disk space of its own, and each is kept only if it matches the
publisher's checksum. Run it again to carry on after a failure. The last thing written is
SAVED.json, the list of files and checksums: without it, the copy isn't complete.

A saved image is loaded with: tar -C <folder> -c . | docker load

Needs only Python 3.9, plus boto3 for S3.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

PART = 64 * 1024 * 1024  # S3 allows 10,000 parts per file, so files up to 640 GB
SMALL = 1024 * 1024  # never frozen, so that licences and settings stay readable
ATTEMPTS = 8


class File(NamedTuple):
    path: str
    size: int
    algorithm: str  # sha256, or git (how Hugging Face identifies small files)
    checksum: str
    url: str = ""
    image: str = ""  # the Docker Hub image to sign in for
    content: bytes | None = None  # for files made here rather than downloaded


def fetch(url, image="", accept="*/*", start=0):
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "save-model"})
    if start:
        request.add_header("Range", f"bytes={start}-")
    if image:
        # Tokens last 5 minutes, so each request gets its own. Not passed on to the download host.
        scope = f"service=registry.docker.io&scope=repository:{image}:pull"
        with urllib.request.urlopen(f"https://auth.docker.io/token?{scope}", timeout=60) as response:
            token = json.load(response)["token"]
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    response = urllib.request.urlopen(request, timeout=60)
    if start and response.status != 206:
        raise OSError("the server can't resume a download")
    return response


def model_files(source):
    model, _, commit = source.partition("@")
    if len(commit) != 40:
        sys.exit(f"{source}: give the exact version, as model@<40-character commit>")
    with fetch(f"https://huggingface.co/api/models/{model}/revision/{commit}?blobs=true") as response:
        listing = json.load(response)["siblings"]
    # Where the model itself is: at the top, or for a Diffusers model (pictures, video) in the
    # folders that its index names. Large files anywhere else are the same model again, in another
    # program's format, or extras.
    folders = {""}
    if any(item["rfilename"] == "model_index.json" for item in listing):
        with fetch(f"https://huggingface.co/{model}/resolve/{commit}/model_index.json") as response:
            index = json.load(response)
        folders = {name for name, part in index.items() if isinstance(part, list) and part[0]}
    for item in listing:
        path, size = item["rfilename"], item["size"]
        if size > 1e9 and path.rpartition("/")[0] not in folders:
            print(f"skipping {path}: not part of the model itself", flush=True)
            continue
        large = item.get("lfs")
        yield File(
            path,
            size,
            "sha256" if large else "git",
            large["sha256"] if large else item["blobId"],
            f"https://huggingface.co/{model}/resolve/{commit}/{urllib.request.quote(path)}",
        )


def image_files(source):
    """An x86 image, laid out as `docker load` expects."""
    name, _, digest = source.partition("@")
    image, _, tag = name.partition(":")
    if not digest.startswith("sha256:") or not tag:
        sys.exit(f"{source}: give the exact version, as docker:image:tag@sha256:<digest>")
    registry = f"https://registry-1.docker.io/v2/{image}"
    kinds = "application/vnd.oci.image.{}.v1+json, application/vnd.docker.distribution.manifest.{}v2+json"
    accept = kinds.format("index", "list.") + ", " + kinds.format("manifest", "")

    def manifest(wanted):
        with fetch(f"{registry}/manifests/{wanted}", image, accept) as response:
            body = response.read()
        if f"sha256:{hashlib.sha256(body).hexdigest()}" != wanted:
            sys.exit(f"{source}: the registry's answer doesn't match its checksum")
        return json.loads(body)

    found = manifest(digest)
    if "manifests" in found:
        x86 = [m for m in found["manifests"] if m.get("platform", {}).get("architecture") == "amd64"]
        found = manifest(x86[0]["digest"])

    def blob(entry):
        checksum = entry["digest"].split(":")[1]
        url = f"{registry}/blobs/{entry['digest']}"
        return File(f"blobs/sha256/{checksum}", entry["size"], "sha256", checksum, url, image)

    config, layers = blob(found["config"]), [blob(layer) for layer in found["layers"]]
    contents = [{"Config": config.path, "RepoTags": [name], "Layers": [layer.path for layer in layers]}]
    body = json.dumps(contents).encode()
    # The same layer can appear twice.
    yield from {file.path: file for file in [config, *layers]}.values()
    yield File("manifest.json", len(body), "sha256", hashlib.sha256(body).hexdigest(), content=body)


def start_digest(file):
    return hashlib.sha1(b"blob %d\0" % file.size) if file.algorithm == "git" else hashlib.sha256()


def parts(file):
    """The file's content in PART-sized pieces, resuming when a connection drops.

    Raises instead of giving the last piece if the whole doesn't match its checksum."""
    digest = start_digest(file)
    done, failures, piece = 0, 0, bytearray(file.content or b"")
    digest.update(piece)
    done += len(piece)
    while done < file.size:
        try:
            with fetch(file.url, file.image, start=done) as response:
                while chunk := response.read(1024 * 1024):
                    digest.update(chunk)
                    done += len(chunk)
                    piece += chunk
                    failures = 0
                    if len(piece) >= PART and done < file.size:
                        yield bytes(piece)
                        piece.clear()
            if done < file.size:
                raise OSError("the connection closed early")
        except OSError as error:
            failures += 1
            if failures == ATTEMPTS:
                raise
            print(f"{file.path}: {error}; carrying on from {done / 1e9:.1f} GB", flush=True)
            time.sleep(2**failures)
    if done != file.size or digest.hexdigest() != file.checksum:
        raise ValueError(f"{file.path} doesn't match the publisher's checksum, so it wasn't kept")
    yield bytes(piece)


class Folder:
    def __init__(self, target):
        self.root = Path(target)

    def has(self, file):
        """Is it there, and this version of it? Another version can have the same size."""
        path = self.root / file.path
        if not path.is_file() or path.stat().st_size != file.size:
            return False
        digest = start_digest(file)
        with path.open("rb") as content:
            while chunk := content.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest() == file.checksum

    def write(self, file):
        path = self.root / file.path
        path.parent.mkdir(parents=True, exist_ok=True)
        unfinished = path.with_name(path.name + ".unfinished")
        with unfinished.open("wb") as output:
            for piece in parts(file):
                output.write(piece)
        unfinished.replace(path)


class Bucket:
    def __init__(self, target, frozen):
        import boto3

        self.s3 = boto3.client("s3")
        self.bucket, _, self.prefix = target[len("s3://") :].strip("/").partition("/")
        self.frozen = frozen

    def has(self, file):
        """Is it there? Only by size: models.sh never saves over another version."""
        prefix = f"{self.prefix}/{file.path}"
        found = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=prefix, MaxKeys=1).get("Contents", [])
        return any(item["Key"] == prefix and item["Size"] == file.size for item in found)

    def write(self, file):
        where = {"Bucket": self.bucket, "Key": f"{self.prefix}/{file.path}"}
        frozen = self.frozen and file.size > SMALL
        # S3 checks each part against a checksum made here. Nothing appears in the bucket until the
        # upload is completed, which is after the whole file's checksum has been checked.
        kind = {"StorageClass": "DEEP_ARCHIVE" if frozen else "STANDARD", "ChecksumAlgorithm": "SHA256"}
        upload = {**where, "UploadId": self.s3.create_multipart_upload(**where, **kind)["UploadId"]}
        try:
            sent = []
            for number, piece in enumerate(parts(file), start=1):
                answer = self.s3.upload_part(
                    **upload, PartNumber=number, Body=piece, ChecksumAlgorithm="SHA256"
                )
                sent.append({"PartNumber": number, **{k: answer[k] for k in ("ETag", "ChecksumSHA256")}})
            self.s3.complete_multipart_upload(**upload, MultipartUpload={"Parts": sent})
        except BaseException:
            self.s3.abort_multipart_upload(**upload)
            raise


def save(source, target, frozen=False, at_once=8):
    is_image = source.startswith("docker:")
    files = list(image_files(source[len("docker:") :]) if is_image else model_files(source))
    place = Bucket(target, frozen) if target.startswith("s3://") else Folder(target)
    total = sum(file.size for file in files)
    print(f"{source}: {len(files)} files, {total / 1e9:.1f} GB", flush=True)
    started, copied = time.time(), 0

    def copy(file):
        if place.has(file):
            return file, 0
        place.write(file)
        return file, file.size

    with ThreadPoolExecutor(at_once) as pool:
        jobs = [pool.submit(copy, file) for file in files]
        try:
            for number, job in enumerate(jobs, start=1):
                file, size = job.result()
                copied += size
                speed = copied / 1e6 / (time.time() - started)
                print(f"[{number}/{len(files)}] {file.path} ({speed:.0f} MB/s)", flush=True)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise

    listing = {
        "source": source,
        "bytes": total,
        "files": [
            {"path": f.path, "bytes": f.size, "algorithm": f.algorithm, "checksum": f.checksum} for f in files
        ],
    }
    body = json.dumps(listing, indent=1).encode()
    place.write(File("SAVED.json", len(body), "sha256", hashlib.sha256(body).hexdigest(), content=body))
    print(f"saved {source} to {target}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source")
    parser.add_argument("target")
    parser.add_argument("--frozen", action="store_true", help="S3 only: Glacier Deep Archive")
    arguments = parser.parse_args()
    save(arguments.source, arguments.target, arguments.frozen)
