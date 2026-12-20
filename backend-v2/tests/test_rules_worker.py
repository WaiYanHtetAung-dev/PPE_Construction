"""Unit tests for the PPE rules workload (no camera, model or network needed)."""

import json
from datetime import datetime, timezone

import pytest

from app.contracts.inference import Detection
from rules_worker.association import associate, missing_ppe
from rules_worker.evidence import EvidenceError, EvidenceStore
from rules_worker.state import ConfirmationPolicy, IncidentTracker
from rules_worker.worker import ConfidenceSetting, DetectionPipeline, _open_options


def test_worker_rtsp_transport_environment(monkeypatch):
    monkeypatch.delenv('PPE_RTSP_TRANSPORT', raising=False)
    assert _open_options(5)['rtsp_transport'] == 'tcp'
    monkeypatch.setenv('PPE_RTSP_TRANSPORT', 'udp')
    options = _open_options(5)
    assert options['rtsp_transport'] == 'udp'
    assert options['protocol_whitelist'] == 'tcp,udp,rtp'
    monkeypatch.setenv('PPE_RTSP_TRANSPORT', 'tls')
    with pytest.raises(ValueError, match='PPE_RTSP_TRANSPORT'):
        _open_options(5)


def det(class_key, score, box, original=None):
    return Detection(class_key=class_key, original_class=original or class_key, score=score,
                     bbox_xyxy=box)


PERSON = (100, 100, 200, 400)
HELMET = (130, 110, 170, 150)
VEST = (115, 220, 185, 320)


def test_association_marks_person_secure():
    people = associate([det('person', 0.9, PERSON), det('helmet', 0.8, HELMET),
                        det('vest', 0.7, VEST)])
    assert len(people) == 1
    assert people[0].secure
    assert missing_ppe(people) == set()


def test_association_reports_missing_vest():
    people = associate([det('person', 0.9, PERSON), det('helmet', 0.8, HELMET)])
    assert people[0].missing == ('vest',)
    assert missing_ppe(people) == {'vest'}


def test_helmet_far_outside_person_is_not_assigned():
    far_away = (400, 250, 440, 290)
    people = associate([det('person', 0.9, PERSON), det('helmet', 0.8, far_away)])
    assert people[0].helmet is None


def test_missing_ppe_unions_number_of_people():
    second = (300, 100, 420, 400)
    people = associate([det('person', 0.9, PERSON), det('person', 0.8, second)])
    assert missing_ppe(people) == {'helmet', 'vest'}


def test_ignores_items_without_people():
    assert associate([det('helmet', 0.9, HELMET)]) == []


def test_tracker_requires_consecutive_samples():
    tracker = IncidentTracker(ConfirmationPolicy(required_samples=3))
    assert tracker.observe({'helmet'}, 0.0) == []
    assert tracker.observe({'helmet'}, 1.0) == []
    assert tracker.observe({'helmet'}, 2.0) == ['missing_helmet']


def test_tracker_resets_streak_on_compliance():
    tracker = IncidentTracker(ConfirmationPolicy(required_samples=3))
    tracker.observe({'helmet'}, 0.0)
    tracker.observe({'helmet'}, 1.0)
    tracker.observe(set(), 2.0)
    assert tracker.observe({'helmet'}, 3.0) == []
    assert tracker.observe({'helmet'}, 4.0) == []
    assert tracker.observe({'helmet'}, 5.0) == ['missing_helmet']


def test_tracker_reminds_only_after_cooldown():
    tracker = IncidentTracker(ConfirmationPolicy(required_samples=1, cooldown_seconds=60))
    assert tracker.observe({'helmet'}, 0.0) == ['missing_helmet']
    assert tracker.observe({'helmet'}, 30.0) == []
    assert tracker.observe({'helmet'}, 61.0) == ['missing_helmet']


def test_tracker_clears_after_sustained_compliance():
    tracker = IncidentTracker(ConfirmationPolicy(required_samples=1, clear_seconds=5))
    tracker.observe({'helmet'}, 0.0)
    tracker.observe(set(), 10.0)
    assert tracker.active
    tracker.observe(set(), 16.0)
    assert not tracker.active


class FakeIngest:
    def __init__(self):
        self.events = []

    def submit(self, violation_type, detected_at):
        self.events.append(violation_type)
        return {'incident_id': 'x'}


def test_pipeline_submits_only_after_confirmation():
    script = [[det('person', 0.9, PERSON), det('vest', 0.7, VEST)]]
    pipeline = DetectionPipeline(
        lambda jpeg, request: script[0], FakeIngest(),
        IncidentTracker(ConfirmationPolicy(required_samples=3)),
        clock=lambda: 0.0, log=lambda *_: None,
    )
    ingest = pipeline.ingest
    for _ in range(2):
        assert pipeline.process(b'', 100, 100) == []
    assert ingest.events == []
    assert pipeline.process(b'', 100, 100) == ['missing_helmet']
    assert ingest.events == ['missing_helmet']


JPEG = b'\xff\xd8\xff\xe0' + b'0' * 512
CAPTURED = datetime(2026, 12, 9, 8, 15, 39, tzinfo=timezone.utc)


def test_evidence_store_writes_image_and_sidecar(tmp_path):
    store = EvidenceStore(tmp_path / 'evidence')
    record = store.save(JPEG, ['missing_helmet'], CAPTURED)
    assert record.image.read_bytes() == JPEG
    assert record.image.name.startswith('20261209T081539Z-')
    assert json.loads(record.sidecar.read_text(encoding='utf-8')) == {
        'captured_at': '2026-12-09T08:15:39+00:00',
        'violations': ['missing_helmet'],
        'incidents': [],
    }


