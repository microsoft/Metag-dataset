"""Score Metag diff-classification predictions with precision, recall, and F1.

Predictions are a JSONL file in one of two formats (they may be mixed):

    Example level: {"example_id": "...", "predicted_diff_indices": [3, 17]}
    Window level:  {"window_id": "...", "response": "<raw model output>"}
                   {"window_id": "...", "predicted_diff_indices": [3, 17]}

Window-level predictions are filtered to the diffs shown in that window and
unioned per example. Examples without any prediction count as predicting none.
"""

import argparse
import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "diff_classification"


def load_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def parse_response(response: str) -> list[int]:
    """Extract ``relevant_diff_indices`` from a raw model response."""
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", response)
    text = match.group(1) if match else response.strip()
    try:
        indices = json.loads(text).get("relevant_diff_indices", [])
        return [int(i) for i in indices]
    except (json.JSONDecodeError, AttributeError, TypeError, ValueError):
        # Same fallback as the paper experiments: take every integer.
        return [int(n) for n in re.findall(r"\b(\d+)\b", response)]


def collect_predictions(
    records: list[dict], split: str, examples: dict
) -> dict[str, set[int]]:
    predictions: dict[str, set[int]] = {}
    windows = None

    for line, record in enumerate(records, 1):
        if "window_id" in record:
            if windows is None:
                path = DATA_DIR / f"{split}_windows.jsonl"
                windows = {w["window_id"]: w for w in load_jsonl(path)}
            window = windows.get(record["window_id"])
            if window is None:
                raise ValueError(
                    f"line {line}: unknown window_id {record['window_id']!r}"
                )
            if "predicted_diff_indices" in record:
                indices = [int(i) for i in record["predicted_diff_indices"]]
            else:
                indices = parse_response(record["response"])
            shown = set(window["diff_indices"])
            predictions.setdefault(window["example_id"], set()).update(
                i for i in indices if i in shown
            )
        elif "example_id" in record:
            if record["example_id"] not in examples:
                raise ValueError(
                    f"line {line}: unknown example_id {record['example_id']!r}"
                )
            predictions.setdefault(record["example_id"], set()).update(
                int(i) for i in record["predicted_diff_indices"]
            )
        else:
            raise ValueError(
                f"line {line}: record needs 'window_id' or 'example_id'"
            )

    return predictions


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    if precision + recall == 0:
        return precision, recall, 0.0
    f1 = 2 * precision * recall / (precision + recall)
    return precision, recall, f1


def compute_metrics(examples: dict, predictions: dict[str, set[int]]) -> dict:
    per_example = []
    total_tp = total_fp = total_fn = 0

    for example_id, example in examples.items():
        gold = set(example["relevant_diff_indices"])
        pred = predictions.get(example_id, set())
        tp, fp, fn = len(gold & pred), len(pred - gold), len(gold - pred)
        total_tp += tp
        total_fp += fp
        total_fn += fn
        precision, recall, f1 = _prf(tp, fp, fn)
        per_example.append({
            "example_id": example_id,
            "precision": precision, "recall": recall, "f1": f1,
            "tp": tp, "fp": fp, "fn": fn,
        })

    micro = _prf(total_tp, total_fp, total_fn)
    n = len(per_example)
    return {
        "n_examples": n,
        "micro": {
            "precision": micro[0], "recall": micro[1], "f1": micro[2],
            "tp": total_tp, "fp": total_fp, "fn": total_fn,
        },
        "macro": {
            key: sum(e[key] for e in per_example) / n if n else 0.0
            for key in ("precision", "recall", "f1")
        },
        "per_example": per_example,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("predictions", type=Path, help="JSONL predictions")
    parser.add_argument(
        "--split", choices=("train", "val", "test"), default="test"
    )
    parser.add_argument(
        "--output", type=Path,
        help="write full metrics, including per-example scores, as JSON",
    )
    args = parser.parse_args()

    split_path = DATA_DIR / f"{args.split}.jsonl"
    examples = {e["example_id"]: e for e in load_jsonl(split_path)}
    records = load_jsonl(args.predictions)
    predictions = collect_predictions(records, args.split, examples)
    metrics = compute_metrics(examples, predictions)

    missing = len(examples) - len(predictions)
    if missing:
        print(
            f"Warning: {missing} {args.split} examples have no predictions.",
            file=sys.stderr,
        )

    micro, macro = metrics["micro"], metrics["macro"]
    print(
        f"Metag diff classification "
        f"({args.split}, {metrics['n_examples']} examples)"
    )
    for name, m in (("Micro", micro), ("Macro", macro)):
        print(
            f"{name}  P={m['precision']:.4f}  R={m['recall']:.4f}  "
            f"F1={m['f1']:.4f}"
        )
    print(f"TP={micro['tp']}  FP={micro['fp']}  FN={micro['fn']}")

    if args.output:
        args.output.write_text(
            json.dumps(metrics, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
