"""Third evidence step (Wikidata, Google News, Brave) with mocked responses only."""
import time

import httpx
import pytest

import detector
import websearch

RSS = """<rss><channel>
<item><title>Keir Starmer meets Modi in Delhi - BBC</title><link>https://news.google.com/rss/articles/abc</link>
<pubDate>Tue, 15 Dec 2026 08:48:01 GMT</pubDate><source url="https://www.bbc.com">BBC</source></item>
<item><title>Shocking secret the PM hides - Random Blog</title><link>https://news.google.com/rss/articles/def</link>
<pubDate>Tue, 15 Dec 2026 09:00:00 GMT</pubDate><source url="https://random-blog.example">Random Blog</source></item>
</channel></rss>"""


def wikidata_response(params):
    action = params["action"]
    if action == "wbsearchentities":
        return {"search": [{"id": "Q145"}]}
    if params.get("props") == "labels":
        return {"entities": {"Q1": {"labels": {"en": {"value": "Keir Starmer"}}},
                             "Q2": {"labels": {"en": {"value": "London"}}},
                             "Q3": {"labels": {"en": {"value": "Prime Minister of the United Kingdom"}}}}}
    statement = lambda value, **extra: {"rank": "normal", "mainsnak": {"datavalue": {"value": value}}, **extra}
    return {"entities": {"Q145": {
        "labels": {"en": {"value": "United Kingdom"}},
        "claims": {
            "P6": [statement({"id": "Q9"}, qualifiers={"P582": [{}]}), statement({"id": "Q1"})],
            "P36": [statement({"id": "Q2"})],
            "P1082": [statement({"amount": "+67326569"}, qualifiers={
                "P585": [{"datavalue": {"value": {"time": "+2021-00-00T00:00:00Z", "precision": 9}}}]})],
        },
    }}}


@pytest.fixture(autouse=True)
def _fresh_caches(monkeypatch):
    for cached in (websearch._wikidata_entity_ids, websearch._wikidata_entities, websearch._wikidata_labels,
                   websearch._google_news, websearch._brave):
        cached.cache_clear()
    monkeypatch.setattr(websearch, "_wikidata", wikidata_response)
    monkeypatch.setattr(websearch, "_get", lambda url, **kw: httpx.Response(
        200, text=RSS, request=httpx.Request("GET", url)))
    yield


def test_trusted_domains():
    assert websearch.is_trusted("www.bbc.co.uk") and websearch.is_trusted("pib.gov.in")
    assert websearch.is_trusted("india.gov.in") and websearch.is_trusted("altnews.in")
    assert not websearch.is_trusted("random-blog.example") and not websearch.is_trusted("bbc.co.uk.evil.example")


def test_wikidata_facts_are_current_plain_sentences():
    item = websearch.wikidata_facts("UK")
    assert item["source"] == "Wikidata: United Kingdom"
    assert item["url"] == "https://www.wikidata.org/wiki/Q145"
    text = item["snippet"]
    assert "The head of government (such as the prime minister) of United Kingdom is Keir Starmer." in text
    assert "The capital of United Kingdom is London." in text
    assert "The population of United Kingdom is 67,326,569 (as of 2021)." in text
    assert "Q9" not in text  # the ended statement is left out


def test_news_keeps_only_trusted_outlets_and_strips_source_suffix():
    items = websearch.news_headlines("Keir Starmer Modi")
    assert [(i["source"], i["snippet"], i["_published"]) for i in items] == [
        ("News: BBC", "Keir Starmer meets Modi in Delhi", "2026-12-15")
    ]


def test_web_pages_need_a_brave_key(monkeypatch):
    monkeypatch.setattr(websearch, "BRAVE_API_KEY", "")
    assert websearch.web_pages("claim", "query", lambda *a: (0, "")) == []


def test_one_failing_source_does_not_drop_the_others(monkeypatch):
    def broken(name):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(websearch, "wikidata_facts", broken)
    items, failed = websearch.evidence("Keir Starmer met Modi.", "Keir Starmer Modi", ["Keir Starmer"],
                                       lambda claim, title, text: (1, text))
    assert failed is True
    assert [item["source"] for item in items] == ["News: BBC"]
    assert all(item["_fresh"] for item in items)


def scores(entailment, contradiction):
    return {"entailment": entailment, "neutral": 1 - entailment - contradiction, "contradiction": contradiction}


