import json
import threading
import time
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

import game_plan
from game_plan import GamePlanService


def player(champ, role="", is_me=False, locked=True, tier="GOLD"):
    return {"champion_name": champ, "assigned_position": role, "is_me": is_me, "champion_locked": locked,
            "rank": {"tier": tier, "division": "II"}, "recent_wr": 55.0}


def scout(status="in_game", my_champ="Lux", my_role="jungle", enemies=("Zed", "Jinx", "Malphite"), locked=True):
    roles = ["middle", "bottom", "top", "jungle", "support"]
    return {
        "status": status,
        "allies": [player(my_champ, my_role, is_me=True, locked=locked), player("Jinx", "bottom")],
        "enemies": [player(c, roles[i] if status == "in_game" else "") for i, c in enumerate(enemies)],
        "direct_matchup": {"enemy_champion": "Zed", "winrate": 48.5, "games": 1200, "difficulty": "Skill Matchup",
                           "counter_notes": ["Compra Zhonya."]},
        "team_balance": {"ally_win_prob": 52.0, "allies_stats": {"damage_profile": {"summary": "Mixto"}},
                         "enemies_stats": {"damage_profile": {"summary": "AD"}}},
    }


class FakeMessages:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


def fake_response(plan=None, stop_reason="end_turn"):
    data = {"headline": "Juega alrededor de Jinx.",
            "plan": plan or [{"kind": "route", "title": "RUTA", "text": "Empieza en top y ganquea bot a nivel 4."},
                             {"kind": "alert", "title": "ALERTA", "text": "Respeta la R de Malphite."}]}
    return SimpleNamespace(stop_reason=stop_reason, model="claude-opus-5-5",
                           content=[SimpleNamespace(type="thinking", thinking=""),
                                    SimpleNamespace(type="text", text=json.dumps(data))])


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: "sk-ant-test" if key == "anthropic_api_key" else default)
    svc = GamePlanService()
    messages = FakeMessages(fake_response())
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(beta=SimpleNamespace(messages=messages)))
    svc.fake = messages
    return svc


def no_env_keys(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(var, raising=False)


def test_not_configured_without_key(monkeypatch):
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: default)
    no_env_keys(monkeypatch)
    assert GamePlanService().get_plan(scout())["status"] == "not_configured"


def test_waiting_without_my_champion(service):
    assert service.get_plan(scout(my_champ="Eligiendo..."))["status"] == "waiting"
    assert service.get_plan({"status": "idle"})["status"] == "waiting"
    assert service.fake.calls == []


def test_champ_select_never_generates_automatically(service):
    assert service.get_plan(scout("champ_select", enemies=("Zed",)))["status"] == "waiting"
    assert service.get_plan(scout("champ_select", locked=False))["status"] == "waiting"
    # Aunque el draft esté completo: se espera a la pantalla de carga
    assert service.get_plan(scout("champ_select", enemies=("Zed", "Jinx", "Malphite", "Ahri", "Nami")))["status"] == "waiting"
    assert service.fake.calls == []
    assert service.get_plan(scout("champ_select", enemies=()), force=True)["status"] == "waiting"
    # Con force se genera igual
    assert service.get_plan(scout("champ_select", enemies=("Zed",)), force=True)["status"] == "ok"


def test_plan_ok_and_cached(service):
    first = service.get_plan(scout())
    assert first["status"] == "ok" and first["cached"] is False
    assert [i["kind"] for i in first["plan"]] == ["route", "alert"]
    second = service.get_plan(scout())
    assert second["cached"] is True
    assert len(service.fake.calls) == 1
    call = service.fake.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["fallbacks"] == "default"


def test_new_enemy_pick_regenerates(service):
    service.get_plan(scout())
    service.get_plan(scout(enemies=("Zed", "Jinx", "Ornn")))
    assert len(service.fake.calls) == 2


def test_prompt_contains_matchup_and_roles(service):
    ctx = service.build_context(scout())
    prompt = service.format_prompt(ctx)
    assert "TÚ: Lux en jungle" in prompt
    assert "Zed (middle" in prompt
    assert "48.5% de victorias" in prompt
    assert "Rival directo" not in prompt  # nadie va de jungla en el equipo rival de este ejemplo
    cs_prompt = service.format_prompt(service.build_context(scout("champ_select")))
    assert "posiciones aún no confirmadas" in cs_prompt


