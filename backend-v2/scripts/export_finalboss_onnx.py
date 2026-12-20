"""Local pilot helper: export the Finalboss checkpoint to the raw ONNX profile.

This is a development convenience for bringing up the rules workload on a
workstation. It is NOT the approved offline release exporter under
``infra/onnx_export`` and produces no signed release evidence.

Usage (from backend-v2, inside the Python environment that has torch and
ultralytics installed):

    python scripts/export_finalboss_onnx.py \
        --weights D:/wyha/PPE_Construction/PPE_Construction/models/finalboss.pt \
        --output C:/path/finalboss-raw.onnx
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LABELS = ('black helmet', 'blue helmet', 'green helmet', 'person',
          'red helmet', 'vest', 'white helmet', 'yellow helmet')
PROFILE = 'finalboss-yolo11-raw-v1'


def export(weights: Path, output: Path, imgsz: int = 640, opset: int = 17) -> Path:
    from ultralytics import YOLO

    model = YOLO(str(weights))
    names = [model.names[index] for index in sorted(model.names)]
    if names != list(LABELS):
        raise SystemExit(f'Checkpoint classes differ from the approved map: {names}')

    exported = Path(model.export(format='onnx', imgsz=imgsz, opset=opset, dynamic=False,
                                 simplify=False, nms=False))
    import onnx

    graph = onnx.load_model(str(exported))
    existing = {entry.key for entry in graph.metadata_props}
    if {'ppe.profile', 'ppe.labels'} & existing:
        raise SystemExit('Refusing to overwrite existing PPE metadata')
    graph.metadata_props.add(key='ppe.profile', value=PROFILE)
    graph.metadata_props.add(key='ppe.labels', value=json.dumps(list(LABELS)))
    output.parent.mkdir(parents=True, exist_ok=True)
    onnx.save_model(graph, str(output))
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Export Finalboss to the raw PPE ONNX profile')
    parser.add_argument('--weights', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--imgsz', type=int, default=640)
    parser.add_argument('--opset', type=int, default=17)
    args = parser.parse_args(argv)

    weights, output = Path(args.weights), Path(args.output)
    if not weights.is_file():
        raise SystemExit(f'Weights not found: {weights}')
    result = export(weights, output, args.imgsz, args.opset)

    from inference_worker.onnx_cpu import validate_graph

    input_name, output_name = validate_graph(result.read_bytes())
    print(f'exported {result} ({result.stat().st_size} bytes)')
    print(f'input={input_name} output={output_name} profile={PROFILE}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
