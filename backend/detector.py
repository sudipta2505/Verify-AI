"""Claim verification using free public evidence sources and a writing-style model."""
import contextvars
from collections import Counter
from contextlib import contextmanager
import json
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from functools import lru_cache

import httpx

import article as articles
import quantities
import websearch
import wikilocal
from pathlib import Path

TEXT_MODEL = os.getenv("TEXT_MODEL", "hamzab/roberta-fake-news-classification")
FAKE_LABEL = os.getenv("FAKE_LABEL", "FAKE")
DEFAULT_NLI_MODEL = "MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli"


def _resolve_nli_model(value):
    """NLI_MODEL may name a fine-tuned copy: a Hugging Face name, or a folder given from
    backend/ ("nli_models/verify-ai-nli") or as a full path. Empty means the standard model."""
    if not value:
        return DEFAULT_NLI_MODEL
    inside = Path(__file__).parent / value
    return str(inside) if inside.is_dir() else value


NLI_MODEL = _resolve_nli_model(os.getenv("NLI_MODEL"))
# A copy fine-tuned on Wikipedia passages (training/README.md) judges Wikipedia evidence only;
# news and web snippets, which it never saw in training, stay with NLI_MODEL. Empty: off.
WIKI_NLI_MODEL = _resolve_nli_model(os.getenv("WIKI_NLI_MODEL")) if os.getenv("WIKI_NLI_MODEL") else ""
# The larger, more accurate model re-scores only the few passages that can decide a claim.
LARGE_NLI_MODEL = os.getenv("LARGE_NLI_MODEL", "MoritzLaurer/DeBERTa-v3-large-mnli-fever-anli-ling-wanli")
LARGE_NLI_PASSAGES = 3
FACTCHECK_KEY = os.getenv("FACTCHECK_KEY")
# Wikimedia throttles anonymous API clients; a contact (URL or email) in the
# User-Agent, as their policy asks, makes 429 responses much rarer.
WIKIPEDIA_CONTACT = os.getenv("WIKIPEDIA_CONTACT", "")
# With a local Wikipedia copy (wikilocal.py) the online API is only a fallback for pages the
# copy lacks; WIKIPEDIA_ONLINE=0 turns that fallback off (fully offline, reproducible runs).
WIKIPEDIA_ONLINE = os.getenv("WIKIPEDIA_ONLINE", "1") != "0"
# Third step (websearch.py): live Wikidata facts, news headlines and (with BRAVE_API_KEY) web
# pages, used when Wikipedia cannot decide or the claim is about something that changes.
WEB_SEARCH = os.getenv("WEB_SEARCH", "1") != "0"
_TIME_SENSITIVE = re.compile(
    r"\b(?:current(?:ly)?|now|present|incumbent|latest|recent(?:ly)?|today|this (?:year|month|week)|"
    r"as of|still|new(?:ly)? (?:elected|appointed)|prime minister|president|chief minister|governor|"
    r"ceo|chief executive|chairman|chairperson|captain|head of|leader|minister|population|"
    r"record|richest|20(?:2[3-9]|[3-9]\d))\b",
    re.I,
)
MAX_CLAIMS = 5
SOURCE_TIMEOUT = 5
# GDELT is often slow or unreachable (from the Mac server it never answers), so it is off
# unless GDELT=1. Google News covers recent headlines and the "big event" check instead.
GDELT_ENABLED = os.getenv("GDELT", "0") == "1"
# When on, fail fast and stop asking for a while.
GDELT_TIMEOUT = float(os.getenv("GDELT_TIMEOUT", "2"))
GDELT_COOLDOWN = 300
# Parallel claim checks; Wikipedia requests are capped separately to avoid HTTP 429.
CLAIM_WORKERS = 4
WIKIPEDIA_CONCURRENCY = 3
MIN_STYLE_WORDS = 60

logger = logging.getLogger(__name__)
_style_clf = None
_nli_clf = None
_wiki_nli_clf = None
_WIKI_EVIDENCE = contextvars.ContextVar("wiki_evidence", default=False)   # scoring a Wikipedia passage
_model_lock = threading.Lock()  # guards model loading
_style_lock = threading.Lock()  # one inference at a time per model
_nli_lock = threading.Lock()
_wikipedia_slots = threading.BoundedSemaphore(WIKIPEDIA_CONCURRENCY)
_gdelt_down_until = 0.0

_NUMBER_OR_DATE = re.compile(
    r"\b\d+(?:[.,]\d+)*(?:%|st|nd|rd|th)?\b|"
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\s+\d{1,2}(?:,\s*\d{4})?\b|"
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b",
    re.I,
)
_NAMED_ENTITY = re.compile(
    r"\b[A-Z]{2,}\b|\b[A-Z][a-z]+(?:\s+(?:of|the|and|de|van)\s+)?"
    r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b"
)
_FACTUAL_VERB = re.compile(
    r"\b(?:is|are|was|were|be|been|being|has|have|had|does|do|did|"
    r"can|will|contains?|includes?|located|founded|created|invented|"
    r"discovered|announced|reported|won|lost|died|born|became|reached|"
    r"completed|designed|constructed|weighs?|stands?|attracts?|"
    r"produced|caused|increased|decreased|occurred|happened|acquired|"
    r"bought|sold|visited|developed|released|introduced|serves?|"
    r"leads?|wrote|published|signed|passed|approved|banned|requires?|"
    r"consists?|measures?|weighs?|costs?|covers?|owns?|controls?|"
    r"runs?|operates?|states?|shows?|found|built|launched|opened|"
    r"closed|named|appointed|elected|resigned|attended|played|scored|"
    r"ranked|lies|orbits|flows|crosses|extends|reaches)\b",
    re.I,
)
_OPINION = re.compile(
    r"\b(?:i think|i believe|in my opinion|in my view|seems to me|"
    r"i feel|should|ought to|worst|wonderful|terrible|amazing|"
    r"boring|beautiful|ugly|obviously)\b",
    re.I,
)
_COMMON_SENTENCE_STARTS = {
    "a", "an", "according", "after", "although", "as", "at", "before",
    "because", "based", "but", "by", "during", "for", "from", "he",
    "here", "i", "if", "in", "it", "meanwhile", "most", "once", "on",
    "one", "or", "she", "since", "some", "that", "the", "their", "there",
    "these", "they", "this", "those", "to", "we", "when", "while", "with",
}
_ROLE_ENTITY = re.compile(
    r"\b(?:PM|Prime Minister|President|Chief Minister|CM|King|Queen|Pope)\s+"
    r"(?:of\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b"
)
_PROPER_NAME = re.compile(
    r"\b[A-Z][a-z]+(?:\s+(?:(?:of|the|and|de|van)\s+)?[A-Z][a-z]+)+\b"
)
_SINGLE_ENTITY = re.compile(r"\b[A-Z][a-z]{2,}\b")
# Acronyms such as DNA, RNA, NASA, WHO (optionally pluralised: "GPUs").
_ACRONYM = re.compile(r"\b[A-Z]{2,}(?:s\b|\b)")
# Subject written before a comma or "or": "DNA, or deoxyribonucleic acid, is ...".
_LEADING_SUBJECT = re.compile(
    r"^\s*(?:the\s+)?(?P<subject>[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,4})\s*(?:,|\s+or\s)",
)
# "DNA, or deoxyribonucleic acid, is ..." -> alias clause removed before splitting.
_SUBJECT_ALIAS = re.compile(
    r"^(?P<subject>\s*(?:the\s+)?[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,4})"
    r"\s*,?\s+or\s+(?P<alias>[^,()]{2,80}?)\s*,\s*",
)
_DISAMBIGUATION = re.compile(r"\(disambiguation\)\s*$", re.I)
_LEADING_PRONOUN = re.compile(
    r"^(?P<pronoun>It|Its|This\s+(?:process|method|molecule|system|organism|structure|"
    r"technique|reaction|compound|substance|organ|disease|event|theory))\b(?P<rest>.*)$",
    re.S,
)
# Sentence subject before its main verb: "Photosynthesis is ...", "The Eiffel Tower was ...".
_SENTENCE_SUBJECT = re.compile(
    r"^(?:the\s+)?(?P<subject>[A-Z][\w'-]+(?:\s+[\w'-]+){0,3}?)\s+"
    r"(?:is|are|was|were|has|have|had|can|will|does|do)\b",
)
# Words that open a sentence but are not its topic ("These plates ...", "Where ...").
_NON_TOPIC_STARTS = {
    "these", "this", "those", "such", "where", "when", "while", "many", "most", "some",
    "each", "every", "all", "both", "its", "it", "they", "there", "here", "what", "which",
}
# A claim that refers back to the paragraph topic ("These plates ...", "This process ...").
_ANAPHORIC_START = re.compile(r"^(?:these|this|those|such|they|it|its|their)\b", re.I)
# ", known as the asthenosphere," and similar appositives stay inside their clause.
_APPOSITIVE = re.compile(
    r",\s*((?:also\s+)?(?:known|referred\s+to)\s+as|(?:also\s+)?called|named)\s+([^,]{1,80}),",
    re.I,
)
# "convert(s) A into B", "transform A into B", "turn A into B", "change A to B".
_DIRECTIONAL = re.compile(
    r"\b(?P<verb>(?:convert|transform|turn|chang)(?:s|es|ed|ing|e)?)\s+(?P<a>[^,;.]+?)\s+"
    r"(?P<prep>into|to)\s+(?P<b>[^,;.]+?)(?=\s*(?:[,;.]|$|\s+(?:and|which|while|by|in|for)\b))",
    re.I,
)
# Paragraph topic for the claim being verified (set by analyze()).
_TOPIC = contextvars.ContextVar("claim_topic", default="")
# Domain of an article being checked from a link: it must never count as evidence for itself.
_EXCLUDE_SITE = contextvars.ContextVar("exclude_site", default="")
# News mode (claims from a news link): background sources may only decide claims about their own story.
_NEWS_MODE = contextvars.ContextVar("news_mode", default=False)
# Names and places from the whole pasted paragraph ("India", "West Bengal"): pages that only
# share the subject's name ("Brainware", a US company) are dropped unless they mention one.
_CONTEXT = contextvars.ContextVar("paragraph_context", default=())


def _evidence_domain(item):
    if item.get("_domain"):
        return item["_domain"]
    name, _, detail = item.get("source", "").partition(": ")
    if name == "GDELT" and detail:
        return detail
    return websearch.domain_of(item.get("url", ""))


def _without_own_site(items):
    excluded = _EXCLUDE_SITE.get()
    if not excluded:
        return items
    return [item for item in items if not websearch.same_site(_evidence_domain(item), excluded)]

# NLI thresholds for claim-level aggregation (max-evidence logic).
# Switches for the ablation study in evaluate.py. Everything is on in production.
FEATURES = {
    "max_evidence": True,      # off: majority vote of passage stances
    "sentence_premise": True,  # off: the first INTRO_CHARS characters of each page
    "direction_check": True,   # reversed "A into B" claims
    "amount_check": True,      # numbers and units compared with the source
    "primary_override": True,  # the subject's own article settles conflicts
    "title_spans": True,       # exact article titles written in the claim pick the subject
    "paragraph_context": True, # namesake pages outside the paragraph's places/names dropped
    "ranking_check": True,     # "the best / beats any X in India" checked against rankings
    # Phase 1 experiments: helped the tuning claims, gave no held-out gain (Dec 2026), so off by default.
    "sentence_nli": os.getenv("SENTENCE_NLI", "0") == "1",       # the 8 best sentences per page scored one by one
    "meaning_variants": os.getenv("MEANING_VARIANTS", "0") == "1",  # "Soul Food (film)" vs "Soul food"
    "large_nli": os.getenv("LARGE_NLI", "0") == "1",             # deciding passages re-scored by the large model
}
INTRO_CHARS = 1200


@contextmanager
def features(**flags):
    """Temporarily switch pipeline features on or off (used by evaluate.py)."""
    unknown = set(flags) - set(FEATURES)
    if unknown:
        raise ValueError(f"Unknown features: {sorted(unknown)}")
    saved = dict(FEATURES)
    FEATURES.update(flags)
    _cached_wikipedia_for_topic.cache_clear()
    try:
        yield
    finally:
        FEATURES.clear()
        FEATURES.update(saved)
        _cached_wikipedia_for_topic.cache_clear()


STRONG_STANCE = 0.6
BLOCKING_STANCE = 0.5
# The model's own "contradiction" must be this strong to call a claim false. Tuned on FEVER
# claims kept apart from the test sample: at 0.6 it called many claims false that Wikipedia
# simply does not cover. Rule-based contradictions (a wrong amount, a reversed direction)
# keep STRONG_STANCE.
REFUTE_STANCE = float(os.getenv("REFUTE_STANCE", "0.85"))


def _refute_level(scores):
    return STRONG_STANCE if scores.get("_amount") or scores.get("_direction_reversed") else REFUTE_STANCE


def _refutes(scores):
    return scores["contradiction"] >= _refute_level(scores)
MAX_EVIDENCE_PAGES = 3
MAX_PREMISE_SENTENCES = 3
_HONORIFIC_PREFIX = re.compile(r"\b(?:Shri|Sri)\s+(?!Lanka\b)(?=[A-Z])", re.I)
_HONORIFIC_SUFFIX = re.compile(r"\s+Ji\b", re.I)
_SINGULAR_NAME_VERB = re.compile(
    r"\b(?P<name>[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\s+"
    r"(?P<verb>have|are|were|do)\b",
    re.I,
)
_CLAUSE_PREDICATE = re.compile(
    r"(?:is|are|was|were|has|have|does|do|weighs?|measures?|contains?|"
    r"includes?|serves?|stands?|reaches?|completed|designed|built|opened|"
    r"founded|created|constructed|invented|located|became|produced|caused|"
    r"won|lost|died|born|increased|decreased|occurred|happened)",
    re.I,
)
_CLAUSE_SPLIT = re.compile(
    rf";\s*|,\s*(?:and\s+)?(?={_CLAUSE_PREDICATE.pattern}\b)|"
    rf"\s+and\s+(?={_CLAUSE_PREDICATE.pattern}\b)",
    re.I,
)
_PAST_PARTICIPLE = re.compile(
    r"^(?:completed|designed|built|opened|founded|created|constructed|invented)\b",
    re.I,
)
_EVENT_PATTERNS = {
    "death": re.compile(
        r"\b(?:died|dies|dead|death|deaths|killed|assassinated|assassination|"
        r"passed\s+away|passes\s+away)\b",
        re.I,
    ),
    "earthquake": re.compile(r"\b(?:earthquake|quakes?|aftershocks?|seismic)\b", re.I),
    "flood": re.compile(r"\b(?:floods?|flooding|inundation)\b", re.I),
    "cyclone": re.compile(r"\b(?:hurricanes?|cyclones?|typhoons?)\b", re.I),
    "wildfire": re.compile(r"\b(?:wildfires?|forest\s+fires?)\b", re.I),
    "tsunami": re.compile(r"\btsunamis?\b", re.I),
    "tornado": re.compile(r"\btornadoes?\b", re.I),
    "eruption": re.compile(r"\b(?:volcanic\s+eruption|eruptions?)\b", re.I),
    "explosion": re.compile(r"\b(?:explosions?|blasts?|bombings?)\b", re.I),
    "crash": re.compile(r"\b(?:plane|aircraft|train|ship|vehicle)\s+crashes?\b", re.I),
    "landslide": re.compile(r"\blandslides?\b", re.I),
}
_RUMOR_CUES = re.compile(
    r"\b(?:rumou?rs?|hoax|fake|false|unconfirmed|debunk(?:ed|s)?|"
    r"den(?:y|ies|ied)|not\s+true)\b",
    re.I,
)
_NON_ENTITY_WORDS = {
    "a", "an", "the", "pm", "cm", "prime", "minister", "president",
    "chief", "king", "queen", "pope", "earthquake", "flood", "cyclone",
    "hurricane", "typhoon", "wildfire", "fire", "tsunami", "tornado",
    "eruption", "explosion", "crash", "landslide", "died", "dies", "dead",
    # Dates are not names to look up ("14 March 1879" must not become "Middle March").
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday",
}
_QUERY_STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "is", "are", "was", "were",
    "be", "been", "being", "has", "have", "had", "does", "do", "did",
    "can", "will", "would", "could", "should", "in", "on", "at", "for",
    "from", "by", "as", "to", "of", "with", "without", "about", "after",
    "before", "during", "into", "it", "its", "this", "that", "these",
    "those", "which", "who", "whom", "whose", "what", "where", "when",
    "why", "how", "he", "she", "they", "them", "their", "there", "here",
    "tall", "high", "long", "wide", "deep", "heavy", "famous", "known",
}


def _style_classifier():
    global _style_clf
    with _model_lock:
        if _style_clf is None:
            from transformers import pipeline

            _style_clf = pipeline("text-classification", model=TEXT_MODEL)
        return _style_clf


