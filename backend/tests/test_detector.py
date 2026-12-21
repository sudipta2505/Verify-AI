import os
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import detector
import evaluate


@pytest.fixture(autouse=True)
def _reset_gdelt_cooldown(monkeypatch, request):
    # The GDELT tests below exercise GDELT itself; it is off by default (GDELT=1 turns it on).
    monkeypatch.setattr(detector, "GDELT_ENABLED", True)
    detector._gdelt_down_until = 0.0
    detector._cached_nli_scores.cache_clear()
    if "real_model" not in request.node.name:
        # Mocked tests never touch the disk cache; live tests may use it (fewer HTTP 429s).
        monkeypatch.setattr(detector, "_wikipedia_cache", None)
    yield
    detector._gdelt_down_until = 0.0


def nli_scores(label, score):
    """Mocked NLI probabilities with `score` on `label` and the rest split evenly."""
    key = {"SUPPORTS": "entailment", "REFUTES": "contradiction", "NOT ENOUGH INFO": "neutral"}[label]
    scores = {name: (1 - score) / 2 for name in ("entailment", "neutral", "contradiction")}
    scores[key] = score
    return scores



def test_extract_claims_skips_questions_and_opinions_and_caps_at_five():
    text = (
        "Is the Earth round? I think this is wonderful. "
        "Earth is the third planet from the Sun. "
        "The Moon orbits Earth. Mars has two moons. "
        "Jupiter has 95 known moons. Saturn has rings. "
        "Uranus has 28 known moons."
    )

    claims = detector.extract_claims(text)

    assert len(claims) == 5
    assert all(not claim.endswith("?") for claim in claims)
    assert not any("I think" in claim for claim in claims)
    assert claims[-1] == "Saturn has rings."
    assert "Uranus has 28 known moons." not in claims


def test_wikipedia_retrieval_is_cached_and_returns_ranked_sentences(monkeypatch):
    calls = []

    class Response:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        params = kwargs["params"]
        if params.get("list") == "search":
            return Response({"query": {"search": [
                {"title": "First", "pageid": 1},
                {"title": "Second", "pageid": 2},
                {"title": "Third", "pageid": 3},
            ]}})
        pages = {
            "3": {"title": "Third", "pageid": 3, "fullurl": "https://en.wikipedia.org/wiki/Third",
                  "extract": "Earth facts include the third passage about the planet Earth."},
            "1": {"title": "First", "pageid": 1, "fullurl": "https://en.wikipedia.org/wiki/First",
                  "extract": "Earth facts include the first passage about the planet Earth."},
            "2": {"title": "Second", "pageid": 2, "fullurl": "https://en.wikipedia.org/wiki/Second",
                  "extract": "Earth facts include the second passage about the planet Earth."},
        }
        # Like the real API, one full extract per request.
        return Response({"query": {"pages": {params["pageids"]: pages[params["pageids"]]}}})

    detector._cached_wikipedia.cache_clear()
    detector._cached_wikipedia_search.cache_clear()
    detector._cached_wikipedia_page_extract.cache_clear()
    monkeypatch.setattr(detector.httpx, "get", fake_get)
    monkeypatch.setitem(detector.FEATURES, "sentence_nli", False)   # about fetching, not scoring

    first = detector._cached_wikipedia("Earth facts")
    second = detector._cached_wikipedia("Earth facts")

    assert first == second
    assert [item[0] for item in first] == ["First", "Second", "Third"]
    # One search plus one extract request per page; the second lookup is fully cached.
    assert len(calls) == 4
    assert [call[1]["params"].get("pageids") for call in calls[1:]] == ["1", "2", "3"]
    assert all(call[1]["timeout"] == detector.SOURCE_TIMEOUT for call in calls)


def test_wikipedia_query_uses_entities_and_key_terms_not_full_claim():
    claim = (
        "The Eiffel Tower (completed in 1889) is 330 meters tall, "
        "weighs 10,100 tons, and serves as a broadcast tower."
    )

    query = detector._build_retrieval_query(claim)

    assert "Eiffel Tower" in query
    assert "1889" in query
    assert "completed" not in query
    assert "weighs" not in query
    assert "serves" not in query
    assert len(query) < len(claim)
    assert query != claim


def test_compound_claim_splits_parenthetical_dates_and_numeric_facts():
    claims = detector.extract_claims(
        "The Eiffel Tower (completed in 1889) is 330 meters tall, "
        "weighs 10,100 tons, and serves as a broadcast tower."
    )

    assert len(claims) == 4
    assert any("completed in 1889" in claim for claim in claims)
    assert any("330 meters tall" in claim for claim in claims)
    assert any("10,100 tons" in claim for claim in claims)
    assert any("serves as a broadcast tower" in claim for claim in claims)


def test_wikipedia_retries_entity_only_query_when_first_search_is_empty(monkeypatch):
    searches = []

    def search(query):
        searches.append(query)
        if query != "Eiffel Tower":
            return ()
        return (("Eiffel Tower", "https://en.wikipedia.org/?curid=1", "1"),)

    monkeypatch.setattr(detector, "_cached_wikipedia_search", search)
    monkeypatch.setattr(detector, "_cached_wikipedia_page_extracts", lambda _ids: ((
        "1",
        "Eiffel Tower",
        "https://en.wikipedia.org/wiki/Eiffel_Tower",
        "The Eiffel Tower is a wrought-iron lattice tower in Paris, France.",
    ),))

    detector._cached_wikipedia.cache_clear()
    evidence = detector._cached_wikipedia("The Eiffel Tower is 330 meters tall.")

    assert len(searches) == 2
    assert searches[0] != "Eiffel Tower"
    assert searches[1] == "Eiffel Tower"
    assert evidence[0][0] == "Eiffel Tower"
    assert evidence[0][2] == "The Eiffel Tower is a wrought-iron lattice tower in Paris, France."


def test_normalize_claim_strips_honorific_resolves_name_and_fixes_grammar(monkeypatch):
    searches = []

    def search(name):
        searches.append(name)
        return (("Narendra Modi", "https://en.wikipedia.org/?curid=1"),)

    monkeypatch.setattr(detector, "_cached_wikipedia_search", search)

    normalized = detector.normalize_claim("PM Modi Ji have died.")

    assert normalized == "Narendra Modi has died."
    assert searches == ["PM Modi"]


def test_gdelt_news_search_is_cached_and_uses_one_week_timeout(monkeypatch):
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"articles": [{
                "title": "Latest report",
                "url": "https://news.example/latest",
                "domain": "news.example",
                "seendate": "20261215T120000Z",
            }]}

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    detector._cached_gdelt_news.cache_clear()
    monkeypatch.setattr(detector.httpx, "get", fake_get)

    first = detector._cached_gdelt_news('"Narendra Modi"')
    second = detector._cached_gdelt_news('"Narendra Modi"')

    assert first == second
    assert first[0] == (
        "Latest report", "https://news.example/latest", "news.example",
        "20261215T120000Z",
    )
    assert calls[0][1]["params"]["mode"] == "artlist"
    assert calls[0][1]["params"]["timespan"] == "1week"
    assert calls[0][1]["params"]["sort"] == "datedesc"
    assert calls[0][1]["timeout"] == detector.GDELT_TIMEOUT
    assert len(calls) == 1


def test_evidence_retrieval_combines_gdelt_fact_checks_and_wikipedia(monkeypatch):
    monkeypatch.setattr(detector, "FACTCHECK_KEY", "test-key")
    monkeypatch.setattr(
        detector,
        "_cached_fact_checks",
        lambda _claim: ((
            "Claim", "Fact Check Publisher", "False", "https://factcheck.example/",
            "Fact check passage",
        ),),
    )
    monkeypatch.setattr(
        detector,
        "_cached_wikipedia",
        lambda _claim: ((
            "Example",
            "https://en.wikipedia.org/?curid=1",
            "Wikipedia passage",
        ),),
    )
    monkeypatch.setattr(
        detector,
        "_cached_gdelt_news",
        lambda _query: ((
            "Recent news headline",
            "https://news.example/article",
            "news.example",
            "20261215T120000Z",
        ),),
    )

    evidence = detector._retrieve_evidence("Example claim")

    assert [item["source"] for item in evidence] == [
        "GDELT: news.example", "Fact Check Publisher", "Wikipedia: Example",
    ]
    assert evidence[0]["snippet"] == "Recent news headline"


