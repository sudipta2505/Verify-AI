"""Evaluate Verify AI and run the ablation study for the research paper.

Datasets (all free and public):
  fever          FEVER dev claims; evidence is retrieved live from Wikipedia (open retrieval).
  fever-numeric  FEVER dev claims that contain a number (dates, amounts, counts).
  quantemp       QuanTemp test claims (real-world numerical claims) with the dataset's own
                 BM25 evidence snippets, so retrieval is the same for every system.

Systems:
  style          baseline: the writing-style fake news classifier on the claim alone
  basic          the NLI verifier with every improvement switched off
  full           Verify AI as deployed
  no-<feature>   full minus one improvement (leave-one-out ablation), e.g. no-large_nli
                 (-<feature> also works in code; on the command line a leading "-" reads as an option)

Outputs (in --out, default eval_results/): results.json, results.md (tables for the
paper) and predictions.csv (one row per claim and system, for error analysis).

Examples:
  python evaluate.py                                  # everything, default sample sizes
  python evaluate.py --datasets quantemp --size 60    # quick run
"""
import argparse
import csv
import json
import logging
import random
import re
import time
import zipfile
from collections import Counter
from pathlib import Path

import httpx

import envfile  # noqa: F401 - loads backend/.env
import detector
import wikilocal

CACHE_DIR = Path(__file__).resolve().parent / ".cache" / "eval"
FEVER_DEV_URL = "https://fever.ai/download/fever/shared_task_dev.jsonl"
QUANTEMP_BASE = "https://raw.githubusercontent.com/factiverse/QuanTemp/main/data"
QUANTEMP_CLAIMS_URL = f"{QUANTEMP_BASE}/raw_data/test_claims_quantemp.json"
QUANTEMP_EVIDENCE_URL = f"{QUANTEMP_BASE}/bm25_scored_evidence/bm25_top_100_claimdecomp.json.zip"
QUANTEMP_TOP_K = 5

NEI = "NOT ENOUGH INFO"
OPEN_DATASETS = ("fever", "fever-numeric")
DATASETS = OPEN_DATASETS + ("quantemp",)
DEFAULT_SIZES = {"fever": 90, "fever-numeric": 60, "quantemp": 150}
FEATURES = tuple(detector.FEATURES)
# Features that only matter when evidence is retrieved from Wikipedia pages.
RETRIEVAL_FEATURES = {"sentence_premise", "primary_override", "title_spans", "paragraph_context", "sentence_nli", "meaning_variants"}
QUANTEMP_LABELS = {"True": "SUPPORTS", "False": "REFUTES", "Conflicting": "CONFLICTING"}
VERDICT_LABELS = {
    "Mostly supported": "SUPPORTS",
    "Mostly refuted": "REFUTES",
    # FEVER counts a claim with any false part as refuted.
    "Mixed": "REFUTES",
    "Not enough evidence": NEI,
}


# ---------------------------------------------------------------- data

def _download(url, path):
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".part")
    with httpx.stream("GET", url, timeout=120, follow_redirects=True) as response:
        response.raise_for_status()
        with partial.open("wb") as handle:
            for chunk in response.iter_bytes():
                handle.write(chunk)
    partial.rename(path)
    return path