def test_refusal_returns_error_and_is_not_cached(service):
    service.fake.response = fake_response(stop_reason="refusal")
    assert service.get_plan(scout())["status"] == "error"
    service.fake.response = fake_response()
    # El error no se cachea como plan: al reintentar (force) se genera de nuevo
    assert service.get_plan(scout(), force=True)["status"] == "ok"


def test_api_errors_map_to_messages(service):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(401, request=request)
    service.fake.error = anthropic.AuthenticationError("bad key", response=response, body=None)
    result = service.get_plan(scout())
    assert result["status"] == "error" and "no es válida" in result["message"]


# ------------------------------------------------------------------ Gemini

def settings(monkeypatch, **values):
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: values.get(key, default))


def test_provider_selection(monkeypatch):
    no_env_keys(monkeypatch)
    settings(monkeypatch, gemini_api_key="AQ.gemini-test-key")
    assert GamePlanService().provider() == "gemini"
    settings(monkeypatch, gemini_api_key="g", anthropic_api_key="sk-ant-x")
    assert GamePlanService().provider() == "claude"
    settings(monkeypatch, gemini_api_key="g", anthropic_api_key="sk-ant-x", ai_provider="gemini")
    assert GamePlanService().provider() == "gemini"
    # Si el proveedor elegido no tiene key, se usa el otro
    settings(monkeypatch, anthropic_api_key="sk-ant-x", ai_provider="gemini")
    assert GamePlanService().provider() == "claude"


class FakeGeminiModels:
    def __init__(self, text=None, error=None):
        self.text, self.error, self.calls = text, error, []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text)


@pytest.fixture
def gemini_service(monkeypatch):
    no_env_keys(monkeypatch)
    settings(monkeypatch, gemini_api_key="AQ.gemini-test-key")
    # La vuelta extra ante saturación no espera en los tests
    monkeypatch.setattr(game_plan, "GEMINI_RETRY_WAIT_SECONDS", 0)
    svc = GamePlanService()
    models = FakeGeminiModels(text=fake_response().content[1].text)
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(models=models))
    svc.fake = models
    return svc


def test_gemini_plan_ok(gemini_service):
    result = gemini_service.get_plan(scout())
    assert result["status"] == "ok" and result["provider"] == "Gemini"
    call = gemini_service.fake.calls[0]
    assert call["model"] == game_plan.DEFAULT_GEMINI_MODEL
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_json_schema == game_plan.PLAN_SCHEMA
    assert "TÚ: Lux" in call["contents"]


def test_gemini_empty_response(gemini_service):
    gemini_service.fake.text = None
    assert gemini_service.get_plan(scout())["status"] == "error"


def test_gemini_invalid_key(gemini_service):
    from google.genai import errors
    gemini_service.fake.error = errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid.",
                                                                   "status": "INVALID_ARGUMENT"}})
    result = gemini_service.get_plan(scout())
    assert result["status"] == "error" and "no es válida" in result["message"]


def test_gemini_rate_limit(gemini_service):
    from google.genai import errors
    gemini_service.fake.error = errors.ClientError(429, {"error": {"code": 429, "message": "Quota exceeded",
                                                                   "status": "RESOURCE_EXHAUSTED"}})
    assert "Límite" in gemini_service.get_plan(scout())["message"]


# ------------------------------------------------------------ estado de la key

def test_status_without_key(monkeypatch):
    no_env_keys(monkeypatch)
    settings(monkeypatch)
    status = GamePlanService().status(validate=True)
    assert {k: status[k] for k in ("configured", "provider", "model", "valid")} == \
        {"configured": False, "provider": None, "model": None, "valid": False}
    assert status["keys"] == {"claude": False, "gemini": False}
    # Se listan los modelos igualmente, pero ninguno se puede elegir sin key
    assert [m["id"] for m in status["models"]] == [m["id"] for m in game_plan.AI_MODELS]
    assert not any(m["available"] or m["selected"] for m in status["models"])


def test_status_validates_gemini_key(monkeypatch):
    from google.genai import errors
    no_env_keys(monkeypatch)
    settings(monkeypatch, gemini_api_key="AQ.gemini-test-key")
    svc = GamePlanService()
    models = SimpleNamespace(get=lambda model: SimpleNamespace(name=model))
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(models=models))
    ok = svc.status(validate=True)
    assert ok["valid"] is True and ok["provider"] == "Gemini" and ok["model"] == game_plan.DEFAULT_GEMINI_MODEL

    def rejected(model):
        raise errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid.", "status": "INVALID_ARGUMENT"}})
    models.get = rejected
    assert svc.status(validate=True)["valid"] is False

    def missing_model(model):
        raise errors.ClientError(404, {"error": {"code": 404, "message": "not found", "status": "NOT_FOUND"}})
    models.get = missing_model
    result = svc.status(validate=True)
    assert result["valid"] is True and "gemini_model" in result["message"]