def test_evidence_store_attaches_incident_ids(tmp_path):
    store = EvidenceStore(tmp_path)
    record = store.save(JPEG, ['missing_vest'], CAPTURED)
    store.attach(record, [{'violation_type': 'missing_vest', 'incident_id': 'inc-1'}])
    data = json.loads(record.sidecar.read_text(encoding='utf-8'))
    assert data['incidents'] == [{'violation_type': 'missing_vest', 'incident_id': 'inc-1'}]


def test_evidence_store_rejects_non_jpeg(tmp_path):
    with pytest.raises(EvidenceError):
        EvidenceStore(tmp_path).save(b'not-a-jpeg', ['missing_helmet'], CAPTURED)


def test_evidence_store_rejects_oversized_image(tmp_path):
    with pytest.raises(EvidenceError):
        EvidenceStore(tmp_path, max_bytes=1024).save(JPEG + b'0' * 2048,
                                                     ['missing_helmet'], CAPTURED)


def test_evidence_store_requires_timestamp_timezone(tmp_path):
    with pytest.raises(EvidenceError):
        EvidenceStore(tmp_path).save(JPEG, ['missing_helmet'], datetime(2026, 12, 9))


def test_evidence_store_prunes_old_snapshots(tmp_path):
    store = EvidenceStore(tmp_path, retention=2)
    for _ in range(3):
        store.save(JPEG, ['missing_helmet'], CAPTURED)
    assert len(list(tmp_path.glob('*.jpg'))) == 2
    assert len(list(tmp_path.glob('*.json'))) == 2


def test_pipeline_saves_evidence_with_incident_ids(tmp_path):
    store = EvidenceStore(tmp_path)
    pipeline = DetectionPipeline(
        lambda jpeg, request: [det('person', 0.9, PERSON), det('vest', 0.7, VEST)],
        FakeIngest(), IncidentTracker(ConfirmationPolicy(required_samples=1)),
        clock=lambda: 0.0, log=lambda *_: None, evidence=store,
    )
    assert pipeline.process(JPEG, 100, 100) == ['missing_helmet']
    images = list(tmp_path.glob('*.jpg'))
    assert len(images) == 1
    data = json.loads(images[0].with_suffix('.json').read_text(encoding='utf-8'))
    assert data['violations'] == ['missing_helmet']
    assert data['incidents'] == [{'violation_type': 'missing_helmet', 'incident_id': 'x'}]


def test_pipeline_submits_even_when_evidence_fails(tmp_path):
    store = EvidenceStore(tmp_path, max_bytes=1024)
    pipeline = DetectionPipeline(
        lambda jpeg, request: [det('person', 0.9, PERSON)],
        FakeIngest(), IncidentTracker(ConfirmationPolicy(required_samples=1)),
        clock=lambda: 0.0, log=lambda *_: None, evidence=store,
    )
    assert pipeline.process(JPEG + b'0' * 2048, 100, 100) == ['missing_helmet',
                                                              'missing_vest']
    assert pipeline.ingest.events == ['missing_helmet', 'missing_vest']
    assert list(tmp_path.glob('*.jpg')) == []


def test_pipeline_writes_no_evidence_when_compliant(tmp_path):
    compliant = [det('person', 0.9, PERSON), det('helmet', 0.9, HELMET),
                 det('vest', 0.9, VEST)]
    pipeline = DetectionPipeline(
        lambda jpeg, request: compliant,
        FakeIngest(), IncidentTracker(ConfirmationPolicy(required_samples=1)),
        clock=lambda: 0.0, log=lambda *_: None, evidence=EvidenceStore(tmp_path),
    )
    assert pipeline.process(JPEG, 100, 100) == []
    assert list(tmp_path.iterdir()) == []


def test_pipeline_skips_ppe_rules_when_the_model_only_sees_people():
    people = [det('person', 0.9, PERSON)]
    pipeline = DetectionPipeline(
        lambda jpeg, request: people, FakeIngest(),
        IncidentTracker(ConfirmationPolicy(required_samples=1)),
        clock=lambda: 0.0, log=lambda *_: None, ppe_classes=frozenset(),
    )
    assert pipeline.process(JPEG, 100, 100) == []
    assert pipeline.last_people == 1
    assert pipeline.last_missing == set()


def test_pipeline_checks_only_supported_ppe_categories():
    people = [det('person', 0.9, PERSON), det('helmet', 0.9, HELMET)]
    ingest = FakeIngest()
    pipeline = DetectionPipeline(
        lambda jpeg, request: people, ingest,
        IncidentTracker(ConfirmationPolicy(required_samples=1)),
        clock=lambda: 0.0, log=lambda *_: None, ppe_classes=frozenset({'helmet'}),
    )
    assert pipeline.process(JPEG, 100, 100) == []
    assert pipeline.last_missing == set()


def test_confidence_setting_reads_updates_and_keeps_fallback(tmp_path):
    path = tmp_path / 'detector-settings.json'
    setting = ConfidenceSetting(str(path), 0.35)
    assert setting.refresh() == 0.35  # missing file keeps the fallback

    path.write_text(json.dumps({'confidence': 0.2}), encoding='utf-8')
    assert setting.refresh() == 0.2

    path.write_text(json.dumps({'confidence': 9}), encoding='utf-8')
    assert setting.refresh() == 0.2  # out of range is ignored

    path.write_text('{not json', encoding='utf-8')
    assert setting.refresh() == 0.2