def test_live_facts_outrank_old_wikipedia_for_changing_facts(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    old_copy = [{"source": "Wikipedia: Rishi Sunak", "url": "w", "snippet": "Sunak is Prime Minister.", "_primary": True}]
    live = [{"source": "Wikidata: United Kingdom", "url": "d", "snippet": "Head of government is Keir Starmer.",
             "_fresh": True}]
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda claim: list(old_copy))
    monkeypatch.setattr(detector, "_reportedness_check", lambda *a: (None, []))
    monkeypatch.setattr(detector.websearch, "evidence", lambda *a: (list(live), False))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: (
        scores(0.95, 0.01) if "Sunak" in premise else scores(0.01, 0.95)))
    result = detector._check_claim("Rishi Sunak is the current Prime Minister of the United Kingdom.")
    assert result["label"] == "REFUTES"
    assert result["evidence"][0]["source"] == "Wikidata: United Kingdom"


def test_web_step_skipped_when_subject_article_decides(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(detector.websearch, "evidence", lambda *a: pytest.fail("web searched"))
    evidence = [{"_scores": scores(0.95, 0.01), "_primary": True}]
    assert detector._with_web_evidence("Mars has two moons.", evidence) == (evidence, False)


def test_site_key_groups_an_organisations_domains():
    assert websearch.site_key("www.bbc.co.uk") == websearch.site_key("bbc.com") == "bbc"
    assert websearch.same_site("altnews.in", "www.altnews.in")
    assert not websearch.same_site("thehindu.com", "hindustantimes.com")
    assert not websearch.same_site("", "bbc.com")


def test_news_never_uses_the_checked_articles_own_site():
    assert websearch.news_headlines("Keir Starmer Modi", exclude="bbc.co.uk") == []


def test_claim_evidence_drops_the_articles_own_site(monkeypatch):
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda claim: [
        {"source": "GDELT: altnews.in", "url": "https://altnews.in/same", "snippet": "Same story."},
        {"source": "Wikipedia: Narendra Modi", "url": "https://en.wikipedia.org/wiki/Narendra_Modi",
         "snippet": "Modi is Prime Minister."},
    ])
    monkeypatch.setattr(detector, "_reportedness_check", lambda *a: (None, []))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: scores(0.9, 0.01))
    result = detector._verify_with_topic("Modi visited Canada in December.", "", "www.altnews.in")
    assert [item["source"] for item in result["evidence"]] == ["Wikipedia: Narendra Modi"]


def test_cross_check_counts_other_outlets_reporting_the_same_story(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "_google_news", lambda query, bucket: (
        ("Europe votes to develop its own astronaut programme", "u1", "reuters.com", "Reuters", ""),
        ("ESA explores independence from Nasa and SpaceX", "u2", "bbc.co.uk", "BBC", ""),
        ("Cricket: India win the series", "u3", "thehindu.com", "The Hindu", ""),
        ("Europe votes against developing independent astronaut programme", "u4", "dw.com", "DW", ""),
        ("Europe astronaut programme vote", "u5", "random-blog.example", "Blog", ""),
    ))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: (
        scores(0.02, 0.9) if "against" in premise else scores(0.8, 0.02)))
    result = detector.cross_check("Europe votes to develop independent astronaut programme", "bbc.com")
    assert result["searched"] is True
    assert [o["name"] for o in result["reporting"]] == ["Reuters"]   # not BBC (own site), not cricket, not blog
    assert [o["name"] for o in result["disputing"]] == ["DW"]


def test_cross_check_ignores_page_titles_that_are_not_stories(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "_google_news", lambda *a: pytest.fail("searched for 'Home'"))
    assert detector.cross_check("Home", "theonion.com")["searched"] is False


def test_unrelated_headlines_are_not_evidence_and_loose_ones_cannot_refute(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    claim = "ESA explores independence from Nasa and SpaceX."
    headlines = [
        {"source": "News: CBS News", "url": "a", "snippet": "NASA seeking help to develop a lower-cost Mars mission"},
        {"source": "News: Reuters", "url": "b", "snippet": "ESA budget row as Nasa deal is rejected"},
        {"source": "News: DW", "url": "c", "snippet": "ESA explores independence from Nasa and SpaceX, ministers say"},
    ]
    monkeypatch.setattr(detector.websearch, "evidence", lambda *a: (list(headlines), False))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: (
        scores(0.9, 0.01) if "ministers" in premise else scores(0.01, 0.95)))
    evidence, _ = detector._with_web_evidence(claim, [])
    stances = {item["source"]: item["stance"] for item in evidence}
    assert "News: CBS News" not in stances                 # different story: dropped
    assert stances["News: Reuters"] == "NOT ENOUGH INFO"   # related, too loose to refute
    assert stances["News: DW"] == "SUPPORTS"


