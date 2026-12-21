"""Build NLI training pairs from FEVER *training* claims, using Verify AI's own evidence finder.

The off-the-shelf NLI model was trained on clean, hand-picked evidence. On the live site it
sees the passages our retriever pulls from today's Wikipedia instead, and that mismatch is
where many answers go wrong. This script runs the real retrieval (offline, local Wikipedia)
for FEVER training claims and records every (premise, claim) pair the model would be asked
to judge. Each pair gets a label only when it can be trusted:

* SUPPORTS / REFUTES claim, premise covers a gold evidence set  -> the claim's label
* SUPPORTS / REFUTES claim, premise does not cover the evidence  -> asked to a teacher (the large
  NLI model): kept with the claim's label if the teacher agrees with FEVER at >= 0.9, kept as
  NOT ENOUGH INFO if the teacher is >= 0.9 sure the passage decides nothing, otherwise skipped
* NOT ENOUGH INFO claim                                         -> NOT ENOUGH INFO
* the gold evidence text itself (from FEVER)                     -> the claim's label

Only FEVER *train* claims are used; the dev claims (our tuning and test sets) are never read.

Usage (from backend/):
    python training/build_nli_pairs.py --fever-train train.jsonl --gold gold_train.jsonl \
        --out pairs.jsonl --claims 15000
Writes one JSON object per line: {"premise", "hypothesis", "label", "claim_id", "kind"}.
The run can be stopped and resumed: claims already in --out are skipped.
"""
import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LABELS = ("SUPPORTS", "REFUTES", "NOT ENOUGH INFO")
COVERAGE = 0.7          # share of an evidence sentence's content words the premise must contain
PREMISES_PER_CLAIM = 4  # keeps one claim with many passages from dominating
TEACHER_SURE = 0.9
STOP = set("""a an the and or but of in on at to for from by with as is are was were be been being
this that these those it its he she his her they their them who whom which what when where
also has have had not no into than then there here about after before over under such""".split())

_PTB = {"-LRB-": "(", "-RRB-": ")", "-LSB-": "[", "-RSB-": "]", "-LCB-": "{", "-RCB-": "}",
        "-COLON-": ":", "``": '"', "''": '"', "--": "-"}


