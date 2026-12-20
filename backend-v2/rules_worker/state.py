"""Temporal confirmation for PPE violations.

A single frame is not evidence: a momentary miss (occlusion, motion blur, a
person turning around) must not create an incident. A violation is confirmed
only after it persists for ``required_samples`` consecutive observations, then
reminded at most once per ``cooldown_seconds`` while it continues. The active
incident clears after ``clear_seconds`` of continuous compliance.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ConfirmationPolicy:
    required_samples: int = 3
    cooldown_seconds: float = 120.0
    clear_seconds: float = 5.0

    def __post_init__(self):
        if self.required_samples < 1:
            raise ValueError('required_samples must be positive')
        if self.cooldown_seconds <= 0 or self.clear_seconds < 0:
            raise ValueError('Invalid confirmation timing')


@dataclass
class IncidentTracker:
    policy: ConfirmationPolicy = field(default_factory=ConfirmationPolicy)
    streak: int = 0
    active: bool = False
    last_emit: float | None = None
    secure_since: float | None = None
    current: set[str] = field(default_factory=set)

    def observe(self, missing: set[str], now: float) -> list[str]:
        """Feed one observation. Return violation types to report, if any."""
        if missing:
            self.secure_since = None
            self.current = set(missing)
            if not self.active:
                self.streak += 1
                if self.streak < self.policy.required_samples:
                    return []
                self.active = True
                self.last_emit = now
                return self._violations()
            if self.last_emit is None or now - self.last_emit >= self.policy.cooldown_seconds:
                self.last_emit = now
                return self._violations()
            return []

        self.streak = 0
        self.current = set()
        if not self.active:
            self.secure_since = None
            return []
        if self.secure_since is None:
            self.secure_since = now
        elif now - self.secure_since >= self.policy.clear_seconds:
            self.active = False
            self.secure_since = None
        return []

    def _violations(self) -> list[str]:
        return sorted(f'missing_{category}' for category in self.current)