def test_brave_articles_one_per_trusted_outlet_never_own_site(monkeypatch):
    monkeypatch.setattr(websearch, "BRAVE_API_KEY", "test-key")
    monkeypatch.setattr(websearch, "_brave", lambda query, bucket: (
        ("ESA story", "https://www.bbc.com/news/esa", "BBC snippet"),          # own organisation
        ("ESA votes", "https://www.reuters.com/science/esa", "Reuters snippet"),
        ("ESA again", "https://www.reuters.com/world/esa-2", "Second Reuters"),  # same outlet
        ("ESA blog", "https://random-blog.example/esa", "Blog"),                 # not trusted
        ("ESA plan", "https://www.dw.com/en/esa", "DW snippet"),
    ))
    monkeypatch.setattr(websearch, "_read_page", lambda url: None)  # page unreadable: use snippet
    found = websearch.brave_articles("ESA independence", exclude="bbc.co.uk")
    assert [(item["name"], item["text"]) for item in found] == [
        ("reuters.com", "Reuters snippet"), ("dw.com", "DW snippet")]


def test_cross_check_uses_full_articles_when_brave_is_on(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "BRAVE_API_KEY", "test-key")
    monkeypatch.setattr(websearch, "_google_news", lambda *a: ())   # headlines worded differently: none match
    monkeypatch.setattr(websearch, "brave_articles", lambda query, exclude="", limit=3: [
        {"name": "Reuters", "title": "Europe space vote", "url": "https://reuters.com/a", "published": "",
         "text": "Ministers backed a plan. European ministers voted to develop an independent astronaut programme."},
        {"name": "DW", "title": "Cricket", "url": "https://dw.com/b", "published": "",
         "text": "India won the cricket series on Sunday."},
    ])
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: (
        scores(0.92, 0.01) if "astronaut" in premise else scores(0.05, 0.1)))
    result = detector.cross_check("Europe votes to develop independent astronaut programme", "bbc.com")
    assert [o["name"] for o in result["reporting"]] == ["Reuters"]
    assert "independent astronaut programme" in result["reporting"][0]["quote"]
    assert result["disputing"] == []


def test_brave_pauses_after_rate_limit(monkeypatch):
    websearch._brave.cache_clear()
    monkeypatch.setattr(websearch, "_brave_down_until", 0.0)
    monkeypatch.setattr(websearch, "BRAVE_INTERVAL", 0)

    def limited(url, **kw):
        raise httpx.HTTPStatusError("429", request=httpx.Request("GET", url),
                                    response=httpx.Response(429, request=httpx.Request("GET", url)))
    monkeypatch.setattr(websearch, "_get", limited)
    with pytest.raises(httpx.HTTPStatusError):
        websearch._brave("q1", 0)
    monkeypatch.setattr(websearch, "_get", lambda *a, **k: pytest.fail("called during the pause"))
    with pytest.raises(httpx.HTTPError):
        websearch._brave("q2", 0)


# ---- news mode: background sources must be about the story; cross-check by names and topic

TRADE_HEADLINE = "Dairy, cereals and sugar off the table: Understanding India's red lines in US trade deal"
TRADE_LEAD = ("Even as New Delhi seeks better access to international markets for its exporters, it has drawn "
              "firm red lines in the interim trade agreement between India and the United States.")


def test_news_mode_background_article_about_one_word_cannot_decide(monkeypatch):
    monkeypatch.setattr(detector, "_retrieve_evidence", lambda claim: [
        {"source": "Wikipedia: Dairy", "url": "https://en.wikipedia.org/wiki/Dairy", "_title": "Dairy",
         "snippet": "A dairy is a place where milk is stored and where butter, cheese and ice cream are made."},
    ])
    monkeypatch.setattr(detector, "_reportedness_check", lambda *a: (None, []))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: scores(0.02, 0.95))
    news = detector._verify_with_topic(TRADE_HEADLINE, "", "timesofindia.indiatimes.com")
    assert news["label"] == "NOT ENOUGH INFO"
    assert news["evidence"][0]["note"].startswith("Background only")
    # The same text pasted as plain text (not news mode) is judged as before.
    assert detector._verify_with_topic(TRADE_HEADLINE, "")["label"] == "REFUTES"


