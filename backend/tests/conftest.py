"""Shared test setup: mocked tests never read the local Wikipedia copy."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import wikilocal


@pytest.fixture(autouse=True)
def _no_local_wikipedia(monkeypatch, request):
    if "real_model" not in request.node.name:
        monkeypatch.setattr(wikilocal, "get", lambda: None)
    yield


@pytest.fixture(autouse=True)
def _no_wikidata_disk_cache(monkeypatch):
    # Tests never read or write the real Wikidata cache on disk.
    import websearch
    monkeypatch.setattr(websearch, "_wikidata_cache", None)
    yield


@pytest.fixture(autouse=True)
def _no_web_search(monkeypatch, request):
    # Mocked tests never reach the live web; web tests switch it on themselves.
    import detector
    monkeypatch.setattr(detector, "WEB_SEARCH", False)
    yield


@pytest.fixture(autouse=True)
def _no_real_sentence_models(monkeypatch, request):
    # Mocked tests never load the embedding model; batched NLI goes through the (mocked)
    # single-pair _nli_scores so each test's fake model decides.
    if "real_model" in request.node.name:
        yield
        return
    import detector
    monkeypatch.setattr(detector, "_similarities", lambda claim, sentences: [0.0] * len(sentences))
    real_single = detector._nli_scores

    def batch(premises, hypothesis):
        # A test that mocks _nli_scores decides; otherwise neutral, never the real model.
        if detector._nli_scores is real_single:
            return [{"entailment": 0.0, "neutral": 1.0, "contradiction": 0.0} for _ in premises]
        return [detector._nli_scores(p, hypothesis) for p in premises]

    monkeypatch.setattr(detector, "_nli_batch", batch)
    monkeypatch.setitem(detector.FEATURES, "large_nli", False)
    yield
