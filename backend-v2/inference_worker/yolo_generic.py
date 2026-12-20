"""Generic Ultralytics YOLO detect ONNX adapter for operator-selected models.

The approved Finalboss PPE artifact keeps its own strict profile in
``onnx_cpu``. This adapter covers the wider family of stock Ultralytics exports
that an administrator can register from the local model directory, so the
dashboard can offer more than one detector.

Two export layouts are supported:

``raw``
    ``(1, 4 + classes, anchors)`` post-trained tensors: centre/size boxes and
    per-class scores. Class-aware NMS is applied here.
``end2end``
    ``(1, detections, 6)`` rows of ``x1, y1, x2, y2, score, class`` that the
    exported graph already suppressed.

Model labels are mapped onto the canonical PPE classes (``person``, ``helmet``,
``vest``). Labels that describe something else, or that name the *absence* of
protective equipment (``no-hardhat``), are dropped: a missing helmet is inferred
from the absence of a helmet box, never from a negative class.
"""

import ast
import json
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from math import isfinite

import cv2
import numpy as np
import onnx
import onnxruntime as ort
from google.protobuf.message import DecodeError

from app.contracts.inference import Detection, FrameRef, InferenceRequest

PROFILE = 'yolo-detect-generic-v1'
LAYOUT_RAW = 'raw'
LAYOUT_END2END = 'end2end'
LAYOUT_KEY = 'ppe.output_layout'
PROFILE_KEY = 'ppe.runtime_profile'
LABELS_KEY = 'ppe.labels'
POSITIVE_MARKERS = {
    'person': ('person', 'people', 'pedestrian', 'human'),
    'helmet': ('helmet', 'hardhat', 'hard hat', 'headgear'),
    'vest': ('vest', 'safety vest', 'hi vis', 'hivis', 'reflective jacket'),
}
NEGATIVE_MARKERS = ('no ', 'not ', 'without', 'missing', 'absent', 'none ')
MAX_MODEL_BYTES = 256 * 1024**2
MAX_FRAME_PIXELS = 16 * 1024**2
MAX_DETECTIONS = 300
MIN_SIZE = 320
MAX_SIZE = 1280
NMS_IOU = 0.7
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'


class GenericModelError(ValueError):
    """Raised when a model is outside the generic YOLO detect profile."""


def canonical_class(label: str) -> str | None:
    """Map one model label onto a canonical PPE class, or ``None`` to drop it."""
    normalized = ' '.join(label.strip().lower().replace('_', ' ').replace('-', ' ').split())
    if not normalized:
        return None
    if any(normalized.startswith(marker) or f' {marker}' in normalized
           for marker in NEGATIVE_MARKERS):
        return None
    for canonical, markers in POSITIVE_MARKERS.items():
        if any(normalized == marker or marker in normalized for marker in markers):
            return canonical
    return None


def read_metadata(graph) -> dict[str, str]:
    metadata = {entry.key: entry.value for entry in graph.metadata_props}
    if len(metadata) != len(graph.metadata_props):
        raise GenericModelError('Duplicate ONNX metadata keys')
    return metadata


def load_graph(artifact: bytes):
    """Parse one bounded immutable ONNX snapshot, refusing anything unreadable."""
    if type(artifact) is not bytes or not 0 < len(artifact) <= MAX_MODEL_BYTES:
        raise GenericModelError('Expected bounded immutable ONNX bytes')
    try:
        return onnx.load_model_from_string(artifact)
    except (DecodeError, ValueError):
        raise GenericModelError('Unreadable ONNX model') from None


def read_profile(artifact: bytes) -> str | None:
    """Return the declared runtime profile without building an inference session."""
    return read_metadata(load_graph(artifact)).get(PROFILE_KEY)


def read_labels(metadata: dict[str, str]) -> list[str]:
    raw = metadata.get(LABELS_KEY)
    if raw is None:
        raw = metadata.get('names')
        if raw is not None:  # Ultralytics writes a Python dict literal
            try:
                parsed = ast.literal_eval(raw)
                raw = json.dumps({int(key): str(value) for key, value in parsed.items()})
            except (ValueError, SyntaxError, TypeError, AttributeError):
                raise GenericModelError('Unreadable ONNX class names') from None
    try:
        labels = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        raise GenericModelError('Unreadable ONNX class names') from None
    if isinstance(labels, dict):
        try:
            labels = [labels[index] for index in sorted(labels, key=int)]
        except (KeyError, TypeError, ValueError):
            raise GenericModelError('Unreadable ONNX class names') from None
    if (not isinstance(labels, list) or not 1 <= len(labels) <= 200
            or not all(isinstance(label, str) and 1 <= len(label) <= 100 for label in labels)):
        raise GenericModelError('Unsupported ONNX class list')
    return labels