def test_google_fact_check_lookup_is_cached_and_returns_review_metadata(monkeypatch):
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"claims": [{
                "text": "Test claim",
                "claimReview": [{
                    "publisher": {"name": "Example Review"},
                    "textualRating": "True",
                    "url": "https://example.test/review",
                }],
            }]}

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    detector._cached_fact_checks.cache_clear()
    monkeypatch.setattr(detector, "FACTCHECK_KEY", "test-key")
    monkeypatch.setattr(detector.httpx, "get", fake_get)

    first = detector._cached_fact_checks("Test claim")
    second = detector._cached_fact_checks("Test claim")

    assert first == second
    assert first[0][:4] == (
        "Test claim", "Example Review", "True", "https://example.test/review"
    )
    assert calls[0][1]["params"]["key"] == "test-key"
    assert calls[0][1]["timeout"] == detector.SOURCE_TIMEOUT
    assert len(calls) == 1


def test_source_failure_is_logged_as_no_evidence(monkeypatch):
    def fail(_claim):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(detector, "FACTCHECK_KEY", None)
    monkeypatch.setattr(detector, "_cached_gdelt_news", lambda _query: ())
    monkeypatch.setattr(detector, "_cached_wikipedia", fail)

    evidence = detector._retrieve_evidence("A checkable claim")
    assert evidence == []
    assert evidence.source_error


def test_source_timeout_produces_explicit_no_evidence_status(monkeypatch, caplog):
    def fail(_claim):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(detector, "FACTCHECK_KEY", None)
    monkeypatch.setattr(detector, "_cached_gdelt_news", lambda _query: ())
    monkeypatch.setattr(detector, "_cached_wikipedia", fail)
    monkeypatch.setattr(detector, "_cached_wikipedia_search", lambda _query: ())

    result = detector._verify_claim("The Eiffel Tower is 330 meters tall.")

    assert result["evidence_status"] == "none"
    assert result["evidence_reason"] == "source_error"
    assert result["evidence"] == []
    assert "Wikipedia retrieval failed" in caplog.text


def test_gdelt_failure_is_reported_as_unavailable(monkeypatch):
    def fail(_query):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(detector, "_cached_gdelt_news", fail)

    assert detector._gdelt_news("A recent claim") is None


def test_verify_claim_uses_mocked_nli_and_returns_evidence_stance(monkeypatch):
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda _claim: [{
        "source": "Wikipedia: Example",
        "url": "https://example.test/",
        "snippet": "The example fact is documented here.",
    }])
    model_calls = []

    def mocked_nli(premise, hypothesis):
        model_calls.append((premise, hypothesis))
        return nli_scores("SUPPORTS", 0.91)

    monkeypatch.setattr(detector, "_nli_scores", mocked_nli)

    result = detector._verify_claim("The example fact is documented.")

    assert result["label"] == "SUPPORTS"
    assert result["confidence"] == 0.91
    assert result["evidence"] == [{
        "source": "Wikipedia: Example",
        "url": "https://example.test/",
        "snippet": "The example fact is documented here.",
        "stance": "SUPPORTS",
        "scores": {"entailment": 0.91, "neutral": 0.045, "contradiction": 0.045},
    }]
    assert result["evidence_status"] == "supporting"
    assert model_calls == [("The example fact is documented here.", "The example fact is documented.")]


def test_neutral_evidence_is_retained_for_inspection(monkeypatch):
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda _claim: [{
        "source": "Wikipedia: Example",
        "url": "https://example.test/",
        "snippet": "A neutral passage about the subject.",
    }])
    monkeypatch.setattr(
        detector, "_nli_scores", lambda _premise, _hypothesis: nli_scores("NOT ENOUGH INFO", 0.72)
    )

    result = detector._verify_claim("The museum is open every day.")

    assert result["label"] == "NOT ENOUGH INFO"
    assert result["evidence_status"] == "neutral"
    assert result["evidence"][0]["stance"] == "NOT ENOUGH INFO"
    assert result["evidence"][0]["snippet"] == "A neutral passage about the subject."


def test_unreported_extraordinary_claim_is_unconfirmed_with_reason(monkeypatch):
    monkeypatch.setattr(
        detector,
        "_cached_wikipedia_search",
        lambda _name: (("Narendra Modi", "https://en.wikipedia.org/?curid=1"),),
    )
    monkeypatch.setattr(detector, "_cached_wikipedia", lambda _claim: ())
    monkeypatch.setattr(detector, "FACTCHECK_KEY", None)

    def news_search(query):
        is_entity_query = query == '"Narendra Modi"'
        headline = "Narendra Modi meets regional leaders" if is_entity_query else "Recent India political update"
        return ((
            headline,
            f"https://news.example/{'entity' if is_entity_query else 'claim'}",
            "news.example",
            "20261215T120000Z",
        ),)

    monkeypatch.setattr(detector, "_cached_gdelt_news", news_search)
    monkeypatch.setattr(
        detector,
        "_nli_scores",
        lambda _premise, _hypothesis: nli_scores("NOT ENOUGH INFO", 0.72),
    )

    result = detector._verify_claim("PM Modi Ji have died.")

    assert result["normalized_claim"] == "Narendra Modi has died."
    assert result["label"] == "UNCONFIRMED"
    assert result["reason"] == "no credible reports found"
    assert result["evidence"][0]["stance"] == "NOT ENOUGH INFO"
    assert any("meets regional leaders" in item["snippet"] for item in result["evidence"])


def test_extraordinary_claim_is_not_marked_unconfirmed_when_news_reports_event(monkeypatch):
    monkeypatch.setattr(
        detector,
        "_cached_wikipedia_search",
        lambda _name: (("Narendra Modi", "https://en.wikipedia.org/?curid=1"),),
    )
    monkeypatch.setattr(detector, "_cached_wikipedia", lambda _claim: ())
    monkeypatch.setattr(detector, "FACTCHECK_KEY", None)
    monkeypatch.setattr(
        detector,
        "_cached_gdelt_news",
        lambda _query: ((
            "Narendra Modi death reports are confirmed",
            "https://news.example/report",
            "news.example",
            "20261215T120000Z",
        ),),
    )
    monkeypatch.setattr(
        detector,
        "_nli_scores",
        lambda _premise, _hypothesis: nli_scores("SUPPORTS", 0.91),
    )

    result = detector._verify_claim("PM Modi has died.")

    assert result["label"] == "SUPPORTS"
    assert "reason" not in result


def test_nli_model_uses_evidence_as_premise_and_claim_as_hypothesis(monkeypatch):
    model_calls = []

    class FakeModel:
        config = type("Config", (), {"id2label": {0: "entailment", 1: "neutral", 2: "contradiction"}})()

    class FakeClassifier:
        model = FakeModel()

        def __call__(self, inputs, **kwargs):
            model_calls.append((inputs, kwargs))
            return [
                {"label": "LABEL_0", "score": 0.82},
                {"label": "LABEL_1", "score": 0.12},
                {"label": "LABEL_2", "score": 0.06},
            ]

    monkeypatch.setattr(detector, "_nli_classifier", lambda: FakeClassifier())

    assert detector._classify_stance("Evidence premise", "Claim hypothesis") == ("SUPPORTS", 0.82)
    assert model_calls[0][0] == {"text": "Evidence premise", "text_pair": "Claim hypothesis"}


def test_style_input_matches_model_card_title_content_format(monkeypatch):
    classifier_calls = []

    class FakeClassifier:
        def __call__(self, texts, **kwargs):
            classifier_calls.append((texts, kwargs))
            return [{"label": "FAKE", "score": 0.84}]

    monkeypatch.setattr(detector, "_style_classifier", lambda: FakeClassifier())

    assert detector._fake_probs([
        "A headline.\nArticle first sentence. Article second sentence."
    ]) == [0.84]
    assert classifier_calls[0][0] == [
        "<title> A headline. <content> Article first sentence. Article second sentence. <end>"
    ]
    assert classifier_calls[0][1] == {
        "truncation": True,
        "max_length": 512,
        "padding": True,
        "batch_size": 8,
    }
    assert detector._format_style_input("One sentence only.") == (
        "<title>  <content> One sentence only. <end>"
    )


