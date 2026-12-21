"""Tests for news-link checking: link safety, extraction, signals, headline check (no network)."""
import os
import socket
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
import pytest

import article
import detector

PUBLIC_IP = "93.184.216.34"


def resolver(address=PUBLIC_IP):
    def resolve(host, port, type=None):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]
    return resolve


PAGE = """<html><head>
<title>Moon landing anniversary | Daily Example</title>
<meta property="og:site_name" content="Daily Example">
<meta property="article:published_time" content="2019-07-20T08:00:00Z">
<script type="application/ld+json">{"@type": "NewsArticle", "headline": "Apollo 11 landed on the Moon in 1969",
 "datePublished": "2019-07-20"}</script>
</head><body><nav><p>Home News Sport Weather and many other navigation links here</p></nav>
<article>
<p>Apollo 11 was the American spaceflight that first landed humans on the Moon on 20 July 1969.</p>
<p>Commander Neil Armstrong and lunar module pilot Buzz Aldrin landed the Apollo Lunar Module Eagle.</p>
<p>Armstrong became the first person to step onto the lunar surface six hours and 39 minutes later.</p>
<p>Michael Collins flew the command module Columbia alone in lunar orbit while they were on the surface.</p>
</article><footer><p>Copyright Daily Example. All rights reserved. Contact us for more information.</p></footer>
</body></html>"""


@pytest.mark.parametrize("url", [
    "ftp://example.com/file",
    "http://user:pass@example.com/",
    "https://example.com:8080/",
    "not a url at all",
])
def test_check_url_rejects_bad_links(url):
    with pytest.raises(article.ArticleError):
        article.check_url(url, resolver())


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "192.168.1.10", "169.254.169.254", "::1", "0.0.0.0"])
def test_check_url_blocks_private_and_local_addresses(address):
    with pytest.raises(article.ArticleError, match="private or local"):
        article.check_url("http://internal.example/", resolver(address))


def test_check_url_adds_scheme_and_drops_fragment():
    assert article.check_url("example.com/news#top", resolver()) == "https://example.com/news"


def test_fetch_checks_every_redirect_hop():
    def handler(request):
        if request.url.host == "news.example":
            return httpx.Response(302, headers={"location": "http://evil.example/"})
        return httpx.Response(200, html="<p>secret</p>")

    def resolve(host, port, type=None):
        address = "127.0.0.1" if host == "evil.example" else PUBLIC_IP
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(article.ArticleError, match="private or local"):
        article.fetch_html("https://news.example/story", client=client, resolve=resolve)


@pytest.mark.parametrize("response, message", [
    (httpx.Response(403), "blocked"),
    (httpx.Response(404), "HTTP 404"),
    (httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}), "isn't a web page"),
])
def test_fetch_reports_unusable_pages(response, message):
    client = httpx.Client(transport=httpx.MockTransport(lambda request: response))
    with pytest.raises(article.ArticleError, match=message):
        article.fetch_html("https://news.example/story", client=client, resolve=resolver())


def test_fetch_limits_page_size(monkeypatch):
    monkeypatch.setattr(article, "MAX_BYTES", 100)
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, html="x" * 500)))
    with pytest.raises(article.ArticleError, match="too large"):
        article.fetch_html("https://news.example/story", client=client, resolve=resolver())


def test_built_in_extractor_reads_headline_date_and_article_text(monkeypatch):
    monkeypatch.setattr(article, "trafilatura", None)
    fields = article.extract(PAGE, "https://daily.example/moon")
    assert fields["title"] == "Apollo 11 landed on the Moon in 1969"
    assert fields["site"] == "Daily Example"
    assert fields["date"] == "2019-07-20"
    assert "Neil Armstrong" in fields["text"]
    assert "navigation links" not in fields["text"] and "Copyright" not in fields["text"]
    assert fields["extractor"] == "built-in"


CLUTTERED_PAGE = """<html><head><title>Trade deal explained | The Daily Example</title></head><body>
<div><p>Be respectful \u00b7 Example community guidelines</p>
<ul><li><a href="/a">India-US interim trade deal signed after PM meets President at G20 Summit</a></li>
<li><a href="/b">Dairy, cereals and sugar off the table: Understanding India's red lines in trade deal</a></li></ul>
<p><a href="/c">AI cheating in campus tests prompts companies to withdraw job offers this year</a></p>
<p>India's plan to buy goods worth $500 billion from the US over five years is not legally binding, the minister said.</p>
<p>The purchases will depend on product availability, technical feasibility and commercial terms, he added.</p>
<p>The figure forms part of the interim India-US trade agreement signed earlier this month in Johannesburg.</p>
</div></body></html>"""


