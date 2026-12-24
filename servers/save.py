#!/usr/bin/env python3
"""Save a copy of a model, or of its server, in a folder or a bucket. `ai backup` runs this.

    servers/save.py model openai/gpt-oss-20b@<commit> /mnt/drive/ai/gpt-oss-20b
    servers/save.py server <image> <build> /mnt/drive/ai/servers/gpt-oss-20b

A model's files are streamed, so this needs no disk space of its own, and each is kept only if it
matches the publisher's checksum. Run it again to carry on after a failure. The last thing written is
SAVED.json, the list of files and checksums: without it, the copy isn't complete.

A server is a Docker image. Most share nearly all of their layers, so each layer is a file of its own,
layers/<checksum>.tar.zst, saved once. <name>.tar.zst is the little that's left. <name>.json says which
build it is and lists its `parts`, and is written last too. Those parts one after another are a file that
Docker can read: cat <each part, in that order> | docker load

A bucket is s3://<bucket>/<path> at Amazon, or https://<company's S3 address>/<bucket>/<path>.
Needs Python 3.9, boto3 for a bucket, and for a server either zstd or Python 3.14.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

PART = 64 * 1024 * 1024  # S3 allows 10,000 parts per file, so files up to 640 GB
SMALL = 1024 * 1024  # never frozen, so that licences and settings stay readable
ATTEMPTS = 8


class File(NamedTuple):
    path: str
    size: int
    algorithm: str  # sha256, or git (how Hugging Face identifies small files)
    checksum: str
    url: str = ""


def fetch(url, start=0):
    request = urllib.request.Request(url, headers={"User-Agent": "save-model"})
    if start:
        request.add_header("Range", f"bytes={start}-")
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


def start_digest(file):
    return hashlib.sha1(b"blob %d\0" % file.size) if file.algorithm == "git" else hashlib.sha256()


def parts(file):
    """The file's content in PART-sized pieces, resuming when a connection drops.

    Raises instead of giving the last piece if the whole doesn't match its checksum."""
    digest = start_digest(file)
    done, failures, piece = 0, 0, bytearray()
    while done < file.size:
        try:
            with fetch(file.url, start=done) as response:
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


# zstd, for a computer that doesn't have it but has this file's Python.
ZSTD = """
import os, shutil, sys
from compression import zstd
options = {zstd.CompressionParameter.nb_workers: os.cpu_count(), zstd.CompressionParameter.checksum_flag: 1}
with zstd.open(sys.stdout.buffer, "wb", options=options) as output:
    shutil.copyfileobj(sys.stdin.buffer, output, 1024 * 1024)
"""


def compressed(content):
    """Compress it, in PART-sized pieces. Raises at the end if anything went wrong, so it isn't kept."""
    command = ["zstd", "-T0", "-q", "-c"] if shutil.which("zstd") else [sys.executable, "-c", ZSTD]
    problems = []
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as small:

        def feed():
            try:
                with small.stdin:
                    for piece in content:
                        small.stdin.write(piece)
            except Exception as error:
                problems.append(error)

        feeding = threading.Thread(target=feed, daemon=True)
        feeding.start()
        while piece := small.stdout.read(PART):
            yield piece
        feeding.join()
    if problems:
        raise problems[0]
    if small.returncode:
        raise OSError("couldn't compress it")


def layer(tar, member):
    """One layer, as it is in Docker's file. Its name is its checksum."""
    yield member.tobuf(tarfile.GNU_FORMAT)
    digest, content = hashlib.sha256(), tar.extractfile(member)
    while chunk := content.read(1024 * 1024):
        digest.update(chunk)
        yield chunk
    if digest.hexdigest() != member.name.rpartition("/")[2]:
        raise ValueError(f"{member.name} isn't a whole layer (this needs Docker 25 or later)")
    yield bytes(-member.size % tarfile.BLOCKSIZE)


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

    def size(self, name):
        """Of a file that's there. It's a whole one: write() gives it its name last."""
        path = self.root / name
        return path.stat().st_size if path.is_file() else None

    def write(self, name, pieces, size=None):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        unfinished = path.with_name(path.name + ".unfinished")
        with unfinished.open("wb") as output:
            for piece in pieces:
                output.write(piece)
        unfinished.replace(path)


