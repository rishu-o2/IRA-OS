import pytest

from ira_os import lookups
from ira_os.lookups import fetch, plan, weather, wikipedia
from ira_os.redact import HIDDEN, looks_secret, redact


# -- redaction ---------------------------------------------------------------------------------

# Fake secrets are split in two so secret scanners don't mistake them for real keys.
@pytest.mark.parametrize("raw, gone", [
    ("key sk-or-" "v1-abcdefghijklmnopqrstuvwx end", "sk-or"),
    ("nvapi-" "AbCdEfGhIjKlMnOpQrStUvWx12", "nvapi"),
    ("gemini AI" "zaSyA1234567890abcdefghijklmnopqrstuv here", "AIza"),
    ("bot 1234567890:" "AAHabcdefghijklmnopqrstuvwxyz0123456", "AAH"),
    ("Your OTP is 482913, valid 10 minutes", "482913"),
    ("verification code: 5521", "5521"),
    ("my password: hunter2!", "hunter2"),
    ("my PIN is 4821", "4821"),
    ("card 4111 1111 1111 1111 exp", "4111"),
])
def test_secrets_are_hidden(raw, gone):
    out = redact(raw)
    assert gone not in out and HIDDEN in out and looks_secret(raw)


@pytest.mark.parametrize("safe", ["Meeting at 10:30 on 12 March 2026", "Order 1234567812345678 shipped",
                                  "It's 24 degrees in Pune", "Call me at 9876543210", ""])
def test_ordinary_text_is_left_alone(safe):
    assert redact(safe) == safe


def test_this_machines_own_secret_values_are_hidden(monkeypatch):
    monkeypatch.setenv("IRA_TOKEN", "very-private-admin-token-123")
    assert redact("the token is very-private-admin-token-123 ok") == f"the token is {HIDDEN} ok"


# -- what gets looked up -------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("What's the weather like in Pune today?", ("weather", "Pune")),
    ("hey IRA, is it raining in Mumbai right now", ("weather", "Mumbai")),
    ("Who is Virat Kohli?", ("wikipedia", "Virat Kohli")),
    ("what is quantum computing", ("wikipedia", "quantum computing")),
    ("latest news about India", ("search", "latest news about India")),
    ("can you tell me the price of gold today", ("search", "the price of gold today")),
])
def test_questions_that_need_live_data(text, expected, monkeypatch):
    monkeypatch.delenv("IRA_HOME_CITY", raising=False)
    assert plan(text) == expected


@pytest.mark.parametrize("text", ["how are you", "open chrome", "what is my name", "remind me to call mum",
                                  "tell me a joke", "what is 2+2", "who are you", "I feel cold", "what is the time",
                                  "what's the weather", "check my email"])
def test_questions_answered_without_live_data(text, monkeypatch):
    monkeypatch.delenv("IRA_HOME_CITY", raising=False)
    assert plan(text) is None


def test_weather_without_a_place_uses_the_home_city(monkeypatch):
    monkeypatch.setenv("IRA_HOME_CITY", "Patna")
    assert plan("will it rain tomorrow?") == ("weather", "Patna")


# -- fetching ------------------------------------------------------------------------------------

def fake_get(responses):
    seen = []

    def get(url, headers):
        seen.append((url, headers))
        for prefix, body in responses.items():
            if url.startswith(prefix):
                return body
        raise AssertionError(f"unexpected request {url}")
    get.seen = seen
    return get


def test_weather_is_summarised():
    get = fake_get({
        "https://geocoding-api.open-meteo.com": {"results": [{"name": "Delhi", "admin1": "Delhi", "country": "India",
                                                               "latitude": 28.6, "longitude": 77.2}]},
        "https://api.open-meteo.com": {"current": {"temperature_2m": 10.5, "apparent_temperature": 9.5,
                                                   "relative_humidity_2m": 80, "weather_code": 0, "wind_speed_10m": 1.8},
                                       "daily": {"temperature_2m_max": [19.1, 19.8], "temperature_2m_min": [8.0, 8.4],
                                                 "precipitation_probability_max": [0, 5], "weather_code": [0, 2]}},
    })
    text = weather("Delhi", get)
    assert text.startswith("Weather in Delhi, Delhi, India: now 10.5 °C")
    assert "clear sky" in text and "Tomorrow: 8.4 to 19.8 °C, partly cloudy." in text


def test_unknown_place():
    assert "No place called" in weather("Atlantis", fake_get({"https://geocoding-api": {"results": []}}))


def test_wikipedia_summary():
    get = fake_get({"https://en.wikipedia.org/w/api.php": {"query": {"search": [{"title": "Virat Kohli"}]}},
                    "https://en.wikipedia.org/api/rest_v1/page/summary/Virat_Kohli": {"extract": "Virat Kohli is an Indian cricketer."}})
    assert wikipedia("Virat Kohli", get) == "Wikipedia, Virat Kohli: Virat Kohli is an Indian cricketer."


