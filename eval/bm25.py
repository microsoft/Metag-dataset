"""BM25 retrieval baseline for Metag diff classification.

The action item's comment and response form the query, and each candidate
diff's old, new, and surrounding text form one document. The top-k ranked diffs
are predicted relevant, with k chosen by validation micro-F1 and then applied
unchanged to test.
"""

import argparse
import json
import re
from collections.abc import Callable
from pathlib import Path

from rank_bm25 import BM25Okapi

from evaluate import DATA_DIR, compute_metrics, load_jsonl


TOKEN_RE = re.compile(r"(?u)\b\w+\b")
DEFAULT_K_VALUES = "1,2,3,5,6,7,8,9,10,15,20,30,40,50,75,100"


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def query_text(example: dict) -> str:
    action_item = example["action_item"]
    comment = action_item.get("comment", "")
    return f"{comment} {action_item.get('response', '')}"


def diff_text(diff: dict) -> str:
    return " ".join(
        str(diff.get(field) or "")
        for field in ("old", "new", "context_before", "context_after")
    )


def rank_by_score(diffs: list[dict], scores) -> list[int]:
    """Return diff indices by descending score, breaking ties by index."""
    order = sorted(
        range(len(diffs)),
        key=lambda pos: (-scores[pos], diffs[pos]["diff_index"]),
    )
    return [diffs[position]["diff_index"] for position in order]


def rank_bm25(example: dict) -> list[int]:
    diffs = example["all_diffs"]
    corpus = [tokenize(diff_text(diff)) for diff in diffs]
    scores = BM25Okapi(corpus).get_scores(tokenize(query_text(example)))
    return rank_by_score(diffs, scores)


def top_k(rankings: dict[str, list[int]], k: int) -> dict[str, set[int]]:
    return {example_id: set(r[:k]) for example_id, r in rankings.items()}


def run(name: str, rank: Callable[[dict], list[int]], doc: str) -> None:
    parser = argparse.ArgumentParser(description=doc.splitlines()[0])
    parser.add_argument(
        "--k-values", default=DEFAULT_K_VALUES,
        help="comma-separated cutoffs to sweep on validation "
        "(default: %(default)s)",
    )
    parser.add_argument(
        "--output-dir", type=Path,
        help="write per-split predictions (evaluate.py format) and metrics",
    )
    args = parser.parse_args()
    k_values = sorted({int(k) for k in args.k_values.split(",")})
    if k_values[0] < 1:
        parser.error("k values must be positive integers")

    examples, rankings = {}, {}
    for split in ("val", "test"):
        split_path = DATA_DIR / f"{split}.jsonl"
        examples[split] = {e["example_id"]: e for e in load_jsonl(split_path)}
        rankings[split] = {
            example_id: rank(example)
            for example_id, example in examples[split].items()
        }

    sweep = []
    for k in k_values:
        metrics = compute_metrics(examples["val"], top_k(rankings["val"], k))
        sweep.append({"k": k, **metrics["micro"]})
    selected_k = max(sweep, key=lambda row: (row["f1"], -row["k"]))["k"]

    results = {"baseline": name, "selected_k": selected_k, "val_sweep": sweep}
    for split in ("val", "test"):
        predictions = top_k(rankings[split], selected_k)
        metrics = compute_metrics(examples[split], predictions)
        results[split] = metrics
        micro, macro = metrics["micro"], metrics["macro"]
        print(
            f"{name} {split} (k={selected_k})  "
            f"Micro P={micro['precision']:.4f} R={micro['recall']:.4f} "
            f"F1={micro['f1']:.4f}  Macro F1={macro['f1']:.4f}"
        )
        if args.output_dir:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            path = args.output_dir / f"{name}_{split}_predictions.jsonl"
            with path.open("w", encoding="utf-8") as handle:
                for example_id, indices in predictions.items():
                    record = {
                        "example_id": example_id,
                        "predicted_diff_indices": sorted(indices),
                    }
                    handle.write(json.dumps(record) + "\n")

    if args.output_dir:
        path = args.output_dir / f"{name}_metrics.json"
        path.write_text(
            json.dumps(results, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    run("bm25", rank_bm25, __doc__)
