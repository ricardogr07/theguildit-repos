#!/usr/bin/env python3
"""Private token validation and conservative extraction for trusted admin uploads."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile


def validate_tokens(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate token identity")
            result[key] = value
        return result
    data = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(data, dict) or not data or len(data) > 100:
        raise ValueError("expected 1..100 tester SHA256 entries")
    for key, value in data.items():
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", key):
            raise ValueError("invalid tester identity")
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("expected lowercase SHA256 hex, never a raw token")
    return data


def extract(archive, destination):
    with tarfile.open(archive, "r:*") as source:
        members = source.getmembers()
        names = set()
        size = 0
        for member in members:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or "\\" in member.name:
                raise ValueError("unsafe archive path")
            if not (member.isdir() or member.isfile()) or member.name in names:
                raise ValueError("links, devices and duplicate paths are forbidden")
            names.add(member.name)
            size += member.size
            if size > 512 * 1024 * 1024 or len(names) > 20000:
                raise ValueError("source archive too large")
        for member in members:
            path = Path(destination).joinpath(*PurePosixPath(member.name).parts)
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
                path.chmod(0o755)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with source.extractfile(member) as content, path.open("xb") as output:
                    shutil.copyfileobj(content, output)
                path.chmod(0o755 if member.mode & 0o111 else 0o644)


def main():
    if sys.argv[1] == "extract":
        extract(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "tokens":
        data = validate_tokens(sys.stdin.buffer.read(65537))
        target = Path("/srv/guildit-demo/secrets/mcp_tokens.json")
        temporary = target.with_suffix(".new")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(data, output)
                output.write("\n")
                os.fchown(output.fileno(), 10001, 10001)
                os.fchmod(output.fileno(), 0o400)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    else:
        raise ValueError("unknown operation")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, tarfile.TarError):
        sys.exit("Invalid input or host file operation failed; no secrets printed")
