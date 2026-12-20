"""Durable evidence snapshots for confirmed PPE violations.

An incident row alone cannot be reviewed later. When the rules worker confirms a
violation it writes the triggering JPEG plus a small JSON sidecar into a private
evidence directory. Files are named from a UTC timestamp and a random suffix, so
nothing from the camera (name, URL, credentials) leaks into a path, and writes
are atomic so a crash cannot leave a half-written image behind.

This is local pilot storage. Object storage, retention policy and signed URLs stay
with the production evidence pipeline.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

JPEG_MAGIC = b'\xff\xd8\xff'
MAX_JPEG_BYTES = 5 * 1024 * 1024


class EvidenceError(ValueError):
    """Raised when a snapshot cannot be accepted as evidence."""


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    image: Path
    sidecar: Path


def _write_atomic(path: Path, payload: bytes) -> None:
    temporary = path.with_name(f'.{path.name}.tmp')
    temporary.write_bytes(payload)
    os.replace(temporary, path)


class EvidenceStore:
    """Write and prune local evidence snapshots."""

    def __init__(self, directory: str | Path, *, max_bytes: int = MAX_JPEG_BYTES,
                 retention: int | None = 500):
        if max_bytes < 1024:
            raise ValueError('Evidence size limit is too small')
        if retention is not None and retention < 1:
            raise ValueError('Evidence retention must be positive')
        self.directory = Path(directory)
        self.max_bytes = max_bytes
        self.retention = retention

    def save(self, jpeg: bytes, violations: list[str] | tuple[str, ...],
             captured_at: datetime) -> EvidenceRecord:
        if not isinstance(jpeg, (bytes, bytearray)) or not jpeg.startswith(JPEG_MAGIC):
            raise EvidenceError('Evidence must be a JPEG image')
        if len(jpeg) > self.max_bytes:
            raise EvidenceError('Evidence image exceeds the size limit')
        if not violations or any(not isinstance(item, str) or not item for item in violations):
            raise EvidenceError('Evidence needs at least one violation type')
        if type(captured_at) is not datetime or captured_at.tzinfo is None:
            raise EvidenceError('Evidence timestamp must be timezone aware')

        self.directory.mkdir(parents=True, exist_ok=True)
        utc = captured_at.astimezone(timezone.utc)
        stem = f'{utc:%Y%m%dT%H%M%SZ}-{uuid4().hex[:12]}'
        image = self.directory / f'{stem}.jpg'
        sidecar = self.directory / f'{stem}.json'

        _write_atomic(image, bytes(jpeg))
        self._write_sidecar(sidecar, {
            'captured_at': utc.isoformat(),
            'violations': sorted(set(violations)),
            'incidents': [],
        })
        self._prune()
        return EvidenceRecord(image=image, sidecar=sidecar)

    def attach(self, record: EvidenceRecord, incidents: list[dict[str, str]]) -> None:
        """Record the incident identifiers created for a snapshot."""
        if not incidents:
            return
        data = json.loads(record.sidecar.read_text(encoding='utf-8'))
        data['incidents'] = incidents
        self._write_sidecar(record.sidecar, data)

    def _write_sidecar(self, path: Path, data: dict) -> None:
        _write_atomic(path, json.dumps(data, indent=2, sort_keys=True).encode('utf-8'))

    def _prune(self) -> None:
        if self.retention is None:
            return
        images = sorted(self.directory.glob('*.jpg'), key=lambda item: item.name, reverse=True)
        for stale in images[self.retention:]:
            stale.unlink(missing_ok=True)
            stale.with_suffix('.json').unlink(missing_ok=True)