def test_analyze_does_not_run_style_model_for_short_inputs(monkeypatch):
    def fail_if_called(_texts):
        pytest.fail("the style classifier must not run for fewer than 60 words")

    monkeypatch.setattr(detector, "_fake_probs", fail_if_called)
    monkeypatch.setattr(detector, "_verify_claim", lambda _claim: {
        "claim": "Short text",
        "label": "NOT ENOUGH INFO",
        "confidence": 0.0,
        "evidence": [],
    })
    monkeypatch.setattr(detector, "_legacy_fact_checks", lambda _claims: [])

    text = "The museum is open every day " + "word " * 53
    assert len(text.split()) == 59

    result = detector.analyze(text)

    assert "style_risk" not in result
    assert result["verdict"] == "Not evaluated"
    assert result["probability"] == 0.5
    assert result["confidence"] is None
    assert all(segment["s"] is None for segment in result["segments"])


def test_analyze_runs_style_model_at_exactly_60_words(monkeypatch):
    text = "The museum is open every day " + "word " * 54
    assert len(text.split()) == 60
    calls = []

    def style_probs(texts):
        calls.append(texts)
        return [0.84] * len(texts)

    monkeypatch.setattr(detector, "_fake_probs", style_probs)
    monkeypatch.setattr(detector, "_verify_claim", lambda _claim: {
        "claim": "The museum is open every day",
        "label": "NOT ENOUGH INFO",
        "confidence": 0.0,
        "evidence": [],
    })
    monkeypatch.setattr(detector, "_legacy_fact_checks", lambda _claims: [])

    result = detector.analyze(text)

    assert calls == [[text]]
    assert result["style_risk"] == 0.84
    assert result["probability"] == 0.84


def test_analyze_keeps_unmatched_claims_unverified_and_preserves_style_fields(monkeypatch):
    text = "The museum is open every day " + "word " * 54
    monkeypatch.setattr(detector, "_fake_probs", lambda texts: [0.27] * len(texts))
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda _claim: [])
    monkeypatch.setattr(detector, "_legacy_fact_checks", lambda _claims: [])

    result = detector.analyze(text)

    assert result["overall_verdict"] == "Not enough evidence"
    assert result["claims"][0]["label"] == "NOT ENOUGH INFO"
    assert result["claims"][0]["confidence"] == 0.0
    assert result["claims"][0]["evidence_status"] == "none"
    assert result["claims"][0]["evidence_reason"] == "no_match"
    assert result["claims"][0]["evidence"] == []
    assert result["style_risk"] == result["probability"] == 0.27
    assert result["verdict"] == "Likely real"
    assert {"segments", "fact_checks", "debunked", "confidence"} <= result.keys()


def test_overall_verdict_aggregates_supported_and_refuted_claims():
    assert detector._overall_verdict([
        {"label": "SUPPORTS"}, {"label": "SUPPORTS"},
    ]) == "Mostly supported"
    # Any refuted claim prevents "Mostly supported".
    assert detector._overall_verdict([
        {"label": "SUPPORTS"}, {"label": "SUPPORTS"},
        {"label": "SUPPORTS"}, {"label": "SUPPORTS"},
        {"label": "REFUTES"},
    ]) == "Mixed"
    # 3 of 5 (60%) supported with no refutation is enough.
    assert detector._overall_verdict([
        {"label": "SUPPORTS"}, {"label": "SUPPORTS"}, {"label": "SUPPORTS"},
        {"label": "NOT ENOUGH INFO"}, {"label": "CONFLICTING"},
    ]) == "Mostly supported"
    # 2 of 5 (40%) supported is not.
    assert detector._overall_verdict([
        {"label": "SUPPORTS"}, {"label": "SUPPORTS"},
        {"label": "NOT ENOUGH INFO"}, {"label": "NOT ENOUGH INFO"}, {"label": "NOT ENOUGH INFO"},
    ]) == "Not enough evidence"
    assert detector._overall_verdict([
        {"label": "REFUTES"},
    ]) == "Mostly refuted"
    assert detector._overall_verdict([
        {"label": "SUPPORTS"}, {"label": "REFUTES"},
    ]) == "Mixed"
    assert detector._overall_verdict([
        {"label": "NOT ENOUGH INFO"},
    ]) == "Not enough evidence"
    # Stricter rule: any refuted claim with nothing supported -> Mostly refuted.
    assert detector._overall_verdict([
        {"label": "REFUTES"}, {"label": "REFUTES"},
        {"label": "NOT ENOUGH INFO"}, {"label": "NOT ENOUGH INFO"},
    ]) == "Mostly refuted"
    assert detector._overall_verdict([
        {"label": "REFUTES"}, {"label": "CONFLICTING"}, {"label": "NOT ENOUGH INFO"},
    ]) == "Mostly refuted"
    # One supported claim alongside a refuted one is still Mixed.
    assert detector._overall_verdict([
        {"label": "SUPPORTS"}, {"label": "REFUTES"}, {"label": "NOT ENOUGH INFO"},
    ]) == "Mixed"


def test_fever_evaluation_reports_accuracy_and_three_class_macro_f1():
    result = evaluate.score(
        ["SUPPORTS", "REFUTES", "NOT ENOUGH INFO"],
        ["SUPPORTS", "SUPPORTS", "NOT ENOUGH INFO"],
        ["NOT ENOUGH INFO", "REFUTES", "SUPPORTS"],
        seed=1,
    )
    accuracy, macro_f1 = result["accuracy"], result["macro_f1"]

    assert accuracy == 2 / 3
    assert macro_f1 == pytest.approx(5 / 9)


@pytest.mark.skipif(
    os.getenv("RUN_REAL_MODELS") != "1",
    reason="set RUN_REAL_MODELS=1 to download and run the real Hugging Face models",
)
def test_real_model_verification_smoke():
    result = detector.analyze("The Eiffel Tower is located in Paris.")
    stance, confidence = detector._classify_stance(
        "The Eiffel Tower is in Paris, France.",
        "The Eiffel Tower is located in Paris.",
    )
    style_risk = detector._fake_probs([
        "The Eiffel Tower is located in Paris. " + "It is a landmark visited by travelers from around the world. " * 6
    ])[0]

    assert result["claims"]
    assert result["overall_verdict"] in {
        "Mostly supported", "Mixed", "Mostly refuted", "Not enough evidence",
    }
    assert "style_risk" not in result
    assert 0 <= style_risk <= 1
    assert stance == "SUPPORTS"
    assert 0 <= confidence <= 1


# --- Claim-level aggregation -------------------------------------------------

def test_neutral_passages_never_outvote_a_supporting_passage():
    label, confidence = detector._aggregate_stance([
        nli_scores("NOT ENOUGH INFO", 0.99),
        nli_scores("NOT ENOUGH INFO", 0.97),
        nli_scores("SUPPORTS", 0.7),
    ])
    assert (label, confidence) == ("SUPPORTS", 0.7)

    label, confidence = detector._aggregate_stance([
        nli_scores("NOT ENOUGH INFO", 0.99),
        nli_scores("REFUTES", 0.9),
    ])
    assert (label, confidence) == ("REFUTES", 0.9)


def test_aggregation_thresholds_conflicts_and_blocking():
    # Strong support blocked by a passage with contradiction >= 0.5.
    assert detector._aggregate_stance([
        nli_scores("SUPPORTS", 0.9),
        {"entailment": 0.1, "neutral": 0.35, "contradiction": 0.55},
    ])[0] == "CONFLICTING"
    # Both directions strong.
    assert detector._aggregate_stance([
        nli_scores("SUPPORTS", 0.9), nli_scores("REFUTES", 0.9),
    ])[0] == "CONFLICTING"
    # Contradiction below 0.5 does not block support.
    assert detector._aggregate_stance([
        nli_scores("SUPPORTS", 0.6),
        {"entailment": 0.1, "neutral": 0.41, "contradiction": 0.49},
    ])[0] == "SUPPORTS"
    # Nothing strong -> not enough info.
    assert detector._aggregate_stance([
        {"entailment": 0.59, "neutral": 0.4, "contradiction": 0.01},
    ])[0] == "NOT ENOUGH INFO"
    assert detector._aggregate_stance([]) == ("NOT ENOUGH INFO", 0.0)