def test_news_mode_keeps_sources_about_the_story():
    claim = "India and the US signed an interim trade deal at the G20 summit in December 2026."
    about = {"_title": "India–United States relations",
             "snippet": "India and the US signed an interim trade deal at the G20 summit in December 2026."}
    unrelated = {"_title": "VinFast", "snippet": "VinFast is opening new factories in India this year."}
    assert detector._about_story(claim, about) is True
    assert detector._about_story(claim, unrelated) is False
    assert detector._about_story("This approach is reflected in the agreement.", about) is False  # no names


def test_story_terms_ignore_title_case_and_keep_multi_word_names():
    names, topic = detector._story_terms(TRADE_HEADLINE, TRADE_LEAD)
    assert names == ["India", "US", "New Delhi", "United States"]
    assert "trade" in topic and "understanding" not in topic
    same = detector._same_story_topic
    assert same(names, topic, "India, US sign 'historic' interim trade deal after PM Modi, Trump meet")
    assert not same(names, topic, "Australia and US agree new trade terms")   # one name only
    assert not same(names, topic, "India beat US in cricket thriller")       # names, different topic


def test_cross_check_counts_differently_worded_coverage_of_the_same_story(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    queries = []

    def google_news(query, bucket):
        queries.append(query)
        return (
            ("India, US sign 'historic' interim trade deal after PM Modi, Trump meet", "u1", "ndtv.com", "NDTV", ""),
            ("Piyush Goyal: India-US trade pact keeps dairy out", "u2", "thehindu.com", "The Hindu", ""),
            ("India beat US in cricket thriller", "u3", "espncricinfo.com", "ESPNcricinfo", ""),
            ("Australia and US agree new trade terms", "u4", "reuters.com", "Reuters", ""),
        )
    monkeypatch.setattr(websearch, "_google_news", google_news)
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: scores(0.2, 0.1))  # neutral wording
    result = detector.cross_check(TRADE_HEADLINE, "timesofindia.indiatimes.com", TRADE_LEAD)
    assert any("India" in q and "trade" in q and "Understanding" not in q for q in queries)
    assert sorted(o["name"] for o in result["reporting"]) == ["NDTV", "The Hindu"]
    assert result["disputing"] == []


# ---- fact-checker lookup: debunks of the same claim

DEBUNKS = (
    ("Video Of Woman Blaming Punjab CM Mann For Drug Addiction Is AI-Edited | BOOM", "u1", "boomlive.in", "BOOM Fact Check", ""),
    ("This viral video allegedly showing Punjab CM Bhagwant Mann in an intoxicated state is a deepfake", "u2", "factly.in", "FACTLY", ""),
    ("Home - Newschecker", "u3", "newschecker.in", "Newschecker", ""),
    ("Woman blaming Mann for drugs: what the video shows", "u4", "random-blog.example", "Blog", ""),
)


def test_fact_checker_lookup_matches_only_the_same_claim(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "_google_news", lambda query, bucket: DEBUNKS)
    found = detector.fact_checker_lookup(
        "Woman blames Punjab CM Bhagwant Mann for drug addiction in viral video",
        "A video shows a woman accusing Punjab Chief Minister Bhagwant Mann of spreading drug addiction.",
    )
    assert [(f["name"], f["verdict"]) for f in found] == [("BOOM Fact Check", "false")]  # not the other Mann video
    assert found[0]["title"] == "Video Of Woman Blaming Punjab CM Mann For Drug Addiction Is AI-Edited"


def test_fact_checker_lookup_ignores_real_stories_on_other_topics(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "_google_news", lambda query, bucket: DEBUNKS)
    assert detector.fact_checker_lookup(TRADE_HEADLINE, TRADE_LEAD) == []


def test_fact_check_verdict_from_headline():
    assert detector._fact_check_verdict("Viral clip shared with false communal angle") == "false"
    assert detector._fact_check_verdict("Photo of flooded airport is AI-generated") == "false"
    assert detector._fact_check_verdict("Yes, the government did announce free rations") == "true"
    assert detector._fact_check_verdict("What we know about the viral school notice") == "unclear"
    assert detector._fact_check_verdict("No, the PM did not ban cash withdrawals") == "false"
    assert detector._fact_check_verdict("Video Claiming To Show A Drunk Bhagwant Mann Is Not Real") == "false"
    assert detector._fact_check_verdict("Real photo of the new Parliament building") == "true"