def test_status_without_network(monkeypatch):
    no_env_keys(monkeypatch)
    settings(monkeypatch, gemini_api_key="AQ.gemini-test-key")
    svc = GamePlanService()

    def offline(model):
        raise ConnectionError("sin red")
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(models=SimpleNamespace(get=offline)))
    assert svc.status(validate=True)["valid"] is None


def test_gemini_overloaded_falls_back_to_lighter_model(gemini_service):
    from google.genai import errors
    calls = []
    original = gemini_service.fake.text

    def generate(**kwargs):
        calls.append(kwargs["model"])
        if kwargs["model"] == game_plan.DEFAULT_GEMINI_MODEL:
            raise errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})
        return SimpleNamespace(text=original)

    gemini_service.fake.generate_content = generate
    result = gemini_service.get_plan(scout())
    assert result["status"] == "ok" and result["model"] == game_plan.GEMINI_FALLBACK_MODEL
    assert calls == [game_plan.DEFAULT_GEMINI_MODEL, game_plan.GEMINI_FALLBACK_MODEL]


def test_gemini_all_models_overloaded(gemini_service):
    from google.genai import errors

    def generate(**kwargs):
        raise errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})

    gemini_service.fake.generate_content = generate
    result = gemini_service.get_plan(scout())
    assert result["status"] == "error" and "saturado" in result["message"]


def test_error_is_remembered_until_user_retries(gemini_service):
    from google.genai import errors
    calls = []
    good_text = gemini_service.fake.text

    def overloaded(**kwargs):
        calls.append(kwargs["model"])
        raise errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})

    gemini_service.fake.generate_content = overloaded
    assert gemini_service.get_plan(scout())["status"] == "error"
    n = len(calls)
    # Los refrescos automáticos devuelven el error guardado sin volver a llamar a la API
    again = gemini_service.get_plan(scout())
    assert again["status"] == "error" and again["cached"] is True and len(calls) == n

    # «Reintentar» (force) siempre vuelve a pedir
    gemini_service.fake.generate_content = lambda **kwargs: SimpleNamespace(text=good_text)
    retried = gemini_service.get_plan(scout(), force=True)
    assert retried["status"] == "ok" and retried["generated_at"]
    assert gemini_service.get_plan(scout())["status"] == "ok"


def test_new_view_parts_are_cleaned_and_optional():
    from game_plan import GamePlanService as S
    assert S.clean_summary({"do": "a", "avoid": "", "goal": "c"}) == {"do": "a", "avoid": "", "goal": "c"}
    assert S.clean_summary("x") is None and S.clean_summary({"do": ""}) is None
    timeline = S.clean_timeline([{"phase": "14-25", "edge": "enemy", "text": "agrupa"},
                                 {"phase": "0-3", "edge": "??", "text": "nivel 2"},
                                 {"phase": "99", "edge": "ally", "text": "x"},
                                 {"phase": "0-3", "edge": "ally", "text": "repetida"}])
    assert timeline == [{"phase": "0-3", "edge": "even", "text": "nivel 2"},
                        {"phase": "14-25", "edge": "enemy", "text": "agrupa"}]
    assert S.clean_timeline(None) is None
    assert S.clean_power({"ally": {"early": 9, "mid": 3, "late": 0}, "enemy": {"early": 2, "mid": 3, "late": 5}}) == \
        {"ally": {"early": 5, "mid": 3, "late": 1}, "enemy": {"early": 2, "mid": 3, "late": 5}}
    assert S.clean_power({"ally": {"early": 1}}) is None


def test_plan_includes_new_view_when_ai_returns_it(service):
    data = json.loads(service.fake.response.content[-1].text)
    data.update(summary={"do": "pokea", "avoid": "río sin visión", "goal": "proteger a Kai'Sa"},
                timeline=[{"phase": p, "edge": "ally", "text": "t"} for p in ("0-3", "3-14", "14-25", "25+")],
                power={"ally": {"early": 2, "mid": 3, "late": 5}, "enemy": {"early": 4, "mid": 3, "late": 2}})
    service.fake.response.content[-1].text = json.dumps(data)
    result = service.get_plan(scout())
    assert result["summary"]["goal"] == "proteger a Kai'Sa" and len(result["timeline"]) == 4
    assert result["power"]["ally"]["late"] == 5


