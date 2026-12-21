"""Compare amounts in a claim with amounts in a source sentence.

NLI models rarely treat a wrong number as a contradiction ("several meters per year"
against "zero to 10 cm annually"). This module finds rates, durations, ages and
lengths, converts them to one base unit per kind and compares them.

Only differences of at least an order of magnitude count as a mismatch, and only when
the source sentence is about the same thing as the claim's clause, so normal rounding
or a different measurement in the same article does not refute a true claim.
"""
import math
import re
from dataclasses import dataclass

MISMATCH_FACTOR = 10  # at least 10x apart -> the amounts disagree
AGREE_FACTOR = 3  # within 3x -> the amounts agree
# Exact figures ("455,503 km²", "a population of 145,170") are held to a tighter standard: when
# the source states a precise figure and the claim doesn't hedge ("about", "over"), 25% apart
# is already a mismatch, and only 10% apart counts as the same amount.
PRECISE_MISMATCH = 1.25
PRECISE_AGREE = 1.10
PRECISE_DIGITS = 3   # significant digits that make a source figure precise ("145,170", not "150,000")

_NUMBER_WORDS = {
    "zero": 0, "one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}
_VAGUE = {
    "a few": (2, 5), "few": (2, 5), "a couple of": (2, 3), "several": (3, 9),
    "many": (5, 99), "dozens of": (24, 99), "tens of": (20, 90),
    "hundreds of": (200, 999), "thousands of": (2_000, 9_999),
    "millions of": (2e6, 999e6), "billions of": (2e9, 999e9),
}
_SCALES = {"hundred": 1e2, "thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}

# Base units: metres for length, years for time.
_LENGTH = {
    "mm": 1e-3, "millimetre": 1e-3, "millimeter": 1e-3, "cm": 1e-2, "centimetre": 1e-2,
    "centimeter": 1e-2, "m": 1.0, "metre": 1.0, "meter": 1.0, "km": 1e3,
    "kilometre": 1e3, "kilometer": 1e3, "inch": 0.0254, "ft": 0.3048, "foot": 0.3048,
    "feet": 0.3048, "mi": 1609.34, "mile": 1609.34,
}
# Square metres for area, kilograms for mass, one for counts of people or things.
_AREA = {
    "km2": 1e6, "km²": 1e6, "sqkm": 1e6, "squarekilometre": 1e6, "squarekilometer": 1e6,
    "mi2": 2_589_988.0, "mi²": 2_589_988.0, "sqmi": 2_589_988.0, "squaremile": 2_589_988.0,
    "m2": 1.0, "m²": 1.0, "squaremetre": 1.0, "squaremeter": 1.0, "sqft": 0.092903, "squarefoot": 0.092903,
    "squarefeet": 0.092903, "hectare": 1e4, "ha": 1e4, "acre": 4046.86,
}
_MASS = {
    "kg": 1.0, "kilogram": 1.0, "kilogramme": 1.0, "g": 1e-3, "gram": 1e-3, "gramme": 1e-3,
    "tonne": 1e3, "ton": 907.185, "t": 1e3, "lb": 0.453592, "lbs": 0.453592, "pound": 0.453592,
}
_TIME = {
    "second": 1 / 31_557_600, "sec": 1 / 31_557_600, "s": 1 / 31_557_600,
    "minute": 1 / 525_960, "min": 1 / 525_960, "hour": 1 / 8_766, "hr": 1 / 8_766,
    "h": 1 / 8_766, "day": 1 / 365.25, "week": 7 / 365.25, "month": 1 / 12,
    "year": 1.0, "yr": 1.0, "a": 1.0, "annum": 1.0, "decade": 10.0, "century": 100.0,
    "centurie": 100.0, "millennium": 1000.0, "millennia": 1000.0,
}

_NUM = r"(?<![\d,.])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|" + "|".join(
    word for word in _NUMBER_WORDS if word not in {"a", "an"}
) + ")"
_AMOUNT = (
    r"(?:(?P<vague>a\s+few|a\s+couple\s+of|few|several|many|dozens\s+of|tens\s+of|"
    r"hundreds\s+of|thousands\s+of|millions\s+of|billions\s+of)"
    r"(?:\s+(?P<vscale>hundred|thousand|million|billion)s?\s+of)?"
    r"|(?P<lo>" + _NUM + r"|an?)(?:\s*(?:–|—|-|to|and)\s*(?P<hi>" + _NUM + r"))?"
    r"(?:\s+(?P<scale>hundred|thousand|million|billion|trillion))?)"
)
_LENGTH_UNIT = (
    r"(?P<length>millimet(?:re|er)s?|mm|centimet(?:re|er)s?|cm|kilomet(?:re|er)s?|km|"
    r"met(?:re|er)s?|miles?|mi|m|inch(?:es)?|ft|feet|foot)"
)
_AREA_UNIT = (
    r"(?P<area>km\s?2|km²|sq\.?\s?km|square\s+kilomet(?:re|er)s?|mi\s?2|mi²|sq\.?\s?mi(?:les?)?|square\s+miles?|"
    r"m²|square\s+met(?:re|er)s?|sq\.?\s?ft|square\s+f(?:ee|oo)t|hectares?|ha|acres?)"
)
_MASS_UNIT = r"(?P<mass>kilogram(?:me)?s?|kg|grams?|tonnes?|tons?|pounds?|lbs?)"
_COUNT_NOUN = (
    r"(?P<count>people|persons|residents|inhabitants|citizens|students|employees|workers|members|"
    r"soldiers|troops|deaths|casualties|visitors|viewers|copies|votes|cases|jobs)"
)
_TIME_UNIT = (
    r"(?P<time>seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|yrs?|"
    r"decades?|centur(?:y|ies)|millenni(?:um|a))"
)
_RATE_SUFFIX = (
    r"(?P<rate>\s*/\s*(?P<slash>yr|year|a|s|sec|h|hr|day)\b"
    r"|\s+(?:per|a|an|each|every)\s+(?P<per>second|minute|hour|day|week|month|year|decade|century)\b"
    r"|\s+per\s+annum\b|\s+annually\b|\s+yearly\b)"
)
_QUANTITY = re.compile(
    r"\b" + _AMOUNT + r"[\s-]*(?:" + _AREA_UNIT + r"(?![A-Za-z0-9])"
    r"|" + _LENGTH_UNIT + r"(?![A-Za-z0-9²³])" + _RATE_SUFFIX + r"?"
    r"|" + _MASS_UNIT + r"(?![A-Za-z0-9])"
    r"|" + _COUNT_NOUN + r"\b"
    r"|" + _TIME_UNIT + r"(?![A-Za-z]))",
    re.I,
)
# "a population of 145,170", "population: 145,170" (a count without a noun after it).
_POPULATION = re.compile(
    r"\bpopulation\s+(?:of|was|is|stood\s+at|reached|:)\s+(?:about\s+|around\s+|approximately\s+|over\s+|nearly\s+)?"
    r"(?P<lo>\d{1,3}(?:,\d{3})+|\d{4,})(?:\s+(?P<scale>million|billion))?",
    re.I,
)
_HEDGE = re.compile(
    r"\b(?:about|around|approximately|approx\.?|roughly|nearly|almost|over|more\s+than|less\s+than|"
    r"fewer\s+than|under|at\s+least|at\s+most|up\s+to|some|estimated|an\s+estimated|circa|c\.)\s*$",
    re.I,
)
_DURATION_LEAD = re.compile(
    r"\b(?:over|within|in|for|during|across|after|takes?|took|lasting|spanning)\s+"
    r"(?:(?:the\s+)?(?:period|course|span)\s+of\s+)?(?:the\s+)?(?:next|past|last|following)?\s*$",
    re.I,
)
_AGE_TAIL = re.compile(r"^\s*(?:ago|old)\b", re.I)
_RELATIVE_TAIL = re.compile(r"^\s*(?:later|earlier|before|after)\b", re.I)

_GENERIC = {
    "about", "approximately", "around", "roughly", "typically", "nearly", "almost",
    "which", "that", "this", "these", "those", "with", "from", "have", "been", "were",
    "their", "there", "into", "than", "over", "under", "within", "during", "across",
    "after", "before", "some", "most", "more", "less", "also", "only", "such", "each",
    "every", "other", "between", "range", "ranges", "rate", "rates", "speed", "period",
    "course", "span", "time", "times", "year", "years", "annually", "several", "many",
    "few", "hundreds", "thousands", "millions", "billions", "hundred", "thousand",
    "million", "billion", "decade", "decades", "century", "centuries", "meters",
    "metres", "meter", "metre", "kilometres", "kilometers", "centimetres", "centimeters",
    "millimetres", "millimeters", "miles", "feet", "inches", "where", "when", "while",
    "largely", "mainly", "very", "much", "long", "slowly", "quickly", "major", "large",
    "small", "they", "them", "then", "will", "would", "could", "should", "being",
}
# How many shared content words make a source sentence "about the same thing".
_MIN_SHARED = {"rate": 1, "duration": 2, "age": 2, "length": 2, "area": 1, "mass": 1, "count": 1}


@dataclass(frozen=True)
class Quantity:
    kind: str  # rate (m/year), duration (years), age (years ago), length (m), area (m²), mass (kg), count
    low: float
    high: float
    text: str
    start: int
    end: int
    precise: bool = False   # one exact figure with enough significant digits, not hedged
    hedged: bool = False    # "about 50,000", "over 3 km"


@dataclass(frozen=True)
class Comparison:
    agrees: bool
    factor: float
    claim_text: str
    source_text: str


def _number(token):
    token = token.casefold()
    if token in _NUMBER_WORDS:
        return float(_NUMBER_WORDS[token])
    return float(token.replace(",", ""))


def _singular(unit):
    unit = unit.casefold()
    for plural, single in (("ies", "y"), ("es", ""), ("s", "")):
        candidate = unit[: -len(plural)] + single if unit.endswith(plural) else None
        if candidate and (candidate in _LENGTH or candidate in _TIME or candidate in _MASS):
            return candidate
    return unit


def _area_unit(unit):
    key = re.sub(r"[\s.]", "", unit.casefold())
    key = key.replace("squarekilometres", "squarekilometre").replace("squarekilometers", "squarekilometer")
    key = key.replace("squaremetres", "squaremetre").replace("squaremeters", "squaremeter")
    key = key.replace("squaremiles", "squaremile").replace("hectares", "hectare").replace("acres", "acre")
    key = key.replace("sqmiles", "sqmi").replace("sqmile", "sqmi")
    return _AREA[key]


def _significant_digits(token):
    digits = re.sub(r"\D", "", token.split(".")[0]) if token and token[0].isdigit() else ""
    return len(digits.rstrip("0")) if digits else 0


def find_quantities(text):
    """Rates, durations, ages, lengths, areas, masses and counts in the text, in base units."""
    found = []
    for match in _POPULATION.finditer(text):
        value = _number(match.group("lo")) * (_SCALES[match.group("scale").casefold()] if match.group("scale") else 1)
        hedged = bool(re.search(r"(?:about|around|approximately|over|nearly)\s+$", text[match.start("lo") - 15: match.start("lo")], re.I))
        found.append(Quantity("count", value, value, match.group(0).strip(), match.start(), match.end(),
                              precise=not hedged and _significant_digits(match.group("lo")) >= PRECISE_DIGITS,
                              hedged=hedged))
    for match in _QUANTITY.finditer(text):
        if match.group("vague"):
            low, high = _VAGUE[re.sub(r"\s+", " ", match.group("vague").casefold())]
            if match.group("vscale"):
                factor = _SCALES[match.group("vscale").casefold()]
                low, high = low * factor, high * factor
        else:
            low = _number(match.group("lo"))
            high = _number(match.group("hi")) if match.group("hi") else low
            if match.group("scale"):
                factor = _SCALES[match.group("scale").casefold()]
                low, high = low * factor, high * factor
        low, high = min(low, high), max(low, high)
        before, after = text[: match.start()], text[match.end():]
        hedged = bool(_HEDGE.search(before[-25:]))
        single = not match.group("vague") and not match.group("hi") and match.group("lo").casefold() not in ("a", "an")
        precise = single and not hedged and _significant_digits(match.group("lo")) >= PRECISE_DIGITS
        if match.group("area"):
            kind, scale = "area", _area_unit(match.group("area"))
        elif match.group("mass"):
            kind, scale = "mass", _MASS.get(_singular(match.group("mass")), 1.0)
        elif match.group("count"):
            if any(q.kind == "count" and q.start <= match.start() < q.end for q in found):
                continue
            kind, scale = "count", 1.0
        elif match.group("length"):
            metres = _LENGTH[_singular(match.group("length"))]
            if match.group("rate"):
                per = match.group("slash") or match.group("per") or "year"
                per_years = _TIME.get(_singular(per), 1.0)
                kind, scale = "rate", metres / per_years
            else:
                kind, scale = "length", metres
        else:
            years = _TIME[_singular(match.group("time"))]
            if _AGE_TAIL.match(after):
                kind = "age"
            elif _RELATIVE_TAIL.match(after):
                continue
            elif _DURATION_LEAD.search(before[-60:]):
                kind = "duration"
            else:
                continue
            scale = years
        found.append(Quantity(kind, low * scale, high * scale, match.group(0).strip(),
                              match.start(), match.end(), precise=precise and kind in _PRECISE_KINDS,
                              hedged=hedged))
    return found


_PEOPLE = {"people", "person", "persons", "resident", "residents", "inhabitant", "inhabitants",
           "citizen", "citizens", "population"}


def _count_family(quantity):
    """What a count counts: "people" and "residents" are the same family, "jobs" another."""
    word = re.findall(r"[a-z]+", quantity.text.casefold())
    noun = "population" if quantity.text.casefold().startswith("population") else (word[-1] if word else "")
    return "people" if noun in _PEOPLE else noun.rstrip("s")


# Kinds where an exact figure means exactly that figure. Rates, ages and durations are often
# rounded or estimated, so they keep the loose 10x rule.
_PRECISE_KINDS = {"length", "area", "mass", "count"}


# Unit words: the amount's kind already says it is a length or a time, and sources
# abbreviate them ("1642 m" for "1,642 metres").
_UNIT_STEMS = {"metre", "meter", "kilom", "centi", "milli", "miles", "feet", "inche", "years", "month",
               "weeks", "hours", "minut", "secon", "annum", "squar", "hecta", "acres", "kilog", "grams",
               "tonne", "pound",
               # What a count counts says nothing about the topic: "21 people" on an actor's page
               # is not about the people at a concert.
               "popul"}


# Words for the same measure: "8,849 metres tall" and "the 8848 m height" are both a height.
_MEASURE_SYNONYMS = {
    "tall": "heigh", "talle": "heigh", "high": "heigh", "highe": "heigh", "heigh": "heigh", "eleva": "heigh",
    "deep": "deep", "deepe": "deep", "depth": "deep",
    "long": "lengt", "longe": "lengt", "lengt": "lengt",
    "wide": "width", "wider": "width", "wides": "width", "width": "width", "broad": "width",
    "area": "area", "cover": "area", "surfa": "area", "spans": "area", "spann": "area",
    "popul": "popul", "inhab": "popul", "resid": "popul", "peopl": "popul",
}


def _stems(text, excluded=()):
    words = {
        word for word in re.findall(r"[a-z]{4,}", text.casefold())
        if word not in _GENERIC
    }
    stems = {_MEASURE_SYNONYMS.get(word[:5], word[:5]) for word in words}
    return {stem for stem in stems if not any(_same_stem(stem, other) for other in excluded)}


def _same_stem(first, second):
    return first.startswith(second) or second.startswith(first)


def _shared(claim_stems, source_stems):
    return sum(1 for stem in claim_stems if any(_same_stem(stem, other) for other in source_stems))


def _clause(text, quantity):
    """The comma or semicolon separated part of the claim that holds the quantity."""
    start = max(text.rfind(",", 0, quantity.start), text.rfind(";", 0, quantity.start)) + 1
    ends = [index for index in (text.find(",", quantity.end), text.find(";", quantity.end)) if index >= 0]
    return text[start: min(ends) if ends else len(text)]


def _factor(claim, source):
    if claim.low > source.high:
        return claim.low / max(source.high, 1e-12)
    if claim.high < source.low:
        return source.low / max(claim.high, 1e-12)
    return 1.0


def compare(claim, sentence, title=""):
    """Comparisons between the claim's amounts and the sentence's amounts of the same kind.

    A sentence only counts when it shares enough content words with the claim's clause
    (words from the article title do not count: every sentence of the page is about it).
    """
    claim_quantities = find_quantities(claim)
    if not claim_quantities:
        return []
    source_quantities = find_quantities(sentence)
    if not source_quantities:
        return []
    title_stems = _stems(title)
    sentence_stems = _stems(sentence, title_stems)
    comparisons = []
    for claimed in claim_quantities:
        clause_stems = _stems(_clause(claim, claimed), title_stems) - _UNIT_STEMS
        # A short claim ("Lake Baikal is about 1,642 metres deep") may have one describing word.
        needed = min(_MIN_SHARED[claimed.kind], max(len(clause_stems), 1))
        if _shared(clause_stems, sentence_stems - _UNIT_STEMS) < needed:
            continue
        for stated in source_quantities:
            if stated.kind != claimed.kind:
                continue
            if claimed.kind == "count" and _count_family(claimed) != _count_family(stated):
                continue
            factor = _factor(claimed, stated)
            if stated.precise and not claimed.hedged and claimed.low == claimed.high:
                mismatch, agree = PRECISE_MISMATCH, PRECISE_AGREE
            else:
                mismatch, agree = MISMATCH_FACTOR, AGREE_FACTOR
            if factor >= mismatch or factor <= agree:
                comparisons.append(Comparison(
                    agrees=factor <= agree,
                    factor=factor,
                    claim_text=claimed.text,
                    source_text=stated.text,
                ))
    return comparisons


def mismatch_confidence(factor):
    """0.8 at 10x apart, up to 0.97 at 1000x or more; exact figures 25%-10x apart get 0.75-0.8."""
    if math.isinf(factor):
        return 0.97
    if factor < MISMATCH_FACTOR:
        return round(0.75 + 0.05 * math.log10(factor) / math.log10(MISMATCH_FACTOR), 4)
    return round(min(0.97, 0.8 + 0.085 * (math.log10(factor) - 1)), 4)
