"""Tests for the ablation switches and the evaluation metrics (no models, no network)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import detector
import evaluate


@pytest.fixture(autouse=True)
def _clean_caches():
    detector._cached_nli_scores.cache_clear()
    yield
    detector._cached_nli_scores.cache_clear()


def scores(entailment, neutral, contradiction):
    return {"entailment": entailment, "neutral": neutral, "contradiction": contradiction}


def test_features_switch_and_restore():
    before = dict(detector.FEATURES)   # large_nli is off in mocked tests (conftest)
    with detector.features(amount_check=False, max_evidence=False):
        assert detector.FEATURES["amount_check"] is False
        assert detector.FEATURES["max_evidence"] is False
        assert detector.FEATURES["direction_check"] is True
    assert detector.FEATURES == before
    with pytest.raises(ValueError):
        with detector.features(no_such_feature=False):
            pass


def test_majority_vote_lets_neutral_passages_outvote_support():
    evidence = [scores(0.9, 0.05, 0.05), scores(0.1, 0.8, 0.1), scores(0.1, 0.8, 0.1)]
    assert detector._aggregate_stance(evidence)[0] == "SUPPORTS"
    with detector.features(max_evidence=False):
        assert detector._aggregate_stance(evidence)[0] == "NOT ENOUGH INFO"


def test_majority_vote_tie_is_not_enough_info():
    evidence = [scores(0.9, 0.05, 0.05), scores(0.05, 0.05, 0.9)]
    with detector.features(max_evidence=False):
        assert detector._aggregate_stance(evidence)[0] == "NOT ENOUGH INFO"


def test_verify_with_evidence_uses_amount_check(monkeypatch):
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: scores(0.1, 0.8, 0.1))
    claim = "Tectonic plates move several meters per year."
    passages = [{"snippet": "Tectonic plates move at speeds of a few centimetres per year."}]
    with detector.features(amount_check=False):
        assert detector.verify_with_evidence(claim, passages)[0] == "NOT ENOUGH INFO"
    assert detector.verify_with_evidence(claim, passages)[0] == "REFUTES"


def test_verify_with_evidence_without_passages():
    assert detector.verify_with_evidence("Water boils at 100 C.", [{"snippet": " "}]) == (
        "NOT ENOUGH INFO", 0.0,
    )


def test_sentence_premise_switch_uses_page_intro():
    extract = ("Alpha is a letter. " * 80) + "Paris is the capital of France."
    _, premise = detector._best_page_passage("Paris is the capital of France.", "Paris", extract)
    assert premise == "Paris is the capital of France."
    with detector.features(sentence_premise=False):
        _, intro = detector._best_page_passage("Paris is the capital of France.", "Paris", extract)
    assert intro == extract[: detector.INTRO_CHARS]


def test_scores_and_coverage():
    gold = ["SUPPORTS", "REFUTES", "SUPPORTS", "REFUTES"]
    predicted = ["SUPPORTS", "REFUTES", evaluate.NEI, "SUPPORTS"]
    result = evaluate.score(gold, predicted, ["REFUTES", "SUPPORTS"], seed=1)
    assert result["accuracy"] == 0.5
    assert result["coverage"] == 0.75
    assert result["selective_accuracy"] == pytest.approx(2 / 3)
    assert result["per_class"]["SUPPORTS"] == pytest.approx(
        {"precision": 0.5, "recall": 0.5, "f1": 0.5}
    )
    low, high = result["macro_f1_ci95"]
    assert 0 <= low <= result["macro_f1"] <= high <= 1


def test_stratified_sample_is_balanced_and_repeatable():
    examples = [{"gold": label, "id": str(i)} for i, label in enumerate("ABC" * 20)]
    first = evaluate.stratified(examples, 9, seed=7)
    assert [e["id"] for e in first] == [e["id"] for e in evaluate.stratified(examples, 9, seed=7)]
    assert sorted(e["gold"] for e in first) == list("AAABBBCCC")


def test_systems_skip_retrieval_features_for_given_evidence():
    assert "-sentence_premise" in evaluate.system_names("fever")
    assert "-sentence_premise" not in evaluate.system_names("quantemp")
    assert evaluate.feature_flags("basic") == {name: False for name in detector.FEATURES}
    assert evaluate.feature_flags("-amount_check") == {"amount_check": False}


def test_open_prediction_maps_overall_verdict(monkeypatch):
    monkeypatch.setattr(detector, "_claims_with_topics", lambda text: [(text, "")])
    monkeypatch.setattr(detector, "_verify_with_topic", lambda claim, topic: {"label": "REFUTES"})
    label, info = evaluate.predict_open({"claim": "The Moon is made of cheese."})
    assert label == "REFUTES"
    assert info["source_error"] is False


def test_markdown_report_lists_systems():
    metrics = evaluate.score(["SUPPORTS", "REFUTES"], ["SUPPORTS", "REFUTES"],
                             ["REFUTES", "SUPPORTS"], seed=1)
    metrics.update(seconds_per_claim=0.5, source_errors=0)
    report = evaluate.markdown_report({
        "seed": 42,
        "datasets": {"fever": {"labels": ["REFUTES", "SUPPORTS"], "systems": {"full": metrics}}},
    })
    assert "Verify AI (full)" in report and "1.000" in report