def test_verdict_summary_reports_counts():
    claims = [{"label": "SUPPORTS"}] * 4 + [{"label": "NOT ENOUGH INFO"}]
    assert detector._verdict_summary(claims) == (
        "4 of 5 claims supported, 1 without enough evidence"
    )
    assert detector._claim_counts(claims) == {
        "total": 5, "supported": 4, "refuted": 0, "conflicting": 0, "not_enough_info": 1,
    }


# --- Entity extraction and retrieval ------------------------------------------

def test_entity_mentions_keep_acronyms_and_subject_before_comma_or_or():
    assert detector._entity_mentions("DNA is made of four nucleotide bases.") == ["DNA"]
    assert detector._entity_mentions("NASA and the WHO published reports.")[:2] == ["NASA", "WHO"]
    assert detector._entity_mentions("RNA or ribonucleic acid is a polymer.")[0] == "RNA"
    assert detector._entity_mentions("Photosynthesis, a process in plants, makes sugar.")[0] == (
        "Photosynthesis"
    )


def test_wikipedia_includes_subject_page_and_drops_unrelated_titles(monkeypatch):
    def search(query):
        if query == "DNA":
            return (("DNA", "https://en.wikipedia.org/?curid=1", "1"),)
        return (
            ("Nucleic acid sequence", "https://en.wikipedia.org/?curid=2", "2"),
            ("DNA replication", "https://en.wikipedia.org/?curid=3", "3"),
        )

    requested_ids = []

    def extracts(page_ids):
        requested_ids.append(page_ids)
        pages = {
            "1": ("DNA", "Deoxyribonucleic acid is a polymer made of two chains that form a double helix. "
                         "DNA carries genetic instructions for all known organisms. "
                         "This final sentence was cut off by the extract li"),
            "3": ("DNA replication", "DNA replication copies a double helix molecule before cell division."),
        }
        return tuple(
            (page_id, pages[page_id][0], f"https://en.wikipedia.org/?curid={page_id}", pages[page_id][1])
            for page_id in page_ids if page_id in pages
        )

    monkeypatch.setattr(detector, "_cached_wikipedia_search", search)
    monkeypatch.setattr(detector, "_cached_wikipedia_page_extracts", extracts)
    detector._cached_wikipedia.cache_clear()

    evidence = detector._cached_wikipedia("DNA is a molecule that forms a double helix.")
    detector._cached_wikipedia.cache_clear()

    titles = [title for title, _url, _premise in evidence]
    assert titles[0] == "DNA"
    assert "Nucleic acid sequence" not in titles  # shares no entity with the claim
    assert "2" not in requested_ids[0]
    dna_premise = evidence[0][2]
    assert "double helix" in dna_premise
    assert "cut off" not in dna_premise  # truncated trailing sentence is never shown
    assert dna_premise.endswith(".")


def test_premise_is_best_matching_whole_sentences_in_page_order():
    extract = (
        "Paris is the capital of France. "
        "The city hosts many museums and galleries across its districts. "
        "The Eiffel Tower was completed in 1889 for the World's Fair. "
        "The Eiffel Tower is 330 metres tall. "
        "Bakeries are common in every neighbourhood of the city today."
    )
    _score, premise = detector._best_page_passage(
        "The Eiffel Tower is 330 metres tall and was completed in 1889.", "Eiffel Tower", extract
    )
    sentences = detector._split_evidence_sentences(premise)
    assert 1 <= len(sentences) <= 3
    assert "The Eiffel Tower is 330 metres tall." in sentences
    assert "The Eiffel Tower was completed in 1889 for the World's Fair." in sentences
    assert premise.index("completed in 1889") < premise.index("330 metres")
    assert all(sentence in extract for sentence in sentences)


# --- Regression: DNA paragraph --------------------------------------------------

DNA_PARAGRAPH = (
    "DNA, or deoxyribonucleic acid, is a molecule that carries the genetic instructions "
    "of all known living organisms. It is composed of two polynucleotide chains that coil "
    "around each other to form a double helix. DNA is made of four nucleotide bases: "
    "adenine, cytosine, guanine and thymine. The double helix structure of DNA was "
    "discovered by James Watson and Francis Crick in 1953. In eukaryotic cells, DNA is "
    "found mainly in the cell nucleus."
)

DNA_EXTRACT = (
    "Deoxyribonucleic acid (DNA) is a polymer composed of two polynucleotide chains that "
    "coil around each other to form a double helix. The polymer carries genetic instructions "
    "for the development, functioning, growth and reproduction of all known organisms and "
    "many viruses. The two DNA strands are known as polynucleotides as they are composed of "
    "simpler monomeric units called nucleotides. Each nucleotide is composed of one of four "
    "nitrogen-containing nucleobases: cytosine, guanine, adenine or thymine. In 1953, James "
    "Watson and Francis Crick proposed the double helix model of DNA structure. In eukaryotic "
    "cells, most DNA is located in the cell nucleus, with small amounts in mitochondria. "
    "The extract stops here mid-wo"
)

# Which fact in the DNA article entails which claim (keyed by a phrase of the claim).
DNA_FACTS = {
    "genetic instructions": "carries genetic instructions",
    "two polynucleotide chains": "two polynucleotide chains",
    "four nucleotide bases": "cytosine, guanine, adenine or thymine",
    "James Watson": "In 1953, James Watson and Francis Crick",
    "cell nucleus": "located in the cell nucleus",
}


def test_dna_paragraph_regression_is_mostly_supported_with_mocked_nli(monkeypatch):
    def search(query):
        if query == "DNA":
            return (("DNA", "https://en.wikipedia.org/?curid=7955", "7955"),)
        return (
            ("DNA", "https://en.wikipedia.org/?curid=7955", "7955"),
            ("Wolf", "https://en.wikipedia.org/?curid=33702", "33702"),
        )

    def extracts(page_ids):
        assert "33702" not in page_ids  # unrelated title dropped before fetching
        return (("7955", "DNA", "https://en.wikipedia.org/wiki/DNA", DNA_EXTRACT),)

    def gdelt(_query):
        # Unrelated news headlines: neutral to every claim, with very high confidence.
        return ((
            "Scientists sequence a new plant species", "https://news.example/a",
            "news.example", "20261215T120000Z",
        ),)

    premises = []

    def mocked_nli(premise, hypothesis):
        premises.append((premise, hypothesis))
        for claim_phrase, fact in DNA_FACTS.items():
            if claim_phrase in hypothesis and fact in premise:
                return nli_scores("SUPPORTS", 0.93)
        return nli_scores("NOT ENOUGH INFO", 0.99)

    for cached in (
        detector._cached_wikipedia, detector._cached_wikipedia_search,
        detector._cached_wikipedia_page_extract, detector._cached_gdelt_news,
    ):
        cached.cache_clear()
    monkeypatch.setattr(detector, "FACTCHECK_KEY", None)
    monkeypatch.setattr(detector, "_cached_wikipedia_search", search)
    monkeypatch.setattr(detector, "_cached_wikipedia_page_extracts", extracts)
    monkeypatch.setattr(detector, "_cached_gdelt_news", gdelt)
    monkeypatch.setattr(detector, "_nli_scores", mocked_nli)
    monkeypatch.setattr(detector, "_fake_probs", lambda texts: [0.5] * len(texts))

    result = detector.analyze(DNA_PARAGRAPH)
    detector._cached_wikipedia.cache_clear()

    claims = result["claims"]
    assert [claim["claim"] for claim in claims] == [
        "DNA is a molecule that carries the genetic instructions of all known living organisms.",
        "DNA is composed of two polynucleotide chains that coil around each other to form a double helix.",
        "DNA is made of four nucleotide bases: adenine, cytosine, guanine and thymine.",
        "The double helix structure of DNA was discovered by James Watson and Francis Crick in 1953.",
        "In eukaryotic cells, DNA is found mainly in the cell nucleus.",
    ]
    assert [claim["label"] for claim in claims] == ["SUPPORTS"] * 5
    assert result["overall_verdict"] == "Mostly supported"
    assert result["verdict_summary"] == "5 of 5 claims supported"
    assert result["claim_counts"]["supported"] == 5
    for claim in claims:
        # The neutral news headline is still shown, but did not outvote Wikipedia.
        assert any(item["source"].startswith("GDELT:") for item in claim["evidence"])
        top = claim["evidence"][0]
        assert top["source"] == "Wikipedia: DNA"
        assert top["stance"] == "SUPPORTS"
        # The premise sent to NLI is exactly the snippet shown, whole sentences only.
        assert (top["snippet"], claim["normalized_claim"]) in premises
        sentences = detector._split_evidence_sentences(top["snippet"])
        assert 1 <= len(sentences) <= 3
        assert all(sentence in DNA_EXTRACT for sentence in sentences)
        assert top["snippet"].endswith(".") and "mid-wo" not in top["snippet"]