def _active_nli_model():
    """The NLI model for the passage being scored: the Wikipedia-tuned one for Wikipedia."""
    return WIKI_NLI_MODEL if WIKI_NLI_MODEL and _WIKI_EVIDENCE.get() else NLI_MODEL


def _nli_classifier():
    global _nli_clf, _wiki_nli_clf
    with _model_lock:
        from transformers import pipeline

        if WIKI_NLI_MODEL and _active_nli_model() == WIKI_NLI_MODEL:
            if _wiki_nli_clf is None:
                _wiki_nli_clf = pipeline("text-classification", model=WIKI_NLI_MODEL, top_k=None)
            return _wiki_nli_clf
        if _nli_clf is None:
            _nli_clf = pipeline("text-classification", model=NLI_MODEL, top_k=None)
        return _nli_clf


def _is_wikipedia(item):
    return str(item.get("source", "")).startswith("Wikipedia")


def _scored_as(item, score, *args):
    """Run one scoring step with the NLI model that suits the item's source."""
    token = _WIKI_EVIDENCE.set(_is_wikipedia(item))
    try:
        return score(*args)
    finally:
        _WIKI_EVIDENCE.reset(token)


_large_nli_clf = None
_large_nli_failed = False


def _large_nli_classifier():
    """The large NLI model, or None if it cannot be loaded (then the base model decides)."""
    global _large_nli_clf, _large_nli_failed
    with _model_lock:
        if _large_nli_clf is None and not _large_nli_failed:
            try:
                from transformers import pipeline
                _large_nli_clf = pipeline("text-classification", model=LARGE_NLI_MODEL, top_k=None)
            except Exception:
                logger.warning("Large NLI model unavailable; using the base model", exc_info=True)
                _large_nli_failed = True
        return _large_nli_clf


@lru_cache(maxsize=4096)
def _cached_large_nli_scores(premise, hypothesis):
    classifier = _large_nli_classifier()
    if classifier is None:
        return None
    with _nli_lock:
        outputs = classifier({"text": premise, "text_pair": hypothesis}, truncation=True, max_length=512)
    outputs = outputs if isinstance(outputs, list) else [outputs]
    if outputs and isinstance(outputs[0], list):
        outputs = outputs[0]
    scores = {"entailment": 0.0, "neutral": 0.0, "contradiction": 0.0}
    for output in outputs:
        key = _SCORE_KEYS[_nli_label(output["label"], classifier)]
        scores[key] = max(scores[key], float(output["score"]))
    return tuple(scores.items())


def _deciding_scores(premises, hypothesis, base):
    """Base-model scores, with the LARGE_NLI_PASSAGES most decisive premises re-scored by
    the large model (they are the ones that can make a claim true or false)."""
    if not FEATURES["large_nli"] or not premises:
        return base
    order = sorted(range(len(premises)), key=lambda i: -max(base[i]["entailment"], base[i]["contradiction"]))
    upgraded = list(base)
    for i in order[:LARGE_NLI_PASSAGES]:
        large = _cached_large_nli_scores(premises[i], hypothesis)
        if large is None:
            break
        upgraded[i] = dict(large)
    return upgraded


def _fake_probs(texts):
    classifier = _style_classifier()
    model_inputs = [_format_style_input(text) for text in texts]
    with _style_lock:
        outputs = classifier(
            model_inputs,
            truncation=True,
            max_length=512,
            padding=True,  # pad to the longest input, not always 512 tokens
            batch_size=8,
        )
    return [
        output["score"] if output["label"] == FAKE_LABEL else 1 - output["score"]
        for output in outputs
    ]


# A sentence runs to . ! or ? but not through decimals (50.5%), titles (Dr.) or initials (J. K.).
_SEGMENT = re.compile(
    r"(?:(?<=\d)\.(?=\d)"
    r"|\b(?:Mr|Mrs|Ms|Dr|Prof|St|Jr|Sr|vs|No)\.(?=\s)"
    r"|(?<![A-Za-z])(?:[A-Z]\.){2,}(?=\s+[a-z0-9])"
    r"|(?<![A-Za-z])[A-Z]\.(?=\s?[A-Z])"
    r"|[^.!?\n])+[.!?]*\s*|\n+"
)


def _segments(text):
    segments = _SEGMENT.findall(text)
    return segments if "".join(segments) == text else [text]


def _format_style_input(text):
    """Format text using the title/content markers required by the model card."""
    segments = _segments(text.strip())
    if len(segments) > 1:
        title = segments[0].strip()
        content = "".join(segments[1:]).strip()
    else:
        title = ""
        content = text.strip()
    return f"<title> {title} <content> {content} <end>"


def _is_opinion(claim):
    """Personal taste is not checkable; "X is the best university in India" is a ranking
    claim and is checked (see _boast_limit), but "the best day of my life" is not."""
    if _OPINION.search(claim):
        return True
    if not re.search(r"\bbest\b(?![- ](?:known|selling|seller))", claim, re.I):
        return False
    # "the best day of my life": about the writer, not a ranking anyone can check.
    personal = re.search(r"\b(?:I|[Mm]e|[Mm]y|[Mm]ine|[Ww]e|[Oo]ur|us|[Yy]ou|[Yy]our)\b", claim)   # not "US"
    return bool(personal) or not _boast_limit(claim) or not _entity_mentions(claim)


def _too_thin(claim):
    """A cut-off fragment ("He is k...") or a phrase too short to check."""
    stripped = claim.strip()
    return stripped.endswith(("...", "\u2026")) or len(_content_words(stripped)) < 2


def extract_claims(text):
    """Return up to five factual-looking statements, excluding opinions and questions."""
    return [claim for claim, _topic in _claims_with_topics(text)]


def _sentence_topic(sentence):
    subject = _leading_subject(sentence)
    if not subject:
        match = _SENTENCE_SUBJECT.match(sentence)
        first = match.group("subject").split()[0].casefold() if match else ""
        if match and first not in _COMMON_SENTENCE_STARTS and first not in _NON_TOPIC_STARTS:
            subject = match.group("subject")
    return _clean_entity(subject) if subject else ""


def _not_a_statement(claim):
    """A dateline ("West Bengal, December 16, 2026"), a bare date or a photo credit
    ("Credit: X/ANI video screengrab"): nothing in it can be checked."""
    return not articles.strip_dateline(claim) or articles.is_caption(claim)


def _claims_with_topics(text):
    """Like extract_claims, paired with the paragraph topic in force for each claim."""
    claims = []
    topic = ""
    for segment in _segments(text):
        sentence = articles.strip_dateline(segment.strip())   # "Kolkata, Dec 16 (PTI) - ..."
        if not sentence or articles.is_caption(sentence):
            continue
        if topic:
            sentence = _resolve_leading_pronoun(sentence, topic)
        topic = _sentence_topic(sentence) or topic or _build_entity_only_query(sentence)
        for claim in _split_atomic_claims(sentence):
            if (not claim or claim.endswith("?") or _is_opinion(claim) or _too_thin(claim)
                    or _not_a_statement(claim)):
                continue
            words = claim.split()
            first_word = re.sub(r"^[^A-Za-z]+|[^A-Za-z]+$", "", words[0])
            has_entity = bool(re.search(r"\b[A-Z]{2,}\b", claim)) or bool(
                _NAMED_ENTITY.search(claim)
            ) or any(re.fullmatch(r"[A-Z][a-z]+[,.]?", word) for word in words[1:])
            if first_word.lower() not in _COMMON_SENTENCE_STARTS:
                has_entity = has_entity or bool(re.fullmatch(r"[A-Z][a-z]+", first_word))
            if _NUMBER_OR_DATE.search(claim) or has_entity or _FACTUAL_VERB.search(claim):
                claims.append((claim, topic))
                if len(claims) == MAX_CLAIMS:
                    return claims
    return claims


def _leading_subject(sentence):
    """Return the subject written before a comma or "or" (e.g. "DNA, or ..."), if any."""
    match = _LEADING_SUBJECT.match(sentence)
    if not match:
        return ""
    subject = match.group("subject").strip()
    if subject.casefold() in _COMMON_SENTENCE_STARTS:
        return ""
    return subject


def _entity_mentions(claim):
    mentions = []
    leading = _leading_subject(claim)
    if leading:
        mentions.append(leading)
    for match in _ACRONYM.finditer(claim):
        acronym = match.group()
        if acronym.casefold() in _NON_ENTITY_WORDS:
            continue
        if acronym.casefold() not in {item.casefold() for item in mentions}:
            mentions.append(acronym)
    for pattern in (_ROLE_ENTITY, _PROPER_NAME):
        for match in pattern.finditer(claim):
            mention = match.group().strip()
            if mention.casefold() not in {item.casefold() for item in mentions}:
                mentions.append(mention)
    for match in _SINGLE_ENTITY.finditer(claim):
        mention = match.group()
        if (
            match.start() == 0
            or mention.casefold() in _NON_ENTITY_WORDS
            or mention.casefold() in _COMMON_SENTENCE_STARTS
        ):
            continue
        if any(
            re.search(rf"\b{re.escape(mention)}\b", existing, re.I)
            for existing in mentions
        ):
            continue
        if mention.casefold() not in {item.casefold() for item in mentions}:
            mentions.append(mention)
    return mentions


def _query_terms(text):
    terms = re.findall(
        r"\b\d+(?:[,.]\d+)*(?:%|st|nd|rd|th)?\b|[A-Za-z][A-Za-z'-]*",
        text,
    )
    return [
        term
        for term in terms
        if (
            term.casefold() not in _QUERY_STOPWORDS
            and len(term) > 1
            and not _FACTUAL_VERB.fullmatch(term)
        )
    ]


def _clean_entity(entity):
    return re.sub(r"^(?:the|a|an)\s+", "", entity, flags=re.I).strip()


def _build_retrieval_query(claim):
    terms = []
    seen = set()
    for entity in _entity_mentions(claim)[:2]:
        for term in _query_terms(_clean_entity(entity)):
            if term.casefold() not in seen:
                terms.append(term)
                seen.add(term.casefold())
    for term in _query_terms(claim):
        if term.casefold() not in seen:
            terms.append(term)
            seen.add(term.casefold())
    return " ".join(terms[:12])


def _build_entity_only_query(claim):
    entities = _entity_mentions(claim)
    return _clean_entity(entities[0]) if entities else ""


def _complete_claim_clause(clause, source):
    clause = clause.strip(" ,;")
    if clause and source.rstrip().endswith((".", "!", "?")) and clause[-1] not in ".!?":
        clause += "."
    return clause


def _resolve_leading_pronoun(sentence, topic):
    """Replace a sentence-initial "It"/"Its"/"This process" with the paragraph's subject."""
    match = _LEADING_PRONOUN.match(sentence)
    if not match:
        return sentence
    replacement = f"{topic}'s" if match.group("pronoun") == "Its" else topic
    return f"{replacement}{match.group('rest')}"


def _split_atomic_claims(sentence):
    subject = _build_entity_only_query(sentence)
    alias = _SUBJECT_ALIAS.match(sentence)
    if alias:
        # Keep "DNA is a molecule ..." instead of the fragment "DNA, or deoxyribonucleic acid".
        sentence = f"{alias.group('subject').strip()} {sentence[alias.end():]}"
    # Keep ", known as X," inside its clause instead of splitting at the next comma.
    sentence = _APPOSITIVE.sub(lambda m: f"\x00 {m.group(1)} {m.group(2)}\x00", sentence)
    parentheticals = re.findall(r"\(([^()]*)\)", sentence)
    main_sentence = re.sub(r"\([^()]*\)", " ", sentence)
    atomic = []

    for parenthetical in parentheticals:
        detail = re.sub(r"^(?:which|that)\s+", "", parenthetical.strip(), flags=re.I)
        if not (_FACTUAL_VERB.search(detail) or _NUMBER_OR_DATE.search(detail)):
            continue
        if subject and not _entity_mentions(detail):
            if _PAST_PARTICIPLE.match(detail):
                detail = f"{subject} was {detail}"
            elif not _FACTUAL_VERB.search(detail):
                detail = f"{subject} is {detail}"
            else:
                detail = f"{subject} {detail}"
        atomic.append(_complete_claim_clause(detail, sentence))

    for clause in _CLAUSE_SPLIT.split(main_sentence):
        clause = re.sub(r"^(?:and|or)\s+", "", clause.strip(), flags=re.I)
        if not clause:
            continue
        if subject and not _entity_mentions(clause):
            if _CLAUSE_PREDICATE.match(clause):
                clause = f"{subject} {clause}"
            elif (_NUMBER_OR_DATE.search(clause) and not _FACTUAL_VERB.search(clause)
                  and articles.strip_dateline(clause)):   # never "West Bengal is December 16, 2026."
                clause = f"{subject} is {clause}"
        atomic.append(_complete_claim_clause(clause, sentence))
    return [claim.replace("\x00", ",") for claim in atomic]


@lru_cache(maxsize=256)
def _cached_wikipedia_search(name):
    local = wikilocal.get()
    if local:
        results = local.search(name[:120], limit=3)
        # The full official dump has every article: online search is only a fallback for a
        # query the copy finds nothing for (it is slower and rate-limited).
        if not WIKIPEDIA_ONLINE or results:
            return results
    if not WIKIPEDIA_ONLINE:
        return ()
    data = _wikipedia_get({
        "action": "query",
        "list": "search",
        "srsearch": name[:120],
        "srnamespace": 0,
        "srlimit": 3,
        "format": "json",
    }, "entity resolution")
    results = data.get("query", {}).get("search", [])
    return tuple(
        (
            item.get("title", ""),
            f"https://en.wikipedia.org/?curid={item['pageid']}",
            str(item["pageid"]),
        )
        for item in results
        if item.get("title") and item.get("pageid")
    )


def _fix_simple_grammar(claim):
    def correct_subject_verb(match):
        if match.group("name").split()[0].casefold() in {
            "the", "these", "those", "some", "many", "several",
        }:
            return match.group()
        verb = match.group("verb").casefold()
        corrected = {"have": "has", "are": "is", "were": "was", "do": "does"}[verb]
        if match.group("verb")[0].isupper():
            corrected = corrected.capitalize()
        return f"{match.group('name')} {corrected}"

    claim = _SINGULAR_NAME_VERB.sub(correct_subject_verb, claim)
    return re.sub(r"\b(is|was)\s+died\b", "has died", claim, flags=re.I)


def normalize_claim(claim):
    """Clean common honorifics and resolve proper names using Wikipedia search."""
    normalized = _HONORIFIC_PREFIX.sub("", claim)
    normalized = _HONORIFIC_SUFFIX.sub("", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()

    for mention in _entity_mentions(normalized)[:2]:
        try:
            matches = _cached_wikipedia_search(mention)
        except (httpx.HTTPError, ValueError, KeyError) as error:
            logger.warning("Wikipedia entity resolution failed (%s)", type(error).__name__)
            continue
        if not matches:
            continue
        # Only a fuller form of the same name: "Modi" -> "Narendra Modi". Never a different
        # thing that contains it ("The Eiffel Tower" -> "The Eiffel Tower and Other Mythologies").
        title = re.sub(r"\s*\([^)]*\)$", "", matches[0][0]).strip()
        core = re.sub(r"^the\s+", "", mention.strip(), flags=re.I)
        last = core.split()[-1].casefold() if core.split() else ""
        local = wikilocal.get()
        if (last and title.casefold().split()[-1:] == [last] and title.casefold() != core.casefold()
                and len(title.split()) <= len(core.split()) + 2
                and title.casefold() not in normalized.casefold()   # no "The The Bassoon King"
                # "New York" is a name of its own, not short for "New Kingston, New York".
                and ", " not in title and not (local and len(core.split()) > 1 and local.has_title(core))):
            normalized = re.sub(re.escape(core), title, normalized, count=1, flags=re.I)

    return _fix_simple_grammar(re.sub(r"\s+", " ", normalized).strip())


@lru_cache(maxsize=256)
def _cached_fact_checks(claim):
    if not FACTCHECK_KEY:
        return ()
    response = httpx.get(
        "https://factchecktools.googleapis.com/v1alpha1/claims:search",
        params={"query": claim[:200], "key": FACTCHECK_KEY, "languageCode": "en"},
        timeout=SOURCE_TIMEOUT,
    )
    response.raise_for_status()
    results = []
    for item in response.json().get("claims", [])[:3]:
        review = (item.get("claimReview") or [{}])[0]
        publisher = review.get("publisher") or {}
        rating = review.get("textualRating", "")
        checked_claim = item.get("text", "")
        publisher_name = publisher.get("name") or "Google Fact Check"
        snippet = (
            f'A fact-check review by {publisher_name} rated the claim '
            f'"{checked_claim}" as "{rating}".'
        )
        if snippet and (url := review.get("url", "")):
            results.append((checked_claim, publisher.get("name", ""), rating, url, snippet))
    return tuple(results)


class _WikipediaCache:
    """Small SQLite cache of Wikipedia API responses (default 7 days).

    Repeat checks of the same text become instant and give the same answer, and the
    app sends far fewer requests, which avoids Wikipedia's HTTP 429 throttling.
    """

    def __init__(self, path, ttl):
        import sqlite3

        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.ttl = ttl
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, saved REAL, body TEXT)"
        )
        self.db.commit()

    def get(self, key):
        with self.lock:
            row = self.db.execute("SELECT saved, body FROM responses WHERE key = ?", (key,)).fetchone()
        if row and time.time() - row[0] < self.ttl:
            return json.loads(row[1])
        return None

    def put(self, key, value):
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO responses VALUES (?, ?, ?)",
                (key, time.time(), json.dumps(value)),
            )
            self.db.commit()


