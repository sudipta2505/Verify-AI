import json

from training import build_nli_pairs as pairs


def test_clean_fever_restores_brackets_and_spacing():
    raw = "Guyana -LRB- officially the Co-operative Republic -RRB- is a country in South America ."
    assert pairs.clean_fever(raw) == "Guyana (officially the Co-operative Republic) is a country in South America."


def test_covers_needs_most_words_of_every_evidence_sentence():
    premise = "Guyana, officially the Co-operative Republic of Guyana, is a country in South America."
    assert pairs.covers(premise, ["Guyana is a country in South America."])
    assert not pairs.covers(premise, ["Guyana is a country in South America.",
                                      "Its capital Georgetown lies on the Demerara River."])
    assert not pairs.covers("Guyana is part of the Guianas.", ["Guyana is a country in South America."])


def test_load_gold_groups_evidence_sets_by_claim(tmp_path):
    path = tmp_path / "gold.jsonl"
    rows = [{"original_id": 7, "evidence": [["Guyana", "0", "Guyana is in South America ."]]},
            {"original_id": 7, "evidence": [["Guyana", "3", "It borders Brazil ."]]},
            {"original_id": 9, "evidence": []}]
    path.write_text("\n".join(json.dumps(r) for r in rows))
    gold = pairs.load_gold(path)
    assert gold == {7: [["Guyana is in South America."], ["It borders Brazil."]]}


def test_sample_claims_is_balanced_and_repeatable(tmp_path):
    path = tmp_path / "train.jsonl"
    labels = ["SUPPORTS"] * 10 + ["REFUTES"] * 10 + ["NOT ENOUGH INFO"] * 10
    path.write_text("\n".join(json.dumps({"id": i, "label": label, "claim": f"c{i}"})
                              for i, label in enumerate(labels)))
    first = pairs.sample_claims(path, 9, seed=1)
    assert [r["id"] for r in first] == [r["id"] for r in pairs.sample_claims(path, 9, seed=1)]
    assert sorted(r["label"] for r in first).count("REFUTES") == 3


def test_nli_model_setting_resolves_folder_inside_backend(tmp_path):
    import detector

    assert detector._resolve_nli_model("") == detector.DEFAULT_NLI_MODEL
    assert detector._resolve_nli_model(None) == detector.DEFAULT_NLI_MODEL
    assert detector._resolve_nli_model("someone/model") == "someone/model"
    assert detector._resolve_nli_model(str(tmp_path)) == str(tmp_path)
    assert detector._resolve_nli_model("tests").endswith("backend/tests")


def test_wikipedia_passages_use_the_wikipedia_model(monkeypatch):
    import detector

    monkeypatch.setattr(detector, "WIKI_NLI_MODEL", "wiki-model")
    seen = []

    def fake_cached(premise, hypothesis, model=None):
        seen.append((premise, detector._active_nli_model()))
        return (("entailment", 0.9), ("neutral", 0.05), ("contradiction", 0.05))

    monkeypatch.setattr(detector, "_cached_nli_scores", fake_cached)
    detector._NLI_MEMO.clear()
    retrieved = [{"source": "Wikipedia: Guyana", "url": "", "snippet": "Guyana is in South America."},
                 {"source": "BBC News", "url": "", "snippet": "Guyana held elections in South America."}]
    detector._score_passages("Guyana is in South America.", retrieved)
    models = dict(seen)
    assert models["Guyana is in South America."] == "wiki-model"
    assert models["Guyana held elections in South America."] == detector.NLI_MODEL
    assert detector._active_nli_model() == detector.NLI_MODEL   # reset after scoring


def test_wikipedia_model_off_by_default():
    import detector

    with_wiki = detector._scored_as({"source": "Wikipedia: X"}, detector._active_nli_model)
    assert with_wiki == (detector.WIKI_NLI_MODEL or detector.NLI_MODEL)
