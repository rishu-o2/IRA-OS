"""Live data for the brain: weather, Wikipedia facts and (with a key) web search.

The same idea as OpenUltron's prefetch (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron):
a language model asked about the weather or the news answers from memory, with made-up numbers,
so questions that need live data are spotted here and the data is fetched first and handed to
the model with the question.

- Weather: Open-Meteo (free, no key). "What's the weather?" with no place uses ``IRA_HOME_CITY``.
  Places are matched in ``IRA_HOME_COUNTRY`` (a two-letter code such as IN) first, Indian state
  names mean their capital, and ``IRA_PLACE_ALIASES`` ("LPU=Phagwara|...") adds the owner's own names.
- Facts about people, places and things ("who is ...", "what is ..."): Wikipedia's public API.
- Live questions (news, prices, scores, "latest", "today"): Brave Search, only when
  ``BRAVE_SEARCH_API_KEY`` is set (free tier at https://brave.com/search/api/). Without it these
  questions go to the model alone, which is told it has no live data.

Only Python's standard library is used, so this also runs inside the IRA Brain Android app.
Everything fetched is marked as untrusted data and passed through ``redact``.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request
from typing import Any, Callable

from .redact import redact

USER_AGENT = "IRA-voice-assistant/1.0 (personal assistant; Python urllib)"
TIMEOUT = 8.0

HttpGet = Callable[[str, dict[str, str]], Any]  # (url, headers) -> parsed JSON


def http_get_json(url: str, headers: dict[str, str]) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _url(base: str, **params: Any) -> str:
    return base + "?" + urllib.parse.urlencode(params)


# WMO weather codes, as Open-Meteo reports them.
_SKY = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
        51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
        61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
        71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "rain showers",
        81: "rain showers", 82: "violent rain showers", 85: "snow showers", 86: "heavy snow showers",
        95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}


# Place search finds towns, not states: a state means its capital.
_INDIAN_STATES = {
    "andhra pradesh": "Amaravati", "arunachal pradesh": "Itanagar", "assam": "Dispur", "bihar": "Patna",
    "chhattisgarh": "Raipur", "goa": "Panaji", "gujarat": "Gandhinagar", "haryana": "Chandigarh",
    "himachal pradesh": "Shimla", "himachal": "Shimla", "jharkhand": "Ranchi", "karnataka": "Bengaluru",
    "kerala": "Thiruvananthapuram", "madhya pradesh": "Bhopal", "maharashtra": "Mumbai", "manipur": "Imphal",
    "meghalaya": "Shillong", "mizoram": "Aizawl", "nagaland": "Kohima", "odisha": "Bhubaneswar",
    "orissa": "Bhubaneswar", "punjab": "Chandigarh", "rajasthan": "Jaipur", "sikkim": "Gangtok",
    "tamil nadu": "Chennai", "telangana": "Hyderabad", "tripura": "Agartala", "uttar pradesh": "Lucknow",
    "up": "Lucknow", "uttarakhand": "Dehradun", "west bengal": "Kolkata", "bengal": "Kolkata",
    "jammu and kashmir": "Srinagar", "kashmir": "Srinagar", "ladakh": "Leh", "delhi": "New Delhi",
}


def _plain(name: str) -> str:
    """Lower case without accents: "Phagwāra" -> "phagwara"."""
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).casefold().strip()


def resolve_place(place: str) -> str:
    """The owner's nicknames (IRA_PLACE_ALIASES), then Indian states (when at home in India) as their capitals."""
    key = _plain(place)
    for pair in os.getenv("IRA_PLACE_ALIASES", "").split("|"):
        name, _, target = pair.partition("=")
        if target.strip() and _plain(name) == key:
            return target.strip()
    if os.getenv("IRA_HOME_COUNTRY", "").strip().upper() in ("", "IN") and key in _INDIAN_STATES:
        return _INDIAN_STATES[key]
    return place


def _best_match(place: str, results: list[dict[str, Any]]) -> dict[str, Any]:
    """The place with exactly this name in the home country first, then the search's own first result."""
    home = os.getenv("IRA_HOME_COUNTRY", "").strip().upper()
    if home:
        for hit in results:
            if hit.get("country_code", "").upper() == home and _plain(hit.get("name", "")) == _plain(place):
                return hit
    return results[0]