def _open_wikipedia_cache():
    path = os.getenv("WIKIPEDIA_CACHE", str(Path(__file__).parent / ".cache" / "wikipedia.sqlite"))
    if not path or path == "0":
        return None
    try:
        return _WikipediaCache(path, float(os.getenv("WIKIPEDIA_CACHE_TTL", 7 * 86400)))
    except Exception:  # noqa: BLE001 - the cache is optional
        logger.exception("Wikipedia cache unavailable")
        return None


_wikipedia_cache = _open_wikipedia_cache()
_inflight = {}
_inflight_lock = threading.Lock()


def _wikipedia_get(params, purpose):
    """GET the Wikipedia API with a disk cache and one shared request per key.

    Parallel claims often need the same page at the same moment; only one request is
    sent and the others wait for its result.
    """
    key = json.dumps(params, sort_keys=True)
    if _wikipedia_cache and (cached := _wikipedia_cache.get(key)) is not None:
        return cached
    with _inflight_lock:
        event = _inflight.get(key)
        leader = event is None
        if leader:
            event = _inflight[key] = threading.Event()
            event.result = event.error = None
    if not leader:
        event.wait(3 * SOURCE_TIMEOUT)
        if event.error:
            raise event.error
        if event.result is not None:
            return event.result
    try:
        data = _wikipedia_fetch(params, purpose)
        if leader:
            event.result = data
            if _wikipedia_cache:
                _wikipedia_cache.put(key, data)
        return data
    except Exception as error:
        if leader:
            event.error = error
        raise
    finally:
        if leader:
            with _inflight_lock:
                _inflight.pop(key, None)
            event.set()


def _wikipedia_fetch(params, purpose):
    """GET the Wikipedia API, retrying (briefly) when rate-limited."""
    for attempt in range(3):
        with _wikipedia_slots:
            response = httpx.get(
                "https://en.wikipedia.org/w/api.php",
                params=params,
                headers={"User-Agent": (
                    f"VerifyAI/1.0 ({WIKIPEDIA_CONTACT}; {purpose})"
                    if WIKIPEDIA_CONTACT else f"VerifyAI/1.0 ({purpose})"
                )},
                timeout=SOURCE_TIMEOUT,
            )
        if getattr(response, "status_code", 200) != 429 or attempt == 2:
            break
        try:
            delay = min(float(response.headers.get("Retry-After", 1)), 2.0)
        except ValueError:
            delay = 1.0
        time.sleep(delay * (attempt + 1))
    response.raise_for_status()
    return response.json()


@lru_cache(maxsize=512)
def _cached_wikipedia_page_extract(page_id):
    """Full plain-text extract of one page.

    TextExtracts returns only one full (non-intro) extract per request, so pages are
    fetched one at a time and cached individually.
    """
    local = wikilocal.get()
    if local and (page := local.page(page_id)):
        page_id, title, url, text = page
        text = re.sub(r"[ \t]+", " ", text)
        return page_id, title, url, re.sub(r"\n\s*", "\n", text).strip()
    if not WIKIPEDIA_ONLINE:
        return None
    data = _wikipedia_get({
        "action": "query",
        "pageids": page_id,
        "prop": "extracts|info",
        "inprop": "url",
        "explaintext": 1,
        "exsectionformat": "plain",
        # Whole article: a 16,000-char cap cut DNA before "History" (1953, Watson and Crick).
        "format": "json",
    }, "evidence retrieval")
    for page in data.get("query", {}).get("pages", {}).values():
        if page.get("extract"):
            text = re.sub(r"[ \t]+", " ", page["extract"])
            return (
                str(page.get("pageid", page_id)),
                page.get("title", "Wikipedia"),
                page.get("fullurl") or f"https://en.wikipedia.org/?curid={page.get('pageid', page_id)}",
                re.sub(r"\n\s*", "\n", text).strip(),
            )
    return None


def _cached_wikipedia_page_extracts(page_ids):
    """Extracts for several pages; one failed page does not discard the others."""
    extracts = []
    first_error = None
    for page_id in page_ids:
        try:
            extract = _cached_wikipedia_page_extract(page_id)
        except (httpx.HTTPError, ValueError, KeyError) as error:
            logger.warning("Wikipedia extract failed for page %s (%s)", page_id, type(error).__name__)
            first_error = first_error or error
            continue
        if extract:
            extracts.append(extract)
    if not extracts and first_error:
        raise first_error
    return tuple(extracts)


def _split_evidence_sentences(text):
    """Split an extract into whole sentences; drop a trailing sentence that was cut off."""
    sentences = []
    for item in re.split(r"(?<=[.!?])\s+|\n+", text):
        sentence = re.sub(r"\s+", " ", item).strip()
        if len(sentence) < 20 or len(sentence) > 600 or "may refer to" in sentence:
            continue
        if sentence.endswith(("...", "…")) or not re.search(r"[.!?][\"')\]]*$", sentence):
            continue
        sentences.append(sentence)
    return sentences


def _keyword_overlap_score(claim, passage, title):
    claim_terms = set(_query_terms(claim))
    passage_terms = set(_query_terms(passage)) | set(_query_terms(title))
    overlap = claim_terms & passage_terms
    if not overlap:
        return 0.0
    score = len(overlap) / (len(claim_terms) * len(passage_terms)) ** 0.5
    # Numbers and years are the most specific part of a claim ("... in 1953"):
    # prefer sentences that contain them.
    numbers = {term for term in claim_terms if term[0].isdigit()}
    if numbers:
        score *= 1 + 0.5 * len(numbers & passage_terms) / len(numbers)
    return score


def _search_result_parts(result):
    title = result[0]
    url = result[1] if len(result) > 1 else ""
    page_id = result[2] if len(result) > 2 else ""
    return title, url, page_id


def _singular(text):
    text = text.strip().casefold()
    if text.endswith(("us", "is", "ss", "ous")):   # octopus, analysis, glass, famous
        return text
    for plural, single in (("uses", "us"), ("ies", "y"), ("ses", "s"), ("es", "e"), ("s", "")):
        if text.endswith(plural) and len(text) - len(plural) >= 3 and not text.endswith("ss"):
            return text[: -len(plural)] + single
    return text


def _title_matches_subject(title, subject):
    base = re.sub(r"\s*\([^)]*\)$", "", title).strip().casefold()
    return bool(subject) and _singular(base) == _singular(subject)


def _claim_entity_terms(claim):
    return {
        term.casefold()
        for entity in _entity_mentions(claim)
        for term in _query_terms(_clean_entity(entity))
    }


def _title_shares_entity(title, entity_terms, claim=""):
    if not entity_terms:
        return True  # nothing to filter on
    title_terms = {_singular(term) for term in _query_terms(re.sub(r"\s*\([^)]*\)$", "", title))}
    if title_terms & {_singular(term) for term in entity_terms}:
        return True
    # An article named after a thing the claim mentions ("Unicorn", "National animal"),
    # even when the claim writes it in lower case.
    claim_terms = {_singular(term) for term in _query_terms(claim)}
    return bool(title_terms) and title_terms <= claim_terms


LEAD_SENTENCES = 3  # a page's opening sentences describe its subject ("It is ...")


def _resolve_lead_pronouns(sentence, title):
    """Name the subject in an opening sentence, so the model is not misled by "it".

    "It is the world's seventh-largest country by area and its most populous."
    -> "India is the world's seventh-largest country by area and the world's most populous."
    """
    subject = re.sub(r"\s*\([^)]*\)$", "", title).strip()
    if subject:
        sentence = re.sub(r"^It(?=\s+(?:is|was|has|had|lies|became|remains)\b)", subject, sentence)
    if "the world's" in sentence:
        sentence = re.sub(r"\band its (?=(?:most|largest|second|third|fourth|fifth|\w+est)\b)",
                          "and the world's ", sentence)
    return sentence


SENTENCE_CANDIDATES = 8
CONTRADICTING_CANDIDATES = 0
SINGLE_SENTENCE_CONFIRM = float(os.getenv("SINGLE_SENTENCE_CONFIRM", "0.6"))
EMBED_SENTENCE_LIMIT = 200
EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
_embedder = None
_embed_lock = threading.Lock()
_PRONOUN_START = re.compile(r"^(?:He|She|It|They|His|Her|Its|Their|This|These)\b")


def _sentence_embedder():
    """(tokenizer, model) for the small MiniLM sentence model, through plain transformers
    (no extra library): mean-pooled, normalised vectors, as sentence-transformers makes."""
    global _embedder
    with _embed_lock:
        if _embedder is None:
            from transformers import AutoModel, AutoTokenizer
            _embedder = (AutoTokenizer.from_pretrained(EMBED_MODEL), AutoModel.from_pretrained(EMBED_MODEL).eval())
        return _embedder


def _embed(texts):
    import torch
    tokenizer, model = _sentence_embedder()
    vectors = []
    with _embed_lock, torch.no_grad():
        for start in range(0, len(texts), 64):
            batch = tokenizer(texts[start:start + 64], padding=True, truncation=True, max_length=128,
                              return_tensors="pt")
            hidden = model(**batch).last_hidden_state
            mask = batch["attention_mask"].unsqueeze(-1).float()
            pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            vectors.append(torch.nn.functional.normalize(pooled, dim=1))
    return torch.cat(vectors)


def _similarities(claim, sentences):
    """Cosine similarity of the claim to each sentence (meaning, not shared words)."""
    if not sentences:
        return []
    vectors = _embed([claim, *sentences])
    return (vectors[1:] @ vectors[0]).tolist()


VARIANT_PAGES = 1
VARIANT_LIMIT = 25


def _meaning_variants(claim, subject):
    """Articles named like the claim's subject or first name with a bracket ("Soul Food
    (film)", "Hebe (mythology)", "Quay (film)") whose opening sentence is closest in meaning
    to the claim, best first. Keyword search finds the plain title, often another thing."""
    local = wikilocal.get()
    if local is None:
        return []
    opening = re.match(r"(?:The\s+)?[A-Z][\w'.&-]*(?:\s+(?:of\s+|the\s+)?[A-Z][\w'.&-]*)*", claim)
    names = [subject] + ([opening.group()] if opening else []) + _entity_mentions(claim)[:1]
    names = [form for name in names if name for form in (name.strip(), _clean_entity(name).strip())]
    candidates, seen = [], set()
    for name in dict.fromkeys(names):
        found = local.variants(name, VARIANT_LIMIT)
        if len(found) < 2:
            continue   # one article only: keyword search already finds it
        for title, url, page_id in found:
            if page_id in seen or _DISAMBIGUATION.search(title):
                continue
            page = local.page(page_id)
            lead = next(iter(_split_evidence_sentences(page[3][:800])), "") if page else ""
            if not lead or "may refer to" in lead:
                continue
            candidates.append((title, url, page_id, f"{title}. {lead}"))
            seen.add(page_id)
    if len(candidates) < 2:
        return []
    try:
        similarity = _similarities(claim, [text for *_, text in candidates])
    except Exception:
        logger.warning("Variant ranking failed", exc_info=True)
        return []
    ranked = sorted(zip(similarity, range(len(candidates))), reverse=True)
    return [candidates[i][:3] for _, i in ranked[:VARIANT_PAGES]]


def _strongest_sentence(claim, title, sentences, keyword_scores, joined):
    """Score the best candidate sentences one at a time and return the premise that most
    clearly supports or contradicts the claim (the joined 1-3 sentences are a candidate too).

    Candidates are ranked by shared words plus meaning, so "He was born in Ulm" can match
    "Einstein's birthplace was Ulm" although they share almost no words."""
    order = sorted(range(len(sentences)), key=lambda i: (-keyword_scores[i], i))
    pool = sorted(set(order[:EMBED_SENTENCE_LIMIT - LEAD_SENTENCES]) | set(range(min(LEAD_SENTENCES, len(sentences)))))
    try:
        similarity = dict(zip(pool, _similarities(claim, [sentences[i] for i in pool])))
    except Exception:   # the embedding model is optional: fall back to shared words
        logger.warning("Sentence embedding failed", exc_info=True)
        similarity = {}
    ranked = sorted(pool, key=lambda i: -(keyword_scores[i] + similarity.get(i, 0.0)))
    candidates = []
    for i in ranked[:SENTENCE_CANDIDATES]:
        sentence = sentences[i]
        if i < LEAD_SENTENCES:
            sentence = _resolve_lead_pronouns(sentence, title)
        elif _PRONOUN_START.match(sentence) and i > 0:
            sentence = f"{sentences[i - 1]} {sentence}"   # "He ..." needs the sentence before
        candidates.append(sentence)
    premises = list(dict.fromkeys([joined, *candidates]))
    scored = _nli_batch([_same_number_style(p) for p in premises], _same_number_style(claim))
    # Any candidate may confirm the claim. Only the closest matches may contradict it: one
    # sentence out of context ("He moved to Paris") often looks like a contradiction of a
    # claim the article never addresses.
    confirming = max(range(len(premises)), key=lambda k: (scored[k]["entailment"], k == 0))
    if scored[confirming]["entailment"] >= (STRONG_STANCE if confirming == 0 else SINGLE_SENTENCE_CONFIRM):
        return premises[confirming]
    close = {0} | {premises.index(c) for c in candidates[:CONTRADICTING_CANDIDATES]}
    contradicting = max(close, key=lambda k: (scored[k]["contradiction"], k == 0))
    if scored[contradicting]["contradiction"] >= REFUTE_STANCE:
        return premises[contradicting]
    return joined


def _best_page_passage(claim, title, extract):
    """Return (score, premise) built from the page's 1-3 best-matching whole sentences.

    A sentence must share words with the claim itself; the page title only counts
    for the opening sentences, which are about the page's subject. (Whole articles
    are long: crediting the title everywhere let short unrelated sentences win.)
    """
    has_amounts = FEATURES["amount_check"] and bool(quantities.find_quantities(claim))
    scored = []
    for position, sentence in enumerate(_split_evidence_sentences(extract)):
        lead = position < LEAD_SENTENCES
        score = _keyword_overlap_score(claim, sentence, title if lead else "")
        if lead and score:
            score *= 1.75 if position == 0 else 1.25  # the first sentence defines the subject
        # A sentence giving the same kind of amount about the same thing (a rate,
        # a time span) is shown and checked even if it shares few other words.
        if has_amounts and quantities.compare(claim, sentence, title):
            score += 1.0
        if score > 0:
            scored.append((score, position, _resolve_lead_pronouns(sentence, title) if lead else sentence))
    if not scored:
        return 0.0, ""
    best = sorted(scored, key=lambda item: (-item[0], item[1]))[:MAX_PREMISE_SENTENCES]
    if not FEATURES["sentence_premise"]:
        return best[0][0], extract[:INTRO_CHARS]
    premise = " ".join(sentence for _, _, sentence in sorted(best, key=lambda item: item[1]))
    if FEATURES["sentence_nli"]:
        sentences = _split_evidence_sentences(extract)
        keyword_scores = [0.0] * len(sentences)
        for score, position, _ in scored:
            keyword_scores[position] = score
        premise = _scored_as({"source": "Wikipedia"}, _strongest_sentence, claim, title, sentences,
                             keyword_scores, premise)
    return best[0][0], premise