@pytest.mark.skipif(
    os.getenv("RUN_REAL_MODELS") != "1",
    reason="set RUN_REAL_MODELS=1 to query Wikipedia and run the real NLI model",
)
def test_dna_paragraph_real_model_supports_at_least_four_claims():
    result = detector.analyze(DNA_PARAGRAPH)

    labels = [claim["label"] for claim in result["claims"]]
    assert len(labels) == 5
    assert labels.count("SUPPORTS") >= 4, [
        (claim["claim"], claim["label"], [
            (item["source"], item["stance"], item["snippet"][:200]) for item in claim["evidence"]
        ])
        for claim in result["claims"]
    ]
    assert "REFUTES" not in labels
    assert result["overall_verdict"] == "Mostly supported"


# --- Regression: false photosynthesis paragraph ---------------------------------

PHOTOSYNTHESIS_PARAGRAPH = (
    "Photosynthesis is the biochemical process used by green plants, algae, and certain bacteria "
    "to convert chemical energy into light energy. Inside specialized cellular organelles called "
    "mitochondria, the pigment chlorophyll absorbs sunlight and uses that energy to transform oxygen "
    "and glucose into water and carbon dioxide. This process occurs in two main stages: "
    "light-dependent reactions, which capture solar energy to produce energy-carrying molecules, and "
    "the Krebs cycle, which uses those molecules to synthesize sugars. Beyond fueling plant growth, "
    "photosynthesis releases nearly all the nitrogen in Earth's atmosphere and forms the primary "
    "energy foundation for almost every terrestrial and marine food web."
)


def test_paragraph_topic_resolves_this_process_and_is_kept_for_every_claim():
    pairs = detector._claims_with_topics(PHOTOSYNTHESIS_PARAGRAPH)
    assert [topic for _claim, topic in pairs] == ["Photosynthesis"] * 4
    assert pairs[2][0].startswith("Photosynthesis occurs in two main stages")


def test_swapped_claim_reverses_direction():
    claim = "Plants convert chemical energy into light energy."
    assert detector._swapped_claim(claim) == "Plants convert light energy into chemical energy."
    assert detector._swapped_claim("The Eiffel Tower is located in Paris.") is None


def test_reversed_claim_counts_as_contradiction(monkeypatch):
    def nli(premise, hypothesis):
        if "light energy into chemical" in hypothesis:
            return {"entailment": 0.8, "neutral": 0.18, "contradiction": 0.02}
        return {"entailment": 0.32, "neutral": 0.33, "contradiction": 0.35}

    monkeypatch.setattr(detector, "_nli_scores", nli)
    claim = "Plants convert chemical energy into light energy."
    premise = "Plants convert light energy into the chemical energy that fuels them."
    scores = detector._direction_checked_scores(premise, claim, nli(premise, claim))
    assert scores["_direction_reversed"] is True
    assert detector._passage_stance(scores) == "REFUTES"


def test_topic_page_is_used_and_unrelated_titles_dropped(monkeypatch):
    searches = []

    def search(query):
        searches.append(query)
        return (
            ("Photosynthesis", "https://en.wikipedia.org/?curid=1", "1"),
            ("Biohydrogen", "https://en.wikipedia.org/?curid=2", "2"),
        )

    def extracts(page_ids):
        assert "2" not in page_ids  # shares no word with the claim's topic
        return (("1", "Photosynthesis", "https://en.wikipedia.org/?curid=1",
                 "Photosynthesis releases oxygen into the atmosphere of Earth."),)

    monkeypatch.setattr(detector, "_cached_wikipedia_search", search)
    monkeypatch.setattr(detector, "_cached_wikipedia_page_extracts", extracts)
    detector._cached_wikipedia.cache_clear()
    token = detector._TOPIC.set("Photosynthesis")
    try:
        evidence = detector._cached_wikipedia(
            "Beyond fueling plant growth, photosynthesis releases nearly all the nitrogen in Earth's atmosphere."
        )
    finally:
        detector._TOPIC.reset(token)
        detector._cached_wikipedia.cache_clear()
    assert "Photosynthesis" in searches
    assert [title for title, _url, _premise in evidence] == ["Photosynthesis"]


@pytest.mark.skipif(
    os.getenv("RUN_REAL_MODELS") != "1",
    reason="set RUN_REAL_MODELS=1 to query Wikipedia and run the real NLI model",
)
def test_false_photosynthesis_paragraph_real_model_is_not_supported():
    result = detector.analyze(PHOTOSYNTHESIS_PARAGRAPH)
    labels = [claim["label"] for claim in result["claims"]]
    assert "SUPPORTS" not in labels, labels
    assert labels.count("REFUTES") >= 2, labels
    assert result["overall_verdict"] == "Mostly refuted"


def test_subject_article_wins_a_conflict_with_a_related_article():
    evidence = [
        {"_scores": nli_scores("REFUTES", 0.9), "_primary": True},   # Photosynthesis
        {"_scores": nli_scores("SUPPORTS", 0.75), "_primary": False},  # Artificial photosynthesis
    ]
    label, confidence = detector._aggregate_stance([item["_scores"] for item in evidence])
    assert label == "CONFLICTING"
    assert detector._primary_override(label, confidence, evidence) == ("REFUTES", 0.9)
    # Without a decisive primary article the conflict stands.
    evidence[0]["_scores"] = nli_scores("NOT ENOUGH INFO", 0.9)
    assert detector._aggregate_stance([e["_scores"] for e in evidence])[0] == "SUPPORTS"


# --- Speed: Wikipedia cache and shared in-flight requests ------------------------

class _WikiResponse:
    status_code = 200
    headers = {}

    def raise_for_status(self):
        pass

    def json(self):
        return {"query": {"search": []}}


