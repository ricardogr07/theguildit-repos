"""Bundle the pinned model into a portable, offline Hugging Face cache."""

import hashlib
import json
from pathlib import Path
import shutil

from huggingface_hub import snapshot_download

from mcp_vault_search.semantic import MODEL_NAME, MODEL_REVISION


FILES = [
    "README.md",
    "config.json",
    "config_sentence_transformers.json",
    "modules.json",
    "sentence_bert_config.json",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "1_Pooling/config.json",
    "model.safetensors",
]
WEIGHTS_SHA256 = "eaa086f0ffee582aeb45b36e34cdd1fe2d6de2bef61f8a559a1bbc9bd955917b"


def main() -> None:
    snapshot = Path(snapshot_download(
        repo_id=MODEL_NAME,
        revision=MODEL_REVISION,
        allow_patterns=FILES,
        cache_dir="/root/.cache/huggingface/hub",
    ))
    root = Path("/opt/huggingface")
    destination = root / "hub" / ("models--" + MODEL_NAME.replace("/", "--")) / "snapshots" / MODEL_REVISION
    hashes = {}
    for name in FILES:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(snapshot / name, target)
        with target.open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    if hashes["model.safetensors"] != WEIGHTS_SHA256:
        raise ValueError("The model weights do not match the pinned snapshot")
    manifest = {"model_name": MODEL_NAME, "revision": MODEL_REVISION, "files_sha256": hashes}
    (root / "model-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Bundled {MODEL_NAME} at {MODEL_REVISION}")


if __name__ == "__main__":
    main()
