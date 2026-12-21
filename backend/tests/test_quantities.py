import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import detector
import quantities as q

RATE_SOURCE = "The relative movement of the plates typically ranges from zero to 10 cm annually."
DURATION_SOURCE = (
    "This process, later called seafloor spreading, operating over many millions of years "
    "continues to form new ocean floor all across the 50,000 km-long system of mid-ocean ridges."
)
RATE_CLAIM = (
    "Driven largely by ocean currents, lunar gravity, and heat escaping from Earth's crust, "
    "these plates move at rates of several meters per year."
)
DURATION_CLAIM = (
    "These boundary interactions generate earthquakes, trigger volcanic eruptions, build major "
    "mountain ranges like the Himalayas, and continuously reshape the distribution of Earth's "
    "continents and ocean basins over a few decades."
)


@pytest.mark.parametrize("text, kind, low, high", [
    ("several meters per year", "rate", 3, 9),
    ("zero to 10 cm annually", "rate", 0, 0.1),
    ("advancing at a rate of 75 mm/a", "rate", 0.075, 0.075),
    ("moving 52–69 mm/a", "rate", 0.052, 0.069),
    ("over a few decades", "duration", 20, 50),
    ("over many millions of years", "duration", 5e6, 99e6),
    ("over the period of hundreds of millions of years", "duration", 2e8, 999e6),
    ("Humans emerged 300,000 years ago", "age", 3e5, 3e5),
    ("The tower is 330 metres tall", "length", 330, 330),
    ("formed 4.5 billion years ago", "age", 4.5e9, 4.5e9),
])
def test_amounts_are_found_in_base_units(text, kind, low, high):
    found = q.find_quantities(text)
    assert [item.kind for item in found] == [kind]
    assert found[0].low == pytest.approx(low)
    assert found[0].high == pytest.approx(high)


def test_dates_and_relative_times_are_not_amounts():
    assert q.find_quantities("an idea that culminated fifty years later") == []
    assert q.find_quantities("It was published in 1953.") == []
    assert q.find_quantities("the first decades of the 20th century") == []


def test_wrong_rate_and_time_span_are_mismatches():
    rate = q.compare(RATE_CLAIM, RATE_SOURCE, "Plate tectonics")
    duration = q.compare(DURATION_CLAIM, DURATION_SOURCE, "Plate tectonics")
    assert [(item.agrees, item.source_text) for item in rate] == [(False, "zero to 10 cm annually")]
    assert [(item.agrees, item.source_text) for item in duration] == [(False, "many millions of years")]


def test_correct_or_roughly_correct_amounts_agree():
    claim = "Tectonic plates move a few centimetres per year."
    assert all(item.agrees for item in q.compare(claim, RATE_SOURCE, "Plate tectonics"))
    tower = q.compare("The Eiffel Tower is 300 metres tall.", "The Eiffel Tower is 330 metres (1,083 ft) tall.")
    assert tower and all(item.agrees for item in tower)


def test_small_differences_and_unrelated_sentences_are_ignored():
    # 6.6x apart: neither agreement nor a mismatch.
    assert q.compare("The Eiffel Tower is 330 metres tall.", "The Eiffel Tower base is 50 metres wide.") == []
    # Same kind of amount, but about something else.
    assert q.compare(RATE_CLAIM, "The Moon recedes from Earth at the rate of approximately 38 mm/a.", "Earth") == []


def test_amount_mismatch_refutes_a_claim_the_nli_model_finds_neutral(monkeypatch):
    monkeypatch.setattr(detector, "normalize_claim", lambda claim: claim)
    monkeypatch.setattr(detector, "_reportedness_check", lambda *args: (None, []))
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda claim: detector._RetrievedEvidence([{
        "source": "Wikipedia: Plate tectonics", "url": "https://en.wikipedia.org/wiki/Plate_tectonics",
        "snippet": RATE_SOURCE, "_title": "Plate tectonics", "_primary": True,
    }]))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: {
        "entailment": 0.01, "neutral": 0.98, "contradiction": 0.01,
    })
    result = detector._verify_claim(RATE_CLAIM)
    assert result["label"] == "REFUTES"
    assert result["confidence"] >= 0.8
    assert "zero to 10 cm annually" in result["evidence"][0]["note"]