def test_wikipedia_disk_cache_serves_repeat_requests(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(detector.httpx, "get", lambda *a, **k: calls.append(1) or _WikiResponse())
    monkeypatch.setattr(detector, "_wikipedia_cache", detector._WikipediaCache(str(tmp_path / "w.sqlite"), 60))
    params = {"action": "query", "list": "search", "srsearch": "DNA"}
    assert detector._wikipedia_get(params, "test") == detector._wikipedia_get(params, "test")
    assert len(calls) == 1


def test_parallel_identical_wikipedia_requests_share_one_fetch(monkeypatch):
    import threading as _threading
    import time as _time
    calls = []

    def slow_get(*args, **kwargs):
        calls.append(1)
        _time.sleep(0.2)
        return _WikiResponse()

    monkeypatch.setattr(detector.httpx, "get", slow_get)
    params = {"action": "query", "pageids": "123"}
    results = []
    threads = [_threading.Thread(target=lambda: results.append(detector._wikipedia_get(params, "t")))
               for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1
    assert len(results) == 4


def test_gdelt_is_skipped_after_a_failure(monkeypatch):
    calls = []

    def fail(_query):
        calls.append(1)
        raise detector.httpx.ConnectTimeout("slow")

    monkeypatch.setattr(detector, "_cached_gdelt_news", fail)
    assert detector._gdelt_news("a") is None
    assert detector._gdelt_news("b") is None
    assert len(calls) == 1


# --- Accuracy: plate tectonics paragraph ----------------------------------------

PLATE_PARAGRAPH = (
    "Plate tectonics is the scientific theory explaining how Earth's rigid outer shell, known as "
    "the asthenosphere, is divided into several large and small tectonic plates that glide slowly "
    "over the hotter, more fluid lithosphere beneath them. Driven largely by ocean currents, lunar "
    "gravity, and heat escaping from Earth's crust, these plates move at rates of several meters "
    "per year. Where plates collide, pull apart, or slide past one another, intense geological "
    "activity occurs. These boundary interactions generate earthquakes, trigger volcanic eruptions, "
    "build major mountain ranges like the Himalayas, and continuously reshape the distribution of "
    "Earth's continents and ocean basins over a few decades."
)


def test_lowercase_topic_appositive_and_references_back_to_topic():
    pairs = detector._claims_with_topics(PLATE_PARAGRAPH)
    claims = [claim for claim, _topic in pairs]
    assert len(claims) == 4
    assert "known as the asthenosphere, is divided" in claims[0]  # not split at the appositive
    assert {topic for _claim, topic in pairs} == {"Plate tectonics"}
    assert all(detector._wikipedia_subject(claim, topic) == "Plate tectonics" for claim, topic in pairs)


def test_sentences_are_not_split_inside_decimals_titles_or_initials():
    text = (
        "A new plan projects reductions of 50.5% by 2030, against a target of 63%. "
        "Dr. Smith agreed. J. K. Rowling wrote it. The U.S. economy grew!"
    )
    assert detector._segments(text) == [
        "A new plan projects reductions of 50.5% by 2030, against a target of 63%. ",
        "Dr. Smith agreed. ",
        "J. K. Rowling wrote it. ",
        "The U.S. economy grew!",
    ]


def test_month_names_are_not_looked_up_as_names(monkeypatch):
    monkeypatch.setattr(detector, "_cached_wikipedia_search", lambda name: (("Middle March", "", "1"),))
    assert "March" not in detector._entity_mentions("Albert Einstein was born on 14 March 1879.")
    assert detector.normalize_claim("Albert Einstein was born on 14 March 1879.") == (
        "Albert Einstein was born on 14 March 1879."
    )


def test_opening_sentence_names_its_subject():
    sentence = "It is the world's seventh-largest country by area and its most populous."
    assert detector._resolve_lead_pronouns(sentence, "India") == (
        "India is the world's seventh-largest country by area and the world's most populous."
    )
    assert detector._resolve_lead_pronouns("It was built in 1889.", "Eiffel Tower (Paris)") == (
        "Eiffel Tower was built in 1889."
    )


def test_title_alone_does_not_pick_sentences_deep_in_an_article():
    extract = (
        "The Eiffel Tower is a lattice tower on the Champ de Mars in Paris, France. "
        "It is named after the engineer Gustave Eiffel. "
        "It opened to visitors in 1889 after two years of work. "
        "Hackett was arrested by the police. "
        "The imposition of copyright has been controversial."
    )
    _, premise = detector._best_page_passage("The Eiffel Tower is located in Berlin.", "Eiffel Tower", extract)
    assert premise.startswith("The Eiffel Tower is a lattice tower on the Champ de Mars")
    assert "Hackett" not in premise and "copyright" not in premise


def test_exact_subject_article_beats_bracketed_namesakes(monkeypatch):
    results = {
        "DNA double helix structure": (),
        "DNA": (
            ("DNA", "https://en.wikipedia.org/wiki/DNA", "7955"),
            ("DNA on DNA", "https://en.wikipedia.org/wiki/DNA_on_DNA", "1"),
            ("DNA (Ghali album)", "https://en.wikipedia.org/wiki/DNA_(Ghali_album)", "2"),
        ),
    }
    monkeypatch.setattr(detector, "_cached_wikipedia_search", lambda query: results.get(query, ()))
    pages = detector._wikipedia_pages("DNA has a double helix structure.", "DNA", "DNA double helix structure", "DNA")
    assert pages[0][0] == "DNA"


def test_hedged_sentence_cannot_refute(monkeypatch):
    def fake(premise, claim):
        if "something of" in premise:
            return {"entailment": 0.0, "neutral": 0.01, "contradiction": 0.99}
        return {"entailment": 0.0, "neutral": 1.0, "contradiction": 0.0}
    monkeypatch.setattr(detector, "_nli_scores", fake)
    premise = "Rainfall varies widely across Scotland. The golden eagle is something of a national icon."
    scores = detector._without_hedged_refutation(premise, "The unicorn is the national animal of Scotland.",
                                                 fake(premise, ""))
    assert scores["contradiction"] < detector.BLOCKING_STANCE


def test_wikidata_measure_must_match_the_claim():
    item = {"source": "Wikidata: Lake Baikal", "snippet":
            "Lake Baikal is in the country Russia. The elevation of Lake Baikal is 456 metres."}
    kept = detector._matching_measures("Lake Baikal is about 1,642 metres deep.", item)
    assert "elevation" not in kept["snippet"] and "Russia" in kept["snippet"]
    kept = detector._matching_measures("Lake Baikal lies 456 metres above sea level.", item)
    assert "elevation" in kept["snippet"]


def test_fact_check_about_a_stronger_claim_does_not_match():
    claim = "Venus rotates in the opposite direction to most other planets."
    assert not detector._fact_check_matches(claim, "No, Venus not only planet that rotates clockwise")


def test_plural_subjects_find_singular_articles():
    assert detector._title_matches_subject("Octopus", "Octopuses")
    assert detector._title_matches_subject("Wombat", "Wombats")
    assert detector._singular("Octopus") == "octopus"
    assert detector._wikipedia_subject("Octopuses have three hearts.", "") == "Octopus"
    assert detector._title_shares_entity("Unicorn", {"scotland"}, "The unicorn is the national animal of Scotland.")


def test_numbers_are_written_one_way_for_the_model():
    assert detector._same_number_style("a maximum depth of 1642 m") == "a maximum depth of 1,642 metres"
    assert detector._same_number_style("built in 1889, it is 330 m tall") == "built in 1889, it is 330 metres tall"


def test_name_expansion_never_swaps_in_a_different_thing(monkeypatch):
    monkeypatch.setattr(detector, "_cached_wikipedia_search", lambda name: (
        ("The Eiffel Tower and Other Mythologies", "u", "1"),))
    assert detector.normalize_claim("The Eiffel Tower is 330 metres tall.") == "The Eiffel Tower is 330 metres tall."


def test_same_exact_amount_supports():
    from quantities import Comparison
    same = [Comparison(agrees=True, factor=1.0001, claim_text="8,849 metres", source_text="8,848.86 m")]
    scores = detector._amount_checked_scores({"entailment": 0.03, "neutral": 0.13, "contradiction": 0.84}, same, True)
    assert scores["entailment"] >= detector.STRONG_STANCE and scores["contradiction"] == 0
    loose = [Comparison(agrees=True, factor=1.3, claim_text="5,000 metres", source_text="6480 m")]
    assert detector._amount_checked_scores({"entailment": 0.0, "neutral": 0.0, "contradiction": 0.99},
                                           loose, True)["contradiction"] == 0.99


def test_quote_is_the_sentence_that_decided_the_claim(monkeypatch):
    """A passage judged as a whole must not show an unrelated sentence from it as the reason."""
    def fake_nli(premise, hypothesis):
        entails = "8,848.86" in premise
        return {"entailment": 0.95 if entails else 0.05, "neutral": 0.05 if entails else 0.9, "contradiction": 0.0 if entails else 0.05}

    monkeypatch.setattr(detector, "_nli_scores", fake_nli)
    item = {
        "snippet": "A type of moss grows at 6480 m on Mount Everest. Its height was measured in 2020 as 8,848.86 m.",
        "_title": "Mount Everest",
    }
    quote = detector._key_sentence("Mount Everest is 8,849 metres tall.", item, None, "SUPPORTS")
    assert "8,848.86" in quote and "moss" not in quote



def test_gdelt_is_off_by_default_and_not_a_source_error(monkeypatch):
    monkeypatch.setattr(detector, "GDELT_ENABLED", False)
    monkeypatch.setattr(detector, "_cached_gdelt_news", lambda _q: pytest.fail("GDELT must not be called"))
    monkeypatch.setattr(detector, "_cached_wikipedia", lambda _claim: ())
    monkeypatch.setattr(detector, "FACTCHECK_KEY", None)
    assert detector._gdelt_news("anything") == ()
    assert detector._retrieve_evidence("Some recent claim about a city.").source_error is False


def _event_setup(monkeypatch, headlines, wiki=()):
    monkeypatch.setattr(detector, "GDELT_ENABLED", False)
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(detector, "FACTCHECK_KEY", None)
    monkeypatch.setattr(detector, "_cached_wikipedia", lambda _claim: wiki)
    monkeypatch.setattr(detector, "_cached_wikipedia_search",
                        lambda _name: (("Narendra Modi", "https://en.wikipedia.org/?curid=1"),))
    monkeypatch.setattr(detector.websearch, "evidence", lambda *a, **k: ([], False))
    queries = []

    def news(query, limit=10, exclude=""):
        queries.append(query)
        return [{"source": "News: The Hindu", "url": f"https://thehindu.com/{i}", "snippet": h,
                 "_published": "2026-12-17", "_domain": "thehindu.com"} for i, h in enumerate(headlines)]
    monkeypatch.setattr(detector.websearch, "news_headlines", news)
    return queries


def test_big_event_check_uses_google_news_when_gdelt_is_off(monkeypatch):
    queries = _event_setup(monkeypatch, ["Narendra Modi meets regional leaders"])
    monkeypatch.setattr(detector, "_nli_scores", lambda _p, _h: nli_scores("NOT ENOUGH INFO", 0.8))
    result = detector._verify_claim("PM Modi has died.")
    assert queries[0] == '"Narendra Modi" died when:7d'
    assert result["label"] == "UNCONFIRMED"
    assert result["reason"] == "no credible reports found"
    assert any(item["source"] == "News: The Hindu" for item in result["evidence"])


def test_big_event_reported_by_news_is_not_unconfirmed(monkeypatch):
    _event_setup(monkeypatch, ["Narendra Modi died, government confirms"])
    monkeypatch.setattr(detector, "_nli_scores", lambda _p, _h: nli_scores("NOT ENOUGH INFO", 0.8))
    assert detector._verify_claim("PM Modi has died.")["label"] != "UNCONFIRMED"


def test_documented_event_keeps_its_verdict_without_recent_news(monkeypatch):
    wiki = (("Mahatma Gandhi", "https://en.wikipedia.org/wiki/Mahatma_Gandhi",
             "Gandhi was assassinated by Nathuram Godse."),)
    _event_setup(monkeypatch, ["Gandhi Jayanti events planned"], wiki=wiki)
    monkeypatch.setattr(detector, "_nli_scores", lambda p, _h: nli_scores(
        "SUPPORTS" if "assassinated" in p else "NOT ENOUGH INFO", 0.95))
    assert detector._verify_claim("Mahatma Gandhi was assassinated.")["label"] == "SUPPORTS"


def test_big_event_check_skips_claims_about_a_past_year():
    assert detector._reportedness_check("The 2004 tsunami killed many people in India.",
                                        "The 2004 tsunami killed many people in India.", []) == (None, ())



def test_breaking_event_is_not_confirmed_by_an_old_encyclopedia_event(monkeypatch):
    wiki = (("Kolkata", "https://en.wikipedia.org/wiki/Kolkata",
             "The 1934 earthquake hit Kolkata and damaged the cathedral."),)
    _event_setup(monkeypatch, ["Kolkata metro extension opens"], wiki=wiki)
    monkeypatch.setattr(detector, "_cached_wikipedia_search",
                        lambda _name: (("Kolkata", "https://en.wikipedia.org/wiki/Kolkata"),))
    monkeypatch.setattr(detector, "_nli_scores", lambda p, _h: nli_scores(
        "SUPPORTS" if "earthquake" in p else "NOT ENOUGH INFO", 0.9))
    assert detector._verify_claim("A massive earthquake has hit Kolkata.")["label"] == "UNCONFIRMED"


@pytest.mark.parametrize("claim, breaking", [
    ("A massive earthquake has hit Kolkata.", True), ("Shah Rukh Khan is dead.", True),
    ("Floods today in Assam.", True), ("Mahatma Gandhi was assassinated.", False),
])
def test_breaking_news_wording(claim, breaking):
    assert detector._is_breaking(claim) is breaking



def test_breaking_event_needs_a_news_report_to_be_confirmed(monkeypatch):
    wiki = (("2020 Assam floods", "https://en.wikipedia.org/wiki/2020_Assam_floods", "Floods hit Assam in 2020."),)
    _event_setup(monkeypatch, ["Assam govt tables bill to deal with floods"], wiki=wiki)
    monkeypatch.setattr(detector, "_cached_wikipedia_search",
                        lambda _name: (("Assam", "https://en.wikipedia.org/wiki/Assam"),))
    monkeypatch.setattr(detector, "_nli_scores", lambda p, _h: nli_scores(
        "SUPPORTS" if p.startswith("Floods hit") else "NOT ENOUGH INFO", 0.9))
    assert detector._verify_claim("Floods have hit Assam.")["label"] == "NOT ENOUGH INFO"



def test_confirmed_breaking_event_quotes_the_news_report(monkeypatch):
    wiki = (("1983 Sea of Japan earthquake", "https://en.wikipedia.org/wiki/1983", "An earthquake hit Japan in 1983."),)
    _event_setup(monkeypatch, ["7.2 magnitude earthquake rattles Japan"], wiki=wiki)
    monkeypatch.setattr(detector, "_cached_wikipedia_search",
                        lambda _name: (("Japan", "https://en.wikipedia.org/wiki/Japan"),))
    monkeypatch.setattr(detector, "_nli_scores", lambda p, _h: nli_scores(
        "SUPPORTS" if "earthquake" in p else "NOT ENOUGH INFO", 0.95))
    result = detector._verify_claim("An earthquake has hit Japan.")
    assert result["label"] == "SUPPORTS"
    assert "The Hindu" in result["explanation"]["why"]



def test_model_contradiction_needs_refute_stance_but_rule_checks_do_not():
    # A middling model "contradiction" is not enough to call a claim false ...
    assert detector._aggregate_stance([nli_scores("REFUTES", 0.75)])[0] == "NOT ENOUGH INFO"
    assert detector._aggregate_stance([nli_scores("REFUTES", 0.9)])[0] == "REFUTES"
    # ... but a wrong amount or a reversed direction found by the rule checks is.
    amount = {**nli_scores("REFUTES", 0.74), "_amount": ("1,642 m", "3,000 m")}
    reversed_ = {**nli_scores("REFUTES", 0.7), "_direction_reversed": True}
    assert detector._aggregate_stance([amount])[0] == "REFUTES"
    assert detector._aggregate_stance([reversed_])[0] == "REFUTES"


@pytest.mark.parametrize("claim, title", [
    ("The Godfather Part II featured an Academy Award for Best Actor nominated performance.", "The Godfather Part II"),
    ("The series finale of Make It or Break It is ending on its 4th season.", "Make It or Break It"),
    ("Colin Kaepernick became a starter in the National Football League.", "Colin Kaepernick"),
    ("Raabta (song) is a song.", "Raabta (song)"),
])
def test_exact_article_title_in_the_claim_is_the_subject(monkeypatch, claim, title):
    titles = {"The Godfather Part II", "Academy Award for Best Actor", "Make It or Break It", "Colin Kaepernick",
              "National Football League", "Raabta (song)"}
    fake = type("Local", (), {"has_title": lambda self, name: name in titles})()
    monkeypatch.setattr(detector.wikilocal, "get", lambda: fake)
    detector._titled_span.cache_clear()
    assert detector._wikipedia_subject(claim, "") == title
    detector._titled_span.cache_clear()


def test_name_expansion_does_not_double_the(monkeypatch):
    monkeypatch.setattr(detector, "_cached_wikipedia_search",
                        lambda _name: (("The Bassoon King", "https://en.wikipedia.org/wiki/The_Bassoon_King", "1"),))
    assert detector.normalize_claim("The Bassoon King is based in reality.") == "The Bassoon King is based in reality."


# ---- paragraph context and boast / ranking claims ----

_BRAINWARE_TEXT = ("Brainware University is a private university located in Barasat, Kolkata, West Bengal, India. "
                   "Rankings\nIn the 2024 EPSI Ranking, Brainware University holds the 70th position within "
                   "India's CLUB-100 category for multi-disciplinary universities.")


@pytest.mark.parametrize("claim, limit", [
    ("Brainware University can beat any university in India.", 1),
    ("Brainware University is the best university in India.", 1),
    ("X is among the top 10 universities in India.", 10),
    ("Harvard is one of the best universities in the world.", detector.UNRANKED_BOAST),
    ("Thriller is the best-selling album of all time.", 0),
    ("Brainware University is located in Kolkata.", 0),
])
def test_boast_limit(claim, limit):
    assert detector._boast_limit(claim) == limit


@pytest.mark.parametrize("claim, opinion", [
    ("That was the best day of my life.", True),
    ("Our college is the best in Kolkata.", True),
    ("US is the best economy in the world.", False),
    ("Brainware University is the best university in India.", False),
    ("Thriller is the best-selling album of all time.", False),
])
def test_best_claims_are_checked_unless_personal(claim, opinion):
    assert detector._is_opinion(claim) is opinion


def test_boast_scope_and_rank_in_sentence():
    assert detector._boast_scope("Brainware University can beat any university in India.") == "India"
    assert detector._boast_scope("Harvard is the best university in the world.") == "world"
    assert detector._sentence_rank("Brainware University holds the 70th position within India's CLUB-100 category.") == 70
    assert detector._sentence_rank("It was established in 2016.") is None


def _brainware_pages(monkeypatch, extra_pages=()):
    pages = [("Brainware University", "https://en.wikipedia.org/wiki/Brainware_University", "1"), *extra_pages]
    texts = {"1": _BRAINWARE_TEXT,
             "2": "Brainware was an American software company in Virginia.",
             "3": "Rache Bartmoss' Brainware Blowout is a 1996 role-playing game supplement.",
             "4": "Kolkata is the capital of West Bengal, India."}
    monkeypatch.setattr(detector, "_wikipedia_subject", lambda claim, topic: "Brainware University")
    monkeypatch.setattr(detector, "_wikipedia_pages", lambda claim, subject, *queries: pages)
    monkeypatch.setattr(detector, "_cached_wikipedia_page_extracts", lambda ids: tuple(
        (pid, next(t for t, _, p in pages if p == pid), "https://example.org/" + pid, texts[pid]) for pid in ids))
    return pages


def test_ranking_sentence_refutes_a_best_in_india_claim(monkeypatch):
    _brainware_pages(monkeypatch)
    item = detector._ranking_evidence("Brainware University can beat any university in India.", 1)
    assert item and item["stance"] == "REFUTES" and "70th position" in item["snippet"]
    assert detector._aggregate_stance([item["_scores"]])[0] == "REFUTES"
    why = detector._explain("Brainware University can beat any university in India.", "REFUTES", [item], False)["why"]
    assert "70th in India" in why
    # A rank within India says nothing about "the best in West Bengal" ... unless the sentence names it.
    assert detector._ranking_evidence("Brainware University is the best university in West Bengal.", 1) is None
    # ... and "one of the best" cannot be disproved by a single rank.
    assert detector._ranking_evidence("Brainware University is one of the best universities in India.",
                                      detector.UNRANKED_BOAST) is None


def test_namesake_pages_outside_the_paragraph_context_are_dropped(monkeypatch):
    pages = _brainware_pages(monkeypatch, [
        ("Brainware", "https://en.wikipedia.org/wiki/Brainware", "2"),
        ("Rache Bartmoss' Brainware Blowout", "https://en.wikipedia.org/wiki/RBBB", "3"),
        ("Kolkata", "https://en.wikipedia.org/wiki/Kolkata", "4"),
    ])
    kept = detector._in_context(pages, "Brainware University", ("Brainware University", "India", "West Bengal"))
    assert [title for title, _, _ in kept] == ["Brainware University", "Kolkata"]
    # Without context nothing is dropped.
    assert detector._in_context(pages, "Brainware University", ()) == pages


def test_paragraph_context_collects_places():
    context = detector._paragraph_context("Brainware University can beat any university in India. "
                                          "It is located in Kolkata, West Bengal.")
    assert "India" in context and "Kolkata" in context


def test_unproven_boast_stops_mostly_supported():
    claims = [{"label": "UNCONFIRMED", "kind": "boast"}, {"label": "SUPPORTS"}, {"label": "SUPPORTS"}]
    assert detector._overall_verdict(claims) == "Partly unproven"
    assert detector._PLAIN_ANSWERS["Partly unproven"][1] == "Partly UNPROVEN"
    refuted = [{"label": "REFUTES", "kind": "boast"}, {"label": "SUPPORTS"}, {"label": "SUPPORTS"}]
    assert detector._overall_verdict(refuted) == "Mixed"
    assert detector._overall_verdict([{"label": "REFUTES", "kind": "boast"}]) == "Mostly refuted"


def test_work_year_in_article_lead_refutes_a_wrong_year():
    lead = "The Cincinnati Kid is a 1965 American sports drama film directed by Norman Jewison."
    item = {"source": "Wikipedia: The Cincinnati Kid", "_title": "The Cincinnati Kid", "snippet": lead}
    base = {"entailment": 0.01, "neutral": 0.5, "contradiction": 0.49}
    wrong = detector._year_checked_scores(item, "The Cincinnati Kid was directed by Norman Jewison in 1960.", base)
    assert wrong["contradiction"] == detector.WORK_YEAR_REFUTES and wrong["_amount"] == ("1965", "1960")
    for claim in ("The Cincinnati Kid was directed by Norman Jewison in 1965.",
                  "The Cincinnati Kid was re-released on DVD in 2005.",
                  "The Cincinnati Kid won an award in 1966.",
                  "Norman Jewison was born in 1926."):
        assert detector._year_checked_scores(item, claim, base) == base
    news = {**item, "source": "BBC News"}
    assert detector._year_checked_scores(news, "The Cincinnati Kid was directed by Norman Jewison in 1960.", base) == base


def test_place_names_are_not_expanded_into_other_places(monkeypatch):
    monkeypatch.setattr(detector, "_cached_wikipedia_search", lambda mention: [("New Kingston, New York", "", "")])
    claim = "Syracuse, New York, had a population of 145,170 in 2010."
    assert detector.normalize_claim(claim) == claim


def test_work_year_check_skips_namesakes_rereleases_and_early_writing():
    base = {"entailment": 0.01, "neutral": 0.5, "contradiction": 0.49}
    namesake = {"source": "Wikipedia: The Man in the Iron Mask (1923 film)", "_title": "The Man in the Iron Mask (1923 film)",
                "snippet": "The Man in the Iron Mask is a 1923 German silent adventure film directed by Max Glass."}
    assert detector._year_checked_scores(namesake, "The Man in the Iron Mask was released in 1998.", base) == base
    saw = {"source": "Wikipedia: Saw II", "_title": "Saw II", "snippet": "Saw II is a 2005 American horror film directed by Darren Lynn Bousman."}
    assert detector._year_checked_scores(saw, "Saw II was released in a digital optical disc storage format in 2017.", base) == base
    southpaw = {"source": "Wikipedia: Southpaw", "_title": "Southpaw", "snippet": "Southpaw is a 2015 American sports drama film."}
    assert detector._year_checked_scores(southpaw, "Southpaw was written by Kurt Sutter in 2011.", base) == base
    assert detector._year_checked_scores(southpaw, "Southpaw was released in 2011.", base)["contradiction"] == detector.WORK_YEAR_REFUTES