def test_schema_has_no_numeric_constraints():
    # Claude no admite minimum/maximum en los esquemas: el rango 1-5 se ajusta al limpiar la respuesta
    assert "minimum" not in json.dumps(game_plan.PLAN_SCHEMA)


# ------------------------------------------- jugadores, habilidades y orden de la respuesta

ZED_KIT = {"passive": {"name": "Contempt for the Weak", "text": "Bonus damage to low health enemies."},
           "spells": [{"key": "Q", "name": "Razor Shuriken", "text": "Throws a shuriken.", "cooldown": "6"},
                      {"key": "W", "name": "Living Shadow", "text": "Dashes a shadow.", "cooldown": "20/19/18/17/16"},
                      {"key": "E", "name": "Shadow Slash", "text": "Slashes around.", "cooldown": "5/4.5/4/3.5/3"},
                      {"key": "R", "name": "Death Mark", "text": "Marks a champion; the mark pops for damage.",
                       "cooldown": "120/100/80"}]}


def claude_text(data, model="claude-opus-5-5"):
    return SimpleNamespace(stop_reason="end_turn", model=model,
                           content=[SimpleNamespace(type="text", text=json.dumps(data))])


def test_prompt_includes_spells_recent_champions_and_kits(service, fake_ddragon, monkeypatch):
    monkeypatch.setattr(fake_ddragon, "_fetch_kit", lambda folder: ZED_KIT if folder == "Zed" else None)
    s = scout()
    s["allies"][0].update(spells=["Flash", "Smite"], top_champions=["Lux (5P, 60.0% WR)"])
    s["enemies"][0].update(spells=["Flash", "Ignite"], top_champions=["Ahri (6P, 50.0% WR)", "Syndra (1P, 0.0% WR)"],
                           streak_type="W", streak_count=4)
    assert service.get_plan(s)["status"] == "ok"
    prompt = service.fake.calls[0]["messages"][0]["content"]
    assert "TÚ: Lux en jungle" in prompt and "hechizos Flash + Smite" in prompt
    zed = next(line for line in prompt.splitlines() if line.startswith("- Zed (middle"))
    assert "hechizos Flash + Ignite" in zed
    assert "últimas partidas: Ahri 6 partidas (50% WR), Syndra 1 partida (0% WR)" in zed
    assert "Zed no está entre los que más jugó últimamente" in zed and "racha de 4 victorias" in zed
    assert "Lux no está" not in prompt   # juega su campeón habitual
    # Habilidades del parche actual: solo las de los campeones que se pudieron cargar
    assert "- Zed: pasiva Contempt for the Weak: Bonus damage to low health enemies." in prompt
    assert "R Death Mark (CD 120/100/80 s): Marks a champion" in prompt
    assert "- Jinx:" not in prompt


def test_off_champion_and_streaks(fake_ddragon):
    from game_plan import _off_champion, _recent_champions, _streak_text
    wukong = {"champion_name": "Wukong", "top_champions": ["MonkeyKing (5P, 60.0% WR)"]}
    assert _off_champion(wukong, _recent_champions(wukong), fake_ddragon) is False   # mismo campeón, otro nombre
    other = {"champion_name": "Wukong", "top_champions": ["Lux (5P, 60.0% WR)"]}
    assert _off_champion(other, _recent_champions(other), fake_ddragon) is True
    assert _off_champion({"champion_name": "Wukong"}, [], fake_ddragon) is False     # sin historial no se sabe
    # Solo rachas de victorias: la app no etiqueta a nadie en negativo
    assert _streak_text({"streak_type": "W", "streak_count": 3}) == "racha de 3 victorias"
    assert _streak_text({"streak_type": "L", "streak_count": 6}) == ""
    assert _streak_text({"streak_type": "W", "streak_count": 2}) == ""