def weather(place: str, get: HttpGet = http_get_json) -> str:
    place = resolve_place(place)
    geo = get(_url("https://geocoding-api.open-meteo.com/v1/search", name=place[:100], count=10, language="en"), {})
    if not geo.get("results"):
        return f"No place called {place!r} was found."
    hit = _best_match(place, geo["results"])
    name = ", ".join(p for p in (hit.get("name"), hit.get("admin1"), hit.get("country")) if p)
    return _forecast(hit["latitude"], hit["longitude"], name, get)


Location = tuple  # (latitude, longitude), rounded to about 1 km


def where(location: Location, get: HttpGet = http_get_json) -> str | None:
    """The town, state and country at ``location`` ("Phagwara, Punjab, India"), or None. Never raises."""
    lat, lon = location
    try:
        found = get(_url("https://api.bigdatacloud.net/data/reverse-geocode-client", latitude=round(lat, 2),
                         longitude=round(lon, 2), localityLanguage="en"), {})
    except Exception:
        return None
    seen: list[str] = []
    for part in (found.get("city") or found.get("locality"), found.get("principalSubdivision"), found.get("countryName")):
        if isinstance(part, str) and part.strip() and part.strip() not in seen:
            seen.append(part.strip())
    return ", ".join(seen) or None


def weather_here(location: Location, get: HttpGet = http_get_json) -> str:
    """The weather where the owner's phone is."""
    name = where(location, get)
    return _forecast(round(location[0], 2), round(location[1], 2),
                     f"your current location ({name})" if name else "your current location", get)


def _forecast(lat: float, lon: float, name: str, get: HttpGet) -> str:
    wx = get(_url("https://api.open-meteo.com/v1/forecast", latitude=lat, longitude=lon,
                  current="temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                  daily="temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
                  timezone="auto", forecast_days=2), {})
    now, day = wx.get("current", {}), wx.get("daily", {})

    def at(key: str, i: int) -> Any:
        values = day.get(key) or []
        return values[i] if len(values) > i else None

    return (f"Weather in {name}: now {now.get('temperature_2m')} °C (feels like {now.get('apparent_temperature')} °C), "
            f"{_SKY.get(now.get('weather_code'), 'unknown sky')}, humidity {now.get('relative_humidity_2m')}%, "
            f"wind {now.get('wind_speed_10m')} km/h. Today: {at('temperature_2m_min', 0)} to "
            f"{at('temperature_2m_max', 0)} °C, {at('precipitation_probability_max', 0)}% chance of rain. "
            f"Tomorrow: {at('temperature_2m_min', 1)} to {at('temperature_2m_max', 1)} °C, "
            f"{_SKY.get(at('weather_code', 1), 'unknown sky')}.")


def wikipedia(query: str, get: HttpGet = http_get_json) -> str | None:
    found = get(_url("https://en.wikipedia.org/w/api.php", action="query", list="search", srsearch=query[:200],
                     srlimit=1, format="json"), {})
    hits = found.get("query", {}).get("search", [])
    if not hits:
        return None
    title = hits[0]["title"]
    page = get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_")), {})
    extract = (page.get("extract") or "").strip()
    return f"Wikipedia, {title}: {extract[:900]}" if extract else None


def brave_search(query: str, key: str, get: HttpGet = http_get_json) -> str | None:
    found = get(_url("https://api.search.brave.com/res/v1/web/search", q=query[:200], count=5),
                {"Accept": "application/json", "X-Subscription-Token": key})
    results = found.get("web", {}).get("results", [])
    if not results:
        return None
    lines = [f"- {r.get('title', '')}: {re.sub(r'<[^>]+>', '', r.get('description', ''))[:300]}" for r in results[:5]]
    return "Web search results:\n" + "\n".join(lines)


# -- spotting questions that need live data ---------------------------------------------------

