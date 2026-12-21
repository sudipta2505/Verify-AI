"""News-link checks: datelines, photo credits and unrelated outlets (mocked; no network).

Regression tests for a live blog from The Hindu (Bengal coal mine explosion) and an
Indian Express story (Siang dam consultation).
"""
from types import SimpleNamespace

import httpx
import pytest

import article
import detector
import main
import websearch


def scores(entailment, contradiction):
    return {"entailment": entailment, "neutral": max(0.0, 1 - entailment - contradiction),
            "contradiction": contradiction}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    websearch._google_news.cache_clear()
    monkeypatch.setattr(websearch, "_get", lambda url, **kw: pytest.fail(f"network call to {url}"))
    monkeypatch.setattr(websearch, "BRAVE_API_KEY", "")
    monkeypatch.setattr(detector, "WEB_SEARCH", True)


# ---- 1 and 2: datelines and photo credits are not article text or claims

LIVE_BLOG = """<html><head><title>Bengal mine explosion LIVE updates: Seven bodies recovered, officials say</title>
</head><body><article>
<p>Updated - December 16, 2026 07:57 am IST</p>
<p class="caption">An ambulance deployed at the blast-hit coal mine site in West Bengal to transport the seven
recovered bodies to Bardhaman Medical College, on December 16, 2026. Credit: X/ANI video screengrab</p>
<p>West Bengal, December 16, 2026</p>
<p>Seven bodies have been recovered so far from the blast-hit Chinakuri coal mine near West Bengal's Asansol,
district officials said early Wednesday.</p>
<p>Rescuers at the mine shaft on Tuesday night, as toxic gases slowed the search. | Photo Credit: PTI</p>
<p>KOLKATA, Dec 16 (PTI) - Rescuers continue efforts amid toxic gases to reach 53 miners trapped for 58 hours.</p>
<p>- December 16, 2026 07:49 Singareni Collieries sends three mine rescue teams to West Bengal's Chinakuri.</p>
<p>The police shared a screengrab of the video on X, which showed the ambulances leaving the site.</p>
</article></body></html>"""


def test_captions_credits_datelines_and_timestamps_are_not_article_text(monkeypatch):
    monkeypatch.setattr(article, "trafilatura", None)
    text = article.extract(LIVE_BLOG, "https://www.thehindu.com/news/live")["text"]
    assert "Seven bodies have been recovered" in text
    assert "screengrab of the video on X" in text                    # a sentence about a screengrab stays
    assert "Credit" not in text and "ambulance deployed" not in text
    assert "West Bengal, December 16, 2026" not in text
    assert "Updated" not in text and "07:49" not in text and "(PTI)" not in text
    lines = text.splitlines()
    assert "Rescuers continue efforts amid toxic gases to reach 53 miners trapped for 58 hours." in lines
    assert lines[-2].startswith("Singareni Collieries sends")


@pytest.mark.parametrize("line", [
    "An ambulance at the mine site in West Bengal, on December 16, 2026. Credit: X/ANI video screengrab",
    "Rescuers at the mine. | Photo Credit: PTI",
    "File photo of the Chinakuri colliery.",
    "Photo: Special Arrangement",
    "Rescue workers at the site (PTI Photo)",
])
def test_photo_captions_and_credits(line):
    assert article.is_caption(line)


@pytest.mark.parametrize("line", [
    "The police shared a screengrab of the video on X, which showed the trucks leaving the site at night.",
    "Seven bodies were recovered on Wednesday, officials said.",
    "The company said credit: was not available to the miners, and wages were delayed for months by the contractor.",
])
def test_story_sentences_are_not_captions(line):
    assert not article.is_caption(line)


@pytest.mark.parametrize("line, expected", [
    ("West Bengal, December 16, 2026", ""),
    ("West Bengal, December 16, 2026.", ""),
    ("Published - December 16, 2026 07:22 am IST", ""),
    ("KOLKATA, Dec 16 (PTI) - Seven bodies were recovered.", "Seven bodies were recovered."),
    ("Kolkata, December 16 (PTI) Seven bodies were recovered.", "Seven bodies were recovered."),
    ("New Delhi, December 16: The Centre sent two teams.", "The Centre sent two teams."),
    ("- December 16, 2026 07:54Recovered bodies not in condition to be identified: Police",
     "Recovered bodies not in condition to be identified: Police"),
    ("On December 16, 2026, seven bodies were recovered.", "On December 16, 2026, seven bodies were recovered."),
    ("December 16, 2026 was the coldest day of the year in Delhi.", "December 16, 2026 was the coldest day of the year in Delhi."),
])
def test_strip_dateline(line, expected):
    assert article.strip_dateline(line) == expected