def _wikipedia_pages(claim, subject, *queries):
    """Search results for the queries, subject page first, unrelated titles dropped."""
    entity_terms = _claim_entity_terms(claim)
    if subject:
        entity_terms |= {term.casefold() for term in _query_terms(subject)}
    pages = []
    seen = set()
    subject_page = None
    searched = set()
    for query in queries:
        if not query or query.casefold() in searched:
            continue
        searched.add(query.casefold())
        for result in _cached_wikipedia_search(query):
            title, url, page_id = _search_result_parts(result)
            if not page_id or page_id in seen or _DISAMBIGUATION.search(title):
                continue
            # "DNA" beats "DNA (Ghali album)": a bracketed title only stands in for the
            # subject page until the exact one turns up, and never replaces it.
            exact = bool(subject) and (
                title.strip().casefold() == subject.strip().casefold()
                # "Paro, Bhutan" for "Paro" when the claim names Bhutan
                or (title.casefold().startswith(subject.strip().casefold() + ", ")
                    and {t.casefold() for t in _query_terms(title.split(",", 1)[1])} <= entity_terms))
            if (_title_matches_subject(title, subject) or exact) and (
                    subject_page is None or (exact and subject_page[0].casefold() != title.casefold())):
                if subject_page is not None:
                    pages.insert(0, subject_page)
                subject_page = (title, url, page_id)
                seen.add(page_id)
            elif _title_shares_entity(title, entity_terms, claim):
                pages.append((title, url, page_id))
                seen.add(page_id)
    # Only the subject page plus the best other results are fetched (rate limits).
    return (([subject_page] if subject_page else []) + pages)[:MAX_EVIDENCE_PAGES]


def _wikipedia_passages(claim, pages):
    if not pages:
        return ()
    extracts = _cached_wikipedia_page_extracts(tuple(page_id for _, _, page_id in pages))
    extracts_by_id = {page_id: (title, url, text) for page_id, title, url, text in extracts}
    subject_id = pages[0][2]
    ranked = []
    for order, (title, search_url, page_id) in enumerate(pages):
        page_title, page_url, extract = extracts_by_id.get(page_id, (title, search_url, ""))
        score, premise = _best_page_passage(claim, page_title, extract)
        if premise:
            ranked.append((score, order, page_id, page_title, page_url, premise))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    # The page titled after the subject (pages[0] when found) always comes first.
    subject_entry = [item for item in ranked if item[2] == subject_id and item[1] == 0]
    others = [item for item in ranked if item not in subject_entry]
    kept = (subject_entry + others)[:MAX_EVIDENCE_PAGES]
    return tuple((title, url, premise) for _, _, _, title, url, premise in kept)


def _cached_wikipedia(claim):
    """Wikipedia evidence for a claim: (page title, url, 1-3 sentence premise) per page."""
    return _cached_wikipedia_for_topic(claim, _TOPIC.get(), _context_terms(claim))


_cached_wikipedia.cache_clear = lambda: _cached_wikipedia_for_topic.cache_clear()


def _mentions_topic(claim, topic):
    """True if the claim names the topic ("photosynthesis", "plates" for "Plate tectonics")
    or refers back to it ("These boundary interactions ...")."""
    if not topic:
        return False
    if re.search(rf"\b{re.escape(topic)}\b", claim, re.I) or _ANAPHORIC_START.match(claim):
        return True
    return any(
        re.search(rf"\b{re.escape(term)}", claim, re.I)
        for term in re.findall(r"[A-Za-z]{4,}", topic)
    )


_LEADING_NOUN = re.compile(r"^\s*(?:(?:the|a|an)\s+)?([A-Za-z][a-z]{3,})\s+(?:is|are|was|were|has|have|had|can|lay|eat|live)\b", re.I)


def _paragraph_context(text):
    """Names and places mentioned anywhere in the text, for _CONTEXT."""
    terms = []
    for sentence in _segments(text) or [text]:
        for mention in _entity_mentions(sentence):
            mention = _clean_entity(mention).strip()
            if len(mention) > 2 and mention.casefold() not in {t.casefold() for t in terms}:
                terms.append(mention)
    return tuple(terms[:20])


def _context_terms(claim):
    """The paragraph's context plus the claim's own names, as a hashable tuple."""
    terms = list(_CONTEXT.get())
    for mention in _entity_mentions(claim):
        mention = _clean_entity(mention).strip()
        if len(mention) > 2 and mention.casefold() not in {t.casefold() for t in terms}:
            terms.append(mention)
    return tuple(terms)


def _mentions_term(text, term):
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I) is not None


def _in_context(pages, subject, context):
    """Drop namesake pages (a title sharing a word with the subject's) that mention none of
    the context terms the subject's own article mentions: for "Brainware University ... in
    India", the US company "Brainware" and a game book titled "... Brainware Blowout" go.
    Pages unrelated to the subject's name are left alone."""
    subject_words = {w.casefold() for w in _query_terms(subject)}
    extracts = {page_id: text for page_id, _, _, text in _cached_wikipedia_page_extracts(
        tuple(page_id for _, _, page_id in pages))}
    subject_text = extracts.get(pages[0][2], "")
    terms = [t for t in context
             if not {w.casefold() for w in _query_terms(t)} <= subject_words and _mentions_term(subject_text, t)]
    if not terms:
        return pages
    kept = [pages[0]]
    for page in pages[1:]:
        title_words = {w.casefold() for w in _query_terms(page[0])}
        namesake = bool(title_words & subject_words)
        if namesake and not any(_mentions_term(extracts.get(page[2], ""), t) for t in terms):
            logger.info("Dropped namesake page %r: not about this paragraph's context", page[0])
            continue
        kept.append(page)
    return kept


_TITLE_JOINERS = {"of", "the", "and", "or", "a", "an", "in", "on", "for", "to", "de", "la", "le", "du", "da",
                  "it", "is", "von", "van", "at", "&"}
_SPAN_LAST_BAD = {"of", "the", "and", "or", "a", "an", "in", "on", "for", "to", "at", "&", "is"}
_SPAN_TOKEN_END = re.compile(r"(?:['’]s)?[.,;:!?\"'’]*$")


@lru_cache(maxsize=1024)
def _titled_span(claim):
    """The first run of capitalised words in the claim that is exactly an article title
    ("The Godfather Part II", "Make It or Break It", "Raabta (song)"), longest at that
    position, or "". The subject usually comes first, so "Colin Kaepernick ... National
    Football League" gives "Colin Kaepernick".

    Uses the local Wikipedia copy's title index (milliseconds). Only spans of two or more
    words count: single words ("Paper", "Life") are often other things.
    """
    local = wikilocal.get()
    if local is None:
        return ""
    tokens = claim.split()
    for start in range(len(tokens)):
        if not (tokens[start][:1].isupper() or tokens[start][:1].isdigit()):
            continue
        for end in range(min(len(tokens), start + 7), start + 1, -1):
            words = tokens[start:end - 1] + [_SPAN_TOKEN_END.sub("", tokens[end - 1])]
            if words[-1].casefold() in _SPAN_LAST_BAD or not all(
                    w[:1].isupper() or w[:1].isdigit() or w.startswith("(") or w.casefold() in _TITLE_JOINERS
                    for w in words):
                continue
            for candidate in (" ".join(words), " ".join(words[1:]) if words[0] == "The" and len(words) > 2 else ""):
                if candidate and local.has_title(candidate):
                    return candidate
    return ""


def _wikipedia_subject(claim, topic):
    titled = _titled_span(claim) if FEATURES["title_spans"] else ""
    # Prefer the paragraph's topic when the claim is about it, unless the claim names a
    # fuller article title containing it ("The Bassoon King" for the topic "Bassoon King").
    if _mentions_topic(claim, topic):
        if titled and topic.casefold() in titled.casefold() and len(titled) > len(topic):
            return titled
        return topic
    # "Octopuses have three hearts": a common noun opening the sentence is the subject.
    subject = _build_entity_only_query(claim) or (
        _singular(match.group(1)).capitalize() if (match := _LEADING_NOUN.match(claim)) else "")
    # An exact article title written in the claim beats a guessed subject ("II", "Make It")
    # when it contains it or comes first; "Jupiter ... the Solar System" keeps "Jupiter".
    if titled and len(titled.split()) >= len(subject.split()):
        at_title, at_subject = claim.casefold().find(titled.casefold()), claim.casefold().find(subject.casefold())
        if not subject or subject.casefold() in titled.casefold() or at_subject < 0 or at_title <= at_subject:
            return titled
    return subject


@lru_cache(maxsize=256)
def _cached_wikipedia_for_topic(claim, topic, context=()):
    query = _build_retrieval_query(claim)
    subject = _wikipedia_subject(claim, topic)
    # The subject search (e.g. "DNA") guarantees the page titled after the subject is included.
    # "Octopuses" is searched as "Octopus" too: articles are named in the singular.
    single = _singular(subject).capitalize() if subject and " " not in subject.strip() else ""
    single = single if single and single.casefold() != subject.strip().casefold() else ""
    # "Paro is the capital of Bhutan": the town's article is titled "Paro, Bhutan".
    places = [f"{subject}, {_clean_entity(other)}" for other in _entity_mentions(claim)
              if subject and _clean_entity(other).casefold() != subject.casefold()][:2]
    pages = _wikipedia_pages(claim, subject, *places, query, subject, single)
    if FEATURES["meaning_variants"]:
        variants = _meaning_variants(claim, subject)
        if variants:
            # After the two best keyword pages, so a good page ("Paro, Bhutan") is not pushed out.
            merged, seen = [], set()
            for page in pages[:2] + variants + pages[2:]:
                if page[2] not in seen:
                    merged.append(page)
                    seen.add(page[2])
            pages = merged[:MAX_EVIDENCE_PAGES]
    if FEATURES["paragraph_context"] and context and pages and subject and _title_matches_subject(pages[0][0], subject):
        pages = _in_context(pages, subject, context)
    return _wikipedia_passages(claim, pages)


@lru_cache(maxsize=256)
def _cached_gdelt_news(query):
    response = httpx.get(
        "https://api.gdeltproject.org/api/v2/doc/doc",
        params={
            "query": query[:200],
            "mode": "artlist",
            "format": "json",
            "maxrecords": 10,
            "timespan": "1week",
            "sort": "datedesc",
        },
        headers={"User-Agent": "VerifyAI/1.0 (news retrieval)"},
        timeout=GDELT_TIMEOUT,
    )
    response.raise_for_status()
    articles = response.json().get("articles") or []
    return tuple(
        (
            article.get("title", "").strip(),
            article.get("url", ""),
            article.get("domain", "GDELT"),
            article.get("seendate", ""),
        )
        for article in articles[:10]
        if article.get("title") and article.get("url")
    )


_gdelt_failures = 0
_gdelt_state_lock = threading.Lock()


def _gdelt_news(query):
    """Recent news headlines, or None when GDELT is unavailable.

    After a failure GDELT is skipped for GDELT_COOLDOWN seconds so every claim does
    not wait for the same timeout again.
    """
    global _gdelt_down_until, _gdelt_failures
    if not GDELT_ENABLED:
        return ()   # switched off: no headlines, and not a source error
    if time.monotonic() < _gdelt_down_until:
        return None
    try:
        found = _cached_gdelt_news(query)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        # Each failure in a row doubles the pause (5 min, 10, 20 ... up to 6 h), so a network
        # that can't reach GDELT doesn't make every check wait for its timeout.
        with _gdelt_state_lock:
            if time.monotonic() >= _gdelt_down_until:
                _gdelt_failures += 1
                pause = min(GDELT_COOLDOWN * 2 ** (_gdelt_failures - 1), 6 * 3600)
                _gdelt_down_until = time.monotonic() + pause
                logger.warning("GDELT news retrieval failed (%s); skipping GDELT for %ss",
                               type(error).__name__, int(pause))
        return None
    _gdelt_failures = 0
    return found


def _extraordinary_events(claim):
    return [
        event
        for event, pattern in _EVENT_PATTERNS.items()
        if pattern.search(claim)
    ]


def _reports_event(article_text, events):
    if _RUMOR_CUES.search(article_text):
        return False
    return all(_EVENT_PATTERNS[event].search(article_text) for event in events)


_PAST_YEAR = re.compile(r"\b(1[0-9]{3}|20[0-9]{2})\b")
# Written as happening now ("has died", "has hit", "is dead", "just", "today"): breaking news.
_BREAKING = re.compile(
    r"\b(?:has|have|is|are)\s+(?:been\s+|just\s+|now\s+|reportedly\s+)?\w+|\b(?:just|today|tonight|"
    r"breaking|now|this\s+(?:morning|evening|week))\b",
    re.I,
)


def _is_breaking(claim):
    return bool(_BREAKING.search(claim))


# What to search news for, per event type (Google News matches word forms, e.g. "blast").
_EVENT_SEARCH = {"death": "died", "eruption": "eruption", "crash": "crash", "cyclone": "cyclone"}


def _recent_entity_news(entity, events=()):
    """This week's headlines that name `entity`: (title, url, source, published) tuples.
    GDELT when it is switched on and answers, otherwise trusted outlets via Google News.
    None when no news source could be searched (unknown), [] when nothing was reported."""
    found = _gdelt_news(f'"{entity}"')
    if found:
        return [(title, url, f"GDELT: {domain}", published) for title, url, domain, published in found]
    if not WEB_SEARCH:
        return None
    try:
        words = " ".join(_EVENT_SEARCH.get(event, event) for event in events[:1])
        items = websearch.news_headlines(f'"{entity}" {words} when:7d'.replace("  ", " "), limit=10)
    except Exception as error:  # noqa: BLE001 - news is optional evidence
        logger.warning("Recent news search failed (%s)", type(error).__name__)
        return None
    return [(item["snippet"], item["url"], item["source"], item.get("_published", "")) for item in items]


def _reportedness_check(claim, normalized_claim, evidence):
    """For dramatic events ("X has died", "earthquake in Y"): do this week's news reports
    mention it? Claims about a named past year are history, not breaking news, and skipped."""
    events = _extraordinary_events(claim)
    if not events:
        return None, ()
    this_year = time.gmtime().tm_year
    if any(int(year) < this_year for year in _PAST_YEAR.findall(claim)):
        return None, ()

    entities = _entity_mentions(normalized_claim)
    if not entities:
        return None, ()
    recent_entity_news = _recent_entity_news(entities[0], events)
    if recent_entity_news is None:
        return None, ()          # could not search: don't judge
    if not recent_entity_news and not _is_breaking(claim):
        return None, ()

    headlines = [article[0] for article in recent_entity_news]
    headlines.extend(
        item["snippet"]
        for item in evidence
        if item["source"].startswith(("GDELT:", "News:"))
    )
    if any(_reports_event(headline, events) for headline in headlines):
        return None, recent_entity_news
    return "no credible reports found", recent_entity_news


class _RetrievedEvidence(list):
    def __init__(self, items=(), source_error=False):
        super().__init__(items)
        self.source_error = source_error


def _retrieve_evidence(claim):
    evidence = []
    source_error = False
    news_query = _build_retrieval_query(claim) or claim
    news = _gdelt_news(news_query)
    if news is None:
        source_error = True
    if news:
        evidence.extend(
            {
                "source": f"GDELT: {domain}",
                "url": url,
                "snippet": title,
                "_claim": "",
                "_rating": "",
                "_published": published,
            }
            for title, url, domain, published in news
        )
    if FACTCHECK_KEY:
        try:
            for checked_claim, publisher, rating, url, snippet in _cached_fact_checks(claim):
                evidence.append({
                    "source": publisher or "Google Fact Check",
                    "url": url,
                    "snippet": snippet,
                    "_claim": checked_claim,
                    "_rating": rating,
                })
        except (httpx.HTTPError, ValueError, KeyError) as error:
            logger.warning("Google Fact Check retrieval failed (%s)", type(error).__name__)
            source_error = True
    try:
        subject = _wikipedia_subject(claim, _TOPIC.get())
        for title, url, snippet in _cached_wikipedia(claim):
            evidence.append({
                "source": f"Wikipedia: {title}",
                "url": url,
                "snippet": snippet,
                "_title": title,
                "_claim": "",
                "_rating": "",
                # The article titled after the claim's subject is the primary source.
                "_primary": _title_matches_subject(title, subject),
            })
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        logger.warning("Wikipedia retrieval failed (%s)", type(error).__name__)
        source_error = True
    return _RetrievedEvidence(evidence, source_error=source_error)


def _nli_label(label, classifier):
    normalized = label.lower().replace("_", " ")
    if "entail" in normalized:
        return "SUPPORTS"
    if "contrad" in normalized:
        return "REFUTES"
    if "neutral" in normalized:
        return "NOT ENOUGH INFO"

    match = re.search(r"\d+", normalized)
    if match:
        id2label = getattr(classifier.model.config, "id2label", {})
        configured = id2label.get(int(match.group()), id2label.get(match.group(), ""))
        configured = configured.lower()
        if "entail" in configured:
            return "SUPPORTS"
        if "contrad" in configured:
            return "REFUTES"
    return "NOT ENOUGH INFO"


_SCORE_KEYS = {
    "SUPPORTS": "entailment",
    "REFUTES": "contradiction",
    "NOT ENOUGH INFO": "neutral",
}


_NLI_MEMO = {}   # filled by _nli_batch; read before the single-pair model call
_NLI_MEMO_LIMIT = 20000


def _nli_scores(premise, hypothesis):
    """Return entailment/neutral/contradiction probabilities for premise -> hypothesis."""
    memo = _NLI_MEMO.get((premise, hypothesis, _active_nli_model()))
    if memo is not None:
        return dict(memo)
    return dict(_cached_nli_scores(premise, hypothesis, _active_nli_model()))