def test_cut_off_fragments_are_not_claims():
    assert detector._too_thin("He is k...")
    assert not detector._too_thin("Saturn has rings.")
    claims = detector.extract_claims("The CBI arrested three ED officers in Delhi. He is k... Saturn has rings.")
    assert "He is k..." not in claims


def test_headline_cannot_refute_a_claim_it_shares_no_words_with():
    item = {"source": "News: The Guardian", "snippet": "An insult: owners not told about plan to rename K'gari"}
    assert detector._headline_overlap("He is.", item) is False


def test_cross_check_reads_abbreviations_and_two_part_headlines(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "_google_news", lambda query, bucket: (
        ("Lt Governor Manoj Sinha nominates 5 members to J&K Assembly, House strength rises to 95", "u1",
         "indiatoday.in", "India Today", ""),
        ("J&K Lt Governor nominates 5 to assembly, including killed Kashmiri Pandits' children", "u2",
         "indianexpress.com", "The Indian Express", ""),
        ("Ladakh rally: Wangchuk asks Centre to restore rights", "u3", "thehindu.com", "The Hindu", ""),
    ))
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: (
        scores(0.85, 0.02) if "nominat" in premise and "nominat" in hypothesis else scores(0.1, 0.1)))
    result = detector.cross_check(
        "LG nominates 5 to J&K assembly; Valley parties allege bid to disempower Muslims, facilitate Op Lotus",
        "timesofindia.indiatimes.com",
        "Lieutenant governor Manoj Sinha nominated five persons as members of the Jammu and Kashmir assembly on Tuesday.",
    )
    assert sorted(o["name"] for o in result["reporting"]) == ["India Today", "The Indian Express"]


def test_expand_abbreviations():
    assert detector._expand_abbreviations("LG nominates 5 to J&K assembly") == \
        "Lieutenant Governor nominates 5 to Jammu and Kashmir assembly"
    assert detector._expand_abbreviations("US, UK and the HC") == "United States, United Kingdom and the High Court"
    assert detector._expand_abbreviations("let us go") == "let us go"


def test_differently_worded_headline_is_not_a_dispute_when_our_lead_agrees(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "_google_news", lambda query, bucket: (
        ("CBI arrests 3 ED officials for demanding Rs 90 lakh bribe from businessman", "u1", "deccanherald.com",
         "Deccan Herald", ""),
    ))
    lead = "The CBI has arrested three ED officers for allegedly demanding a bribe of Rs 90 lakh from a businessman."
    # headline vs headline looks contradictory to the model; our first sentence agrees with theirs
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: (
        scores(0.9, 0.02) if premise == lead else scores(0.05, 0.8)))
    result = detector.cross_check("A Rs 90 lakh bribe plot, a 'Virat Kohli' link, and 3 ED officials arrested",
                                  "indianexpress.com", lead)
    assert result["disputing"] == [] and [o["name"] for o in result["reporting"]] == ["Deccan Herald"]


def test_outlets_that_only_differ_on_figures_still_report_the_story(monkeypatch):
    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "_google_news", lambda query, bucket: (
        ("Code word 'Virat Kohli 657': CBI arrests 3 ED officials for demanding Rs 1 crore bribe", "u1",
         "deccanherald.com", "Deccan Herald", ""),
    ))
    # Contradiction only while the amounts are in the sentences.
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: (
        scores(0.1, 0.9) if any(ch.isdigit() for ch in premise + hypothesis) else scores(0.6, 0.05)))
    result = detector.cross_check("CBI arrests 3 ED officials over Rs 90 lakh bribe, 'Virat Kohli 657' code word",
                                  "indianexpress.com")
    assert result["disputing"] == []
    assert [(o["name"], o.get("figures_differ")) for o in result["reporting"]] == [("Deccan Herald", True)]


def test_unreachable_gdelt_is_skipped_for_longer_each_time(monkeypatch):
    calls = []

    def down(query):
        calls.append(query)
        raise httpx.ConnectTimeout("no route")

    monkeypatch.setattr(detector, "GDELT_ENABLED", True)   # off by default; this test turns it on
    monkeypatch.setattr(detector, "_cached_gdelt_news", down)
    monkeypatch.setattr(detector, "_gdelt_down_until", 0.0)
    monkeypatch.setattr(detector, "_gdelt_failures", 0)
    assert detector._gdelt_news("a") is None
    first_pause = detector._gdelt_down_until - detector.time.monotonic()
    assert detector._gdelt_news("b") is None and calls == ["a"]   # skipped during the pause
    monkeypatch.setattr(detector, "_gdelt_down_until", 0.0)        # pause over, fails again
    assert detector._gdelt_news("c") is None
    assert detector._gdelt_down_until - detector.time.monotonic() > first_pause * 1.5