def test_draft_prompt_lists_ultimates_with_low_effort(service, fake_ddragon, monkeypatch):
    monkeypatch.setattr(fake_ddragon, "_fetch_kit", lambda folder: ZED_KIT if folder == "Zed" else None)
    verdict = {"label": "Parejo", "score": 0.5, "my_lane": "middle", "draft_key": "k",
               "lanes": [{"lane": "middle", "lane_name": "Mid", "is_me": True, "ally": "Lux", "enemy": "Zed",
                          "winrate": 48.0, "games": 900, "label": "Parejo"}],
               "allies_comp": {"summary": "AP"}, "enemies_comp": {"summary": "AD"}, "alerts": []}
    service.fake.response = claude_text({"lanes": [{"lane": "mid", "note": "Juega a distancia."}],
                                         "synergies": "s", "power_curve": "p", "danger": "d",
                                         "win_condition": "w", "headline": "h", "runes": {}})
    result = service.analyze_draft(verdict)
    assert result["status"] == "ok" and result["lanes"] == {"Mid": "Juega a distancia."}
    call = service.fake.calls[0]
    assert "- Zed: R Death Mark (CD 120/100/80 s)" in call["messages"][0]["content"]
    assert "Razor Shuriken" not in call["messages"][0]["content"]   # del draft solo las definitivas
    assert call["output_config"]["effort"] == "low"


def test_effort_per_task_and_no_fallback_for_haiku(monkeypatch):
    values = {"anthropic_api_key": "sk-ant-test", "claude_model": "claude-haiku-5-5"}
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: values.get(key, default))
    svc = GamePlanService()
    fake = FakeMessages(fake_response())
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(beta=SimpleNamespace(messages=fake)))
    assert svc.get_plan(scout())["status"] == "ok"
    call = fake.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["output_config"]["effort"] == "medium"          # la estrategia razona más
    assert "fallbacks" not in call and "betas" not in call       # Haiku no tiene modelo de respaldo
    assert "thinking" not in call                                # la estrategia razona (adaptativo)

    fake.response = claude_text({"summary": "s", "meta": [], "pool": [], "best": {"champion": "Zed", "reason": "r"}},
                                model="claude-haiku-5-5")
    picks = svc.suggest_picks({"meta": [{"champion": "Zed", "winrate": 51.0}], "my_role": "middle"})
    assert picks["best"]["champion"] == "Zed" and fake.calls[1]["output_config"]["effort"] == "low"
    assert fake.calls[1]["thinking"] == {"type": "disabled"}     # los picks, sin razonamiento: llegan antes

    # «claude_effort» en config.json fija el mismo nivel para todas las consultas
    values["claude_effort"] = "high"
    fake.response = fake_response()
    svc.get_plan(scout(), force=True)
    assert fake.calls[2]["output_config"]["effort"] == "high"


PICKS_ADVICE = {"meta": [{"champion": "Zed", "winrate": 51.0}], "my_role": "middle"}
PICKS_ANSWER = {"summary": "s", "meta": [], "pool": [], "best": {"champion": "Zed", "reason": "r"}}


def haiku_service(monkeypatch, fake, **settings_values):
    values = {"anthropic_api_key": "sk-ant-test", "claude_model": "claude-haiku-5-5", **settings_values}
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: values.get(key, default))
    svc = GamePlanService()
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(beta=SimpleNamespace(messages=fake)))
    return svc


@pytest.mark.parametrize("task,model,effort,expected", [
    ("picks", "claude-haiku-5-5", "low", {"type": "disabled"}),
    ("picks", "claude-haiku-5-5", "high", {"type": "disabled"}),
    ("picks", "claude-haiku-5-5", "max", None),                     # solo se apaga con esfuerzo «high» o menor
    ("picks", "claude-sonnet-5-5", "low", {"type": "between_tools"}),  # Sonnet 5.5 rechaza «disabled»
    ("picks", "claude-opus-5-5", "low", None),                      # Opus 5.5 no permite apagarlo
    ("picks", "claude-modelo-propio", "low", None),
    ("draft", "claude-haiku-5-5", "low", None),
    ("plan", "claude-haiku-5-5", "medium", None),
])
def test_thinking_off_only_for_picks_and_models_that_allow_it(task, model, effort, expected):
    assert GamePlanService.claude_thinking(task, model, effort) == expected