class Bucket:
    def __init__(self, target, frozen, profile):
        import boto3
        from botocore.config import Config

        address = urlsplit(target)
        elsewhere = f"{address.scheme}://{address.netloc}" if address.scheme != "s3" else None
        # Only Amazon is sure to have these: a checksum of each part, made here, and the frozen kind.
        self.checks = {} if elsewhere else {"ChecksumAlgorithm": "SHA256"}
        config = Config(request_checksum_calculation="when_required") if elsewhere else None
        self.s3 = boto3.Session(profile_name=profile).client("s3", endpoint_url=elsewhere, config=config)
        path = address.path if elsewhere else address.netloc + address.path
        self.bucket, _, self.prefix = path.strip("/").partition("/")
        self.frozen = frozen

    def has(self, file):
        """Is it there? Only by size: `ai backup` never saves over another version."""
        return self.size(file.path) == file.size

    def size(self, name):
        key = f"{self.prefix}/{name}"
        found = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=key, MaxKeys=1).get("Contents", [])
        return next((item["Size"] for item in found if item["Key"] == key), None)

    def write(self, name, pieces, size=None):
        where = {"Bucket": self.bucket, "Key": f"{self.prefix}/{name}"}
        frozen = self.frozen and (size is None or size > SMALL)
        kind = {**self.checks, **({"StorageClass": "DEEP_ARCHIVE"} if frozen else {})}
        # Nothing appears in the bucket until the upload is completed, which is after the whole file's
        # checksum has been checked.
        upload = {**where, "UploadId": self.s3.create_multipart_upload(**where, **kind)["UploadId"]}
        try:
            sent = []
            for number, piece in enumerate(pieces, start=1):
                answer = self.s3.upload_part(**upload, PartNumber=number, Body=piece, **self.checks)
                kept = {k: answer[k] for k in ("ETag", "ChecksumSHA256") if k in answer}
                sent.append({"PartNumber": number, **kept})
            self.s3.complete_multipart_upload(**upload, MultipartUpload={"Parts": sent})
        except BaseException:
            self.s3.abort_multipart_upload(**upload)
            raise


def open_place(target, frozen=False, profile=None):
    return Bucket(target, frozen, profile) if "://" in target else Folder(target)


def write_listing(place, name, listing):
    body = json.dumps(listing, indent=1).encode()
    place.write(name, [body], len(body))


def save_model(source, place, at_once=8):
    files = list(model_files(source))
    total = sum(file.size for file in files)
    print(f"{source}: {len(files)} files, {total / 1e9:.1f} GB", flush=True)
    started, copied = time.time(), 0

    def copy(file):
        if place.has(file):
            return file, 0
        place.write(file.path, parts(file), file.size)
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

    listed = [
        {"path": f.path, "bytes": f.size, "algorithm": f.algorithm, "checksum": f.checksum} for f in files
    ]
    write_listing(place, "SAVED.json", {"source": source, "bytes": total, "files": listed})
    print(f"saved the model {source}", flush=True)


def save_server(image, build, place, name):
    print(f"saving the server {image}", flush=True)
    sizes, rest = {}, io.BytesIO()

    def save(path, content):
        def counted():
            for piece in compressed(content):
                sizes[path] += len(piece)
                yield piece

        sizes[path] = 0
        place.write(path, counted())

    with subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE) as made:
        with (
            tarfile.open(fileobj=made.stdout, mode="r|") as tar,
            tarfile.open(fileobj=rest, mode="w", format=tarfile.GNU_FORMAT) as others,
        ):
            for member in tar:
                if member.size <= SMALL:
                    others.addfile(member, tar.extractfile(member) if member.isfile() else None)
                    continue
                path = f"layers/{member.name.rpartition('/')[2]}.tar.zst"
                if size := place.size(path):
                    sizes[path] = size
                    print("a layer is there already", flush=True)
                else:
                    save(path, layer(tar, member))
                    print(f"saved a layer: {sizes[path] / 1e9:.1f} GB", flush=True)
        while made.stdout.read(PART):  # Docker's file has an empty end
            pass
    if made.returncode:
        raise OSError(f"couldn't save the image {image}")
    save(f"{name}.tar.zst", [rest.getvalue()])  # last, because it has the end of the file
    total = sum(sizes.values())
    write_listing(place, f"{name}.json", {"build": build, "image": image, "bytes": total, "parts": [*sizes]})
    print(f"saved the server {image}: {total / 1e9:.1f} GB", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    what = parser.add_subparsers(dest="what", required=True)
    model, server = what.add_parser("model"), what.add_parser("server")
    model.add_argument("source")
    server.add_argument("image")
    server.add_argument("build")
    for command in (model, server):
        command.add_argument("target")
        command.add_argument("--frozen", action="store_true", help="only at Amazon: Glacier Deep Archive")
        command.add_argument("--profile", help="whose keys to use, from ~/.aws/credentials")
    given = parser.parse_args()
    if given.what == "model":
        save_model(given.source, open_place(given.target, given.frozen, given.profile))
    else:
        parent, _, name = given.target.rpartition("/")
        save_server(given.image, given.build, open_place(parent, given.frozen, given.profile), name)