def validate_graph(artifact: bytes):
    model = load_graph(artifact)
    metadata = read_metadata(model)
    if metadata.get(PROFILE_KEY) != PROFILE:
        raise GenericModelError('Unexpected ONNX runtime profile')
    labels = read_labels(metadata)
    if model.functions or model.training_info:
        raise GenericModelError('Unsupported ONNX operator profile')
    for message in model.graph.node:
        if message.op_type == 'NonMaxSuppression':
            raise GenericModelError('Unsupported ONNX operator')
    pending = [model.graph]
    while pending:
        message = pending.pop()
        if isinstance(message, onnx.TensorProto) and (message.external_data or message.data_location):
            raise GenericModelError('External ONNX tensor data is unsupported')
        for field, value in message.ListFields():
            if field.message_type is not None:
                pending.extend(value if field.is_repeated else [value])
    if len(model.graph.input) != 1 or len(model.graph.output) != 1:
        raise GenericModelError('Unsupported ONNX input or output count')

    size = None
    shape = model.graph.input[0].type.tensor_type.shape.dim
    dims = [dim.dim_value if dim.HasField('dim_value') else None for dim in shape]
    if (len(dims) == 4 and dims[0] == 1 and dims[1] == 3 and dims[2] == dims[3]
            and isinstance(dims[2], int) and MIN_SIZE <= dims[2] <= MAX_SIZE and not dims[2] % 32):
        size = dims[2]
    if size is None or model.graph.input[0].type.tensor_type.elem_type != onnx.TensorProto.FLOAT:
        raise GenericModelError('Unsupported ONNX input tensor')

    out_dims = [dim.dim_value if dim.HasField('dim_value') else None
                for dim in model.graph.output[0].type.tensor_type.shape.dim]
    declared = metadata.get(LAYOUT_KEY)
    if declared == LAYOUT_END2END:
        layout = LAYOUT_END2END
    elif declared == LAYOUT_RAW:
        layout = LAYOUT_RAW
    elif len(out_dims) == 3 and out_dims[2] == 6:
        layout = LAYOUT_END2END
    else:
        layout = LAYOUT_RAW
    if layout == LAYOUT_END2END:
        if not (len(out_dims) == 3 and out_dims[0] == 1 and isinstance(out_dims[1], int)
                and 0 < out_dims[1] <= 30_000 and out_dims[2] == 6):
            raise GenericModelError('Unsupported end-to-end ONNX output tensor')
    elif not (len(out_dims) == 3 and out_dims[0] == 1 and out_dims[1] == 4 + len(labels)
              and isinstance(out_dims[2], int) and out_dims[2] > 0):
        raise GenericModelError('Unsupported raw ONNX output tensor')
    try:
        onnx.checker.check_model(model)
    except (onnx.checker.ValidationError, ValueError):
        raise GenericModelError('ONNX graph validation failed') from None
    return model.graph.input[0].name, model.graph.output[0].name, size, labels, layout


def frame_format(frame: bytes) -> str | None:
    if frame.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if frame.startswith(PNG_MAGIC):
        return 'image/png'
    return None