def test_picks_retry_with_thinking_if_the_model_rejects_turning_it_off(monkeypatch):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    rejected = anthropic.BadRequestError("thinking.type: disabled is not supported for this model",
                                         response=httpx2.Response(400, request=request), body=None)

    class RejectsThinkingOff(FakeMessages):
        def create(self, **kwargs):
            self.calls.append(kwargs)
            if "thinking" in kwargs:
                raise rejected
            return self.response

    fake = RejectsThinkingOff(claude_text(PICKS_ANSWER, model="claude-haiku-5-5"))
    picks = haiku_service(monkeypatch, fake).suggest_picks(PICKS_ADVICE)
    assert picks["status"] == "ok" and picks["best"]["champion"] == "Zed"
    assert [("thinking" in c) for c in fake.calls] == [True, False]


def test_slow_picks_get_a_second_attempt_in_parallel(monkeypatch):
    monkeypatch.setitem(game_plan.TASK_HEDGE_SECONDS, "picks", 0.05)
    release = threading.Event()

    class FirstAttemptStalls(FakeMessages):
        def create(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                release.wait(5)            # la primera se queda colgada en el servidor
            return self.response

    fake = FirstAttemptStalls(claude_text(PICKS_ANSWER, model="claude-haiku-5-5"))
    started = time.time()
    picks = haiku_service(monkeypatch, fake).suggest_picks(PICKS_ADVICE)
    release.set()
    assert picks["status"] == "ok" and picks["best"]["champion"] == "Zed"
    assert len(fake.calls) == 2 and time.time() - started < 2
    assert fake.calls[0] == fake.calls[1]                     # el segundo intento es la misma consulta


def test_hedge_returns_fast_errors_and_waits_for_the_other_attempt():
    hedged = GamePlanService._hedged

    # Un error rápido (key inválida...) no lanza un segundo intento
    calls = []

    def fails_fast():
        calls.append(1)
        raise ValueError("bad key")

    with pytest.raises(ValueError):
        hedged(fails_fast, 1.0, "picks")
    assert len(calls) == 1

    # Si el primero en terminar falla, vale el otro intento
    order = []

    def first_fails_then_second_answers():
        order.append(len(order))
        if order[-1] == 0:
            time.sleep(0.15)
            raise ConnectionError("cortada")
        time.sleep(0.25)
        return "ok"

    assert hedged(first_fails_then_second_answers, 0.05, "picks") == "ok" and len(order) == 2

    # Si fallan los dos, se devuelve el error
    def always_fails():
        time.sleep(0.1)
        raise ConnectionError("sin conexión")

    with pytest.raises(ConnectionError):
        hedged(always_fails, 0.05, "picks")

    # Sin plazo (la estrategia y el veredicto): una sola llamada, en el mismo hilo
    assert hedged(lambda: threading.current_thread().name, None, "plan") == threading.current_thread().name


def test_gemini_thinking_level_per_task(gemini_service):
    gemini_service.get_plan(scout())
    config = gemini_service.fake.calls[0]["config"]
    assert config.thinking_config.thinking_level.value == "MEDIUM"
    assert config.max_output_tokens == game_plan.GEMINI_MAX_OUTPUT_TOKENS
    level = GamePlanService.gemini_thinking
    assert level("gemini-3.5-flash-lite", "minimal") == "minimal"
    assert level("gemini-3.8-flash", "minimal") == "low"        # 3.8 Flash no admite «minimal»
    assert level("gemini-3.8-flash", "max") == "high"
    assert level("gemini-3.8-flash", "rarísimo") == "low"


def test_gemini_retries_without_thinking_if_the_model_rejects_it(gemini_service):
    from google.genai import errors
    good, configs = gemini_service.fake.text, []

    def generate(**kwargs):
        configs.append(kwargs["config"])
        if kwargs["config"].thinking_config is not None:
            raise errors.ClientError(400, {"error": {"code": 400, "message": "Thinking level is not supported.",
                                                     "status": "INVALID_ARGUMENT"}})
        return SimpleNamespace(text=good)

    gemini_service.fake.generate_content = generate
    assert gemini_service.get_plan(scout())["status"] == "ok"
    assert len(configs) == 2 and configs[1].thinking_config is None


def test_gemini_overloaded_gets_one_more_round_if_there_is_time(gemini_service, monkeypatch):
    from google.genai import errors
    good, calls = gemini_service.fake.text, []

    def generate(**kwargs):
        calls.append(kwargs["model"])
        if len(calls) <= 2:
            raise errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})
        return SimpleNamespace(text=good)

    gemini_service.fake.generate_content = generate
    assert gemini_service.get_plan(scout())["status"] == "ok"
    assert calls == [game_plan.DEFAULT_GEMINI_MODEL, game_plan.GEMINI_FALLBACK_MODEL, game_plan.DEFAULT_GEMINI_MODEL]

    # Sin margen para otra vuelta, el error llega enseguida
    calls.clear()
    monkeypatch.setattr(game_plan, "TASK_RETRY_SECONDS", {"picks": 0, "draft": 0, "plan": 0})
    result = gemini_service.get_plan(scout(), force=True)
    assert result["status"] == "error" and "saturado" in result["message"] and len(calls) == 2