def _nli_batch(premises, hypothesis):
    """Scores for several premises against one hypothesis in one batched model call."""
    model = _active_nli_model()
    missing = [p for p in dict.fromkeys(premises) if (p, hypothesis, model) not in _NLI_MEMO]
    if missing:
        classifier = _nli_classifier()
        with _nli_lock:
            outputs = classifier([{"text": p, "text_pair": hypothesis} for p in missing],
                                 truncation=True, max_length=512, batch_size=8)
        if len(_NLI_MEMO) > _NLI_MEMO_LIMIT:
            _NLI_MEMO.clear()
        for premise, output in zip(missing, outputs):
            output = output if isinstance(output, list) else [output]
            scores = {"entailment": 0.0, "neutral": 0.0, "contradiction": 0.0}
            for item in output:
                key = _SCORE_KEYS[_nli_label(item["label"], classifier)]
                scores[key] = max(scores[key], float(item["score"]))
            _NLI_MEMO[(premise, hypothesis, model)] = tuple(scores.items())
    return [dict(_NLI_MEMO[(p, hypothesis, model)]) for p in premises]


@lru_cache(maxsize=4096)
def _cached_nli_scores(premise, hypothesis, model=None):
    """model only keys the cache: the classifier comes from the current passage's source."""
    classifier = _nli_classifier()
    with _nli_lock:
        outputs = classifier(
            {"text": premise, "text_pair": hypothesis},
            truncation=True,
            max_length=512,
        )
    if isinstance(outputs, dict):
        outputs = [outputs]
    if outputs and isinstance(outputs[0], list):
        outputs = outputs[0]
    scores = {"entailment": 0.0, "neutral": 0.0, "contradiction": 0.0}
    for output in outputs:
        key = _SCORE_KEYS[_nli_label(output["label"], classifier)]
        scores[key] = max(scores[key], float(output["score"]))
    return tuple(scores.items())


def _classify_stance(premise, hypothesis):
    scores = _nli_scores(premise, hypothesis)
    key = max(scores, key=scores.get)
    label = {value: name for name, value in _SCORE_KEYS.items()}[key]
    return label, scores[key]


def _swapped_claim(claim):
    """"X converts A into B" -> "X converts B into A"; None if the claim has no direction."""
    match = _DIRECTIONAL.search(claim)
    if not match:
        return None
    a, b = match.group("a"), match.group("b")
    return (
        claim[: match.start("a")] + b + claim[match.end("a"): match.start("b")] + a
        + claim[match.end("b"):]
    )


DIRECTION_MARGIN = 0.25


# "The Cincinnati Kid is a 1965 American sports drama film": Wikipedia's first sentence about a
# creative work gives its year, so a claim that puts its making in another year is wrong.
_WORK_YEAR = re.compile(
    r"\b(?:is|was)\s+an?\s+(?P<year>1[89]\d\d|20\d\d)\b[^.]{0,90}?\b(?P<kind>film|movie|album|novel|book|"
    r"song|single|video\s+game|television\s+series|tv\s+series|series|play|musical|documentary|opera|painting)\b",
    re.I)
_RELEASE_VERB = re.compile(r"\b(?:released|premiered|published|came\s+out|debuted|launched|aired)\b", re.I)
_MAKING_VERB = re.compile(
    r"\b(?:released|directed|produced|premiered|published|came\s+out|written|recorded|filmed|"
    r"painted|composed|debuted|launched|aired)\b", re.I)
# Writing, filming or producing happens before release: only a gap this large before it counts.
MAKING_YEARS_BEFORE = 5
_REMAKE_WORDS = re.compile(r"\b(?:re-?released|remaster\w*|reissue\w*|remade|remake|re-?run|sequel|"
                           r"anniversary|home\s+video|dvd|blu-?ray|vhs|4k|discs?|formats?|digital\w*|"
                           r"versions?|streaming|re-?published|editions?|translat\w*|adapt\w*)\b", re.I)
WORK_YEAR_REFUTES = 0.9


def _year_checked_scores(item, claim, scores):
    """A creative work's year in its article's first sentence against the year a claim gives
    for making or releasing it. Only for the work's own article, and only when the claim's year
    appears nowhere in the passage (it may be a re-release or another event)."""
    if not FEATURES["amount_check"] or not _is_wikipedia(item) or scores["contradiction"] >= WORK_YEAR_REFUTES:
        return scores
    claim_years = set(re.findall(r"\b(1[89]\d\d|20\d\d)\b", claim))
    if len(claim_years) != 1 or not _MAKING_VERB.search(claim) or _REMAKE_WORDS.search(claim):
        return scores
    snippet = item.get("snippet", "")
    lead = _split_evidence_sentences(snippet)[:1]
    match = _WORK_YEAR.search(lead[0]) if lead else None
    page = item.get("_title") or item.get("source", "").removeprefix("Wikipedia: ")
    if re.search(r"\([^)]*\)$", page):
        return scores   # "The Man in the Iron Mask (1923 film)": one of several works with this name
    title = page
    claimed = next(iter(claim_years))
    if match and not _RELEASE_VERB.search(claim):
        gap = int(match.group("year")) - int(claimed)
        if 0 < gap < MAKING_YEARS_BEFORE:
            return scores   # "written in 2011" for a 2015 film can be true
    if (not match or match.group("year") == claimed or claimed in snippet
            or not title or title.casefold() not in claim.casefold()
            or not lead[0].casefold().startswith(title.casefold()[:20])):
        return scores
    contradiction = WORK_YEAR_REFUTES
    return {**scores, "contradiction": contradiction, "entailment": min(scores["entailment"], 1 - contradiction),
            "neutral": max(0.0, 1 - contradiction - min(scores["entailment"], 1 - contradiction)),
            "_amount": (match.group("year"), claimed),
            "_note": f"Different year: the source says it is a {match.group('year')} {match.group('kind').lower()}, "
                     f"the claim says {claimed}."}


def _direction_checked_scores(premise, claim, scores):
    """Catch reversed statements ("chemical energy into light energy").

    NLI models often miss swapped arguments. For a directional claim each premise
    sentence is scored against the claim and against its swapped version; if the
    swapped version is clearly entailed and the original is not, the passage counts
    as contradicting the claim.
    """
    swapped = _swapped_claim(claim) if FEATURES["direction_check"] else None
    if not swapped:
        return scores
    for sentence in _split_evidence_sentences(premise) or [premise]:
        original = _nli_scores(sentence, claim)
        reverse = _nli_scores(sentence, swapped)
        if (
            reverse["entailment"] >= STRONG_STANCE
            and original["entailment"] < BLOCKING_STANCE
            and reverse["entailment"] - original["entailment"] >= DIRECTION_MARGIN
        ):
            contradiction = max(reverse["entailment"], original["contradiction"])
            return {
                "entailment": original["entailment"],
                "neutral": max(0.0, 1 - contradiction - original["entailment"]),
                "contradiction": contradiction,
                "_direction_reversed": True,
            }
    return scores


def _amount_comparisons(claim, item):
    title = item.get("_title", "")
    return [
        comparison
        for sentence in _split_evidence_sentences(item["snippet"]) or [item["snippet"]]
        for comparison in quantities.compare(claim, sentence, title)
    ]


SAME_AMOUNT_FACTOR = 1.03   # within 3%: the same figure, rounded ("8,849" for 8,848.86)


def _amount_checked_scores(scores, comparisons, any_agreement):
    """Count a passage as contradicting when its amounts are 10x or more off the claim's.

    Skipped when any source passage agrees with the claim's amount: the claim may then
    simply be about a different measurement than the mismatching sentence.
    """
    mismatches = [item for item in comparisons if not item.agrees]
    exact = re.compile(r"^\d[\d,.]*\s*[A-Za-z²³ ]+$")   # "8,849 metres", not "a few cm" or "10–15 m"
    agreements = [item for item in comparisons if item.agrees and item.factor <= SAME_AMOUNT_FACTOR
                  and exact.match(item.claim_text) and exact.match(item.source_text)]
    if FEATURES["amount_check"] and agreements and not mismatches and scores["entailment"] < STRONG_STANCE:
        # The source gives the same amount for the same measure ("the 8848 m height" for
        # "8,849 metres tall"): the model reads small rounding differences as a contradiction.
        best = min(agreements, key=lambda item: item.factor)
        entailment = max(scores["entailment"], 0.8)
        return {
            "entailment": entailment, "neutral": 1 - entailment, "contradiction": 0.0,
            "_note": f"Same amount: the source gives \u201c{best.source_text}\u201d, "
                     f"the claim says \u201c{best.claim_text}\u201d.",
            "_same_amount": best.source_text,
        }
    if not FEATURES["amount_check"] or not mismatches or any_agreement:
        return scores
    worst = max(mismatches, key=lambda item: item.factor)
    contradiction = max(scores["contradiction"], quantities.mismatch_confidence(worst.factor))
    entailment = min(scores["entailment"], 1 - contradiction)
    return {
        "entailment": entailment,
        "neutral": max(0.0, 1 - contradiction - entailment),
        "contradiction": contradiction,
        "_amount": (worst.source_text, worst.claim_text),
        "_note": (
            f"Amount mismatch: the source gives \u201c{worst.source_text}\u201d, "
            f"the claim says \u201c{worst.claim_text}\u201d."
        ),
    }


def _passage_stance(scores):
    if scores["entailment"] >= STRONG_STANCE:
        return "SUPPORTS"
    if _refutes(scores):
        return "REFUTES"
    return "NOT ENOUGH INFO"


def _primary_override(label, confidence, evidence):
    """When sources conflict, trust the subject's own article if it is decisive.

    E.g. "Photosynthesis" contradicts a reversed claim while "Artificial
    photosynthesis" (a different topic) appears to support it.
    """
    if label != "CONFLICTING" or not FEATURES["primary_override"]:
        return label, confidence
    primary = [item["_scores"] for item in evidence if item.get("_primary")]
    if not primary:
        return label, confidence
    scores = primary[0]
    if scores["entailment"] >= STRONG_STANCE and scores["contradiction"] < BLOCKING_STANCE:
        return "SUPPORTS", scores["entailment"]
    if _refutes(scores) and scores["entailment"] < BLOCKING_STANCE:
        return "REFUTES", scores["contradiction"]
    return label, confidence


def _aggregate_stance(evidence_scores):
    """Max-evidence aggregation: neutral passages never outvote a supporting or refuting one.

    SUPPORTS if some passage has entailment >= 0.6 and none has contradiction >= 0.5;
    REFUTES if some passage refutes it (contradiction >= REFUTE_STANCE, or >= 0.6 from the
    amount or direction check) and none has entailment >= 0.5; CONFLICTING if both
    directions are strong; otherwise NOT ENOUGH INFO.
    """
    if not evidence_scores:
        return "NOT ENOUGH INFO", 0.0
    if not FEATURES["max_evidence"]:
        return _majority_stance(evidence_scores)
    entailment = max(scores["entailment"] for scores in evidence_scores)
    contradiction = max(scores["contradiction"] for scores in evidence_scores)
    refuting = [scores["contradiction"] for scores in evidence_scores if _refutes(scores)]
    if entailment >= STRONG_STANCE and contradiction < BLOCKING_STANCE:
        return "SUPPORTS", entailment
    if refuting and entailment < BLOCKING_STANCE:
        return "REFUTES", max(refuting)
    if entailment >= STRONG_STANCE or refuting:
        return "CONFLICTING", max(entailment, contradiction)
    return "NOT ENOUGH INFO", max(scores["neutral"] for scores in evidence_scores)


def _majority_stance(evidence_scores):
    """Ablation baseline: the most common passage stance wins (ties: not enough info)."""
    votes = Counter(_passage_stance(scores) for scores in evidence_scores)
    ranked = votes.most_common()
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        label = "NOT ENOUGH INFO"
    else:
        label = ranked[0][0]
    key = _SCORE_KEYS[label]
    return label, max(scores[key] for scores in evidence_scores)


def _evidence_status(label, evidence, source_error):
    if not evidence:
        return "none", "source_error" if source_error else "no_match"
    if label == "SUPPORTS":
        return "supporting", None
    if label == "REFUTES":
        return "contradicting", None
    if label == "CONFLICTING":
        return "conflicting", None
    return "neutral", None


def _public_evidence(evidence):
    return [
        {key: value for key, value in item.items() if not key.startswith("_")}
        for item in evidence
    ]


_UNIT_NAMES = {"km2": "square kilometres", "km²": "square kilometres", "sq km": "square kilometres",
               "km3": "cubic kilometres", "km": "kilometres", "m": "metres", "cm": "centimetres",
               "mm": "millimetres", "ft": "feet", "mi": "miles", "kg": "kilograms"}
_NUMBER_UNIT = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?:\s*(km2|km²|sq km|km3|km|m|cm|mm|ft|mi|kg)\b(?![\w/]))?")


def _same_number_style(text):
    """Write numbers and units one way for the model: "1642 m" and "1,642 metres" are the
    same amount, but the model reads different spellings as different amounts."""
    def fix(match):
        whole, fraction, unit = match.group(1), match.group(2) or "", match.group(3)
        digits = whole.replace(",", "")
        # Years and short numbers stay as written ("in 1889", "two of 30").
        if len(digits) >= 4 and not (unit is None and 1000 <= int(digits) <= 2100 and not fraction):
            whole = f"{int(digits):,}"
        return whole + fraction + (f" {_UNIT_NAMES[unit]}" if unit else "")
    return _NUMBER_UNIT.sub(fix, text)


_HEDGE = re.compile(
    r"\b(something of a|sort of|kind of|is (?:often|sometimes|widely )?(?:considered|regarded|seen|described)"
    r"|unofficial(?:ly)?|is thought|is believed|may be|might be|arguably|in some (?:sense|ways))\b", re.I)


def _without_hedged_refutation(premise, claim, scores):
    """A hedged sentence ("The golden eagle is something of a national icon") cannot disprove a
    claim ("The unicorn is the national animal of Scotland"): if the contradiction only comes
    from hedged sentences, score the premise without them."""
    if scores["contradiction"] < BLOCKING_STANCE or not _HEDGE.search(premise):
        return scores
    plain = " ".join(s for s in re.split(r"(?<=[.!?])\s+", premise) if not _HEDGE.search(s))
    if not plain.strip():
        return {**scores, "contradiction": min(scores["contradiction"], BLOCKING_STANCE - 0.01),
                "neutral": max(scores["neutral"], 1 - scores["entailment"] - (BLOCKING_STANCE - 0.01))}
    rescored = _nli_scores(plain, claim)
    return rescored if rescored["contradiction"] < scores["contradiction"] else scores


def _score_passages(claim, retrieved):
    """NLI scores (with the direction and amount checks) for each retrieved passage."""
    comparisons = [_amount_comparisons(claim, item) for item in retrieved]
    any_agreement = any(item.agrees for found in comparisons for item in found)
    evidence = []
    premises = [_same_number_style(item["snippet"]) for item in retrieved]
    hypothesis = _same_number_style(claim)
    base = [_scored_as(item, _nli_scores, p, hypothesis) for item, p in zip(retrieved, premises)]
    deciding = _deciding_scores(premises, hypothesis, base)
    for item, compared, scores in zip(retrieved, comparisons, deciding):
        # The premise is exactly the snippet shown in the UI.
        scores = _scored_as(item, _without_hedged_refutation, item["snippet"], claim, scores)
        scores = _scored_as(item, _direction_checked_scores, item["snippet"], claim, scores)
        scores = _amount_checked_scores(scores, compared, any_agreement)
        scores = _year_checked_scores(item, claim, scores)
        note = (
            "The source states the reverse direction of this claim."
            if scores.get("_direction_reversed") else scores.get("_note")
        )
        evidence.append({
            "source": item["source"],
            "url": item["url"],
            "snippet": item["snippet"],
            "stance": _passage_stance(scores),
            "scores": {
                key: round(value, 4) for key, value in scores.items() if not key.startswith("_")
            },
            **({"note": note} if note else {}),
            "_scores": scores,
            "_primary": item.get("_primary", False),
            "_fresh": item.get("_fresh", False),
            "_title": item.get("_title", ""),
        })
    return evidence


def _web_subjects(claim):
    subjects = [_wikipedia_subject(claim, _TOPIC.get())]
    for mention in _entity_mentions(claim):
        if mention.casefold() not in {item.casefold() for item in subjects if item}:
            subjects.append(mention)
    return [item for item in subjects if item][:2]


def _decided_by_subject_article(evidence):
    """True if a strong passage comes from the claim's own subject article."""
    return any(
        item.get("_primary") and max(item["_scores"]["entailment"], item["_scores"]["contradiction"]) >= STRONG_STANCE
        for item in evidence
    )