def test_news_link_statements_skip_wikidata(monkeypatch):
    seen = {}

    def fake_evidence(claim, query, subjects, best_passage, exclude=""):
        seen["subjects"] = subjects
        return [], False

    monkeypatch.setattr(detector, "WEB_SEARCH", True)
    monkeypatch.setattr(websearch, "evidence", fake_evidence)
    token = detector._NEWS_MODE.set(True)
    try:
        detector._with_web_evidence("India and the United States signed a trade deal.", [])
    finally:
        detector._NEWS_MODE.reset(token)
    assert seen["subjects"] == []


def test_encyclopedia_cannot_refute_a_news_event():
    claim = "Jammu and Kashmir Lieutenant Governor Manoj Sinha on Tuesday nominated five members to the Assembly."
    item = {"source": "Wikipedia: Manoj Sinha", "url": "w",
            "snippet": "Manoj Sinha was elected to the Lok Sabha from Ghazipur; he became Lieutenant Governor of Jammu and Kashmir.",
            "_scores": {"entailment": 0.0, "neutral": 0.27, "contradiction": 0.73}}
    token = detector._NEWS_MODE.set(True)
    try:
        [gated] = detector._story_gate(claim, [item])
    finally:
        detector._NEWS_MODE.reset(token)
    assert gated["_scores"]["contradiction"] < detector.BLOCKING_STANCE and gated["stance"] != "REFUTES"
    # pasted text (not a news link) keeps Wikipedia's power to refute
    assert detector._story_gate(claim, [item])[0]["_scores"]["contradiction"] == 0.73


# The real function: this module's autouse fixture replaces websearch._wikidata with a fake.
_REAL_WIKIDATA = websearch._wikidata

class _Resp:
    def __init__(self, status=200, data=None, headers=None):
        import httpx
        self.status_code, self._data, self.headers = status, data or {}, httpx.Headers(headers or {})
        self.request = httpx.Request("GET", websearch.WIKIDATA_API)

    def json(self):
        return self._data

    def raise_for_status(self):
        import httpx
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("error", request=self.request, response=self)


def test_wikidata_answers_are_cached_on_disk(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(websearch, "_get", lambda url, **kw: calls.append(kw) or _Resp(data={"search": []}))
    monkeypatch.setattr(websearch, "_wikidata_cache", websearch._DiskCache(str(tmp_path / "wd.sqlite"), 3600))
    monkeypatch.setattr(websearch, "_wikidata_down_until", 0.0)
    params = {"action": "wbsearchentities", "search": "Bhutan"}
    assert _REAL_WIKIDATA(params) == {"search": []}
    assert _REAL_WIKIDATA(dict(params)) == {"search": []}
    assert len(calls) == 1
    # a new cache object on the same file, as after a server restart
    monkeypatch.setattr(websearch, "_wikidata_cache", websearch._DiskCache(str(tmp_path / "wd.sqlite"), 3600))
    _REAL_WIKIDATA(params)
    assert len(calls) == 1


def test_wikidata_waits_only_as_long_as_asked_after_429(monkeypatch):
    import httpx
    monkeypatch.setattr(websearch, "_wikidata_down_until", 0.0)
    monkeypatch.setattr(websearch, "_get", lambda url, **kw: _Resp(429, headers={"Retry-After": "5"}).raise_for_status())
    start = time.time()
    with pytest.raises(httpx.HTTPStatusError):
        _REAL_WIKIDATA({"action": "wbsearchentities", "search": "Paro"})
    assert 4 <= websearch._wikidata_down_until - start <= 6
    with pytest.raises(httpx.HTTPError):   # skipped while Wikidata asked us to wait
        _REAL_WIKIDATA({"action": "wbsearchentities", "search": "Thimphu"})
    monkeypatch.setattr(websearch, "_wikidata_down_until", 0.0)


def test_wikidata_timeout_does_not_switch_it_off(monkeypatch):
    import httpx
    monkeypatch.setattr(websearch, "_wikidata_down_until", 0.0)

    def slow(url, **kw):
        raise httpx.ReadTimeout("slow")
    monkeypatch.setattr(websearch, "_get", slow)
    with pytest.raises(httpx.TimeoutException):
        _REAL_WIKIDATA({"action": "wbsearchentities", "search": "Everest"})
    assert websearch._wikidata_down_until == 0.0
