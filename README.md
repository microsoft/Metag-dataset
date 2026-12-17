# Metag Dataset

**[Dataset](data/diff_classification) | [Paper (arXiv)](https://arxiv.org/abs/2608.20488)**

<p align="center">
    <img src="figures/metag-overview.png" alt="Overview of the Metag dataset construction and diff-linking task" width="95%">
</p>

## Abstract

AI tools increasingly support tasks across the scientific research cycle, from
experiment design and manuscript preparation to peer review. At the same time,
the continuing growth in conference submissions has increased the burden on
meta-reviewers, who must synthesize reviewer feedback, author rebuttals, and
manuscript revisions. We introduce **Metag**, a dataset designed to accelerate
the development of meta-reviewing agents that identify changes made to
scientific articles during the review--rebuttal process. Each instance contains
a reviewer concern, the author's proposed resolution, and the manuscript diffs
implementing the stated change. We construct Metag by obtaining manuscript
versions from before the review deadline and after acceptance, computing the
differences between them, and asking human annotators to align those differences
with action items from OpenReview discussions. The resulting dataset contains
349 high-quality action items linked to manuscript revisions. Metag supports the
development of tools that help meta-reviewers determine whether author
commitments were implemented and locate the corresponding evidence in revised
papers, improving transparency and traceability throughout peer review.

## Dataset

The release is under `data/diff_classification/`:

| File | Description |
|---|---|
| `train.jsonl` | One full diff-classification example per action item. |
| `val.jsonl` | Validation examples with complete candidate diff pools. |
| `test.jsonl` | Test examples with complete candidate diff pools. |
| `train_windows.jsonl` | Model-facing training prompts containing up to 40 diffs. |
| `val_windows.jsonl` | Model-facing validation prompts covering every candidate diff. |
| `test_windows.jsonl` | Model-facing test prompts covering every candidate diff. |
| `stats.json` | Dataset configuration and split statistics. |

### Statistics

| Split | Papers | Action items | Candidate diffs | Relevant diffs | Windows |
|---|---:|---:|---:|---:|---:|
| Train | 93 | 248 | 219,569 | 1,557 | 999 |
| Validation | 22 | 41 | 41,445 | 273 | 1,060 |
| Test | 22 | 60 | 62,772 | 494 | 1,599 |
| **Total** | **137** | **349** | **323,786** | **2,324** | **3,658** |

There is no paper overlap between splits. An action item has 927.8 candidate
diffs and 6.66 relevant diffs on average.

## Example Schema

Each line in `train.jsonl`, `val.jsonl`, and `test.jsonl` is a JSON object:

```json
{
    "example_id": "paper_id::ai0",
    "paper_id": "paper_id",
    "split": "test",
    "action_item": {
        "comment": "Reviewer concern",
        "response": "Author description of the revision"
    },
    "all_diffs": [
        {
            "diff_index": 0,
            "tag": "replace",
            "is_moved": false,
            "page": 0,
            "old": "Text in the original paper",
            "new": "Text in the revised paper",
            "context_before": "Preceding text",
            "context_after": "Following text"
        }
    ],
    "relevant_diff_indices": [0],
    "labels": [true],
    "n_diffs": 1,
    "n_relevant": 1
}
```

`diff_index` is global within a paper. The Boolean values in `labels` are aligned
with `all_diffs`, while `relevant_diff_indices` provides the positive indices
directly.

## Prompt Windows

Papers often contain more candidate diffs than fit in one model prompt. The
window files divide each action item's candidate pool into contiguous groups of
up to 40 diffs and include the rendered prompt and JSON target. Validation and
test windows cover every candidate diff. Training windows use negative
subsampling: all positive windows are retained, together with up to two
all-negative windows per positive window and at least two negative windows per
example.

## Validation

The release includes a standard-library validation script that checks the split
counts, paper counts, relevant indices, and alignment between each diff and its
Boolean label:

```bash
python validate_dataset.py
```

## Evaluation

`eval/evaluate.py` scores diff-classification predictions with micro- and
macro-averaged precision, recall, and F1 over action items, the metrics reported
in the paper. It uses only the Python standard library. Predictions are a JSONL
file with one record per example or per prompt window:

```json
{"example_id": "paper_id::ai0", "predicted_diff_indices": [3, 17]}
{"window_id": "paper_id::ai0::w0", "response": "{\"relevant_diff_indices\": [3]}"}
```

Window records may give either the raw model `response` (parsed like the
`target` field) or `predicted_diff_indices`. Window predictions are restricted
to the diffs shown in that window and combined per example. Examples with no
predictions count as predicting no relevant diffs.

```bash
python eval/evaluate.py predictions.jsonl --split test --output metrics.json
```

### Lexical Baselines

`eval/bm25.py` and `eval/tfidf.py` rank each action item's candidate diffs
against the concatenated reviewer comment and author response, using each
diff's old, new, and context text. The top-k diffs are predicted relevant, with
k selected on validation micro-F1 and then applied to test.

```bash
pip install -r eval/requirements.txt
python eval/bm25.py --output-dir results
python eval/tfidf.py --output-dir results
```

`--output-dir` writes per-split predictions in the `evaluate.py` format and a
metrics file containing the validation sweep.

| Baseline | k | Val micro P / R / F1 | Test micro P / R / F1 | Test macro F1 |
|---|---:|---:|---:|---:|
| BM25 | 6 | 0.114 / 0.103 / 0.108 | 0.117 / 0.085 / 0.098 | 0.136 |
| TF-IDF (unigram) | 6 | 0.098 / 0.088 / 0.093 | 0.114 / 0.083 / 0.096 | 0.127 |

### Embedding Baseline

`eval/embedding_classifier.py` embeds action items and diffs independently with
`all-MiniLM-L6-v2` and trains an MLP on `[a; d; a * d]` using the train split,
10:1 negative sampling, and a weighted loss (positive weight 10). The epoch
with the best validation micro-F1 is kept, and test is scored once. A run takes
about 25 minutes on a 4-core CPU, mostly spent embedding 131K distinct texts.

```bash
pip install -r eval/requirements-embedding.txt
python eval/embedding_classifier.py --output-dir results
```

| Baseline | Epoch | Val micro P / R / F1 | Test micro P / R / F1 | Test macro F1 |
|---|---:|---:|---:|---:|
| MiniLM + MLP (seed 42) | 16 | 0.024 / 0.451 / 0.045 | 0.034 / 0.445 / 0.063 | 0.056 |

## Intended Use

Metag is released for research on action-item extraction, scientific-document
revision analysis, and diff classification. It should not be used to evaluate
paper quality, predict review outcomes, or make publication or other high-risk
decisions without substantial additional validation.

> Trademarks: This project may contain trademarks or logos for projects,
> products, or services. Authorized use of Microsoft trademarks or logos is
> subject to and must follow Microsoft's Trademark & Brand Guidelines. Use of
> Microsoft trademarks or logos in modified versions of this project must not
> cause confusion or imply Microsoft sponsorship. Any use of third-party
> trademarks or logos is subject to those third parties' policies.


