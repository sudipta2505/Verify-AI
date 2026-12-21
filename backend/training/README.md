# Phase 2: fine-tuning the evidence-checking model

The site's NLI model (DeBERTa-v3-base, trained on MNLI, FEVER and ANLI) learned from clean,
hand-picked evidence. On the live site it judges the passages our retriever pulls from today's
Wikipedia instead. This folder teaches it that kind of passage, using only free tools.

Only FEVER **training** claims are used. The FEVER dev claims, which hold our tuning and test
sets, are never read, so the evaluation numbers stay honest.

## 1. Build training pairs (on the Mac, about 3–4 hours, runs in the background)

Inputs:

- FEVER `train.jsonl` from https://fever.ai/download/fever/train.jsonl
- gold evidence text: `train.jsonl` from the Hugging Face dataset `copenlu/fever_gold_evidence`

```bash
cd backend
LARGE_NLI=1 nice -n 10 python training/build_nli_pairs.py \
    --fever-train fever_train.jsonl --gold gold_train.jsonl --out pairs.jsonl --claims 12000
```

The script runs the real offline retrieval for each claim and keeps the passages it finds. A
passage gets a label only when that label can be trusted:

| Case | Label |
|---|---|
| The passage contains a gold evidence set for a true or false claim | the claim's FEVER label |
| The passage lacks the evidence; the large model is ≥ 0.9 sure and agrees with FEVER | the claim's FEVER label |
| The passage lacks the evidence; the large model is ≥ 0.9 sure it decides nothing | NOT ENOUGH INFO |
| Any other passage | skipped |
| A passage retrieved for a NOT ENOUGH INFO claim | NOT ENOUGH INFO |
| FEVER's own gold evidence | the claim's FEVER label |

If the run stops, start it again with the same command: it resumes where it left off.

## 2. Train on a free GPU (about 1 hour)

1. Open `Verify_AI_train_NLI.ipynb` in Google Colab (File > Upload notebook).
2. Choose Runtime > Change runtime type > T4 GPU, then Runtime > Run all.
3. Upload `pairs.jsonl` when asked.

The notebook prints macro F1 on held-out pairs before and after training. At the end it
downloads `verify-ai-nli.zip`. On Kaggle, turn on GPU T4 and Internet, and add `pairs.jsonl`
as a dataset.

Don't train on a Mac. Apple's MPS backend corrupts DeBERTa's weights, so `train_nli.py` falls
back to the CPU there, which is far too slow for a full run.

## 3. Use it

1. Unzip the download into `backend/nli_models/`. You should get `backend/nli_models/verify-ai-nli/`. Git ignores this folder.
2. Add this line to `backend/.env`:

   ```
   WIKI_NLI_MODEL=nli_models/verify-ai-nli
   ```

   The trained model then judges Wikipedia passages only. News and web snippets keep the standard
   model, because the trained model never saw that kind of text. On QuanTemp's web evidence it
   answered only 12% of tuning claims, against 44% for the standard model.
3. Measure it on the tuning claims first, then once on the test claims, using
   `evaluate.py --offline`.
4. Publish only if it helps.

To switch back, remove the `.env` line. Use `NLI_MODEL=` only to replace the standard model
everywhere, which isn't recommended for this model.

## Results (December 2026)

Pair-level, on 2,184 held-out training pairs from unseen claims (part of their labels come from the teacher):

| | Accuracy | Macro F1 |
|---|---|---|
| Before training | 81.0% | 0.808 |
| After training | 88.0% | 0.878 |

End to end, macro F1:

| Claims | Before | After |
|---|---|---|
| FEVER tuning (300) | 0.648 | 0.706 |
| QuanTemp tuning (300) | 0.169 | 0.169 (unchanged with routing; 0.084 if the trained model judged web text too) |

Held-out test, 500 claims per dataset, measured once, macro F1 (right-when-answering in brackets):

| Dataset | Standard model | Routing (live since 20 Dec 2026) |
|---|---|---|
| FEVER | 0.620 (67%) | **0.660 (82%)** |
| FEVER-numeric | 0.598 (66%) | **0.613 (72%)** |
| QuanTemp | 0.176 (39%) | 0.176 (39%), unchanged |