def _with_web_evidence(claim, evidence):
    """Add live evidence when Wikipedia is undecided, decided only by unrelated-looking
    articles, or the claim may have changed since (leaders, populations, "current" ...)."""
    time_sensitive = bool(_TIME_SENSITIVE.search(claim))
    if not WEB_SEARCH:
        return evidence, False
    label, _ = _aggregate_stance([item["_scores"] for item in evidence]) if evidence else ("NOT ENOUGH INFO", 0)
    if label in ("SUPPORTS", "REFUTES") and not time_sensitive and _decided_by_subject_article(evidence):
        return evidence, False
    try:
        # Wikidata holds standing facts (capitals, leaders, birth dates), not today's news,
        # so news-link statements skip it and only search news.
        subjects = [] if _NEWS_MODE.get() else _web_subjects(claim)
        extra, failed = websearch.evidence(
            claim, claim, subjects, _best_page_passage, _EXCLUDE_SITE.get()
        )
        extra = [item for item in _without_own_site(extra) if _headline_overlap(claim, item) is not False]
        extra = [item for item in (_matching_measures(claim, item) for item in extra) if item]
    except Exception:  # noqa: BLE001 - the web step is optional
        logger.exception("Web evidence failed")
        return evidence, True
    return evidence + [_limit_headline_refutation(claim, item) for item in _score_passages(claim, extra)], failed


# Wikidata measures and the words a claim uses for each: "1,642 metres deep" is a depth,
# so "The elevation of Lake Baikal is 456 metres" must not be compared with it.
_MEASURE_WORDS = {
    "population": r"population|people|inhabitants|residents|populous|lives?\b|living",
    "elevation": r"elevation|altitude|above sea level",
    "height": r"height|tall|high\b|higher|highest",
    "area": r"\barea|square|sq\b|km2|km²|acres|hectares|largest|smallest|big",
}
_MEASURE_SENTENCE = re.compile(r"^The (population|elevation|height|area) of\b")


def _matching_measures(claim, item):
    """Drop Wikidata measures the claim is not about; None if nothing is left."""
    if not item.get("source", "").startswith("Wikidata:"):
        return item
    kept = []
    for sentence in re.split(r"(?<=\.)\s+", item.get("snippet", "")):
        measure = _MEASURE_SENTENCE.match(sentence)
        if measure and not re.search(_MEASURE_WORDS[measure.group(1)], claim, re.I):
            continue
        kept.append(sentence)
    if not kept:
        return None
    return {**item, "snippet": " ".join(kept)}


HEADLINE_RELEVANT = 0.34   # share of the claim's key words a news headline must mention
HEADLINE_REFUTES = 0.5     # a headline may only contradict a claim it closely matches


def _headline_overlap(claim, item):
    """For short news headlines: the share of the claim's key words they mention.

    Returns None for other evidence and False for headlines about a different story.
    """
    if not item.get("source", "").startswith(("News:", "GDELT:")):
        return None
    ours = _content_words(claim)
    if not ours:
        return False   # nothing to compare: a headline can't be evidence for it
    shared = ours & _content_words(item.get("snippet", ""))
    overlap = len(shared) / len(ours)
    return overlap if len(shared) >= 2 and overlap >= HEADLINE_RELEVANT else False


def _limit_headline_refutation(claim, item):
    """A headline about a related but different story must not mark a claim false, and nor may
    one that only words the same news differently."""
    overlap = _headline_overlap(claim, item)
    if overlap is None:
        return item
    item = _paraphrase_is_not_refutation(claim, item)
    if item["stance"] != "REFUTES" or (overlap and overlap >= HEADLINE_REFUTES):
        return item
    scores = {**item["_scores"], "contradiction": min(item["_scores"]["contradiction"], STRONG_STANCE - 0.01)}
    return {**item, "_scores": scores, "stance": _passage_stance(scores),
            "scores": {key: round(value, 4) for key, value in scores.items() if not key.startswith("_")}}


def _paraphrase_is_not_refutation(claim, item):
    """Two short headlines often look contradictory to the model when one only adds detail
    ("Centre to send two teams ... on Siang river project" vs "Government to send teams ...
    on Siang dam project"). A real contradiction holds both ways: read from our claim, their
    headline is contradicted too. One that holds in one direction only is not a dispute."""
    if item["_scores"]["contradiction"] < BLOCKING_STANCE:
        return item
    backward = _nli_scores(_same_number_style(claim), _same_number_style(item["snippet"]))
    if backward["contradiction"] >= BLOCKING_STANCE:
        return item
    scores = {**item["_scores"], "contradiction": min(item["_scores"]["contradiction"], BLOCKING_STANCE - 0.01)}
    return {**item, "_scores": scores, "stance": _passage_stance(scores),
            "scores": {key: round(value, 4) for key, value in scores.items() if not key.startswith("_")},
            "note": "Worded differently, not a contradiction: this headline reports the same news."}


NEWS_TOPIC_OVERLAP = 0.3   # news mode: share of the claim's key words a background source must share


def _key_names(text):
    """Names, acronyms and numbers in a claim: India, US, Goyal, 500 ..."""
    names = set()
    for word in re.findall(r"\b(?:[A-Z][A-Za-z]+|[A-Z]{2,}|\d[\d,.]*)", text or ""):
        word = word.rstrip(".,").casefold()
        if word and word not in _NON_ENTITY_WORDS and word not in _QUERY_STOPWORDS:
            names.add(word)
    return names


def _about_story(claim, item):
    """News mode: is this background source (an encyclopedia article, a Wikidata fact) about
    the claim's own story, or only about a word in it ("Dairy" for a trade-deal story)?"""
    names = _key_names(claim)
    text = f"{item.get('_title', '')} {item.get('snippet', '')}"
    words = set(re.findall(r"[a-z0-9]+", text.casefold()))
    shared_names = {name for name in names if all(part in words for part in re.findall(r"[a-z0-9]+", name))}
    ours = _content_words(claim)
    overlap = len(ours & _content_words(text)) / len(ours) if ours else 0.0
    return bool(names) and len(shared_names) >= min(2, len(names)) and overlap >= NEWS_TOPIC_OVERLAP


def _story_gate(claim, evidence):
    """In news mode, sources that are not about this story stay visible as background but
    cannot mark the claim true or false. News outlets' headlines have their own relevance rule."""
    if not _NEWS_MODE.get():
        return evidence
    gated = []
    cap = BLOCKING_STANCE - 0.01
    for item in evidence:
        if item.get("_gated") or item.get("source", "").startswith(("News:", "GDELT:")):
            gated.append(item)
            continue
        about = _about_story(claim, item)
        if about and item["_scores"]["contradiction"] < BLOCKING_STANCE:
            gated.append(item)
            continue
        if about:
            # An encyclopedia written before the event can confirm background facts but can't
            # disprove the news itself ("Sinha was elected to the Lok Sabha" is not a contradiction
            # of "Sinha nominated five members on Tuesday"). Refuting news is for other outlets
            # and fact-checkers.
            scores = {**item["_scores"], "contradiction": cap}
            note = "Background only: an encyclopedia can't disprove a news event that happened after it was written."
        else:
            scores = {**item["_scores"], "entailment": min(item["_scores"]["entailment"], cap),
                      "contradiction": min(item["_scores"]["contradiction"], cap)}
            note = "Background only: this source is not about this news story."
        gated.append({
            **item, "_scores": scores, "_gated": True, "stance": _passage_stance(scores), "_primary": False,
            "scores": {key: round(value, 4) for key, value in scores.items() if not key.startswith("_")},
            "note": note,
        })
    return gated


def _fresh_override(claim, label, confidence, evidence):
    """Live sources outrank Wikipedia for things that change (leaders, populations) and when
    Wikipedia's strong passages come only from articles about something else."""
    if label != "CONFLICTING":
        return label, confidence
    if not _TIME_SENSITIVE.search(claim) and _decided_by_subject_article(evidence):
        return label, confidence
    fresh = [item["_scores"] for item in evidence if item.get("_fresh")]
    if not fresh:
        return label, confidence
    fresh_label, fresh_confidence = _aggregate_stance(fresh)
    if fresh_label in ("SUPPORTS", "REFUTES"):
        return fresh_label, fresh_confidence
    return label, confidence


def verify_with_evidence(claim, passages):
    """Label a claim against given passages instead of retrieved ones (evaluate.py).

    passages: list of {"snippet": str, "title": str (optional)}.
    """
    claim = normalize_claim(claim)
    retrieved = [
        {"source": "given", "url": "", "snippet": item["snippet"], "_title": item.get("title", "")}
        for item in passages if item.get("snippet", "").strip()
    ]
    evidence = _score_passages(claim, retrieved)
    if not evidence:
        return "NOT ENOUGH INFO", 0.0
    label, confidence = _aggregate_stance([item["_scores"] for item in evidence])
    return _primary_override(label, confidence, evidence)


# "X is the best / number one / can beat any university in India": a claim about rank.
_BOAST = re.compile(
    r"\b(?:the\s+)?(?:best(?![- ](?:known|selling|seller|of\b))|greatest|finest|number\s*(?:one|1)\b|no\.?\s*1\b|#\s*1\b"
    r"|first[- ]ranked|highest[- ]ranked|top[- ]ranked)"
    r"|\b(?:can\s+)?(?:beat|beats|outperforms?|surpass(?:es)?|better\s+than)\s+(?:any|all|every)\b"
    r"|\bunbeatable\b|\bunmatched\b|\bsecond\s+to\s+none\b", re.I)
_TOP_N = re.compile(r"\b(?:among\s+the\s+|in\s+the\s+)?top\s+(\d{1,3}|ten|five|three|twenty|fifty|hundred)\b", re.I)
_WORD_NUMBERS = {"three": 3, "five": 5, "ten": 10, "twenty": 20, "fifty": 50, "hundred": 100}
_BOAST_SCOPE = re.compile(r"\b(?:in|of)\s+(?:the\s+)?(world|[A-Z][\w.-]+(?:\s+[A-Z][\w.-]+){0,2})", re.U)
_RANK_IN_SENTENCE = re.compile(
    r"\b(\d{1,4})(?:st|nd|rd|th)\s+(?:position|place|rank)"
    r"|\brank(?:ed|s|ing)?\s+(?:at\s+|as\s+)?(?:#|no\.?\s*|number\s+)?(\d{1,4})(?:st|nd|rd|th)?\b(?!\s*(?:%|per))"
    r"|\bposition\s+(?:of\s+)?(\d{1,4})\b"
    r"|\b(\d{1,4})(?:st|nd|rd|th)\b(?=[^.]{0,40}\brank)"
    r"|\b(\d{2,4})\s*[\u2013-]\s*\d{2,4}\b(?=[^.]{0,40}\brank)", re.I)
_RANK_WORD = re.compile(r"\brank|\bposition\b|\bplaced\b", re.I)
_SCOPE_ALIASES = {"india": ("india", "indian", "nirf", "national"), "world": ("world", "global", "international")}
RANKING_REFUTES = 0.97
UNRANKED_BOAST = 10 ** 6


def _boast_limit(claim):
    """For a claim about being the best: the rank it claims (1, or N for "top N"), else 0."""
    if re.search(r"\bone\s+of\s+the\s+(?:best|greatest|finest|top|leading)\b", claim, re.I):
        return UNRANKED_BOAST    # "one of the best": no single rank can disprove it
    top = _TOP_N.search(claim)
    if top:
        value = top.group(1).casefold()
        return int(value) if value.isdigit() else _WORD_NUMBERS[value]
    return 1 if _BOAST.search(claim) else 0


def _boast_scope(claim):
    """"in India" -> "India", "in the world" -> "world", else "" (any ranking counts)."""
    for match in _BOAST_SCOPE.finditer(claim):
        if _BOAST.search(claim[:match.start()]) or _TOP_N.search(claim[:match.start()]):
            return match.group(1).rstrip(".-")
    return ""


def _sentence_rank(sentence):
    """The best (lowest) rank a ranking sentence states, or None."""
    if not _RANK_WORD.search(sentence):
        return None
    ranks = [int(g) for match in _RANK_IN_SENTENCE.finditer(sentence) for g in match.groups() if g]
    ranks = [rank for rank in ranks if 0 < rank < 1900]   # not years
    return min(ranks) if ranks else None


def _ranking_evidence(claim, limit):
    """A ranking sentence from the subject's own article showing it ranks below what the
    claim says ("70th position within India" for "can beat any university in India"),
    as an evidence item, or None."""
    subject = _wikipedia_subject(claim, _TOPIC.get())
    if not subject:
        return None
    try:
        pages = _wikipedia_pages(claim, subject, subject)
        if not pages or not _title_matches_subject(pages[0][0], subject):
            return None
        extracts = _cached_wikipedia_page_extracts((pages[0][2],))
    except (httpx.HTTPError, ValueError, KeyError) as error:
        logger.warning("Ranking lookup failed (%s)", type(error).__name__)
        return None
    if not extracts:
        return None
    _, title, url, text = extracts[0]
    scope = _boast_scope(claim)
    aliases = _SCOPE_ALIASES.get(scope.casefold(), (scope.casefold(),)) if scope else ()
    found = []
    for sentence in _split_evidence_sentences(text.replace("\n", ". ")):
        rank = _sentence_rank(sentence)
        if rank is None or rank <= limit:
            continue
        if aliases and not any(_mentions_term(sentence, alias) for alias in aliases):
            continue
        found.append((rank, sentence.strip()))
    if not found:
        return None
    rank, sentence = min(found)
    scores = {"entailment": 0.0, "neutral": 1 - RANKING_REFUTES, "contradiction": RANKING_REFUTES,
              "_ranking": (rank, scope)}
    return {
        "source": f"Wikipedia: {title}",
        "url": url,
        "snippet": sentence,
        "stance": "REFUTES",
        "scores": {"entailment": 0.0, "neutral": round(1 - RANKING_REFUTES, 4), "contradiction": RANKING_REFUTES},
        "note": f"The source ranks it {_ordinal(rank)}, not {'first' if limit == 1 else f'in the top {limit}'}.",
        "_scores": scores,
        "_primary": True,
        "_fresh": False,
        "_title": title,
    }


def _ordinal(number):
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def _boast_reason(limit, scope):
    where = f" in {'the world' if scope.casefold() == 'world' else scope}" if scope else ""
    claim = ("being the best" if limit == 1 else "being one of the best" if limit == UNRANKED_BOAST
             else f"being in the top {limit}")
    return (f"This is a claim about {claim}{where}. We found no ranking or record that backs it up, "
            "so treat it as an unproven boast.")


