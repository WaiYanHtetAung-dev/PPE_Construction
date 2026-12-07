from dataclasses import replace
from uuid import UUID

import pytest

from tests.synthetic_helmet_confirmation import HelmetConfirmation, Observation, ObservationKind, TrackBinding

BINDING = TrackBinding(UUID(int=1), UUID(int=2), UUID(int=3), UUID(int=4), 1, 2, 3, 'synthetic-v1')
VIOLATION, COMPLIANT, UNKNOWN = ObservationKind.VIOLATION, ObservationKind.COMPLIANT, ObservationKind.UNKNOWN


def observe(rule, milliseconds, kind=VIOLATION, binding=BINDING):
    return rule.observe(Observation(binding, UUID(int=100 + milliseconds), milliseconds, kind))


def test_confirm_once_replay_with_same_identity_then_reopen_after_compliance():
    rule = HelmetConfirmation(BINDING)
    assert observe(rule, 0) is None
    assert observe(rule, 1000) is None
    confirmed = observe(rule, 2000)
    assert confirmed is not None and confirmed.event_id != confirmed.episode_id
    assert observe(rule, 2100) is None
    assert observe(rule, 2400, UNKNOWN) is None
    assert observe(rule, 4000) is None
    for time in (4100, 4300, 4500):
        assert observe(rule, time, COMPLIANT) is None
    assert observe(rule, 5000) is None
    assert observe(rule, 5100) is None
    reopened = observe(rule, 5200)
    assert reopened is not None and reopened.event_id != confirmed.event_id

    replay = HelmetConfirmation(BINDING)
    for time in (0, 1000):
        assert observe(replay, time) is None
    assert observe(replay, 2000) == confirmed


def test_unknown_duplicates_and_long_gaps_do_not_confirm_an_episode():
    rule = HelmetConfirmation(BINDING)
    for time, label in ((0, VIOLATION), (100, VIOLATION), (150, UNKNOWN), (200, VIOLATION),
                        (200, VIOLATION), (180, VIOLATION), (2400, VIOLATION),
                        (4500, VIOLATION), (4600, VIOLATION)):
        assert observe(rule, time, label) is None
    assert observe(rule, 4700) is not None


@pytest.mark.parametrize('selector', [
    {'source_epoch': 2}, {'assignment_revision': 3}, {'verification_generation': 4},
    {'camera_id': UUID(int=5)}, {'organization_id': UUID(int=6)}, {'site_id': UUID(int=7)},
    {'track_id': UUID(int=8)}, {'policy_version': 'synthetic-v2'},
])
def test_binding_changes_cannot_reuse_an_old_confirmation_window(selector):
    changed = replace(BINDING, **selector)
    original = HelmetConfirmation(BINDING)
    assert observe(original, 0) is None
    assert observe(original, 100) is None
    assert observe(original, 200, binding=changed) is None
    assert observe(original, 300) is not None

    replacement = HelmetConfirmation(changed)
    assert observe(replacement, 100) is None
    assert observe(replacement, 200, binding=changed) is None
    assert observe(replacement, 300, binding=changed) is None
    assert observe(replacement, 400, binding=changed) is not None