def test_datelines_and_credits_never_become_claims():
    claims = detector.extract_claims(
        "Rescue teams reached the Chinakuri mine on Tuesday. West Bengal, December 16, 2026. "
        "Kolkata, December 16 (PTI) Seven bodies were recovered from the Chinakuri mine. "
        "Credit: X/ANI video screengrab"
    )
    assert claims == ["Rescue teams reached the Chinakuri mine on Tuesday.",
                      "Seven bodies were recovered from the Chinakuri mine."]
    assert not any(" is December" in claim for claim in claims)


def test_a_bare_date_clause_is_not_turned_into_a_claim_about_the_subject():
    claims = detector.extract_claims("Workers gathered at the mine in West Bengal, December 16, 2026.")
    assert not any(claim.startswith("West Bengal is") for claim in claims)


def test_other_claims_with_dates_still_work():
    assert detector.extract_claims("Everest is 8,849 metres tall. It was first climbed in 1953.") == [
        "Everest is 8,849 metres tall.", "Everest was first climbed in 1953."]


def test_live_labels_are_not_part_of_the_headline_that_is_checked():
    assert article.headline_for_checks(
        "Bengal mine explosion LIVE updates: Seven bodies recovered, officials say"
    ) == "Bengal mine explosion: Seven bodies recovered, officials say"
    assert article.headline_for_checks("LIVE: Budget 2026") == "Budget 2026"
    assert article.headline_for_checks("People live longer in Japan") == "People live longer in Japan"


# ---- 3: another outlet must name a place or person of the story

BENGAL_HEADLINE = "Bengal mine explosion: Seven bodies recovered, officials say; Army, Australian teams to join rescue operations"
BENGAL_LEAD = "Recovered bodies not in condition to be identified: Police"
BENGAL_TEXT = (
    "Recovered bodies not in condition to be identified: Police\n"
    "“None of them have been identified yet,” Asansol Durgapur Police Commissionerate Commissioner "
    "Pranav Kumar said, stating that seven bodies have been recovered so far.\n"
    "The Singareni Collieries Company Limited has sent three mine rescue teams to Chinakuri No. 3 Colliery in "
    "West Bengal, where over 50 miners are trapped following an explosion inside.\n"
    "Seven bodies have been recovered from the blast-hit Chinakuri coal mine near West Bengal's Asansol."
)
BENGAL_NEWS = (
    ("Bengal coal mine blast: Seven bodies recovered, remains sent for identification", "u1",
     "timesofindia.indiatimes.com", "The Times of India", ""),
    ("Bengal Coal Mine Explosion Live Updates: 2 dead, 48 trapped after blast in underground mine", "u2",
     "indianexpress.com", "The Indian Express", ""),
    ("Two killed in powerful Bengal coal mine explosion; 48 workers remain trapped, rescue operation gathers pace",
     "u3", "livemint.com", "Livemint", ""),
    ("7 bodies recovered from Asansol coal mine, ops underway to rescue trapped workers", "u4",
     "indiatoday.in", "India Today", ""),
    ('"No connection has been established" between bodies found near Dominguez Channel in Carson, officials say',
     "u5", "cbsnews.com", "CBS News", ""),
    ("Seven bodies, including those of two missing teens, found in Oklahoma", "u6", "theguardian.com",
     "The Guardian", ""),
    ("Palestinian death toll in Gaza tops 69,000 as more bodies are exchanged, local health officials say", "u7",
     "politico.com", "Politico", ""),
)


def test_cross_check_skips_outlets_that_share_only_generic_words(monkeypatch):
    monkeypatch.setattr(websearch, "_google_news", lambda query, bucket: BENGAL_NEWS)
    # Worst case: the model calls every headline the same story. Names must still decide.
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: scores(0.8, 0.02))
    result = detector.cross_check(BENGAL_HEADLINE, "thehindu.com", BENGAL_LEAD, BENGAL_TEXT)
    names = sorted(outlet["name"] for outlet in result["reporting"])
    assert names == ["India Today", "Livemint", "The Indian Express", "The Times of India"]
    assert result["disputing"] == []


def test_story_names_come_from_places_and_people_not_generic_words():
    names = detector.story_names(BENGAL_HEADLINE, BENGAL_LEAD, BENGAL_TEXT)
    assert {"bengal", "asansol", "chinakuri", "pranav", "singareni"} <= names
    assert not names & {"seven", "army", "police", "officials", "west", "live", "recovered"}
    assert detector.shares_story_name(names, "7 bodies recovered from Asansol coal mine")
    assert not detector.shares_story_name(names, "Seven bodies, including those of two missing teens, found in Oklahoma")
    assert detector.shares_story_name(set(), "anything at all")   # no names: no gate