def test_one_agreeing_source_prevents_an_amount_refutation(monkeypatch):
    claim = "Tectonic plates move a few centimetres per year."
    monkeypatch.setattr(detector, "normalize_claim", lambda text: text)
    monkeypatch.setattr(detector, "_reportedness_check", lambda *args: (None, []))
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda text: detector._RetrievedEvidence([
        {"source": "Wikipedia: Plate tectonics", "url": "u1", "snippet": RATE_SOURCE,
         "_title": "Plate tectonics", "_primary": True},
        {"source": "Wikipedia: Plate", "url": "u2", "_title": "Plate",
         "snippet": "Tectonic plates move several metres per year in this fictional example."},
    ]))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: {
        "entailment": 0.01, "neutral": 0.98, "contradiction": 0.01,
    })
    result = detector._verify_claim(claim)
    assert result["label"] != "REFUTES"
    assert not any("note" in item for item in result["evidence"])


def test_amount_sentence_is_chosen_as_premise():
    extract = (
        "Plate tectonics is the scientific theory that Earth's lithosphere comprises a number of large tectonic plates. "
        "Tectonic plates are composed of the oceanic lithosphere and the thicker continental lithosphere. "
        "Plate boundaries are commonly associated with geological events such as earthquakes. "
        "The lithosphere is the outermost shell of the planet. " + RATE_SOURCE
    )
    _, premise = detector._best_page_passage(RATE_CLAIM, "Plate tectonics", extract)
    assert RATE_SOURCE in premise


# --- Plain-English answer and reasons -------------------------------------------

def test_amount_refutation_is_explained_in_plain_english(monkeypatch):
    monkeypatch.setattr(detector, "normalize_claim", lambda claim: claim)
    monkeypatch.setattr(detector, "_reportedness_check", lambda *args: (None, []))
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda claim: detector._RetrievedEvidence([{
        "source": "Wikipedia: Plate tectonics", "url": "https://en.wikipedia.org/wiki/Plate_tectonics",
        "snippet": "The lithosphere is broken into plates. " + RATE_SOURCE,
        "_title": "Plate tectonics", "_primary": True,
    }]))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: {
        "entailment": 0.01, "neutral": 0.98, "contradiction": 0.01,
    })
    explanation = detector._verify_claim(RATE_CLAIM)["explanation"]
    assert explanation["result"] == "false"
    assert explanation["why"] == (
        "Wrong amount: Wikipedia (Plate tectonics) says “zero to 10 cm annually”, "
        "not “several meters per year”."
    )
    assert explanation["quote"] == RATE_SOURCE  # the one sentence that matters, not the whole passage
    assert explanation["url"].endswith("Plate_tectonics")


def test_supported_and_unclear_claims_are_explained(monkeypatch):
    monkeypatch.setattr(detector, "normalize_claim", lambda claim: claim)
    monkeypatch.setattr(detector, "_reportedness_check", lambda *args: (None, []))
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda claim: detector._RetrievedEvidence([{
        "source": "Wikipedia: DNA", "url": "u", "snippet": "DNA is a polymer. DNA carries genetic instructions.",
        "_title": "DNA", "_primary": True,
    }]))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: {
        "entailment": 0.95, "neutral": 0.04, "contradiction": 0.01,
    })
    supported = detector._verify_claim("DNA carries genetic instructions.")["explanation"]
    assert supported["result"] == "true"
    assert supported["why"] == "Wikipedia (DNA) confirms this."
    assert supported["quote"] == "DNA carries genetic instructions."

    monkeypatch.setattr(detector, "_retrieve_evidence",
                        lambda claim: detector._RetrievedEvidence([], source_error=True))
    unclear = detector._verify_claim("DNA carries genetic instructions.")["explanation"]
    assert unclear == {
        "result": "unclear",
        "why": "We couldn't reach our sources for this statement. Please try again in a minute.",
    }


