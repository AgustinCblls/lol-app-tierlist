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


def test_config_lives_in_appdata_and_migrates_legacy(tmp_path, monkeypatch):
    import json
    import config
    old_exe = tmp_path / "exe_config.json"
    old_src = tmp_path / "src_config.json"
    old_exe.write_text(json.dumps({"hotkey": "f9", "gemini_api_key": "g-key", "riot_api_key": "RGAPI-1"}))
    old_src.write_text(json.dumps({"hotkey": "ctrl+shift+x", "riot_api_key": ""}))
    # Orden: junto al .exe primero (más específica)
    monkeypatch.setattr(config, "legacy_config_paths", lambda: [str(old_exe), str(old_src)])
    cfg = config.load_config()
    assert cfg == {"hotkey": "f9", "gemini_api_key": "g-key", "riot_api_key": "RGAPI-1"}
    assert config.config_path().startswith(str(tmp_path / "appdata"))
    # Lo guardado persiste aunque desaparezcan los archivos antiguos (p. ej. al recompilar)
    config.set_setting("riot_api_key", "RGAPI-2")
    old_exe.unlink()
    assert config.get_setting("riot_api_key") == "RGAPI-2"
    assert config.get_setting("gemini_api_key") == "g-key"


def test_config_set_setting_aborts_on_transient_read_error(monkeypatch):
    import config
    assert config.set_setting("anthropic_api_key", "sk-ant-secret") is True
    assert config.set_setting("hotkey", "f6") is True

    def failing_read(_path):
        raise PermissionError("bloqueado por antivirus")

    with monkeypatch.context() as mp:
        mp.setattr(config, "_read_strict", failing_read)
        assert config.set_setting("hotkey", "f9") is False

    # Al restaurar lectura normal: las API keys siguen intactas en disco
    assert config.get_setting("anthropic_api_key") == "sk-ant-secret"
    assert config.get_setting("hotkey") == "f6"


def test_config_corrupt_json_is_backed_up_before_saving():
    import os
    import config
    path = config.config_path()
    with open(path, "w", encoding="utf-8") as f:
        f.write("{json roto")
    assert config.set_setting("hotkey", "f2") is True
    assert os.path.exists(path + ".corrupt")
    assert config.get_setting("hotkey") == "f2"


def test_config_concurrent_set_setting_preserves_all_keys():
    import threading
    import config
    errors = []

    def writer(i):
        try:
            assert config.set_setting(f"k_{i}", i) is True
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    cfg = config.load_config()
    for i in range(12):
        assert cfg.get(f"k_{i}") == i


def test_ttl_cache_ignores_non_dict_json_and_clear_cancels_timer(tmp_path):
    path = tmp_path / "list.json"
    path.write_text("[1, 2, 3]")
    c = TTLCache(ttl_seconds=60, path=str(path), save_delay=5.0)
    assert len(c) == 0
    c.set("a", 1)
    assert c._save_timer is not None
    c.clear()
    assert c._save_timer is None and c._dirty is False and len(c) == 0


def test_config_encrypts_secret_keys_with_dpapi_and_reads_legacy_plaintext():
    import json
    import os
    import config

    assert config.set_setting("anthropic_api_key", "sk-ant-api03-supersecret123456") is True
    assert config.set_setting("riot_api_key", "RGAPI-11112222-3333-4444-5555-666677778888") is True
    assert config.set_setting("hotkey", "f8") is True

    raw = json.loads(open(config.config_path(), "r", encoding="utf-8").read())
    if os.name == "nt":
        assert raw["anthropic_api_key"].startswith("dpapi:")
        assert raw["riot_api_key"].startswith("dpapi:")
        assert "supersecret123456" not in raw["anthropic_api_key"]
    assert raw["hotkey"] == "f8"

    # Lectura transparente descifrada
    assert config.get_setting("anthropic_api_key") == "sk-ant-api03-supersecret123456"
    assert config.get_setting("riot_api_key") == "RGAPI-11112222-3333-4444-5555-666677778888"

    # Retrocompatibilidad con claves antiguas en texto plano y valor dpapi corrupto
    with open(config.config_path(), "w", encoding="utf-8") as f:
        json.dump({"gemini_api_key": "AIzaPlainLegacyKey1234567890", "riot_api_key": "dpapi:!!!corrupto!!!"}, f)
    assert config.get_setting("gemini_api_key") == "AIzaPlainLegacyKey1234567890"
    assert config.get_setting("riot_api_key") == ""


def test_redacting_formatter_scrubs_secrets_in_messages_and_tracebacks():
    import logging
    import sys
    from app_logging import RedactingFormatter, redact_secrets

    sample = (
        "Claude=sk-ant-api03-abcdef1234567890 Riot=RGAPI-1234abcd-5678-90ab-cdef-1234567890ab "
        "Gem=AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz12345 AQ.AbCdEfGhIjKlMnOpQrStUvWxYz "
        "Authorization: Basic cmlvdDpwYXNzd29yZDEyMzQ1 https://api.example/v1?api_key=secreto999"
    )
    cleaned = redact_secrets(sample)
    for leaked in ("abcdef1234567890", "1234abcd", "SyAbCdEfGhIjKlMn", "cmlvdDpwYXNzd29y", "secreto999"):
        assert leaked not in cleaned
    assert "sk-ant-[REDACTED]" in cleaned
    assert "RGAPI-[REDACTED]" in cleaned
    assert "AIza[REDACTED]" in cleaned
    assert "Basic [REDACTED]" in cleaned

    fmt = RedactingFormatter("%(levelname)s %(message)s")
    try:
        raise RuntimeError("Fallo con key sk-ant-api03-tracebacksecret999")
    except RuntimeError:
        rec = logging.LogRecord("test", logging.ERROR, __file__, 1, "Error llamando %s",
                                ("https://x/?key=AIzaSyTracebackKey1234567890",), sys.exc_info())
    rendered = fmt.format(rec)
    assert "tracebacksecret999" not in rendered
    assert "TracebackKey1234567890" not in rendered


def test_single_instance_mutex_and_api_shutdown():
    import threading
    import app_gui

    name = "Local\\LoLCompanion_PytestMutex_Block5"
    h1, dup1 = app_gui._acquire_single_instance_mutex(name)
    try:
        assert h1 is not None and dup1 is False
        h2, dup2 = app_gui._acquire_single_instance_mutex(name)
        assert h2 is None and dup2 is True
    finally:
        app_gui._release_single_instance_mutex(h1)

    events = []
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._stop_event = threading.Event()
    api._shutdown_done = False
    api._hotkey_mgr = type("H", (), {"stop": lambda s: events.append("hotkey")})()
    api._ws_client = type("W", (), {"stop": lambda s: events.append("ws")})()
    api._apply_executor = type("E", (), {"shutdown": lambda s, **kw: events.append("exec")})()
    api._lolalytics = type("L", (), {"flush": lambda s: events.append("flush")})()

    api.shutdown()
    api.shutdown()  # idempotente
    assert api._stop_event.is_set()
    assert events == ["hotkey", "ws", "exec", "flush"]