def test_select_model_switches_provider_and_model(monkeypatch):
    no_env_keys(monkeypatch)
    store = {"gemini_api_key": "AQ.gemini-test-key", "anthropic_api_key": "sk-ant-x"}
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: store.get(key, default))
    monkeypatch.setattr(game_plan, "set_setting", lambda key, value: store.__setitem__(key, value))
    svc = GamePlanService()
    api = SimpleNamespace(models=SimpleNamespace(retrieve=lambda model: None, get=lambda model: None))
    monkeypatch.setattr(svc, "_get_client", lambda provider: api)

    result = svc.select_model("gemini-3.8-flash")
    assert result["ok"] and result["provider"] == "Gemini" and result["valid"] is True
    assert store["ai_provider"] == "gemini" and store["gemini_model"] == "gemini-3.8-flash"
    assert [m["id"] for m in result["models"] if m["selected"]] == ["gemini-3.8-flash"]
    assert svc.gemini_models() == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]   # el otro gratuito, de respaldo

    result = svc.select_model("claude-haiku-5-5")
    assert result["ok"] and result["model_name"] == "Claude Haiku 5.5" and store["ai_provider"] == "claude"
    assert svc.select_model("gpt-9")["ok"] is False
    del store["gemini_api_key"]
    refused = svc.select_model("gemini-3.5-flash-lite")
    assert refused["ok"] is False and "Gemini" in refused["message"] and store["ai_provider"] == "claude"


def test_custom_model_from_config_is_listed(monkeypatch):
    no_env_keys(monkeypatch)
    settings(monkeypatch, anthropic_api_key="sk-ant-x", claude_model="claude-opus-5")
    custom = next(m for m in GamePlanService().model_choices() if m["id"] == "claude-opus-5")
    assert custom["selected"] and custom["available"] and custom["provider"] == "claude"


def test_schemas_put_the_conclusion_last():
    assert list(game_plan.PLAN_SCHEMA["properties"]) == ["plan", "timeline", "power", "items", "summary", "headline"]
    assert list(game_plan.PICKS_SCHEMA["properties"]) == ["summary", "meta", "pool", "best"]
    assert list(game_plan.DRAFT_SCHEMA["properties"]) == ["lanes", "synergies", "power_curve", "danger",
                                                          "win_condition", "headline", "runes"]
    for schema in (game_plan.PLAN_SCHEMA, game_plan.PICKS_SCHEMA, game_plan.DRAFT_SCHEMA):
        assert schema["required"] == list(schema["properties"])


def test_each_answer_is_saved_in_the_ai_history(service, tmp_path):
    from ai_history import AIHistory
    history = AIHistory(str(tmp_path / "ai_history.json"))
    service._history = history
    service.get_plan(scout())
    service.get_plan(scout())   # sale de la caché: no se guarda otra vez
    entries = AIHistory(str(tmp_path / "ai_history.json"))._load()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["kind"] == "plan" and entry["champion"] == "Lux" and entry["model"] == "claude-opus-5-5"
    assert entry["effort"] == "medium" and entry["prompt_version"] == game_plan.PROMPT_VERSION
    assert entry["result"] is None and entry["headline"] == "Juega alrededor de Jinx."
    assert "thinking" not in entry               # la estrategia se pide con el razonamiento del modelo


def test_picks_without_thinking_are_marked_in_the_ai_history(monkeypatch, tmp_path):
    from ai_history import AIHistory
    svc = haiku_service(monkeypatch, FakeMessages(claude_text(PICKS_ANSWER, model="claude-haiku-5-5")))
    svc._history = AIHistory(str(tmp_path / "ai_history.json"))
    assert svc.suggest_picks(PICKS_ADVICE)["status"] == "ok"
    entry = AIHistory(str(tmp_path / "ai_history.json"))._load()[0]
    assert entry["kind"] == "picks" and entry["effort"] == "low" and entry["thinking"] == "off"


