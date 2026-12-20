"""Tests for the generic Ultralytics YOLO ONNX adapter."""

import json
from io import BytesIO
from uuid import uuid4

import numpy as np
import onnx
import pytest
from onnx import TensorProto, helper, numpy_helper
from PIL import Image

from app.contracts.inference import FrameRef, InferenceOptions, InferenceRequest
from inference_worker import yolo_generic


def frame(width=640, height=640):
    with BytesIO() as buffer:
        Image.new('RGB', (width, height), (90, 90, 90)).save(buffer, 'JPEG')
        return buffer.getvalue()


def request(width=640, height=640, threshold=0.35):
    ref = FrameRef(object_key='rules/live', width=width, height=height, content_type='image/jpeg')
    return InferenceRequest(request_id=uuid4(), frame_id=str(uuid4()), model_key='local',
                            model_version='local-1', frame=ref,
                            options=InferenceOptions(confidence_threshold=threshold))


def build_model(output, labels, layout, size=640, metadata=None, drop=()):
    array = numpy_helper.from_array(np.ascontiguousarray(output, dtype=np.float32), name='detections')
    graph = helper.make_graph(
        [helper.make_node('Identity', ['detections'], ['detections_out'])],
        'synthetic',
        [helper.make_tensor_value_info('images', TensorProto.FLOAT, [1, 3, size, size])],
        [helper.make_tensor_value_info('detections_out', TensorProto.FLOAT,
                                       list(np.shape(output)))],
        [array],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid('', 17)])
    props = {
        yolo_generic.PROFILE_KEY: yolo_generic.PROFILE,
        yolo_generic.LAYOUT_KEY: layout,
        yolo_generic.LABELS_KEY: json.dumps(labels),
    }
    props.update(metadata or {})
    for key in drop:
        props.pop(key, None)
    onnx.helper.set_model_props(model, props)
    onnx.checker.check_model(model)
    return model.SerializeToString()


def raw_output(labels, detections, anchors=8400):
    output = np.zeros((1, 4 + len(labels), anchors), dtype=np.float32)
    for index, (box, label, score) in enumerate(detections):
        cx, cy, width, height = box
        output[0, :4, index] = (cx, cy, width, height)
        output[0, 4 + label, index] = score
    return output


def test_canonical_class_maps_ppe_labels():
    assert yolo_generic.canonical_class('person') == 'person'
    assert yolo_generic.canonical_class('Person') == 'person'
    assert yolo_generic.canonical_class('hardhat') == 'helmet'
    assert yolo_generic.canonical_class('Safety Vest') == 'vest'
    assert yolo_generic.canonical_class('no-safety vest') is None
    assert yolo_generic.canonical_class('NO-Hardhat') is None
    assert yolo_generic.canonical_class('Fall-Detected') is None
    assert yolo_generic.canonical_class('car') is None
    assert yolo_generic.canonical_class('  ') is None


def test_raw_layout_decodes_and_maps_classes():
    artifact = build_model(
        raw_output(['person', 'hardhat'], [((320, 320, 100, 100), 0, 0.9)]),
        ['person', 'hardhat'], yolo_generic.LAYOUT_RAW,
    )
    runtime = yolo_generic.CpuRuntime()
    with runtime.load(artifact) as model:
        detections = runtime.infer(model, frame(), request())
    assert len(detections) == 1
    detection = detections[0]
    assert detection.class_key == 'person'
    assert detection.original_class == 'person'
    assert detection.bbox_xyxy == (270.0, 270.0, 370.0, 370.0)


def test_raw_layout_letterbox_offsets_boxes():
    artifact = build_model(
        raw_output(['person'], [((320, 320, 64, 64), 0, 0.8)]),
        ['person'], yolo_generic.LAYOUT_RAW,
    )
    runtime = yolo_generic.CpuRuntime()
    with runtime.load(artifact) as model:
        detections = runtime.infer(model, frame(1280, 720), request(1280, 720))
    assert len(detections) == 1
    # 1280x720 letterboxes into 640x360 with 140 padded rows, so gain is 0.5.
    assert detections[0].bbox_xyxy == pytest.approx((576.0, 296.0, 704.0, 424.0), abs=1e-4)


def test_end2end_layout_drops_unknown_classes():
    output = np.zeros((1, 4, 6), dtype=np.float32)
    output[0] = [
        [10, 20, 110, 220, 0.77, 0],
        [30, 40, 130, 240, 0.66, 1],
        [50, 60, 150, 260, 0.05, 0],
        [0, 0, 0, 0, 0.0, 0],
    ]
    artifact = build_model(output, ['person', 'no-hardhat'], yolo_generic.LAYOUT_END2END)
    runtime = yolo_generic.CpuRuntime()
    with runtime.load(artifact) as model:
        detections = runtime.infer(model, frame(), request(threshold=0.5))
    assert [item.class_key for item in detections] == ['person']
    assert detections[0].bbox_xyxy == (10.0, 20.0, 110.0, 220.0)


def test_end2end_layout_is_inferred_from_shape():
    output = np.zeros((1, 2, 6), dtype=np.float32)
    output[0, 0] = [5, 6, 7, 8, 0.9, 0.0]
    artifact = build_model(output, ['person'], 'unset')
    assert yolo_generic.validate_graph(artifact)[4] == yolo_generic.LAYOUT_END2END


def test_profile_and_shape_guards():
    output = raw_output(['person'], [])
    with pytest.raises(yolo_generic.GenericModelError):
        yolo_generic.validate_graph(build_model(output, ['person'], yolo_generic.LAYOUT_RAW,
                                                metadata={yolo_generic.PROFILE_KEY: 'other'}))
    with pytest.raises(yolo_generic.GenericModelError):
        yolo_generic.validate_graph(build_model(
            np.zeros((1, 9, 100), dtype=np.float32), ['person'], yolo_generic.LAYOUT_RAW))
    with pytest.raises(yolo_generic.GenericModelError):
        yolo_generic.validate_graph(build_model(
            np.zeros((1, 4, 5), dtype=np.float32), ['person'], yolo_generic.LAYOUT_END2END))
    with pytest.raises(yolo_generic.GenericModelError):
        yolo_generic.read_profile(b'not-an-onnx-graph')
    with pytest.raises(yolo_generic.GenericModelError):
        yolo_generic.validate_graph(b'not-an-onnx-graph')


def test_model_without_ppe_class_cannot_load():
    artifact = build_model(raw_output(['car'], []), ['car'], yolo_generic.LAYOUT_RAW)
    runtime = yolo_generic.CpuRuntime()
    with pytest.raises(yolo_generic.GenericModelError):
        with runtime.load(artifact):
            pass


def test_ultralytics_name_metadata_is_accepted():
    output = np.zeros((1, 2, 6), dtype=np.float32)
    artifact = build_model(output, ['person'], yolo_generic.LAYOUT_END2END,
                           metadata={'names': "{0: 'person', 1: 'hardhat'}"},
                           drop=[yolo_generic.LABELS_KEY])
    graph = onnx.load_model_from_string(artifact)
    assert yolo_generic.read_labels(yolo_generic.read_metadata(graph)) == ['person', 'hardhat']
