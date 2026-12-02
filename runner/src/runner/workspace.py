"""The task's workspace: one folder the model can list, read and write, and nothing else.

A workspace is an S3 prefix (`s3://bucket/some/prefix`) or, for runs on your own machine, a
local folder. The model only ever sees paths inside it (`hi.txt`, `notes/a.md`).

What the model sends is data, never code: a path and some text, passed to S3's API or Python's
file functions as values. Nothing is built into a command or a shell line, so there's nothing
to inject into. The tools also refuse:
- paths that leave the workspace (absolute paths, `..`, local symlinks pointing outside);
- reads and writes over MAX_BYTES, so one call can't flood the model's context or the bucket.

Beyond that, the AWS credentials the task runs with set the outer limit (on the cluster: a role
that may only read and write its own prefix).
"""

from pathlib import Path, PurePosixPath
from typing import Any

import boto3
from strands import tool

MAX_BYTES = 1_000_000


class Workspace:
    def __init__(self, location: str, s3_client: Any = None):
        self.location = location
        if location.startswith("s3://"):
            self.bucket, _, prefix = location.removeprefix("s3://").partition("/")
            self.prefix = prefix.strip("/")
            self.s3 = s3_client or boto3.client("s3")
        else:
            self.root = Path(location).resolve()
            self.root.mkdir(parents=True, exist_ok=True)
            self.s3 = None

    def read(self, path: str) -> str:
        path = _inside(path)
        if self.s3:
            body = self.s3.get_object(Bucket=self.bucket, Key=self._key(path))["Body"].read(MAX_BYTES + 1)
        else:
            with self._local(path).open("rb") as f:
                body = f.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError(f"{path} is larger than {MAX_BYTES} bytes")
        return body.decode()

    def write(self, path: str, text: str) -> None:
        path, body = _inside(path), text.encode()
        if len(body) > MAX_BYTES:
            raise ValueError(f"refusing to write more than {MAX_BYTES} bytes")
        if self.s3:
            self.s3.put_object(Bucket=self.bucket, Key=self._key(path), Body=body)
        else:
            target = self._local(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)

    def list(self) -> list[str]:
        if self.s3:
            start = f"{self.prefix}/" if self.prefix else ""
            pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=start)
            return sorted(
                obj["Key"].removeprefix(start) for page in pages for obj in page.get("Contents", [])
            )
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.is_file())

    def _local(self, path: str) -> Path:
        target = (self.root / path).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError(f"{path!r} is not a path inside the workspace")
        return target

    def _key(self, path: str) -> str:
        return f"{self.prefix}/{path}" if self.prefix else path

    def tools(self) -> dict[str, Any]:
        """The workspace's tools, by the names a task lists them under."""

        @tool
        def list_files() -> list[str]:
            """List every file in the workspace, as paths relative to it."""
            return self.list()

        @tool
        def read_file(path: str) -> str:
            """Read a text file from the workspace.

            Args:
                path: the file's path inside the workspace, e.g. "notes/a.md"
            """
            return self.read(path)

        @tool
        def write_file(path: str, text: str) -> str:
            """Create or replace a text file in the workspace.

            Args:
                path: the file's path inside the workspace, e.g. "notes/a.md"
                text: the whole content of the file
            """
            self.write(path, text)
            return f"wrote {path} ({len(text)} characters)"

        return {t.tool_name: t for t in (list_files, read_file, write_file)}


def _inside(path: str) -> str:
    """A workspace path, refusing absolute paths and any that climb out with '..'."""
    parts = PurePosixPath(path).parts
    if not parts or path.startswith("/") or ".." in parts or "\\" in path or "\0" in path:
        raise ValueError(f"{path!r} is not a path inside the workspace")
    return str(PurePosixPath(*parts))