def test_built_in_extractor_skips_related_links_and_boilerplate(monkeypatch):
    monkeypatch.setattr(article, "trafilatura", None)
    text = article.extract(CLUTTERED_PAGE, "https://daily.example/trade")["text"]
    assert "$500 billion" in text and "commercial terms" in text
    assert "community guidelines" not in text
    assert "red lines" not in text and "AI cheating" not in text


def test_built_in_extractor_prefers_publisher_article_body(monkeypatch):
    monkeypatch.setattr(article, "trafilatura", None)
    body = ("NEW DELHI: The plan is not a legally binding commitment, the minister said. "
            "It will depend on product availability, technical feasibility and commercial terms, officials explained. "
            "Private sector considerations will also be taken into account over the five years.The list covers energy products, aircraft and data centre equipment.")
    page = ('<html><head><script type="application/ld+json">{"@type": "NewsArticle", "headline": "Deal explained",'
            ' "articleBody": "%s"}</script></head><body><p><a href="/x">Unrelated related story headline about'
            ' something else entirely</a></p></body></html>' % body)
    lines = article.extract(page, "https://daily.example/deal")["text"].splitlines()
    assert lines[0].startswith("NEW DELHI") and "Unrelated" not in " ".join(lines)
    assert "The list covers energy products, aircraft and data centre equipment." in lines  # glued sentence split off


def test_fetch_article_end_to_end_with_signals(monkeypatch):
    monkeypatch.setattr(article, "trafilatura", None)
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, html=PAGE)))
    page = article.fetch_article(
        "https://www.theonion.com/moon", client=client, resolve=resolver(), today=date(2026, 12, 15)
    )
    assert page.domain == "theonion.com"
    assert page.title.startswith("Apollo 11")
    kinds = [signal["kind"] for signal in page.signals]
    assert kinds == ["satire", "old_news"]
    assert "7 years ago" in page.signals[1]["text"]
    assert page.to_dict()["type"] == "url"


def test_fetch_article_without_text_asks_for_paste(monkeypatch):
    monkeypatch.setattr(article, "trafilatura", None)
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, html="<html><title>App</title><div id=root></div></html>")
    ))
    with pytest.raises(article.ArticleError, match="paste it instead"):
        article.fetch_article("https://app.example/", client=client, resolve=resolver())


def test_source_signals_for_fact_checker_and_missing_date():
    signals = article.source_signals("altnews.in", "", today=date(2026, 12, 15))
    assert [signal["kind"] for signal in signals] == ["fact_checker", "no_date"]
    assert article.source_signals("news.example", "2026-12-01", today=date(2026, 12, 15)) == []


def test_headline_check(monkeypatch):
    body = (
        "The city council met on Monday. The council approved a new park in the north district. "
        "Construction starts next spring."
    )
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: {
        "entailment": 0.05, "neutral": 0.1, "contradiction": 0.85,
    })
    result = detector.headline_check("Council rejects new park", body)
    assert result["result"] == "contradicts"
    assert "park" in result["quote"]
    monkeypatch.setattr(detector, "_nli_scores", lambda premise, hypothesis: {
        "entailment": 0.9, "neutral": 0.05, "contradiction": 0.05,
    })
    assert detector.headline_check("Council approves new park", body)["result"] == "matches"
    assert detector.headline_check("", body) is None


def test_author_bios_teasers_and_read_more_are_not_article_text(monkeypatch):
    monkeypatch.setattr(article, "trafilatura", None)
    page = ("<html><head><title>Bribe plot</title></head><body><article>"
            "<p>Mahender Singh Manral is an Assistant Editor with the national bureau of The Indian Express. "
            "He is k... Read More The CBI has arrested three Enforcement Directorate officers for allegedly "
            "demanding a bribe of Rs 90 lakh from a Delhi-based businessman.</p>"
            "<p>The officers were posted at the agency's Visakhapatnam sub-zonal office, officials said on Tuesday.</p>"
            "</article></body></html>")
    text = article.extract(page, "https://news.example/bribe")["text"]
    assert text.startswith("The CBI has arrested three Enforcement Directorate officers")
    assert "Assistant Editor" not in text and "He is k" not in text and "Read More" not in text
