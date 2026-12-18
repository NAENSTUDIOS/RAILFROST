"""Train and package the synthetic GBDT delay model artifact for SageMaker Serverless Inference."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.ml.gbdt import train_and_evaluate_delay_artifact  # noqa: E402


def _add_clean_dir(tar: tarfile.TarFile, arcname: str) -> None:
    info = tarfile.TarInfo(name=arcname)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    info.mtime = 0
    tar.addfile(info)


def _add_clean_file(tar: tarfile.TarFile, arcname: str, raw_bytes: bytes) -> None:
    info = tarfile.TarInfo(name=arcname)
    info.type = tarfile.REGTYPE
    info.mode = 0o644
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    info.mtime = 0
    info.size = len(raw_bytes)
    tar.addfile(info, io.BytesIO(raw_bytes))


def _write_reproducible_tar_gz(tar_path: Path, files: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            _add_clean_dir(tar, "code")
            for arcname, payload in files:
                _add_clean_file(tar, arcname, payload)
    tar_bytes = buf.getvalue()
    tar_path.parent.mkdir(parents=True, exist_ok=True)
    tar_path.write_bytes(tar_bytes)
    return tar_bytes


def build_sagemaker_bundle(output_dir: Path | None = None) -> tuple[Path, dict]:
    target_dir = output_dir or (REPO_ROOT / ".aws-sam" / "ml-artifacts")
    target_dir.mkdir(parents=True, exist_ok=True)
    artifact = train_and_evaluate_delay_artifact(seed=20261217)

    artifact_json_text = json.dumps(artifact, ensure_ascii=False, indent=2) + "\n"
    artifact_json_bytes = artifact_json_text.encode("utf-8")

    json_path = BACKEND_SRC / "railfrost" / "ml" / "sagemaker_artifact" / "model_artifact.json"
    with open(json_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(artifact_json_text)

    inference_py = BACKEND_SRC / "railfrost" / "ml" / "sagemaker_artifact" / "code" / "inference.py"
    inference_bytes = inference_py.read_bytes().replace(b"\r\n", b"\n")

    versioned_tar_path = target_dir / str(artifact["model_version"]) / "model.tar.gz"
    latest_tar_path = target_dir / "model.tar.gz"

    files = [
        ("model_artifact.json", artifact_json_bytes),
        ("code/inference.py", inference_bytes),
    ]
    tar_bytes = _write_reproducible_tar_gz(versioned_tar_path, files)
    latest_tar_path.write_bytes(tar_bytes)

    return versioned_tar_path, artifact


if __name__ == "__main__":
    bundle_path, summary = build_sagemaker_bundle()
    sha256_hex = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    print(f"[OK] Built SageMaker versioned artifact: {bundle_path}")
    print(f"[OK] Updated convenience tarball: {bundle_path.parent.parent / 'model.tar.gz'}")
    print(f"[OK] Artifact SHA-256: {sha256_hex} ({bundle_path.stat().st_size} bytes)")
    print(f"[OK] Model version: {summary['model_version']}")
    print(f"[OK] Holdout metrics (synthetic only): {json.dumps(summary['holdout_metrics'])}")
