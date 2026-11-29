"""Inspect runtime packages, permissions and optional bundled model files."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tomllib


CONTAINER_CHECK = r'''
import hashlib
from importlib.metadata import distributions
import json
import os
from pathlib import Path
import platform
import shutil
import tempfile

import sentence_transformers
import torch
from mcp_vault_search import semantic, server, vault

assert os.getuid() == 10001 and os.getgid() == 10001
cache = Path(os.environ["HF_HOME"])
manifest_path = cache / "model-manifest.json"
bundled_model = None
if manifest_path.is_file():
    bundled_model = json.loads(manifest_path.read_text())
    assert bundled_model["model_name"] == semantic.MODEL_NAME
    assert bundled_model["revision"] == semantic.MODEL_REVISION
    snapshot = cache / "hub" / ("models--" + semantic.MODEL_NAME.replace("/", "--")) / "snapshots" / semantic.MODEL_REVISION
    for name, expected in bundled_model["files_sha256"].items():
        with (snapshot / name).open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == expected, name
    assert bundled_model["files_sha256"]["model.safetensors"] == "eaa086f0ffee582aeb45b36e34cdd1fe2d6de2bef61f8a559a1bbc9bd955917b"
    assert not os.access(cache, os.W_OK)
    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["VAULT_SEMANTIC"] == "1"
    assert (cache / "APACHE-2.0.txt").is_file()
else:
    with tempfile.TemporaryFile(dir=cache) as handle:
        handle.write(b"cache permission check")
    assert not any(path.is_file() for path in cache.rglob("*")), "Unexpected cached model files"
assert not os.access("/app/.venv", os.W_OK), "The runtime user can modify installed code"
assert sorted(path.name for path in Path("/app").iterdir()) == [".venv"]
assert shutil.which("uv") is None, "Build tooling leaked into the runtime"
assert shutil.which("mcp-vault-search") == "/app/.venv/bin/mcp-vault-search"
assert os.environ["VAULT_PATH"] == "/vault"
assert torch.tensor([2.0], device="cpu").square().item() == 4.0
packages = {dist.metadata["Name"]: dist.version for dist in distributions()}
sources = {
    Path(module.__file__).name: hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
    for module in (semantic, server, vault)
}
print(json.dumps({
    "python": platform.python_version(),
    "uid": os.getuid(),
    "gid": os.getgid(),
    "cache": str(cache),
    "cache_writable_and_empty": bundled_model is None,
    "bundled_model": bundled_model,
    "torch_cuda_build": torch.version.cuda,
    "cpu_tensor_check": True,
    "packages": packages,
    "source_sha256": sources,
    "model_name": semantic.MODEL_NAME,
    "model_revision": semantic.MODEL_REVISION,
}))
'''


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="mcp-vault-search:parte-3")
    parser.add_argument("--cpu", action="store_true", help="Validate the CPU-only Docker profile")
    parser.add_argument("--bundled-model", action="store_true", help="Require the pinned model inside the image")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    image = json.loads(subprocess.check_output(["docker", "image", "inspect", args.image]))[0]
    assert (image["Os"], image["Architecture"]) == ("linux", "amd64")
    assert image["Config"]["Entrypoint"] == ["mcp-vault-search"]
    assert image["Config"]["User"] == "app"
    assert not image["Config"].get("ExposedPorts")
    completed = subprocess.run(
        ["docker", "run", "--rm", "-i", "--network", "none", "--entrypoint", "python", image["Id"], "-"],
        input=CONTAINER_CHECK,
        text=True,
        encoding="utf-8",
        capture_output=True,
    )
    if completed.returncode:
        raise RuntimeError(f"Container verification failed:\n{completed.stderr}")
    runtime = json.loads(completed.stdout)
    assert (runtime["bundled_model"] is not None) == args.bundled_model
    assert runtime["python"] == "3.11.14", runtime["python"]
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    locked = {(package["name"], package["version"]) for package in lock["package"]}
    for name, version in runtime["packages"].items():
        normalized = name.lower().replace("_", "-").replace(".", "-")
        if args.cpu and normalized == "torch":
            assert version == "2.14.1+cpu", version
            continue
        assert (normalized, version) in locked, (name, version)
    if args.cpu:
        assert runtime["torch_cuda_build"] is None
        assert not any(
            name.startswith(("cuda-", "nvidia-")) or name == "triton"
            for name in runtime["packages"]
        )
        runtime["cpu_requirements_sha256"] = hashlib.sha256(
            (root / "docker" / "requirements-cpu.txt").read_bytes()
        ).hexdigest()
    for name in ("mcp", "sentence-transformers", "transformers", "torch", "mcp-vault-search"):
        assert name in runtime["packages"], name
    for name, digest in runtime["source_sha256"].items():
        expected = hashlib.sha256((root / "src" / "mcp_vault_search" / name).read_bytes()).hexdigest()
        assert digest == expected, name
    runtime["image"] = {
        "tag": args.image,
        "id": image["Id"],
        "size_bytes": image["Size"],
        "os": image["Os"],
        "architecture": image["Architecture"],
    }
    runtime["lock_sha256"] = hashlib.sha256((root / "uv.lock").read_bytes()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(runtime, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Verified image {image['Id']}; report: {args.output}")


if __name__ == "__main__":
    main()