SIANG_HEADLINE = "Government to send teams to Arunachal Pradesh for consultation on Siang dam project"
SIANG_TEXT = (
    "Two teams of Union government officers will be visiting Siang and Upper Siang in Arunachal Pradesh this "
    "week to conduct stakeholders' consultation for the proposed multi-purpose project, the Ministry of Home "
    "Affairs said on Tuesday.\nThe MHA's move comes in the wake of protests by locals against the proposed "
    "Siang Upper Multipurpose Project. The indigenous Adi community has opposed the project."
)
SIANG_LEAD = SIANG_TEXT.split("\n")[0]
SIANG_NEWS = (
    ("Centre to send teams to Arunachal Pradesh for Siang project consultations", "s1", "newsonair.gov.in",
     "News On AIR", ""),
    ("Centre to hold stakeholder consultations on Siang multipurpose project in Arunachal Pradesh", "s2",
     "ddnews.gov.in", "DD News", ""),
    ("Centre to send two teams to Arunachal for consultations on Siang Valley dam project | India News", "s3",
     "hindustantimes.com", "Hindustan Times", ""),
    ("Centre to send two teams to Arunachal Pradesh for consultations with locals on Siang river project", "s4",
     "telegraphindia.com", "Telegraph India", ""),
    ("Government to send teams to Gaza for aid consultations", "s5", "theguardian.com", "The Guardian", ""),
)


def test_cross_check_still_matches_same_story_coverage_worded_differently(monkeypatch):
    monkeypatch.setattr(websearch, "_google_news", lambda query, bucket: SIANG_NEWS)
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: scores(0.7, 0.05))
    result = detector.cross_check(SIANG_HEADLINE, "indianexpress.com", SIANG_LEAD, SIANG_TEXT)
    assert sorted(outlet["name"] for outlet in result["reporting"]) == [
        "DD News", "Hindustan Times", "News On AIR", "Telegraph India"]


def test_headline_support_from_claims_also_needs_a_story_name():
    page = SimpleNamespace(title=BENGAL_HEADLINE, text=BENGAL_TEXT)
    result = {"claims": [{"claim": "Bengal mine explosion: Seven bodies recovered, officials say.", "evidence": [
        {"source": "News: The Guardian", "stance": "SUPPORTS", "url": "g",
         "snippet": "Seven bodies, including those of two missing teens, found in Oklahoma"},
        {"source": "News: The Times of India", "stance": "SUPPORTS", "url": "t",
         "snippet": "Bengal coal mine blast: Seven bodies recovered"},
    ]}]}
    cross = {"searched": False, "reporting": [], "disputing": []}
    main._add_headline_support(result, cross, page, BENGAL_HEADLINE, BENGAL_LEAD)
    assert [outlet["name"] for outlet in cross["reporting"]] == ["The Times of India"]


# ---- Siang headline: a reworded headline is not a contradiction

SIANG_CLAIM = SIANG_HEADLINE + "."
TELEGRAPH = SIANG_NEWS[3][0]


def test_reworded_headline_does_not_make_the_claim_conflicting(monkeypatch):
    def nli(premise, hypothesis):
        if premise.startswith("Centre to send two teams"):
            return scores(0.06, 0.84)      # headline -> claim: looks contradictory (extra detail)
        if premise.startswith("Government to send teams"):
            return scores(0.01, 0.001)     # claim -> headline: no contradiction at all
        return scores(0.53, 0.05)          # another outlet: partial support
    monkeypatch.setattr(detector, "_nli_scores", nli)
    monkeypatch.setattr(websearch, "evidence", lambda *a: ([
        {"source": "News: Telegraph India", "url": "s4", "snippet": TELEGRAPH},
        {"source": "News: The Hindu", "url": "h", "snippet": "Inter-Ministerial teams to visit Siang for ground consultation on dam project"},
    ], False))
    evidence, _ = detector._with_web_evidence(SIANG_CLAIM, [])
    telegraph = next(item for item in evidence if item["source"] == "News: Telegraph India")
    assert telegraph["stance"] == "NOT ENOUGH INFO" and "Worded differently" in telegraph["note"]
    label, _ = detector._aggregate_stance([item["_scores"] for item in evidence])
    assert label != "CONFLICTING"


def test_a_real_contradiction_holds_both_ways_and_still_refutes(monkeypatch):
    denial = "Government denies plan to send teams to Arunachal Pradesh for consultation on Siang dam project"
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: scores(0.03, 0.95))
    monkeypatch.setattr(websearch, "evidence", lambda *a: ([
        {"source": "News: Telegraph India", "url": "s4", "snippet": denial}], False))
    evidence, _ = detector._with_web_evidence(SIANG_CLAIM, [])
    assert evidence[0]["stance"] == "REFUTES"