def stratified(examples, size, seed):
    """Same number of examples per label (as far as possible), fixed random seed."""
    by_label = {}
    for example in examples:
        by_label.setdefault(example["gold"], []).append(example)
    rng = random.Random(seed)
    per_label = -(-size // len(by_label))
    chosen = []
    for label in sorted(by_label):
        items = list(by_label[label])
        rng.shuffle(items)
        chosen.extend(items[:per_label])
    rng.shuffle(chosen)
    return chosen[:size]


def load_fever(numeric_only=False):
    path = _download(FEVER_DEV_URL, CACHE_DIR / "fever_shared_task_dev.jsonl")
    examples = []
    with path.open() as handle:
        for line in handle:
            row = json.loads(line)
            claim, label = row.get("claim"), row.get("label")
            if not claim or label not in ("SUPPORTS", "REFUTES", NEI):
                continue
            if numeric_only and not re.search(r"\d", claim):
                continue
            examples.append({"id": str(row["id"]), "claim": claim, "gold": label})
    return examples


def load_quantemp():
    claims_path = _download(QUANTEMP_CLAIMS_URL, CACHE_DIR / "quantemp" / "test_claims_quantemp.json")
    evidence_path = CACHE_DIR / "quantemp" / "bm25_top_100_claimdecomp.json"
    if not evidence_path.exists():
        archive = _download(QUANTEMP_EVIDENCE_URL, CACHE_DIR / "quantemp" / "bm25.zip")
        with zipfile.ZipFile(archive) as bundle:
            evidence_path.write_bytes(bundle.read("bm25_top_100_claimdecomp.json"))
    claims = json.loads(claims_path.read_text())
    evidence = json.loads(evidence_path.read_text())
    if len(evidence) != len(claims):
        raise RuntimeError("QuanTemp claims and evidence files do not line up.")
    examples = []
    for index, (row, found) in enumerate(zip(claims, evidence)):
        if found["claim"].strip() != row["claim"].strip():
            raise RuntimeError(f"QuanTemp evidence does not match claim {index}.")
        gold = QUANTEMP_LABELS.get(row["label"])
        if not gold:
            continue
        examples.append({
            "id": str(index),
            "claim": row["claim"],
            "gold": gold,
            "category": row["taxonomy_label"].strip(),
            "passages": [{"snippet": text} for text in found["docs"][:QUANTEMP_TOP_K]],
        })
    return examples


def load_dataset(name, size, seed):
    if name == "fever":
        examples = load_fever()
    elif name == "fever-numeric":
        examples = load_fever(numeric_only=True)
    elif name == "quantemp":
        examples = load_quantemp()
    else:
        raise ValueError(name)
    return stratified(examples, size, seed)


# ---------------------------------------------------------------- systems

def system_names(dataset):
    names = ["style", "basic", "full"]
    for feature in FEATURES:
        if dataset == "quantemp" and feature in RETRIEVAL_FEATURES:
            continue
        names.append(f"-{feature}")
    return names


def feature_flags(system):
    if system == "full":
        return {}
    if system == "basic":
        return {feature: False for feature in FEATURES}
    if system.startswith("-"):
        return {system[1:]: False}
    if system.startswith("no-"):
        return {system[3:]: False}
    raise ValueError(system)


def predict_style(example):
    fake_probability = detector._fake_probs([example["claim"]])[0]
    return ("REFUTES" if fake_probability >= 0.5 else "SUPPORTS"), {}


def predict_open(example):
    """Run the deployed pipeline (claim splitting, Wikipedia, checks) without the style model."""
    pairs = detector._claims_with_topics(example["claim"])
    if not pairs:
        pairs = [(example["claim"], "")]
    claims = [detector._verify_with_topic(claim, topic) for claim, topic in pairs]
    source_error = any(item.get("evidence_reason") == "source_error" for item in claims)
    label = VERDICT_LABELS[detector._overall_verdict(claims)]
    return label, {"source_error": source_error, "claims": len(claims)}


def predict_given(example):
    label, _ = detector.verify_with_evidence(example["claim"], example["passages"])
    if label == "UNCONFIRMED":
        label = NEI
    return label, {}


def predict(dataset, system, example):
    if system == "style":
        return predict_style(example)
    if dataset == "quantemp":
        return predict_given(example)
    return predict_open(example)


# ---------------------------------------------------------------- metrics

def macro_f1(gold, predicted, labels):
    scores = per_class(gold, predicted, labels)
    return sum(item["f1"] for item in scores.values()) / len(labels)


def per_class(gold, predicted, labels):
    result = {}
    for label in labels:
        tp = sum(g == label and p == label for g, p in zip(gold, predicted))
        fp = sum(g != label and p == label for g, p in zip(gold, predicted))
        fn = sum(g == label and p != label for g, p in zip(gold, predicted))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        result[label] = {"precision": precision, "recall": recall, "f1": f1}
    return result


def bootstrap_ci(gold, predicted, labels, seed, rounds=1000):
    """95% bootstrap confidence interval for macro F1."""
    rng = random.Random(seed)
    n = len(gold)
    samples = []
    for _ in range(rounds):
        picks = [rng.randrange(n) for _ in range(n)]
        samples.append(macro_f1([gold[i] for i in picks], [predicted[i] for i in picks], labels))
    samples.sort()
    return samples[int(0.025 * rounds)], samples[int(0.975 * rounds) - 1]


def score(gold, predicted, labels, seed):
    n = len(gold)
    covered = [(g, p) for g, p in zip(gold, predicted) if p != NEI]
    low, high = bootstrap_ci(gold, predicted, labels, seed)
    return {
        "n": n,
        "accuracy": sum(g == p for g, p in zip(gold, predicted)) / n,
        "macro_f1": macro_f1(gold, predicted, labels),
        "macro_f1_ci95": [low, high],
        "per_class": per_class(gold, predicted, labels),
        # Share of claims given a decisive answer, and accuracy on those.
        "coverage": len(covered) / n,
        "selective_accuracy": (
            sum(g == p for g, p in covered) / len(covered) if covered else 0.0
        ),
        "confusion": {
            g: dict(Counter(p for gg, p in zip(gold, predicted) if gg == g)) for g in labels
        },
    }


# ---------------------------------------------------------------- run

class _FailureCounter(logging.Handler):
    """Counts source failures the detector only logs (e.g. a rate-limited page extract)."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.count = 0

    def emit(self, record):
        if "failed" in record.getMessage():
            self.count += 1


def run(datasets, sizes, seed, out_dir, systems_filter=None):
    detector.warm_up()
    failures = _FailureCounter()
    detector.logger.addHandler(failures)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {"seed": seed, "quantemp_top_k": QUANTEMP_TOP_K, "datasets": {}}
    rows = []
    for dataset in datasets:
        examples = load_dataset(dataset, sizes[dataset], seed)
        labels = sorted({example["gold"] for example in examples})
        systems = [s for s in system_names(dataset) if not systems_filter or s in systems_filter]
        # "full" first: it fills the Wikipedia cache that the other systems reuse.
        systems.sort(key=lambda name: name != "full")
        results["datasets"][dataset] = {
            "labels": labels,
            "gold_distribution": dict(Counter(example["gold"] for example in examples)),
            "systems": {},
        }
        for system in systems:
            gold, predicted, errors = [], [], 0
            failures.count = 0
            started = time.perf_counter()
            flags = feature_flags(system) if system != "style" else {}
            with detector.features(**flags):
                for number, example in enumerate(examples, 1):
                    label, info = predict(dataset, system, example)
                    errors += bool(info.get("source_error"))
                    gold.append(example["gold"])
                    predicted.append(label)
                    rows.append({
                        "dataset": dataset,
                        "system": system,
                        "id": example["id"],
                        "category": example.get("category", ""),
                        "gold": example["gold"],
                        "predicted": label,
                        "claim": example["claim"],
                    })
                    if number % 10 == 0:
                        print(f"  {dataset} {system}: {number}/{len(examples)}", flush=True)
            elapsed = time.perf_counter() - started
            metrics = score(gold, predicted, labels, seed)
            metrics["seconds_per_claim"] = elapsed / len(examples)
            metrics["source_errors"] = errors + failures.count
            if dataset == "quantemp":
                metrics["by_category"] = {
                    category: score(
                        [g for g, e in zip(gold, examples) if e["category"] == category],
                        [p for p, e in zip(predicted, examples) if e["category"] == category],
                        labels, seed,
                    )["macro_f1"]
                    for category in sorted({e["category"] for e in examples})
                }
            results["datasets"][dataset]["systems"][system] = metrics
            _write(out_dir, results, rows)  # saved after every system: stopping loses nothing
            print(
                f"{dataset:14s} {system:18s} acc {metrics['accuracy']:.3f}  "
                f"macro-F1 {metrics['macro_f1']:.3f}  coverage {metrics['coverage']:.2f}  "
                f"{metrics['seconds_per_claim']:.1f}s/claim  source errors {metrics['source_errors']}",
                flush=True,
            )

    _write(out_dir, results, rows)
    return results


def _write(out_dir, results, rows):
    (out_dir / "results.json").write_text(json.dumps(results, indent=2))
    with (out_dir / "predictions.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]) if rows else ["dataset"])
        writer.writeheader()
        writer.writerows(rows)
    (out_dir / "results.md").write_text(markdown_report(results))


SYSTEM_TITLES = {
    "style": "Style classifier (baseline)",
    "basic": "NLI verifier, no improvements",
    "full": "**Verify AI (full)**",
    "-max_evidence": "  − max-evidence aggregation",
    "-sentence_premise": "  − best-sentence premises",
    "-direction_check": "  − direction (reversal) check",
    "-amount_check": "  − amount check",
    "-primary_override": "  − subject-article rule",
}


def markdown_report(results):
    lines = [
        "# Verify AI evaluation",
        "",
        f"Random seed {results['seed']}; stratified samples (equal claims per gold label). "
        "Macro F1 counts every gold label; a NOT ENOUGH INFO answer is wrong on QuanTemp, "
        "which has no such label. Coverage is the share of claims given a decisive answer.",
    ]
    for dataset, data in results["datasets"].items():
        systems = data["systems"]
        lines += [
            "",
            f"## {dataset} (n = {next(iter(systems.values()))['n']}, "
            f"labels: {', '.join(data['labels'])})",
            "",
            "| System | Accuracy | Macro F1 (95% CI) | Coverage | Selective acc. | s/claim |",
            "|---|---|---|---|---|---|",
        ]
        order = [name for name in SYSTEM_TITLES if name in systems]
        for name in order:
            m = systems[name]
            low, high = m["macro_f1_ci95"]
            lines.append(
                f"| {SYSTEM_TITLES[name]} | {m['accuracy']:.3f} | {m['macro_f1']:.3f} "
                f"({low:.3f}–{high:.3f}) | {m['coverage']:.2f} | {m['selective_accuracy']:.3f} "
                f"| {m['seconds_per_claim']:.2f} |"
            )
        errors = {name: m["source_errors"] for name, m in systems.items() if m["source_errors"]}
        if errors:
            lines += ["", f"Source errors (e.g. Wikipedia rate limits) per system: {errors}. "
                      "Re-run to fill the cache before reporting these numbers."]
        if dataset == "quantemp" and "full" in systems:
            lines += ["", "Macro F1 by QuanTemp category (full system): " + ", ".join(
                f"{category} {value:.3f}" for category, value in systems["full"]["by_category"].items()
            )]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--datasets", nargs="+", choices=DATASETS, default=list(DATASETS))
    parser.add_argument("--size", type=int, help="claims per dataset (default: 90/60/150)")
    parser.add_argument("--systems", nargs="+", help="only these systems, e.g. full basic style")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("eval_results"))
    parser.add_argument("--offline", action="store_true",
                        help="use only the local Wikipedia copy (no online API): reproducible, no rate limits")
    args = parser.parse_args()
    if args.offline:
        local = wikilocal.get()
        if local is None:
            parser.error("--offline needs the local Wikipedia copy: run build_wikipedia_index.py first")
        detector.WIKIPEDIA_ONLINE = False
        detector.WEB_SEARCH = False  # live web results change over time
        detector.FACTCHECK_KEY = None
        detector._gdelt_news = lambda query: ()  # no live news: every run sees the same evidence
        print(f"Offline: local Wikipedia snapshot {local.snapshot}, {local.pages:,} pages")
    if args.size is not None and not 3 <= args.size <= 3000:
        parser.error("--size must be between 3 and 3000")
    sizes = {name: args.size or DEFAULT_SIZES[name] for name in DATASETS}
    systems = [f"-{name[3:]}" if name.startswith("no-") else name for name in args.systems or []] or None
    run(args.datasets, sizes, args.seed, args.out, systems)
    print(f"\nWrote {args.out / 'results.md'}, results.json and predictions.csv")


if __name__ == "__main__":
    main()