def clean_fever(text):
    """FEVER's tokenised Wikipedia text -> ordinary text."""
    for token, plain in _PTB.items():
        text = text.replace(token, plain)
    text = re.sub(r"\s+([.,;:!?%)\]'])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def content_words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 and w not in STOP}


def covers(premise, sentences):
    """True if the premise contains (most of the words of) every sentence of one evidence set."""
    words = content_words(premise)
    for sentence in sentences:
        needed = content_words(sentence)
        if needed and len(needed & words) / len(needed) < COVERAGE:
            return False
    return True


def load_gold(path):
    """claim id -> list of evidence sets, each a list of cleaned sentences."""
    gold = {}
    for line in open(path):
        row = json.loads(line)
        sentences = [clean_fever(ev[2]) for ev in row["evidence"] if len(ev) > 2 and ev[2]]
        if sentences:
            gold.setdefault(int(row["original_id"]), []).append(sentences)
    return gold


def sample_claims(path, n, seed):
    rows = [json.loads(line) for line in open(path)]
    by_label = {label: [r for r in rows if r["label"] == label] for label in LABELS}
    rng = random.Random(seed)
    picked = []
    for label in LABELS:
        rng.shuffle(by_label[label])
        picked += by_label[label][: n // len(LABELS)]
    rng.shuffle(picked)
    return picked


def teacher_scores(detector, pairs):
    """Large-model probabilities for (premise, hypothesis) pairs, or None if it can't load."""
    classifier = detector._large_nli_classifier()
    if classifier is None or not pairs:
        return None
    outputs = classifier([{"text": p, "text_pair": h} for p, h in pairs],
                         truncation=True, max_length=512, batch_size=8)
    results = []
    for output in outputs:
        output = output if isinstance(output, list) else [output]
        scores = {label: 0.0 for label in LABELS}
        for item in output:
            scores[detector._nli_label(item["label"], classifier)] = float(item["score"])
        results.append(scores)
    return results


def capture_premises(detector, evaluate, claim):
    """Run the deployed retrieval for one claim; return the (premise, hypothesis) pairs the NLI
    model would score (the hypothesis is the claim as the pipeline rewrites it).

    The model itself is replaced by a neutral stub, so every fallback source is tried and the
    run is fast; only the (premise, hypothesis) pairs are kept."""
    seen = []
    neutral = {"entailment": 0.0, "neutral": 1.0, "contradiction": 0.0}

    def record(premise, hypothesis):
        if (premise, hypothesis) not in seen:
            seen.append((premise, hypothesis))
        return dict(neutral)

    detector._nli_scores = record
    detector._nli_batch = lambda premises, hypothesis: [record(p, hypothesis) for p in premises]
    evaluate.predict_open({"claim": claim})
    return seen


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fever-train", required=True)
    parser.add_argument("--gold", required=True, help="copenlu/fever_gold_evidence train.jsonl")
    parser.add_argument("--out", required=True)
    parser.add_argument("--claims", type=int, default=15000)
    parser.add_argument("--seed", type=int, default=13)
    parser.add_argument("--no-teacher", action="store_true", help="skip uncovered passages instead")
    args = parser.parse_args()

    import detector
    import evaluate
    import wikilocal

    detector.WIKIPEDIA_ONLINE = False
    detector.WEB_SEARCH = False
    detector.FACTCHECK_KEY = None
    detector._gdelt_news = lambda query: ()
    if wikilocal.get() is None:
        sys.exit("The local Wikipedia copy is needed (offline retrieval).")

    gold = load_gold(args.gold)
    claims = sample_claims(args.fever_train, args.claims, args.seed)
    out_path = Path(args.out)
    done = set()
    if out_path.exists():
        done = {json.loads(line)["claim_id"] for line in open(out_path)}
    print(f"{len(claims)} claims sampled, {len(done)} already done", flush=True)

    counts = {label: 0 for label in LABELS}
    skipped = 0
    started = time.time()
    with open(out_path, "a") as out:
        for i, row in enumerate(claims, 1):
            claim_id, label, claim = row["id"], row["label"], row["claim"]
            if claim_id in done:
                continue
            pairs = []   # (premise, hypothesis, label, kind)
            evidence_sets = gold.get(claim_id, [])
            if label != "NOT ENOUGH INFO":
                for sentences in evidence_sets[:1]:
                    pairs.append((" ".join(sentences), claim, label, "gold"))
            try:
                premises = capture_premises(detector, evaluate, claim)
            except Exception as exc:  # noqa: BLE001 - one bad claim must not stop a long run
                print(f"claim {claim_id} failed: {exc}", flush=True)
                premises = []
            kept = 0
            uncovered = []
            for premise, hypothesis in premises:
                if kept >= PREMISES_PER_CLAIM:
                    break
                if label == "NOT ENOUGH INFO":
                    pairs.append((premise, hypothesis, label, "retrieved"))
                    kept += 1
                elif any(covers(premise, sentences) for sentences in evidence_sets):
                    pairs.append((premise, hypothesis, label, "retrieved"))
                    kept += 1
                else:
                    uncovered.append((premise, hypothesis))
            uncovered = uncovered[: max(0, PREMISES_PER_CLAIM - kept)]
            taught = None if args.no_teacher else teacher_scores(detector, uncovered)
            for index, (premise, hypothesis) in enumerate(uncovered):
                scores = taught[index] if taught else {}
                if scores.get(label, 0) >= TEACHER_SURE:
                    pairs.append((premise, hypothesis, label, "teacher"))
                elif scores.get("NOT ENOUGH INFO", 0) >= TEACHER_SURE:
                    pairs.append((premise, hypothesis, "NOT ENOUGH INFO", "teacher"))
                else:
                    skipped += 1
            for premise, hypothesis, pair_label, kind in pairs:
                out.write(json.dumps({"premise": premise, "hypothesis": hypothesis, "label": pair_label,
                                      "claim_id": claim_id, "kind": kind}) + "\n")
                counts[pair_label] += 1
            out.flush()
            if i % 200 == 0:
                rate = (time.time() - started) / max(1, i - len(done))
                print(f"{i}/{len(claims)} claims  pairs {counts}  skipped {skipped}  {rate:.2f}s/claim",
                      flush=True)
    print(f"done: pairs {counts}, skipped {skipped}", flush=True)


if __name__ == "__main__":
    main()