_LEAD = re.compile(
    r"^\W*(?:(?:hey|hi|ok|okay|ira|please|so)\W+)*(?:(?:can|could|would|will) you\s+|please\s+)*"
    r"(?:(?:tell|show|give) me|let me know|find(?: out)?|check|look up|search(?: for| the web for)?)?\s*", re.I)
_WEATHER = re.compile(r"\b(?:weather|temperature|forecast|rain|raining|rainy|humid|humidity)\b", re.I)
_WEATHER_PLACE = re.compile(r"\b(?:in|at|for|of)\s+([^?!.]+)", re.I)
_LIVE = re.compile(
    r"\b(latest|current(?:ly)?|today'?s?|tonight|tomorrow|yesterday|this (?:week|month|year)|right now|news|"
    r"headlines?|price|cost|rates?|stocks?|shares?|score|won|winner|results?|election|who won|live)\b", re.I)
_FACT = re.compile(r"^(?:who (?:is|was|are|were)|what (?:is|are|was|were)|tell me about|who's|what's)\s+(.+)$", re.I)
# About the owner, their devices or IRA itself: not a question for the web.
_PERSONAL = re.compile(
    r"\b(my|me|mine|i|i'?m|you|your|yourself|remind\w*|remember|e-?mails?|mail|inbox|calendar|meetings?|"
    r"screen|pc|computer|laptop|phone|battery|volume|apps?|open|close|time is it|the time|date today)\b", re.I)
_NOT_PLACE = re.compile(r"\b(right now|now|today|tomorrow|tonight|currently|please|this week|the moment|outside|"
                        r"here|my (?:area|city|place|location)|home)\b", re.I)


def _place(text: str) -> str | None:
    match = _WEATHER_PLACE.search(text)
    if not match:
        return None
    place = _NOT_PLACE.sub("", match.group(1)).strip(" ,")
    return place or None


def plan(text: str) -> tuple[str, str] | None:
    """What to look up for ``text``: ("weather", place), ("wikipedia", topic), ("search", query) or None."""
    ask = _LEAD.sub("", text.strip()).strip()
    if _WEATHER.search(ask):
        place = _place(ask) or os.getenv("IRA_HOME_CITY", "").strip()
        return ("weather", place) if place else None
    if len(ask.split()) < 2 or _PERSONAL.search(ask):
        return None
    if _LIVE.search(ask):
        return ("search", ask)
    fact = _FACT.match(ask.rstrip("?.! "))
    if fact and len(fact.group(1).split()) <= 8 and re.search(r"[a-z]{3}", fact.group(1), re.I):
        return ("wikipedia", fact.group(1))
    return None


def fetch(text: str, get: HttpGet = http_get_json, location: Location | None = None) -> str | None:
    """Live data for ``text``, ready to hand to the model, or None. Never raises.

    ``location`` (from the owner's phone, if they share it) answers weather questions that name no
    place: "is it going to rain?" means where the owner is now, not the home city. A place that
    can't be found (often a misheard name) falls back to there too, saying so.
    """
    ask = _LEAD.sub("", text.strip()).strip()
    if location is not None and _WEATHER.search(ask) and _place(ask) is None:
        try:
            return redact(weather_here(location, get))
        except Exception:
            return None
    planned = plan(text)
    if planned is None:
        return None
    kind, subject = planned
    try:
        if kind == "weather":
            data = weather(subject, get)
            if data.startswith("No place called"):
                home = os.getenv("IRA_HOME_CITY", "").strip()
                if location is not None:
                    data = f"{data} (Maybe misheard.) Instead: " + weather_here(location, get)
                elif home and _plain(home) != _plain(subject):
                    data = f"{data} (Maybe misheard.) Instead, the owner's home city: " + weather(home, get)
        elif kind == "wikipedia":
            data = wikipedia(subject, get)
        else:
            key = os.getenv("BRAVE_SEARCH_API_KEY", "").strip()
            data = brave_search(subject, key, get) if key else None
            if data is None:
                return ("NO LIVE DATA: this question needs current information and no web search is available. "
                        "Say you can't check live information right now; don't guess numbers, scores or news.")
    except Exception:
        return None
    return redact(data) if data else None