@pytest.mark.parametrize("labels, answer, breakdown", [
    (["REFUTES", "REFUTES", "NOT ENOUGH INFO"], "Likely FAKE", "We checked 3 statements: 2 false, 1 unclear."),
    (["SUPPORTS", "SUPPORTS", "SUPPORTS"], "Likely REAL", "We checked 3 statements: 3 true."),
    (["SUPPORTS", "REFUTES", "REFUTES", "REFUTES"], "Partly FALSE", "We checked 4 statements: 1 true, 3 false."),
    (["NOT ENOUGH INFO"], "Can't tell", "We checked 1 statement: 1 unclear."),
])
def test_plain_answer_for_the_whole_text(labels, answer, breakdown):
    claims = [{"label": label} for label in labels]
    plain = detector._plain_answer(claims, detector._overall_verdict(claims))
    assert plain["answer"] == answer
    assert plain["breakdown"] == breakdown


def test_thousands_with_decimals_and_areas():
    found = q.find_quantities("measured as 8,848.86 m in 2020")
    assert [(q.kind, q.low) for q in found] == [("length", 8848.86)]
    assert [(x.kind, x.low) for x in q.find_quantities("an area of 31,722 km2")] == [("area", 31_722e6)]


def test_areas_in_different_units_are_compared():
    found = q.compare("Yemen has an area of 250,750 square miles.",
                      "Covering 455503 km2, with a coastline of approximately 2000 km, Yemen is a country.", "Yemen")
    assert [(x.agrees, round(x.factor, 2)) for x in found] == [(False, 1.43)]
    assert q.compare("Yemen covers about 176,000 square miles.", "Covering 455503 km2, Yemen is a country.", "Yemen")[0].agrees


def test_exact_source_figures_need_a_close_match():
    source = "The population was 145,170 at the 2010 census."
    wrong = q.compare("Syracuse had a population of 50,000 according to the 2010 census.", source, "Syracuse")
    assert [(x.agrees, round(x.factor, 1)) for x in wrong] == [(False, 2.9)]
    assert q.compare("Syracuse had a population of 145,000 in the 2010 census.", source, "Syracuse")[0].agrees
    # A hedged claim keeps the loose rule: "about 100,000" is not called wrong for 145,170.
    assert all(x.agrees for x in q.compare("Syracuse had a population of about 100,000 in the 2010 census.", source, "Syracuse"))
    # A rounded or hedged source figure keeps the loose rule too.
    assert all(x.agrees for x in q.compare("The blue whale weighs 300 tonnes.", "The blue whale can weigh up to 199 tonnes.", "Blue whale"))


def test_counts_only_compare_like_with_like():
    assert q.compare("The firm has 9,000 employees.", "The firm had 45,000 visitors and 9,120 employees.", "Firm")[0].agrees
    assert not q.compare("The firm has 9,000 employees.", "The firm had 45,310 visitors last year.", "Firm")


def test_elevation_counts_as_height():
    assert q.compare("Mount Everest is 8,849 metres tall.", "Its elevation of 8,848.86 m was set in 2020.", "Mount Everest")


def test_measure_synonyms_and_unit_words():
    sentence = "The 8848 m height given was officially recognised by Nepal and China."
    assert q.compare("Mount Everest is 8,849 metres tall.", sentence, "Mount Everest")
    assert q.compare("Lake Baikal is about 1,642 metres deep.",
                              "Lake Baikal is the deepest lake in the world at 1642 m.", "Lake Baikal")


def test_a_shared_count_noun_is_not_a_shared_topic():
    assert not q.compare("The Concert for Bangladesh was attended by 40,000 people of ages ranging from 5-80.",
                         "From 2008 to 2012, she was one of 21 people in the group.", "Alissa Yagi")
