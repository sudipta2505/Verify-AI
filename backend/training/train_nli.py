"""Fine-tune Verify AI's NLI model on pairs from build_nli_pairs.py (run on a free GPU).

Starts from the model the site already uses (DeBERTa-v3-base, trained on MNLI/FEVER/ANLI)
and teaches it the kind of passages our retriever actually finds. A low learning rate and
two epochs keep what it already knows; the gold FEVER evidence pairs anchor it.

Works on Google Colab (Runtime > Change runtime type > T4 GPU) or a Kaggle notebook with a
GPU and internet on. Upload pairs.jsonl, then:
    python train_nli.py --pairs pairs.jsonl --out verify-ai-nli
About 45-75 minutes on a T4 for ~40k pairs. The result is a folder (about 700 MB) that the
backend loads with NLI_MODEL=<path to the folder>.
"""
import argparse
import collections
import json
import random

import numpy as np
import torch
from torch.utils.data import Dataset
from transformers import (AutoModelForSequenceClassification, AutoTokenizer, Trainer,
                          TrainingArguments, set_seed)

BASE_MODEL = "MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli"
OUR_TO_NLI = {"SUPPORTS": "entailment", "NOT ENOUGH INFO": "neutral", "REFUTES": "contradiction"}


def load_pairs(path, seed, val_share=0.05, max_nei_ratio=1.3):
    rows = [json.loads(line) for line in open(path)]
    claims = sorted({row["claim_id"] for row in rows})
    random.Random(seed).shuffle(claims)
    val_claims = set(claims[: int(len(claims) * val_share)])   # split by claim: no leakage
    train = [r for r in rows if r["claim_id"] not in val_claims]
    val = [r for r in rows if r["claim_id"] in val_claims]
    # Too many "doesn't decide" pairs would make the model shy of answering.
    counts = collections.Counter(r["label"] for r in train)
    cap = int(max_nei_ratio * max(counts["SUPPORTS"], counts["REFUTES"]))
    nei = [r for r in train if r["label"] == "NOT ENOUGH INFO"]
    random.Random(seed).shuffle(nei)
    train = [r for r in train if r["label"] != "NOT ENOUGH INFO"] + nei[:cap]
    random.Random(seed).shuffle(train)
    return train, val


class Pairs(Dataset):
    def __init__(self, rows, tokenizer, label2id, max_length):
        self.rows, self.tokenizer, self.label2id, self.max_length = rows, tokenizer, label2id, max_length

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        row = self.rows[index]
        item = self.tokenizer(row["premise"], row["hypothesis"], truncation="only_first",
                              max_length=self.max_length)
        item["labels"] = self.label2id[OUR_TO_NLI[row["label"]]]
        return item


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", default="pairs.jsonl")
    parser.add_argument("--out", default="verify-ai-nli")
    parser.add_argument("--base", default=BASE_MODEL)
    parser.add_argument("--epochs", type=float, default=2)
    parser.add_argument("--lr", type=float, default=1e-5)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--max-length", type=int, default=320)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-steps", type=int, default=-1, help="for a quick smoke test")
    parser.add_argument("--no-fp16", action="store_true", help="if the loss turns into nan on the GPU")
    parser.add_argument("--limit", type=int, default=0, help="use only this many pairs (smoke test)")
    args = parser.parse_args()
    set_seed(args.seed)
    cuda = torch.cuda.is_available()
    use_cpu = not cuda           # never Apple's MPS backend: it corrupts DeBERTa's weights
    fp16 = cuda and not args.no_fp16
    print("device:", torch.cuda.get_device_name(0) if cuda else "CPU (slow: use a GPU runtime)")

    tokenizer = AutoTokenizer.from_pretrained(args.base)
    # .float(): the checkpoint is stored in half precision, and newer transformers keep that;
    # mixed-precision training needs full-precision weights ("Attempting to unscale FP16 gradients").
    model = AutoModelForSequenceClassification.from_pretrained(args.base).float()
    label2id = {name.lower(): i for name, i in model.config.label2id.items()}
    train_rows, val_rows = load_pairs(args.pairs, args.seed)
    if args.limit:
        train_rows, val_rows = train_rows[: args.limit], val_rows[: max(8, args.limit // 4)]
    print("train", len(train_rows), collections.Counter(r["label"] for r in train_rows))
    print("val", len(val_rows), collections.Counter(r["label"] for r in val_rows))
    train_set = Pairs(train_rows, tokenizer, label2id, args.max_length)
    val_set = Pairs(val_rows, tokenizer, label2id, args.max_length)

    def metrics(prediction):
        predicted = np.argmax(prediction.predictions, axis=-1)
        gold = prediction.label_ids
        per_label = {}
        for name, i in label2id.items():
            tp = int(((predicted == i) & (gold == i)).sum())
            precision = tp / max(1, int((predicted == i).sum()))
            recall = tp / max(1, int((gold == i).sum()))
            per_label[name] = 2 * precision * recall / max(1e-9, precision + recall)
        return {"accuracy": float((predicted == gold).mean()),
                "macro_f1": float(np.mean(list(per_label.values()))),
                **{f"f1_{name}": value for name, value in per_label.items()}}

    def evaluate_base():
        """Score the untouched model on the same validation pairs, for comparison."""
        trainer = Trainer(model=model, args=TrainingArguments(output_dir="tmp_eval", report_to=[],
                          per_device_eval_batch_size=args.batch * 2, use_cpu=use_cpu,
                          fp16=fp16),
                          eval_dataset=val_set, processing_class=tokenizer, compute_metrics=metrics)
        return trainer.evaluate()

    print("before training:", evaluate_base())
    total_steps = args.max_steps if args.max_steps > 0 else int(len(train_set) / args.batch * args.epochs)
    training = TrainingArguments(
        output_dir="checkpoints", num_train_epochs=args.epochs, learning_rate=args.lr,
        per_device_train_batch_size=args.batch, per_device_eval_batch_size=args.batch * 2,
        warmup_steps=max(1, total_steps // 10), weight_decay=0.01, lr_scheduler_type="linear",
        eval_strategy="steps", eval_steps=500, save_strategy="steps", save_steps=500,
        save_total_limit=2, load_best_model_at_end=True, metric_for_best_model="macro_f1",
        logging_steps=100, max_steps=args.max_steps, use_cpu=use_cpu, fp16=fp16, report_to=[], seed=args.seed,
    )
    trainer = Trainer(model=model, args=training, train_dataset=train_set, eval_dataset=val_set,
                      processing_class=tokenizer, compute_metrics=metrics)
    trainer.train()
    print("after training:", trainer.evaluate())
    trainer.save_model(args.out)
    tokenizer.save_pretrained(args.out)
    print("saved to", args.out)


if __name__ == "__main__":
    main()
