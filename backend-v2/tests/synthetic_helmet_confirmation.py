"""ADR-005 confirmation experiment for generated, already-classified tracks."""

import json
from collections import deque
from dataclasses import dataclass
from enum import Enum
from uuid import NAMESPACE_URL, UUID, uuid5

OBSERVATIONS = 3
WINDOW_MS = 2000


class ObservationKind(Enum):
    COMPLIANT = 'compliant'
    VIOLATION = 'violation'
    UNKNOWN = 'unknown'


@dataclass(frozen=True)
class TrackBinding:
    organization_id: UUID
    site_id: UUID
    camera_id: UUID
    track_id: UUID
    source_epoch: int
    assignment_revision: int
    verification_generation: int
    policy_version: str


@dataclass(frozen=True)
class Observation:
    binding: TrackBinding
    frame_id: UUID
    monotonic_ms: int
    kind: ObservationKind


@dataclass(frozen=True)
class Confirmation:
    episode_id: UUID
    event_id: UUID


class HelmetConfirmation:
    """A single track and binding. The caller replaces it when the binding changes."""

    def __init__(self, binding: TrackBinding):
        self.binding = binding
        self.last_ms: int | None = None
        self.recent: deque[Observation] = deque(maxlen=OBSERVATIONS)
        self.active: Confirmation | None = None

    def observe(self, sample: Observation) -> Confirmation | None:
        if sample.binding != self.binding or sample.monotonic_ms < 0:
            return None
        if self.last_ms is not None:
            elapsed = sample.monotonic_ms - self.last_ms
            if elapsed <= 0:
                return None
            if elapsed > WINDOW_MS:
                self.recent.clear()
        self.last_ms = sample.monotonic_ms

        desired = ObservationKind.COMPLIANT if self.active else ObservationKind.VIOLATION
        if sample.kind is not desired:
            self.recent.clear()
            return None
        while self.recent and sample.monotonic_ms - self.recent[0].monotonic_ms > WINDOW_MS:
            self.recent.popleft()
        self.recent.append(sample)
        if len(self.recent) < OBSERVATIONS:
            return None

        first = self.recent[0]
        self.recent.clear()
        if self.active:
            self.active = None
            return None
        binding = self.binding
        identity = json.dumps([
            str(binding.organization_id), str(binding.site_id), str(binding.camera_id), str(binding.track_id),
            binding.source_epoch, binding.assignment_revision, binding.verification_generation,
            binding.policy_version, str(first.frame_id),
        ], separators=(',', ':'))
        episode_id = uuid5(NAMESPACE_URL, 'ppe:synthetic-helmet:' + identity)
        self.active = Confirmation(episode_id, uuid5(episode_id, 'incident.created'))
        return self.active
