"""Prepare operator-supplied YOLO detectors and register them for the dashboard.

This local tool copies (or converts) detector files from an operator source
directory into the platform model directory, normalises each one onto the
generic YOLO ONNX profile, and registers the usable ones as verified model
versions so Model Management can offer them.

It refuses to run against PostgreSQL: production eligibility must come from the
signed manifest verifier (``app/scripts/model_artifact_verifier.py``) instead.

Usage:
    python -m local_models.sync --source D:\\wyha\\Models [--target <dir>]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

try:
    from local_models.convert import GENERIC_PROFILE, convert
except ModuleNotFoundError:  # executed as a plain script from any directory
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from local_models.convert import GENERIC_PROFILE, convert

from sqlalchemy import select

from app.db.models import ModelVersion, ModelVerification, PlatformAuditLog, utcnow
from app.db.session import SessionLocal
from app.model_artifacts import valid_object_key, within_namespace
from inference_worker.yolo_generic import LABELS_KEY, LAYOUT_END2END, LAYOUT_KEY, LAYOUT_RAW
from inference_worker.yolo_generic import PROFILE_KEY, canonical_class, read_labels, read_metadata
from inference_worker.yolo_generic import validate_graph

DEFAULT_VERSION = 'local-1'
VERIFICATION_DAYS = 30
KEY_PATTERN = re.compile(r'[^a-z0-9]+')


def model_key(stem: str) -> str:
    key = KEY_PATTERN.sub('-', stem.strip().lower()).strip('-')
    return key[:100]


def normalise(source: Path, destination: Path) -> None:
    """Re-stamp an existing ONNX export with the generic runtime profile."""
    import onnx

    graph = onnx.load(str(source), load_external_data=False)
    metadata = read_metadata(graph)
    labels = read_labels(metadata)
    out_dims = [dim.dim_value if dim.HasField('dim_value') else None
                for dim in graph.graph.output[0].type.tensor_type.shape.dim]
    layout = LAYOUT_END2END if len(out_dims) == 3 and out_dims[2] == 6 else LAYOUT_RAW
    onnx.helper.set_model_props(graph, {
        PROFILE_KEY: GENERIC_PROFILE, LAYOUT_KEY: layout, LABELS_KEY: json.dumps(labels),
    })
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(graph.SerializeToString())


def prepare(source: Path, target: Path, imgsz: int) -> tuple[Path, list[str]]:
    """Return the platform-ready artifact path and every label it declares."""
    key = model_key(source.stem)
    if not key:
        raise ValueError('Unusable file name')
    destination = target / f'{key}.onnx'
    if source.suffix.lower() == '.onnx':
        normalise(source, destination)
    elif source.suffix.lower() == '.pt':
        convert(source, imgsz, 17, destination)
    else:
        raise ValueError('Unsupported model file type')
    labels = validate_graph(destination.read_bytes())[3]
    if not any(canonical_class(label) for label in labels):
        destination.unlink(missing_ok=True)
        raise ValueError('Model exposes no canonical PPE class')
    return destination, labels


def register(artifact: Path, namespace: str, labels: list[str], actor: str) -> str:
    artifact_ref = f'{namespace}/{artifact.name}'
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    class_map = {label: canonical for label in labels if (canonical := canonical_class(label))}
    with SessionLocal.begin() as db:
        if db.get_bind().dialect.name == 'postgresql':
            raise ValueError('Local model registration requires the local SQLite stack')
        record = db.scalar(select(ModelVersion).where(
            ModelVersion.model_key == model_key(artifact.stem), ModelVersion.version == DEFAULT_VERSION,
        ))
        if record is None:
            record = ModelVersion(
                model_key=model_key(artifact.stem), version=DEFAULT_VERSION,
                artifact_ref=artifact_ref, artifact_sha256=digest, class_map=class_map,
            )
            db.add(record)
            db.flush()
        record.artifact_ref = artifact_ref
        record.artifact_sha256 = digest
        record.class_map = class_map
        now = utcnow()
        db.add(ModelVerification(
            model_version_id=record.id, artifact_ref=artifact_ref, artifact_sha256=digest,
            manifest_sha256=uuid4().hex * 2, signer_key_sha256='0' * 64,
            verifier='local-model-sync', manifest_issued_at=now, verified_at=now,
            expires_at=now + timedelta(days=VERIFICATION_DAYS),
        ))
        db.add(PlatformAuditLog(actor=actor, action='model_version.local_sync',
                                target_id=record.id, details={'artifact_ref': artifact_ref}))
        return record.id


def candidates(source_dir: Path) -> list[Path]:
    """Prefer an ONNX export over the checkpoint it was produced from."""
    onnx_stems = {
        path.stem.lower() for path in source_dir.iterdir()
        if path.is_file() and path.suffix.lower() == '.onnx'
    }
    selected: list[Path] = []
    for path in sorted(source_dir.iterdir()):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix == '.onnx':
            selected.append(path)
        elif suffix == '.pt' and path.stem.lower() not in onnx_stems:
            selected.append(path)
    return selected


def main(argv=None) -> int:
    from app.config import get_settings

    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--target', type=Path,
                        default=Path(settings.detection_model_dir) if settings.detection_model_dir else None)
    parser.add_argument('--namespace', default=settings.model_artifact_namespace or 'local')
    parser.add_argument('--imgsz', type=int, default=640)
    parser.add_argument('--actor', default='local-model-sync')
    args = parser.parse_args(argv)
    if args.target is None:
        parser.exit(2, 'Provide --target or set DETECTION_MODEL_DIR.\n')
    if not within_namespace(f'{args.namespace}/x', args.namespace):
        parser.exit(2, 'Invalid artifact namespace.\n')
    if not args.source.is_dir():
        parser.exit(2, f'Source directory not found: {args.source}\n')

    target = args.target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    ready: list[str] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for source in candidates(args.source):
        key = model_key(source.stem)
        if key in seen:
            skipped.append(f'{source.name}: duplicate of an earlier file')
            continue
        seen.add(key)
        try:
            artifact, labels = prepare(source, target, args.imgsz)
        except Exception as error:
            skipped.append(f'{source.name}: {type(error).__name__}: {error}')
            continue
        if not valid_object_key(artifact.name):
            skipped.append(f'{source.name}: unusable artifact name')
            continue
        model_id = register(artifact, args.namespace, labels, args.actor)
        classes = sorted({value for value in
                          (canonical_class(label) for label in labels) if value})
        ready.append(f'{artifact.name}  classes={classes}  id={model_id}')
    print(f'registered {len(ready)} model(s) in {target}')
    for line in ready:
        print(f'  ok  {line}')
    for line in skipped:
        print(f'  --  {line}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