def test_search_uses_brave_only_with_a_key(monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    result = fetch("latest news about India", fake_get({}))
    assert result.startswith("NO LIVE DATA")  # and nothing was requested

    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "brave-test-key-1234")
    get = fake_get({"https://api.search.brave.com": {"web": {"results": [
        {"title": "India news", "description": "Something <strong>happened</strong> today."}]}}})
    result = fetch("latest news about India", get)
    assert result == "Web search results:\n- India news: Something happened today."
    assert get.seen[0][1]["X-Subscription-Token"] == "brave-test-key-1234"


def test_fetched_data_is_redacted():
    get = fake_get({"https://en.wikipedia.org/w/api.php": {"query": {"search": [{"title": "X"}]}},
                    "https://en.wikipedia.org/api/rest_v1/page/summary/X": {"extract": "The password: swordfish is famous."}})
    assert "swordfish" not in fetch("what is swordfish password trivia", get)


def test_a_failing_lookup_returns_nothing():
    def broken(url, headers):
        raise OSError("offline")
    assert fetch("What's the weather in Pune?", broken) is None


# -- in the assistant ----------------------------------------------------------------------------

@pytest.mark.anyio
async def test_live_data_and_redaction_reach_the_model():
    from tests.ira_brain.test_assistant import FakeLLM, manager
    from ira_os.assistant import IraAssistant
    llm = FakeLLM(['{"reply": "It is 10 degrees, your code was [hidden]."}'])
    assistant = IraAssistant(llm, manager(), lookup=lambda text: "Weather in Delhi: now 10.5 °C.")
    reply = await assistant.handle("weather in Delhi? my OTP is 482913", "owner", "phone", [])
    system, messages = llm.systems[0]
    assert "LIVE DATA" in system and "Weather in Delhi: now 10.5 °C." in system
    assert "482913" not in messages[-1]["content"]
    assert reply.reply == "It is 10 degrees, your code was [hidden]."


def _geo(*hits):
    return {"https://geocoding-api": {"results": [dict(h, latitude=1, longitude=2) for h in hits]},
            "https://api.open-meteo.com": {"current": {"temperature_2m": 16.5}, "daily": {}}}


def test_places_in_the_home_country_come_first(monkeypatch):
    monkeypatch.setenv("IRA_HOME_COUNTRY", "IN")
    text = weather("Phagwara", fake_get(_geo({"name": "Phagwara", "admin1": "Punjab", "country": "Pakistan", "country_code": "PK"},
                                             {"name": "Phagwāra", "admin1": "Punjab", "country": "India", "country_code": "IN"})))
    assert "India" in text and "Pakistan" not in text


def test_states_mean_their_capital_and_nicknames_work(monkeypatch):
    from ira_os.lookups import resolve_place
    monkeypatch.setenv("IRA_HOME_COUNTRY", "IN")
    monkeypatch.setenv("IRA_PLACE_ALIASES", "LPU=Phagwara|Lovely Professional University=Phagwara")
    assert resolve_place("Punjab") == "Chandigarh"
    assert resolve_place("lpu") == "Phagwara"
    assert resolve_place("Lovely Professional University") == "Phagwara"
    assert resolve_place("Pune") == "Pune"


def test_outside_means_the_home_city(monkeypatch):
    monkeypatch.setenv("IRA_HOME_CITY", "Phagwara")
    assert plan("What is the temperature outside?") == ("weather", "Phagwara")
    assert plan("how hot is it here, what's the temperature") == ("weather", "Phagwara")
    assert plan("What is the temperature at LPU?") == ("weather", "LPU")


def _here():
    return fake_get({"https://api.bigdatacloud.net": {"city": "Phagwara", "principalSubdivision": "Punjab", "countryName": "India"},
                     "https://api.open-meteo.com": {"current": {"temperature_2m": 16.5}, "daily": {}},
                     "https://geocoding-api": {"results": []}})


def test_a_shared_location_answers_weather_without_a_place():
    text = fetch("is it going to rain today?", _here(), location=(31.22, 75.77))
    assert "your current location (Phagwara, Punjab, India)" in text and "16.5" in text


def test_a_named_place_still_wins_over_the_location():
    get = fake_get({"https://geocoding-api": {"results": [{"name": "Pune", "country": "India", "latitude": 1, "longitude": 2}]},
                    "https://api.open-meteo.com": {"current": {"temperature_2m": 30}, "daily": {}}})
    assert "Pune" in fetch("weather in Pune", get, location=(31.22, 75.77))


def test_a_misheard_place_falls_back_to_where_the_owner_is(monkeypatch):
    monkeypatch.setenv("IRA_HOME_CITY", "Phagwara")
    text = fetch("What are the temperature in for water either?", _here(), location=(31.22, 75.77))
    assert "No place called" in text and "Maybe misheard" in text and "your current location" in text


def test_a_misheard_place_falls_back_to_the_home_city(monkeypatch):
    monkeypatch.setenv("IRA_HOME_CITY", "Phagwara")
    calls = {"n": 0}

    def get(url, headers):
        if url.startswith("https://geocoding-api"):
            calls["n"] += 1
            return {"results": []} if calls["n"] == 1 else {"results": [{"name": "Phagwara", "country": "India", "latitude": 1, "longitude": 2}]}
        return {"current": {"temperature_2m": 16.5}, "daily": {}}

    text = fetch("What is the temperature in a Bahautai meaner area?", get)
    assert "Maybe misheard" in text and "home city" in text and "Phagwara" in text
