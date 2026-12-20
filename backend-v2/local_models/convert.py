"""Convert an Ultralytics YOLO checkpoint to a locally selectable ONNX artifact.

This is a development convenience for the local model directory
(``DETECTION_MODEL_DIR``). The approved Finalboss PPE artifact keeps its own
signed, offline conversion sandbox; this tool only produces the generic YOLO
detect profile that ``inference_worker.yolo_generic`` accepts, and it never
touches the business database.

Usage:
    python -m local_models.convert <checkpoint.pt> [--imgsz 640] [--output FILE]

The ONNX file is written next to the checkpoint unless ``--output`` is given.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

GENERIC_PROFILE = 'yolo-detect-generic-v1'


def convert(checkpoint: Path, imgsz: int, opset: int, destination: Path | None = None) -> Path:
    import onnx
    from ultralytics import YOLO

    if not checkpoint.is_file():
        raise ValueError(f'Checkpoint not found: {checkpoint}')
    if not 320 <= imgsz <= 1280 or imgsz % 32:
        raise ValueError('Image size must be a multiple of 32 between 320 and 1280')
    model = YOLO(str(checkpoint), task='detect')
    if model.task != 'detect':
        raise ValueError('Only detection checkpoints can be converted')
    labels = [model.names[index] for index in sorted(model.names)]
    if not labels or len(labels) > 200:
        raise ValueError('Checkpoint class list is unsupported')
    print(f'class list: {labels}', file=sys.stderr)

    options = dict(format='onnx', opset=opset, imgsz=imgsz, batch=1, dynamic=False,
                   half=False, simplify=False, nms=False, device='cpu')
    try:
        exported = Path(model.export(**options, end2end=True))
    except TypeError:  # ultralytics builds without the end-to-end head option
        exported = Path(model.export(**options))
    graph = onnx.load(str(exported), load_external_data=False)
    shapes = [
        [[dim.dim_value for dim in item.type.tensor_type.shape.dim] for item in entries]
        for entries in (graph.graph.input, graph.graph.output)
    ]
    anchors = sum((imgsz // stride) ** 2 for stride in (8, 16, 32))
    if shapes[0] != [[1, 3, imgsz, imgsz]]:
        raise RuntimeError(f'Unexpected exported input profile: {shapes[0]}')
    if shapes[1] == [[1, 4 + len(labels), anchors]] or (
            len(shapes[1]) == 1 and len(shapes[1][0]) == 3
            and shapes[1][0][0] == 1 and shapes[1][0][1] == 4 + len(labels)):
        layout = 'raw'
    elif len(shapes[1]) == 1 and len(shapes[1][0]) == 3 and shapes[1][0][2] == 6:
        layout = 'end2end'
    else:
        raise RuntimeError(f'Unexpected exported output profile: {shapes[1]}')
    onnx.helper.set_model_props(graph, {
        'ppe.runtime_profile': GENERIC_PROFILE,
        'ppe.output_layout': layout,
        'ppe.labels': json.dumps(labels),
    })
    onnx.checker.check_model(graph)
    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(graph.SerializeToString())
        exported = destination
    else:
        exported.write_bytes(graph.SerializeToString())
    print(f'output layout: {layout} {shapes[1]}', file=sys.stderr)
    return exported


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('--imgsz', type=int, default=640)
    parser.add_argument('--opset', type=int, default=17)
    parser.add_argument('--output', type=Path, default=None,
                        help='write the ONNX artifact here instead of beside the checkpoint')
    args = parser.parse_args(argv)
    try:
        output = convert(args.checkpoint.resolve(), args.imgsz, args.opset,
                         args.output.resolve() if args.output else None)
    except Exception as error:  # surfaced as a single readable line for operators
        parser.exit(1, f'Conversion failed: {type(error).__name__}: {error}\n')
    print(output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