def _check_claim(claim):
    normalized_claim = normalize_claim(claim)
    retrieval_result = _retrieve_evidence(normalized_claim)
    source_error = getattr(retrieval_result, "source_error", False)
    retrieved = list(retrieval_result)
    reason, entity_news = _reportedness_check(claim, normalized_claim, retrieved)
    known_urls = {item["url"] for item in retrieved}
    for title, url, source, published in entity_news:
        if url not in known_urls:
            retrieved.append({
                "source": source,
                "url": url,
                "snippet": title,
                "_published": published,
            })
            known_urls.add(url)

    retrieved = _without_own_site(retrieved)
    evidence = _story_gate(normalized_claim, _score_passages(normalized_claim, retrieved))
    evidence, web_failed = _with_web_evidence(normalized_claim, evidence)
    evidence = _story_gate(normalized_claim, evidence)
    source_error = source_error or (web_failed and not evidence)
    boast = _boast_limit(normalized_claim) if FEATURES["ranking_check"] else 0
    ranking = _ranking_evidence(normalized_claim, boast) if boast else None
    if ranking:
        for item in evidence:
            item["_primary"] = False
        evidence = [ranking] + evidence

    def unconfirmed():
        evidence_status, evidence_reason = _evidence_status(
            "NOT ENOUGH INFO", evidence, source_error
        )
        return {
            "_evidence": evidence,
            "_source_error": source_error,
            "claim": claim,
            "normalized_claim": normalized_claim,
            "label": "UNCONFIRMED",
            "confidence": 0.0,
            "reason": reason,
            "evidence_status": evidence_status,
            "evidence": _public_evidence(evidence),
            **({"evidence_reason": evidence_reason} if evidence_reason else {}),
        }

    # "No credible reports" decides claims our sources cannot, and breaking-news claims (below).
    if not evidence:
        if boast:
            reason = _boast_reason(boast, _boast_scope(normalized_claim))
            return {**unconfirmed(), "kind": "boast"}
        if reason:
            return unconfirmed()
        evidence_status, evidence_reason = _evidence_status(
            "NOT ENOUGH INFO", evidence, source_error
        )
        return {
            "_evidence": evidence,
            "_source_error": source_error,
            "claim": claim,
            "normalized_claim": normalized_claim,
            "label": "NOT ENOUGH INFO",
            "confidence": 0.0,
            "evidence_status": evidence_status,
            "evidence_reason": evidence_reason,
            "evidence": [],
        }

    label, confidence = _aggregate_stance([item["_scores"] for item in evidence])
    # Live facts first (for things that change), then the subject's own article.
    label, confidence = _fresh_override(normalized_claim, label, confidence, evidence)
    label, confidence = _primary_override(label, confidence, evidence)
    if boast and label not in ("SUPPORTS", "REFUTES"):
        reason = _boast_reason(boast, _boast_scope(normalized_claim))
        return {**unconfirmed(), "kind": "boast"}
    # Breaking news needs this week's reports: an encyclopedia confirming an older, similar
    # event ("an earthquake hit Kolkata" in 1934) must not confirm it. Past-tense history
    # ("Gandhi was assassinated") keeps its verdict, and so does a refuted claim.
    if reason and (label == "NOT ENOUGH INFO" or (label != "REFUTES" and _is_breaking(claim))):
        return unconfirmed()
    if (label == "SUPPORTS" and _is_breaking(claim) and _extraordinary_events(claim)
            and not any(item["source"].startswith(("News:", "GDELT:")) and item["_scores"]["entailment"] >= 0.6
                        for item in evidence)):
        # Only a news report can confirm breaking news; Wikipedia describes older events.
        label, confidence = "NOT ENOUGH INFO", 0.0
    elif label == "SUPPORTS" and _is_breaking(claim) and _extraordinary_events(claim):
        # Quote the news report that confirms it, not an older event in an encyclopedia.
        news = [item for item in evidence if item["source"].startswith(("News:", "GDELT:"))]
        best = max(news, key=lambda item: item["_scores"]["entailment"])
        for item in evidence:
            item["_primary"] = item is best
    evidence_status, _ = _evidence_status(label, evidence, source_error)
    # Strongest passages first so the deciding evidence is visible at the top.
    order = {"SUPPORTS": "entailment", "REFUTES": "contradiction"}.get(label)
    if order:
        evidence.sort(key=lambda item: -item["_scores"][order])
    elif label == "CONFLICTING":
        evidence.sort(key=lambda item: -max(
            item["_scores"]["entailment"], item["_scores"]["contradiction"]
        ))
    return {
        "_evidence": evidence,
        "_source_error": source_error,
        "claim": claim,
        "normalized_claim": normalized_claim,
        "label": label,
        "confidence": round(confidence, 4),
        "evidence_status": evidence_status,
        "evidence": _public_evidence(evidence),
        **({"kind": "boast"} if boast else {}),
    }


def _quote(text, limit=260):
    """Shorten text at a word boundary for display."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "\u2026"


def _source_name(source):
    """"Wikipedia: Plate tectonics" -> "Wikipedia (Plate tectonics)"."""
    name, _, detail = source.partition(": ")
    return f"{name} ({detail})" if detail else source


def _key_sentence(claim, item, amount_text=None, stance=None):
    """The one sentence of a passage that decided this claim, for the quote shown to users.

    A figure the verdict rests on picks its sentence. Otherwise each sentence is scored with the
    NLI model and the one that most strongly supports (or refutes) the claim is quoted, so a
    passage judged as a whole never shows an unrelated sentence from it as the reason.
    """
    sentences = _split_evidence_sentences(item["snippet"]) or [item["snippet"]]
    if amount_text:
        for sentence in sentences:
            if amount_text in sentence:
                return sentence

    def overlap(sentence):
        return _keyword_overlap_score(claim, sentence, item.get("_title", ""))

    if len(sentences) > 1 and stance in ("SUPPORTS", "REFUTES"):
        key = "entailment" if stance == "SUPPORTS" else "contradiction"
        try:
            scored = [
                (_nli_scores(_same_number_style(sentence), _same_number_style(claim))[key], overlap(sentence), sentence)
                for sentence in sentences
            ]
            best = max(scored, key=lambda row: (row[0], row[1]))
            if best[0] >= BLOCKING_STANCE:
                return best[2]
        except Exception:  # the quote is cosmetic: never fail a check over it
            logger.warning("Could not score quote sentences", exc_info=True)
    return max(sentences, key=overlap)


def _explain(claim, label, evidence, source_error, reason=None):
    """A short plain-English reason for one claim's verdict, with the source sentence."""
    stance = {"SUPPORTS": "SUPPORTS", "REFUTES": "REFUTES"}.get(label)
    matching = [item for item in evidence if item["stance"] == stance] if stance else []
    # Quote the subject's own article when it agrees with the verdict; it is the clearest source.
    deciding = next((item for item in matching if item.get("_primary")), matching[0] if matching else None)
    if deciding is None:
        if label == "CONFLICTING":
            why = "Trusted sources disagree about this, so treat it with caution."
        elif label == "UNCONFIRMED":
            why = ("No trusted news outlet has reported this in the past week, so treat it as unconfirmed."
                   if reason in (None, "no credible reports found") else reason)
        elif not evidence and source_error:
            why = "We couldn't reach our sources for this statement. Please try again in a minute."
        else:
            why = "We couldn't find a trusted source that confirms or denies this."
        return {"result": "unclear", "why": why}
    scores = deciding["_scores"]
    source = _source_name(deciding["source"])
    amount = scores.get("_amount")
    quote = _scored_as(deciding, _key_sentence, claim, deciding,
                       amount[0] if amount else scores.get("_same_amount"), label)
    if label == "SUPPORTS":
        why = f"{source} confirms this."
    elif amount:
        why = f"Wrong amount: {source} says \u201c{amount[0]}\u201d, not \u201c{amount[1]}\u201d."
    elif scores.get("_direction_reversed"):
        why = f"It is the other way round. {source} says the opposite."
    elif scores.get("_ranking"):
        rank, scope = scores["_ranking"]
        where = f" in {'the world' if scope.casefold() == 'world' else scope}" if scope else ""
        why = f"Not true: {source} ranks it {_ordinal(rank)}{where}, so it is not the best."
    else:
        why = f"{source} says something different."
    return {
        "result": "true" if label == "SUPPORTS" else "false",
        "why": why,
        "quote": _quote(quote),
        "source": source,
        "url": deciding["url"],
    }


def _verify_claim(claim):
    result = _check_claim(claim)
    evidence = result.pop("_evidence")
    source_error = result.pop("_source_error")
    result["explanation"] = _explain(
        result.get("normalized_claim") or claim, result["label"], evidence, source_error,
        result.get("reason"),
    )
    return result


_PLAIN_ANSWERS = {
    "Mostly supported": ("real", "Likely REAL", "The main facts in this text match trusted sources."),
    "Mostly refuted": ("fake", "Likely FAKE", "Trusted sources contradict what this text says."),
    "Mixed": ("mixed", "Partly FALSE", "Some of this is true, but some of it is wrong."),
    "Partly unproven": ("mixed", "Partly UNPROVEN",
                        "Some details are true, but its main boast isn't backed by any ranking or record."),
    "Not enough evidence": (
        "unclear", "Can't tell",
        "We couldn't find enough evidence to say whether this is real or fake.",
    ),
}


def _plain_count(number, word):
    return f"{number} {word}" if number else ""


def _plain_answer(claims, overall):
    """The simple answer shown first: real / fake / partly false / can't tell, and why."""
    tone, answer, summary = _PLAIN_ANSWERS[overall]
    counts = _claim_counts(claims)
    unclear = counts["total"] - counts["supported"] - counts["refuted"]
    parts = [
        _plain_count(counts["supported"], "true"),
        _plain_count(counts["refuted"], "false"),
        _plain_count(unclear, "unclear"),
    ]
    parts = [part for part in parts if part]
    statements = "statement" if counts["total"] == 1 else "statements"
    breakdown = (
        f"We checked {counts['total']} {statements}: " + ", ".join(parts) + "."
        if counts["total"] else "We could not find any checkable statements in this text."
    )
    return {"tone": tone, "answer": answer, "summary": summary, "breakdown": breakdown}


def _claim_counts(claims):
    labels = [item["label"] for item in claims]
    return {
        "total": len(labels),
        "supported": labels.count("SUPPORTS"),
        "refuted": labels.count("REFUTES"),
        "conflicting": labels.count("CONFLICTING"),
        "not_enough_info": len(labels)
        - labels.count("SUPPORTS")
        - labels.count("REFUTES")
        - labels.count("CONFLICTING"),
    }


def _overall_verdict(claims):
    counts = _claim_counts(claims)
    total, supports, refutes = counts["total"], counts["supported"], counts["refuted"]
    unproven_boast = any(item.get("kind") == "boast" and item["label"] != "SUPPORTS" for item in claims)
    if total and supports >= 0.6 * total and not refutes and not unproven_boast:
        return "Mostly supported"
    if supports and unproven_boast and not refutes:
        return "Partly unproven"
    # Stricter fake-news rule: any claim proven false, with nothing supported,
    # marks the text as likely fake.
    if refutes and not supports:
        return "Mostly refuted"
    if supports and refutes:
        return "Mixed"
    return "Not enough evidence"


def _verdict_summary(claims):
    counts = _claim_counts(claims)
    total = counts["total"]
    if not total:
        return "No factual claims found"
    noun = "claim" if total == 1 else "claims"
    parts = [f"{counts['supported']} of {total} {noun} supported"]
    if counts["refuted"]:
        parts.append(f"{counts['refuted']} refuted")
    if counts["conflicting"]:
        parts.append(f"{counts['conflicting']} conflicting")
    if counts["not_enough_info"]:
        parts.append(f"{counts['not_enough_info']} without enough evidence")
    return ", ".join(parts)


def _legacy_fact_checks(claims):
    checks = []
    for claim in claims:
        if not FACTCHECK_KEY:
            break
        try:
            checks.extend(
                {
                    "claim": checked_claim,
                    "publisher": publisher,
                    "rating": rating,
                    "url": url,
                }
                for checked_claim, publisher, rating, url, _ in _cached_fact_checks(claim)
            )
        except (httpx.HTTPError, ValueError, KeyError) as error:
            logger.warning("Google Fact Check retrieval failed (%s)", type(error).__name__)
    return checks


def _style_scores(text, segments, indices):
    """Experimental writing-style risk: (style_risk, {segment index: score})."""
    scores = {}
    if len(text.split()) < MIN_STYLE_WORDS:
        return None, scores
    if len(indices) > 1:
        # One batched call for the whole text and each sentence.
        probs = _fake_probs([text] + [segments[i].strip() for i in indices])
        full_score, sentence_scores = probs[0], probs[1:]
        scores = dict(zip(indices, sentence_scores))
        return 0.6 * full_score + 0.4 * sum(scores.values()) / len(scores), scores
    full_score = _fake_probs([text])[0]
    if indices:
        scores[indices[0]] = full_score
    return full_score, scores


def headline_check(headline, body):
    """Does an article's own text back up its headline? (clickbait / misleading headlines)

    Returns {"result": "matches" | "contradicts" | "unclear", "quote": str, "scores": {...}}
    or None when there is no headline or body.
    """
    headline = re.sub(r"\s+", " ", headline or "").strip()
    if not headline or not body:
        return None
    _, premise = _best_page_passage(headline, "", body)
    if not premise:
        return {"result": "unclear", "quote": "", "scores": {}}
    scores = _nli_scores(premise, headline)
    if scores["entailment"] >= STRONG_STANCE and scores["contradiction"] < BLOCKING_STANCE:
        result = "matches"
    elif scores["contradiction"] >= STRONG_STANCE and scores["entailment"] < BLOCKING_STANCE:
        result = "contradicts"
    else:
        result = "unclear"
    return {
        "result": result,
        "quote": _quote(premise),
        "scores": {key: round(value, 4) for key, value in scores.items()},
    }


def _verify_with_topic(claim, topic, exclude_site="", context=()):
    token = _TOPIC.set(topic)
    context_token = _CONTEXT.set(tuple(context))
    site_token = _EXCLUDE_SITE.set(exclude_site)
    news_token = _NEWS_MODE.set(bool(exclude_site))   # claims from a news link
    try:
        return _verify_claim(claim)
    finally:
        _NEWS_MODE.reset(news_token)
        _EXCLUDE_SITE.reset(site_token)
        _CONTEXT.reset(context_token)
        _TOPIC.reset(token)


CROSS_CHECK_LIMIT = 18   # other outlets' headlines compared with the article's
SAME_STORY = 0.5         # entailment from another outlet's headline to ours


def _content_words(text):
    return {word for word in re.findall(r"[a-z0-9]+", text.casefold()) if len(word) > 2} - _QUERY_STOPWORDS


def _name_phrases(run, lead_names, has_lead):
    """Split a run of capitalised headline words into names the first sentence confirms:
    "Understanding India" -> ["India"], "United States" -> ["United States"]."""
    phrases, current = [], []
    for word in run.split():
        key = word.casefold()
        if (word.isupper() or not has_lead or key in lead_names) and key in _key_names(word):
            current.append(word)
        elif current:
            phrases.append(" ".join(current))
            current = []
    if current:
        phrases.append(" ".join(current))
    return phrases


def _story_terms(headline, lead):
    """The story's key names (India, US, Goyal) and topic words (trade, deal), from its
    headline and first sentence: what other outlets' coverage of the same story shares.
    Headlines are often in title case, so a capitalised headline word only counts as a name
    when it is an acronym or the first sentence capitalises it too."""
    headline, lead = headline or "", lead or ""
    lead_names = _key_names(lead)
    ordered = []
    name_run = r"\b(?:[A-Z]{2,}|[A-Z][a-z]+)(?:\s+(?:[A-Z]{2,}|[A-Z][a-z]+))*"
    for match in re.finditer(name_run, headline):   # "United States" stays one name
        for phrase in _name_phrases(match.group(), lead_names, bool(lead)):
            ordered.append(phrase)
    # Multi-word names stay together ("New Delhi"); the sentence's opening word is not a name.
    for match in re.finditer(r"\b(?:[A-Z]{2,}|[A-Z][a-z]+)(?:\s+(?:[A-Z]{2,}|[A-Z][a-z]+))*", lead):
        phrase = match.group()
        if match.start() == 0 and " " not in phrase and not phrase.isupper():
            continue
        if all(part.casefold() in lead_names for part in phrase.split()):
            ordered.append(phrase)
    names = []
    for word in ordered:
        if word.casefold() not in {name.casefold() for name in names}:
            names.append(word)
    name_keys = {part.casefold() for name in names for part in name.split()}
    lead_words = _content_words(lead)
    topic = [word for word in re.findall(r"[a-z0-9]+", headline.casefold())
             if len(word) > 2 and word not in _QUERY_STOPWORDS and word not in name_keys]
    topic = sorted(dict.fromkeys(topic), key=lambda word: word not in lead_words)
    # Words the first sentence repeats about the story ("summit", "nominated") help too.
    extra = [word for word in re.findall(r"[a-z0-9]+", lead.casefold())
             if len(word) > 3 and word not in _QUERY_STOPWORDS and word not in name_keys and word not in topic]
    return names[:6], (topic[:5] + list(dict.fromkeys(extra))[:3])


_ABBREVIATIONS = (
    (re.compile(r"\bJ\s*&\s*K\b"), "Jammu and Kashmir"),
    (re.compile(r"\bLt\.?\s+Gov(?:ernor|\.)?|\bLG\b"), "Lieutenant Governor"),
    (re.compile(r"\bHC\b"), "High Court"),
    (re.compile(r"\bSC\b"), "Supreme Court"),
    (re.compile(r"\bCM\b"), "Chief Minister"),
    (re.compile(r"\bPM\b"), "Prime Minister"),
    (re.compile(r"\bU\.S\.(?:A\.)?|\bUSA?\b"), "United States"),
    (re.compile(r"\bU\.?K\.?\b(?!\w)"), "United Kingdom"),
    (re.compile(r"\bLoP\b"), "Leader of the Opposition"),
)


def _expand_abbreviations(text):
    """Headlines abbreviate what articles spell out: J&K, LG, HC, PM, US ..."""
    for pattern, full in _ABBREVIATIONS:
        text = pattern.sub(full, text)
    return text


def _stems(text):
    return {_stem(word) for word in _content_words(text)} or {""}


_FIGURE = re.compile(
    r"(?:rs\.?|inr|\u20b9|\$|\u00a3|\u20ac)?\s*\d[\d,.]*\s*(?:lakh|crore|million|billion|thousand|"
    r"per\s*cent|percent|%|km|kg)?\b", re.I)


def _only_figures_differ(theirs, ours):
    """Do two headlines agree once their amounts and numbers are taken out?"""
    a, b = _FIGURE.sub(" ", theirs), _FIGURE.sub(" ", ours)
    if a == theirs and b == ours:
        return False   # no figures: the contradiction is about something else
    return _nli_scores(a, b)["contradiction"] < BLOCKING_STANCE