# ------------------------------------------------------------ guardar una key

def key_store(monkeypatch, checks):
    """config.json en memoria y respuestas fijas de los proveedores ({proveedor: True/False/None})."""
    no_env_keys(monkeypatch)
    store = {"gemini_api_key": "AIza-la-de-antes-que-funciona"}
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: store.get(key, default))
    monkeypatch.setattr(game_plan, "set_setting", lambda key, value: store.__setitem__(key, value))
    asked = []

    def check(provider, key):
        asked.append(provider)
        return checks.get(provider)
    monkeypatch.setattr(GamePlanService, "check_key", staticmethod(check))
    return store, asked


def test_claude_key_is_cleaned_and_saved(monkeypatch):
    store, asked = key_store(monkeypatch, {"claude": True})
    pasted = '\ufeff "ANTHROPIC_API_KEY=sk-ant-api03-' + "x" * 40 + '"\u200b '
    assert GamePlanService().save_key(pasted) == {"ok": True, "provider": "claude", "checked": True}
    assert store["anthropic_api_key"] == "sk-ant-api03-" + "x" * 40 and store["ai_provider"] == "claude"
    assert asked == ["claude"] and store["gemini_api_key"] == "AIza-la-de-antes-que-funciona"


def test_rejected_key_never_replaces_the_previous_one(monkeypatch):
    store, asked = key_store(monkeypatch, {"claude": False, "gemini": False})
    result = GamePlanService().save_key("apikey_01" + "y" * 30)   # formato desconocido: se prueban los dos
    assert result["ok"] is False and "sk-ant-" in result["message"] and asked == ["claude", "gemini"]
    assert store == {"gemini_api_key": "AIza-la-de-antes-que-funciona"}


def test_unknown_format_goes_where_it_is_accepted(monkeypatch):
    store, asked = key_store(monkeypatch, {"claude": False, "gemini": True})
    assert GamePlanService().save_key("nuevo-formato-" + "z" * 30)["provider"] == "gemini"
    assert store["ai_provider"] == "gemini"


def test_known_format_is_saved_without_network(monkeypatch):
    store, _ = key_store(monkeypatch, {"claude": None})
    result = GamePlanService().save_key("sk-ant-api03-" + "x" * 40)
    assert result == {"ok": True, "provider": "claude", "checked": False}
    store2, _ = key_store(monkeypatch, {"claude": None, "gemini": None})
    assert GamePlanService().save_key("formato-raro-" + "x" * 30)["ok"] is False


def test_claude_request_enables_ephemeral_prompt_caching(service):
    assert service.get_plan(scout())["status"] == "ok"
    system_blocks = service.fake.calls[0]["system"]
    assert isinstance(system_blocks, list) and len(system_blocks) == 1
    assert system_blocks[0]["type"] == "text"
    assert system_blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert "League of Legends" in system_blocks[0]["text"]


def test_switching_model_invalidates_plan_cache(monkeypatch):
    no_env_keys(monkeypatch)
    store = {"anthropic_api_key": "sk-ant-test", "claude_model": "claude-haiku-5-5"}
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: store.get(key, default))
    svc = GamePlanService()
    fake = FakeMessages(fake_response())
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(beta=SimpleNamespace(messages=fake)))

    first = svc.get_plan(scout())
    assert first["status"] == "ok" and first["cached"] is False
    # Mismo modelo -> usa caché
    assert svc.get_plan(scout())["cached"] is True
    assert len(fake.calls) == 1

    # Cambiar de modelo -> no debe devolver el plan cacheado del modelo anterior
    store["claude_model"] = "claude-opus-5-5"
    second = svc.get_plan(scout())
    assert second["status"] == "ok" and second["cached"] is False
    assert len(fake.calls) == 2
    assert [c["model"] for c in fake.calls] == ["claude-haiku-5-5", "claude-opus-5-5"]


def test_aram_mode_adds_context_to_prompt_and_differentiates_cache_key(service):
    s_sr = scout()
    s_aram = {**scout(), "game_mode": "ARAM"}
    ctx_sr = service.build_context(s_sr)
    ctx_aram = service.build_context(s_aram)
    assert service.cache_key(ctx_aram) != service.cache_key(ctx_sr)
    prompt_aram = service.format_prompt(ctx_aram)
    assert "ARAM" in prompt_aram and "sin jungla" in prompt_aram
    assert "ARAM" not in service.format_prompt(ctx_sr)
