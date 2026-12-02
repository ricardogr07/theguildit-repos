"""Derive the Linux amd64/Python 3.11 CPU image requirements from uv.lock."""

from __future__ import annotations

import hashlib
from pathlib import Path
import subprocess
import tomllib


TORCH_WHEEL = (
    "https://download-r2.pytorch.org/whl/cpu/"
    "torch-2.14.1%2Bcpu-cp311-cp311-manylinux_2_28_x86_64.whl"
)
TORCH_SHA256 = "5e38154c8896d426a5df58bf2276b603e82184dfae4f54d77dbb212f36e34f37"


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    # Use the Git text representation regardless of checkout line endings.
    lock_bytes = (root / "uv.lock").read_text(encoding="utf-8").encode("utf-8")
    lock = tomllib.loads(lock_bytes.decode("utf-8"))
    torch_versions = {p["version"] for p in lock["package"] if p["name"] == "torch"}
    if torch_versions != {"2.14.1"}:
        raise ValueError("Review the CPU wheel when the locked torch version changes")
    excluded = sorted({
        p["name"] for p in lock["package"]
        if p["name"] in {"torch", "triton"} or p["name"].startswith(("cuda-", "nvidia-"))
    })
    command = [
        "uv", "export", "--locked", "--extra", "semantic", "--no-dev",
        "--extra", "storage", "--extra", "wikipedia",
        "--no-emit-project", "--no-annotate", "--no-header",
    ]
    for package in excluded:
        command.extend(["--no-emit-package", package])
    exported = subprocess.check_output(command, cwd=root).decode("utf-8").replace("\r\n", "\n")
    header = (
        "# Linux amd64 / CPython 3.11. Regenerate with scripts/export_cpu_requirements.py.\n"
        f"# Source uv.lock SHA-256: {hashlib.sha256(lock_bytes).hexdigest()}\n"
        "# CUDA distributions omitted; the remaining pins and hashes come from uv.lock.\n"
    )
    output = root / "docker" / "requirements-cpu.txt"
    output.parent.mkdir(exist_ok=True)
    output.write_text(
        header + exported.rstrip() + "\n"
        + f"torch @ {TORCH_WHEEL} --hash=sha256:{TORCH_SHA256}\n",
        encoding="utf-8", newline="\n",
    )
    print(output)


if __name__ == "__main__":
    main()