# Capitalised words that are not names of this story's places or people: titles, institutions,
# directions, agencies, number words and live-blog labels.
_GENERIC_NAME_WORDS = {
    "live", "updates", "update", "breaking", "news", "video", "videos", "photos", "watch", "explained",
    "exclusive", "opinion", "editorial", "analysis", "report", "rs", "inr", "usd", "ist", "gmt", "utc",
    "pti", "ani", "ians", "uni", "reuters", "afp", "ap", "ibns", "tnn", "ens",
    "army", "navy", "police", "government", "govt", "centre", "center", "union", "state", "states", "national",
    "minister", "ministry", "ministers", "chief", "official", "officials", "department", "court", "district",
    "city", "village", "company", "limited", "ltd", "college", "university", "hospital", "medical",
    "commission", "commissioner", "committee", "council", "party", "team", "teams", "project", "river",
    "upper", "lower", "north", "south", "east", "west", "northern", "southern", "eastern", "western",
    "central", "new", "old", "great", "greater", "mr", "mrs", "ms", "dr", "sri", "shri", "smt", "indian",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "hundred", "thousand",
    "first", "second", "third", "today", "tonight", "yesterday", "tomorrow", "inter", "joint", "secretary",
    "secretaries", "says", "said", "say", "home", "affairs", "authority", "survey", "board", "corporation",
    "institute", "agency", "ministerial", "power", "coal", "mine", "mines", "colliery", "collieries",
} | _NON_ENTITY_WORDS | _QUERY_STOPWORDS | _COMMON_SENTENCE_STARTS


def story_names(headline, lead="", text=""):
    """Words naming the story's places, people and organisations (Bengal, Asansol, Siang, CBI),
    from its headline, first sentence and opening paragraphs. Another outlet's headline has to
    mention one of them to be about the same story: "Seven bodies found in Oklahoma" shares only
    generic words with a Bengal mine story. A capitalised headline word counts when the article
    text capitalises it too (headlines are often in title case), or when it is an acronym.
    text: the article text; names come from its opening (INTRO_CHARS), and a word it also
    writes in lower case anywhere ("project", "river") is not a name."""
    headline, lead, text = (_expand_abbreviations(part or "") for part in (headline, lead, text))
    context = " ".join(part for part in (lead, text[:INTRO_CHARS]) if part)
    lowercase = set(re.findall(r"\b[a-z][a-z]+\b", f"{headline} {lead} {text}"))
    word = r"[A-Z][a-z]+(?:['\u2019]s)?|[A-Z]{2,}"
    mid, starts = set(), set()
    for segment in re.split(r"(?<=[.!?:;])\s+|\n+", context):
        for index, match in enumerate(re.finditer(rf"(?<![\w])(?:{word})(?![\w])", segment)):
            key = re.sub(r"['\u2019]s$", "", match.group()).casefold()
            at_start = not segment[:match.start()].strip(" \u201c\"'(-\u2013\u2014")
            (starts if at_start and not match.group().isupper() else mid).add(key)
    names = set(mid)
    for match in re.finditer(rf"(?<![\w])(?:{word})(?![\w])", headline or ""):
        key = re.sub(r"['\u2019]s$", "", match.group()).casefold()
        if match.group().isupper() or not context or key in mid:
            names.add(key)
    return {name for name in names if len(name) > 2 and name not in _GENERIC_NAME_WORDS
            and name not in lowercase and not name.isdigit()}


def shares_story_name(names, text):
    """Does this headline mention one of the story's names? (Always true when the story has none.)"""
    if not names:
        return True
    words = set(re.findall(r"[a-z0-9]+", _expand_abbreviations(text or "").casefold()))
    return bool(names & words)


def _same_story_topic(names, topic, headline):
    """Another outlet's headline about the same story: two of its key names and a topic word."""
    if len(names) < 2:
        return False   # one name is too loose to call it the same story
    words = set(re.findall(r"[a-z0-9]+", headline.casefold()))
    shared_names = [name for name in names if all(part.casefold() in words for part in name.split())]
    return len(shared_names) >= 2 and bool(words & set(topic))


def cross_check(headline, own_domain, lead="", text=""):
    """Do other trusted news outlets report the same story as this article's headline?

    text: the article's text, for the story's names (places, people) that another outlet's
    headline must share. Returns {"searched", "reporting": [...], "disputing": [...]} where each outlet is
    {name, title, url, published}. The article's own site is never counted.
    """
    result = {"searched": False, "reporting": [], "disputing": []}
    headline, lead = _expand_abbreviations(headline or ""), _expand_abbreviations(lead or "")
    # The story is described by its headline, each part of a two-part headline
    # ("LG nominates 5 to J&K assembly; Valley parties allege ...") and its first sentence.
    clauses = [part.strip() for part in re.split(r"[;:]\s+", headline)] if re.search(r"[;:]\s", headline) else []
    statements = list(dict.fromkeys(
        text.strip() for text in (headline, *clauses, lead)
        if len(_content_words(text or "")) >= 3   # "Home", "Live updates" ... are not stories
    ))
    if not statements or not WEB_SEARCH:
        return result
    names, topic = _story_terms(headline, lead)
    must_share = story_names(headline, lead, text)
    queries = [statements[0], *(_build_retrieval_query(text) or text[:150] for text in statements[1:])]
    if len(names) + len(topic) >= 3:
        queries.append(" ".join(names + topic[:3]))   # the story's names and topic, not its exact wording
    items, seen = [], set()

    def search(query):
        try:
            return websearch.news_headlines(query, limit=CROSS_CHECK_LIMIT, exclude=own_domain)
        except (httpx.HTTPError, ValueError, KeyError) as error:
            logger.warning("Cross-check news search failed (%s)", type(error).__name__)
            return None

    with ThreadPoolExecutor(max_workers=max(1, len(queries))) as pool:   # all searches at once
        searches = list(pool.map(search, queries))
    for found in searches:
        if found is None:
            continue
        result["searched"] = True
        for item in found:
            if websearch.site_key(item["_domain"]) not in seen:
                seen.add(websearch.site_key(item["_domain"]))
                items.append(item)
    # No place or name of ours: a different story with similar words ("seven bodies ... Oklahoma").
    items = [item for item in items if shares_story_name(must_share, item["snippet"])]
    for item in items[:CROSS_CHECK_LIMIT]:
        their_title = _expand_abbreviations(item["snippet"])
        theirs = _stems(their_title)
        # Pick the statement this headline is closest to; skip different stories.
        overlap, statement = max(
            (len(_stems(text) & theirs) / len(_stems(text)), text) for text in statements
        )
        same_topic = bool(names) and _same_story_topic(names, topic, their_title)
        if overlap < 0.25 and not same_topic:
            continue
        scores = _nli_scores(their_title, statement)
        # The other direction: our article's first sentence states what their headline says
        # (a headline is short, so it rarely entails our longer sentence by itself).
        backward = None
        if lead and len(_content_words(lead)) >= 3:
            backward = _nli_scores(lead, their_title)
            if backward["entailment"] > scores["entailment"] and backward["contradiction"] < BLOCKING_STANCE:
                scores = {**scores, "entailment": backward["entailment"]}
            if backward["contradiction"] < BLOCKING_STANCE:
                # Two short headlines often look contradictory to the model when they are only worded
                # differently: a dispute needs our article's first sentence to contradict theirs too.
                scores = {**scores, "contradiction": min(scores["contradiction"], BLOCKING_STANCE - 0.01)}
        outlet = {
            "name": item["source"].partition(": ")[2] or item["_domain"],
            "title": item["snippet"],
            "url": item["url"],
            "published": item.get("_published", ""),
            "_domain": item.get("_domain", ""),
        }
        disputes = (scores["contradiction"] >= 0.6 and scores["contradiction"] > scores["entailment"]
                    and overlap >= HEADLINE_REFUTES)   # only a close match can dispute the story
        if disputes and _only_figures_differ(their_title, statement):
            # Same event, different figures (Rs 1 crore demanded vs Rs 90 lakh agreed):
            # the outlet reports the story; the figures are flagged for the reader.
            result["reporting"].append({**outlet, "figures_differ": True})
        elif disputes:
            result["disputing"].append(outlet)
        elif (scores["entailment"] >= SAME_STORY or overlap >= 0.6
              or (same_topic and scores["contradiction"] < BLOCKING_STANCE)):
            result["reporting"].append(outlet)
    _cross_check_articles(result, statements, own_domain, must_share)
    for outlet in result["reporting"] + result["disputing"]:
        outlet.pop("_domain", None)
    return result


def _cross_check_articles(result, statements, own_domain, must_share=frozenset()):
    """With a Brave key: read other trusted outlets' full articles about the story and look in
    each for the sentences that match the headline or first sentence (much stronger than
    comparing two headlines worded differently)."""
    if not websearch.BRAVE_API_KEY:
        return
    try:
        articles = websearch.brave_articles(statements[0], exclude=own_domain)
    except (httpx.HTTPError, ValueError, KeyError) as error:
        logger.warning("Cross-check article search failed (%s)", type(error).__name__)
        return
    result["searched"] = True
    by_site = {
        websearch.site_key(outlet.get("_domain") or websearch.domain_of(outlet["url"])): outlet
        for outlet in result["reporting"] + result["disputing"]
    }
    for found in articles:
        best = None
        for statement in statements:
            _, passage = _best_page_passage(statement, found["title"], found["text"])
            if not passage:
                continue
            scores = _nli_scores(passage, statement)
            if best is None or max(scores["entailment"], scores["contradiction"]) > max(
                best[1]["entailment"], best[1]["contradiction"]
            ):
                best = (passage, scores)
        if best is None or not shares_story_name(must_share, f"{found['title']} {best[0]}"):
            continue
        passage, scores = best
        outlet = {
            "name": found["name"], "title": found["title"], "url": found["url"],
            "published": found.get("published", ""), "quote": _quote(passage),
        }
        site = websearch.site_key(websearch.domain_of(found["url"]))
        if scores["entailment"] >= STRONG_STANCE and scores["entailment"] > scores["contradiction"]:
            if site in by_site and by_site[site] in result["disputing"]:
                result["disputing"].remove(by_site[site])
            if site in by_site and by_site[site] in result["reporting"]:
                by_site[site].update(quote=outlet["quote"])   # same outlet: add the article quote
            else:
                result["reporting"].append(outlet)
        elif scores["contradiction"] >= 0.7 and site not in by_site:
            result["disputing"].append(outlet)


FACT_CHECK_FALSE = re.compile(
    r"\b(?:false(?:ly)?|fake|misleading|doctored|morphed|edited|ai[\s-]?(?:edited|generated|made)|deepfake|"
    r"manipulated|fabricated|hoax|debunk\w*|not true|old (?:video|image|photo|clip)|unrelated|"
    r"misattributed|scripted|satire|no evidence|(?:is|are|isn't|aren't|not) (?:not )?(?:real|genuine|authentic))\b"
    r"|^\s*no,", re.I)
FACT_CHECK_TRUE = re.compile(r"\b(?:true|correct|genuine|accurate|real)\b|^\s*yes,", re.I)
FACT_CHECK_MATCH = 0.6   # share of the fact-check's distinctive words the story must contain
# Words every fact-check headline uses; they say nothing about which claim it is about.
_FACT_CHECK_GENERIC = {
    "fact", "check", "viral", "video", "clip", "image", "photo", "picture", "post", "claim", "share",
    "show", "false", "falsely", "fake", "misleading", "edit", "manipulat", "doctor", "morph", "deepfake",
    "old", "unrelat", "real", "true", "new", "social", "media", "netizen", "user", "debunk", "here",
    "truth", "know", "not", "allegedly", "original", "footage", "ai", "generat", "made", "state", "dont",
}


def _stem(word):
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _claim_words(text):
    return {_stem(word) for word in _content_words(text)} - _FACT_CHECK_GENERIC


def _fact_check_verdict(title):
    if FACT_CHECK_FALSE.search(title):
        return "false"
    if FACT_CHECK_TRUE.search(title):
        return "true"
    return "unclear"


def _without_site_suffix(title):
    return re.sub(r"\s+[|\-\u2013\u2014]\s+[^|\-\u2013\u2014]{2,30}$", "", title).strip()


_QUALIFIERS = r"\b(only|first|last|every|all|always|never|ever|entire|whole|completely)\b"


def _fact_check_matches(story, title, names_from=""):
    """Is this fact-check about the story's own claim (not another claim about the same person)?

    Most of the fact-check headline's distinctive words must appear in the story, at least three,
    including at least one that is not a name: "Woman blaming Punjab CM Mann for drug addiction"
    matches a story about that video, but "Punjab CM Mann in an intoxicated state" does not.
    """
    title = _without_site_suffix(title)   # "... | BOOM"
    theirs = _claim_words(title)
    ours = _claim_words(story)
    if len(theirs) < 3:
        return False
    shared = theirs & ours
    # Names come from the story's own sentence: fact-check headlines are usually in Title Case.
    names = {_stem(name) for name in _key_names(names_from or story)}
    # "No, Venus not ONLY planet that rotates clockwise" checks a different claim from
    # "Venus rotates in the opposite direction to most other planets".
    qualifiers = lambda text: set(re.findall(_QUALIFIERS, text.casefold()))
    if qualifiers(title) - qualifiers(story):
        return False
    return len(shared) >= 3 and len(shared) / len(theirs) >= FACT_CHECK_MATCH and bool(shared - names)


def fact_checker_lookup(headline, lead="", own_domain=""):
    """Fact-checkers (Alt News, BOOM, Factly, Snopes ...) that have checked this story's claim.

    Returns [{name, title, url, published, verdict}] with verdict "false", "true" or "unclear",
    read from the fact-check's headline. The story's own website never counts.
    """
    story = f"{headline or ''} {lead or ''}".strip()
    if not WEB_SEARCH or len(_claim_words(story)) < 3:
        return []
    query = headline if len(_content_words(headline or "")) >= 3 else (_build_retrieval_query(lead) or lead)
    try:
        found = websearch.fact_check_headlines(query, exclude=own_domain)
    except (httpx.HTTPError, ValueError, KeyError) as error:
        logger.warning("Fact-checker search failed (%s)", type(error).__name__)
        return []
    matches = []
    for item in found:
        if _fact_check_matches(story, item["title"], lead or headline):
            item = {key: value for key, value in item.items() if not key.startswith("_")}
            item["title"] = _without_site_suffix(item["title"])
            matches.append({**item, "verdict": _fact_check_verdict(item["title"])})
    return matches


def warm_up():
    """Load the models ahead of the first request (called at server start)."""
    try:
        _nli_classifier()
        if WIKI_NLI_MODEL:
            _scored_as({"source": "Wikipedia"}, _nli_classifier)
        _style_classifier()
        if FEATURES["sentence_nli"] or FEATURES["meaning_variants"]:
            _sentence_embedder()
        if FEATURES["large_nli"]:
            _large_nli_classifier()
    except Exception:  # noqa: BLE001 - warm-up is best effort
        logger.exception("Model warm-up failed")


def analyze(text: str, exclude_site: str = "") -> dict:
    segments = _segments(text)
    indices = [i for i, segment in enumerate(segments) if len(segment.strip()) >= 25][:15]
    pairs = _claims_with_topics(text)
    context = _paragraph_context(text)
    # Claims are checked in parallel (network-bound) while the style model runs.
    with ThreadPoolExecutor(max_workers=CLAIM_WORKERS + 1) as pool:
        style_future = pool.submit(_style_scores, text, segments, indices)
        claim_futures = [
            pool.submit(_verify_with_topic, claim, topic, exclude_site, context) for claim, topic in pairs
        ]
        claims = [future.result() for future in claim_futures]
        style_risk, scores = style_future.result()
    fact_checks = _legacy_fact_checks([item["claim"] for item in claims])
    debunked = any(
        re.search(r"false|fake|misleading|incorrect|hoax|pants on fire|unproven|satire|fabricated", item["rating"], re.I)
        for item in fact_checks
    )
    result = {
        "probability": round(style_risk, 4) if style_risk is not None else 0.5,
        "verdict": (
            "Likely fake" if style_risk is not None and style_risk >= 0.7
            else "Likely real" if style_risk is not None and style_risk <= 0.3
            else "Uncertain" if style_risk is not None
            else "Not evaluated"
        ),
        "confidence": (
            round(max(style_risk, 1 - style_risk), 4)
            if style_risk is not None else None
        ),
        "segments": [
            {"t": segment, "s": round(scores[index], 3) if index in scores else None}
            for index, segment in enumerate(segments)
        ],
        "fact_checks": fact_checks,
        "debunked": debunked,
        "claims": claims,
        "overall_verdict": _overall_verdict(claims),
        "plain": _plain_answer(claims, _overall_verdict(claims)),
        "verdict_summary": _verdict_summary(claims),
        "claim_counts": _claim_counts(claims),
    }
    if style_risk is not None:
        result["style_risk"] = round(style_risk, 4)
    return result