def preprocess(frame: bytes, ref: FrameRef, size: int):
    """Letterbox with the same bilinear resampling the checkpoints were trained with."""
    if ref.width * ref.height > MAX_FRAME_PIXELS:
        raise GenericModelError('Frame exceeds pixel limit')
    detected = frame_format(frame)
    if detected is None:
        raise OSError('Unreadable frame')
    if detected != ref.content_type:
        raise GenericModelError('Frame format differs from request')
    if detected == 'image/png' and b'acTL' in frame:
        raise GenericModelError('Animated frames are unsupported')
    image = cv2.imdecode(np.frombuffer(frame, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise OSError('Unreadable frame')
    height, width = image.shape[:2]
    if (width, height) != (ref.width, ref.height):
        raise GenericModelError('Frame dimensions differ from request')
    gain = min(size / ref.width, size / ref.height)
    new_w, new_h = round(ref.width * gain), round(ref.height * gain)
    if not new_w or not new_h:
        raise GenericModelError('Unsupported frame aspect ratio')
    resized = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    top, left = (size - new_h) // 2, (size - new_w) // 2
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    canvas[top:top + new_h, left:left + new_w] = resized
    tensor = np.ascontiguousarray(
        canvas[:, :, ::-1].transpose(2, 0, 1)[None], dtype=np.float32,
    ) / 255
    return tensor, gain, left, top


def suppress(boxes, classes, scores):
    order = np.argsort(-scores, kind='stable')
    area = np.prod(boxes[:, 2:] - boxes[:, :2], axis=1)
    while order.size:
        head, tail = order[0], order[1:]
        yield head
        intersection = np.prod(np.maximum(
            np.minimum(boxes[head, 2:], boxes[tail, 2:])
            - np.maximum(boxes[head, :2], boxes[tail, :2]), 0,
        ), axis=1)
        iou = intersection / (area[head] + area[tail] - intersection)
        order = tail[(classes[tail] != classes[head]) | (iou <= NMS_IOU)]


def _raw_candidates(output, threshold):
    candidates = output[0].T
    scores = candidates[:, 4:].max(axis=1)
    if ((candidates[:, 4:] < 0) | (candidates[:, 4:] > 1)).any():
        raise GenericModelError('Invalid class confidence')
    candidates, scores = candidates[scores > threshold], scores[scores > threshold]
    if not candidates.size:
        return None
    centers, sizes = candidates[:, :2].astype(np.float64), candidates[:, 2:4].astype(np.float64)
    if (sizes <= 0).any():
        raise GenericModelError('Invalid detection box size')
    boxes = np.concatenate((centers - sizes / 2, centers + sizes / 2), axis=1)
    if (boxes[:, 2:] <= boxes[:, :2]).any():
        raise GenericModelError('Invalid detection corners')
    return boxes, candidates[:, 4:].argmax(axis=1), scores


def _end2end_candidates(output, threshold, classes):
    rows = output[0]
    if ((rows[:, 4] < 0) | (rows[:, 4] > 1) | (rows[:, 5] < 0)
            | (rows[:, 5] >= classes) | (np.rint(rows[:, 5]) != rows[:, 5])).any():
        raise GenericModelError('Invalid end-to-end detector output')
    rows = rows[rows[:, 4] > threshold]
    if not rows.size:
        return None
    boxes = rows[:, :4].astype(np.float64)
    if (boxes[:, 2:] <= boxes[:, :2]).any():
        raise GenericModelError('Invalid detection corners')
    return boxes, rows[:, 5].astype(np.int64), rows[:, 4]


@dataclass
class LoadedModel:
    session: ort.InferenceSession | None
    input_name: str
    input_size: int
    output_name: str
    classes: list[str | None]
    layout: str

    @property
    def supports(self) -> frozenset[str]:
        """Canonical PPE classes this model can report."""
        return frozenset(item for item in self.classes if item)


class CpuRuntime:
    @contextmanager
    def load(self, artifact: bytes):
        input_name, output_name, size, labels, layout = validate_graph(artifact)
        classes = [canonical_class(label) for label in labels]
        if not any(classes):
            raise GenericModelError('Model exposes no canonical PPE class')
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(artifact, sess_options=options, providers=['CPUExecutionProvider'])
        session.disable_fallback()
        loaded = LoadedModel(session, input_name, size, output_name, classes, layout)
        del session
        try:
            yield loaded
        finally:
            loaded.session = None

    def infer(self, model: LoadedModel, frame: bytes, request: InferenceRequest) -> list[Detection]:
        if model.session is None:
            raise GenericModelError('Model session is closed')
        threshold = request.options.confidence_threshold
        if not isfinite(threshold) or not 0 <= threshold <= 1:
            raise GenericModelError('Invalid confidence threshold')
        tensor, gain, left, top = preprocess(frame, request.frame, model.input_size)
        output, = model.session.run([model.output_name], {model.input_name: tensor})
        if output.dtype != np.float32 or not np.isfinite(output).all():
            raise GenericModelError('Malformed detector output')
        if model.layout == LAYOUT_END2END:
            candidates = _end2end_candidates(output, threshold, len(model.classes))
            selected = range(len(candidates[0])) if candidates is not None else None
        else:
            candidates = _raw_candidates(output, threshold)
            selected = (islice(suppress(*candidates), MAX_DETECTIONS)
                        if candidates is not None else None)
        if candidates is None or selected is None:
            return []
        boxes, classes, scores = candidates
        result = []
        for index in selected:
            label = model.classes[int(classes[index])]
            if label is None:
                continue
            box = (boxes[index] - (left, top, left, top)) / gain
            box[::2] = box[::2].clip(0, request.frame.width)
            box[1::2] = box[1::2].clip(0, request.frame.height)
            if box[0] < box[2] and box[1] < box[3]:
                result.append(Detection(
                    class_key=label, original_class=model.classes[int(classes[index])],
                    score=float(scores[index]), bbox_xyxy=tuple(map(float, box)),
                ))
        return result[:MAX_DETECTIONS]


def factory() -> CpuRuntime:
    return CpuRuntime()
