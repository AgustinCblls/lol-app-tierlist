import time

import pytest

from cache import TTLCache
from riot_api import RateLimiter, RiotAPIClient


def test_ttl_cache_expires(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])
    c = TTLCache(ttl_seconds=10)
    c.set("a", 1)
    assert c.get("a") == 1
    now[0] += 11
    assert c.get("a") is None


def test_ttl_cache_evicts_oldest():
    c = TTLCache(ttl_seconds=60, max_entries=2)
    c.set("a", 1)
    c.set("b", 2)
    c.get("a")  # "a" pasa a ser la más reciente
    c.set("c", 3)
    assert c.get("b") is None and c.get("a") == 1 and c.get("c") == 3


def test_ttl_cache_persists(tmp_path):
    path = str(tmp_path / "c.json")
    TTLCache(ttl_seconds=60, path=path).set("k", {"x": [1, 2]})
    assert TTLCache(ttl_seconds=60, path=path).get("k") == {"x": [1, 2]}


def test_ttl_cache_ignores_corrupt_file(tmp_path):
    path = tmp_path / "c.json"
    path.write_text("{no es json")
    assert TTLCache(ttl_seconds=60, path=str(path)).get("k") is None


def test_rate_limiter_blocks_when_window_full():
    limiter = RateLimiter(limits=((3, 60.0),))
    assert all(limiter.acquire(max_wait=0) for _ in range(3))
    assert limiter.acquire(max_wait=0) is False


def test_rate_limiter_waits_for_short_window():
    limiter = RateLimiter(limits=((2, 0.2),))
    limiter.acquire()
    limiter.acquire()
    start = time.monotonic()
    assert limiter.acquire(max_wait=2)
    assert time.monotonic() - start >= 0.1


class FakeResponse:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


def test_riot_client_retries_after_429(monkeypatch):
    client = RiotAPIClient(api_key="RGAPI-test", platform="euw1")
    responses = [FakeResponse(429, headers={"Retry-After": "0"}), FakeResponse(200, {"ok": True})]
    monkeypatch.setattr(client.session, "get", lambda *a, **k: responses.pop(0))
    assert client.get_league_entries_by_puuid("p") == {"ok": True}
    assert client.region == "europe"


def test_riot_client_gives_up_on_long_retry_after(monkeypatch):
    client = RiotAPIClient(api_key="RGAPI-test")
    monkeypatch.setattr(client.session, "get", lambda *a, **k: FakeResponse(429, headers={"Retry-After": "60"}))
    assert client.get_league_entries_by_puuid("p") is None


@pytest.mark.parametrize("platform,region", [("la2", "americas"), ("kr", "asia"), ("oc1", "sea"), ("tr1", "europe")])
def test_riot_regional_routing(platform, region):
    client = RiotAPIClient(api_key="x")
    client.set_platform(platform)
    assert client.region == region
