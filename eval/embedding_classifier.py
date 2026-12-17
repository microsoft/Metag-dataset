"""Embedding + MLP baseline for Metag diff classification.

Action items and diffs are embedded independently with a sentence-transformer.
An MLP over [a; d; a * d] is trained on the train split with sampled negatives
and a weighted loss. The epoch with the best validation micro-F1 is kept, and
test is scored once with that model.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import torch
from sentence_transformers import SentenceTransformer
from torch import nn

from evaluate import DATA_DIR, compute_metrics, load_jsonl


NEG_RATIO = 10
POS_WEIGHT = 10.0
HIDDEN_DIM = 256
LEARNING_RATE = 1e-3
BATCH_SIZE = 512
THRESHOLD = 0.5


def action_item_text(action_item: dict) -> str:
    return (
        f"Reviewer concern: {action_item['comment']}\n"
        f"Author response: {action_item['response']}"
    )


def diff_text(diff: dict) -> str:
    parts = [f"tag: {diff['tag']}"]
    for field in ("old", "new", "context_before", "context_after"):
        if diff.get(field):
            parts.append(f"{field}: {diff[field]}")
    if diff.get("page") is not None:
        parts.append(f"page: {diff['page']}")
    return "\n".join(parts)


class Pairs:
    """Every (action item, candidate diff) pair in a split."""

    def __init__(self, examples: dict, rows: dict[str, int]):
        ai_rows, diff_rows, labels, self.keys = [], [], [], []
        for example_id, example in examples.items():
            ai_row = rows[action_item_text(example["action_item"])]
            relevant = set(example["relevant_diff_indices"])
            for diff in example["all_diffs"]:
                ai_rows.append(ai_row)
                diff_rows.append(rows[diff_text(diff)])
                labels.append(diff["diff_index"] in relevant)
                self.keys.append((example_id, diff["diff_index"]))
        self.ai_rows = torch.tensor(ai_rows)
        self.diff_rows = torch.tensor(diff_rows)
        self.labels = torch.tensor(labels, dtype=torch.float32)


class Classifier(nn.Module):
    def __init__(self, embeddings: torch.Tensor):
        super().__init__()
        self.embeddings = nn.Embedding.from_pretrained(embeddings)
        dim = embeddings.shape[1]
        self.net = nn.Sequential(
            nn.Linear(3 * dim, HIDDEN_DIM),
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(HIDDEN_DIM, HIDDEN_DIM // 2),
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(HIDDEN_DIM // 2, 1),
        )

    def forward(self, ai_rows, diff_rows):
        a, d = self.embeddings(ai_rows), self.embeddings(diff_rows)
        return self.net(torch.cat([a, d, a * d], dim=-1)).squeeze(-1)


def predict(model: Classifier, pairs: Pairs, device) -> dict[str, set[int]]:
    model.eval()
    predictions: dict[str, set[int]] = {}
    with torch.no_grad():
        for start in range(0, len(pairs.keys), 8192):
            batch = slice(start, start + 8192)
            logits = model(
                pairs.ai_rows[batch].to(device),
                pairs.diff_rows[batch].to(device),
            )
            positive = (torch.sigmoid(logits) >= THRESHOLD).cpu().tolist()
            for (example_id, diff_index), hit in zip(
                pairs.keys[batch], positive
            ):
                if hit:
                    predictions.setdefault(example_id, set()).add(diff_index)
    return predictions


def train(model, train_pairs, val_pairs, val_examples, epochs, rng, device):
    labels = train_pairs.labels.numpy()
    positives = np.flatnonzero(labels == 1)
    negatives = np.flatnonzero(labels == 0)
    n_negatives = min(len(positives) * NEG_RATIO, len(negatives))
    sample = np.concatenate([
        positives, rng.choice(negatives, size=n_negatives, replace=False)
    ])

    optimizer = torch.optim.Adam(
        model.parameters(), lr=LEARNING_RATE, weight_decay=1e-4
    )
    loss_fn = nn.BCEWithLogitsLoss(pos_weight=torch.tensor(POS_WEIGHT))
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, mode="max", factor=0.5, patience=3
    )
    best_f1, best_epoch, best_state = -1.0, 0, None

    for epoch in range(1, epochs + 1):
        model.train()
        rng.shuffle(sample)
        for start in range(0, len(sample), BATCH_SIZE):
            batch = torch.from_numpy(sample[start:start + BATCH_SIZE])
            logits = model(
                train_pairs.ai_rows[batch].to(device),
                train_pairs.diff_rows[batch].to(device),
            )
            loss = loss_fn(logits, train_pairs.labels[batch].to(device))
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()

        f1 = compute_metrics(
            val_examples, predict(model, val_pairs, device)
        )["micro"]["f1"]
        scheduler.step(f1)
        print(f"epoch {epoch:2d}  val micro F1={f1:.4f}")
        if f1 > best_f1:
            best_f1, best_epoch = f1, epoch
            best_state = {
                k: v.detach().clone()
                for k, v in model.net.state_dict().items()
            }

    model.net.load_state_dict(best_state)
    return best_epoch


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--embed-model", default="sentence-transformers/all-MiniLM-L6-v2"
    )
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--output-dir", type=Path,
        help="write per-split predictions (evaluate.py format) and metrics",
    )
    args = parser.parse_args()

    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"

    examples = {
        split: {
            e["example_id"]: e
            for e in load_jsonl(DATA_DIR / f"{split}.jsonl")
        }
        for split in ("train", "val", "test")
    }

    # Diff pools are shared by all action items of a paper, so embed each
    # distinct text once.
    texts = sorted({
        text
        for split in examples.values()
        for example in split.values()
        for text in [action_item_text(example["action_item"])]
        + [diff_text(diff) for diff in example["all_diffs"]]
    })
    print(f"Embedding {len(texts):,} distinct texts with {args.embed_model}")
    encoder = SentenceTransformer(args.embed_model, device=device)
    embeddings = torch.from_numpy(
        encoder.encode(texts, batch_size=256, show_progress_bar=True)
    )
    rows = {text: row for row, text in enumerate(texts)}
    pairs = {split: Pairs(examples[split], rows) for split in examples}

    model = Classifier(embeddings).to(device)
    best_epoch = train(
        model, pairs["train"], pairs["val"], examples["val"],
        args.epochs, rng, device,
    )

    results = {
        "baseline": "embedding_mlp",
        "embed_model": args.embed_model,
        "best_epoch": best_epoch,
        "seed": args.seed,
    }
    for split in ("val", "test"):
        predictions = predict(model, pairs[split], device)
        metrics = compute_metrics(examples[split], predictions)
        results[split] = metrics
        micro, macro = metrics["micro"], metrics["macro"]
        print(
            f"embedding_mlp {split} (epoch {best_epoch})  "
            f"Micro P={micro['precision']:.4f} R={micro['recall']:.4f} "
            f"F1={micro['f1']:.4f}  Macro F1={macro['f1']:.4f}"
        )
        if args.output_dir:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            path = args.output_dir / f"embedding_mlp_{split}_predictions.jsonl"
            with path.open("w", encoding="utf-8") as handle:
                for example_id in examples[split]:
                    record = {
                        "example_id": example_id,
                        "predicted_diff_indices": sorted(
                            predictions.get(example_id, ())
                        ),
                    }
                    handle.write(json.dumps(record) + "\n")

    if args.output_dir:
        path = args.output_dir / "embedding_mlp_metrics.json"
        path.write_text(
            json.dumps(results, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
