import json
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
    settings(monkeypatch, anthropic_api_key="sk-ant-test", claude_model="claude-opus-5-5")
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


def test_haiku_only_when_no_model_is_selected(monkeypatch):
    settings(monkeypatch, anthropic_api_key="sk-ant-test")
    assert GamePlanService.model_for("claude") == "claude-haiku-5-5"
    settings(monkeypatch, claude_model="claude-sonnet-5-5")
    assert GamePlanService.model_for("claude") == "claude-sonnet-5-5"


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
    assert call["output_config"]["effort"] == "low"
    assert "fallbacks" not in call and "betas" not in call       # Haiku no tiene modelo de respaldo
    assert call["thinking"] == {"type": "disabled"}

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
    assert "thinking" not in fake.calls[2]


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
    ("draft", "claude-haiku-5-5", "low", {"type": "disabled"}),
    ("plan", "claude-haiku-5-5", "low", {"type": "disabled"}),
    ("plan", "claude-haiku-5-5", "medium", None),
])
def test_thinking_off_depends_on_task_effort_and_model(task, model, effort, expected):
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


def test_picks_send_one_request_on_calling_thread(monkeypatch):
    import threading
    caller = threading.current_thread()

    class SingleRequest(FakeMessages):
        def create(self, **kwargs):
            assert threading.current_thread() is caller
            return super().create(**kwargs)

    fake = SingleRequest(claude_text(PICKS_ANSWER, model="claude-haiku-5-5"))
    assert haiku_service(monkeypatch, fake).suggest_picks(PICKS_ADVICE)["status"] == "ok"
    assert len(fake.calls) == 1
    assert fake.calls[0]["system"][0]["cache_control"] == {"type": "ephemeral"}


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
    assert list(game_plan.PLAN_SCHEMA["properties"]) == ["timeline", "power", "items", "priority", "summary"]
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
    assert entry["effort"] == "low" and entry["prompt_version"] == game_plan.PROMPT_VERSION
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


def test_plan_avoids_short_lived_cache_writes(service):
    assert service.get_plan(scout())["status"] == "ok"
    system_blocks = service.fake.calls[0]["system"]
    assert isinstance(system_blocks, list) and len(system_blocks) == 1
    assert system_blocks[0]["type"] == "text"
    assert "cache_control" not in system_blocks[0]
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
    assert "ARAM" in prompt_aram and "world atlas" in prompt_aram.lower()
    assert "TÚ: Lux en ARAM" in prompt_aram
    assert "ARAM" not in service.format_prompt(ctx_sr)


def test_aram_strips_support_role_and_blocks_world_atlas_and_quest_items(fake_ddragon):
    # Añadimos World Atlas (400g) y Zaz'Zak's Realmspike (mejora de misión de support) al Data Dragon de prueba
    fake_ddragon._data["items"][3865] = {
        "name": "World Atlas", "gold": 400, "purchasable": True, "sr": True,
        "starter": True, "complete": False, "boots": False, "tags": ["GoldPer"],
        "recipe": [], "quest": False, "antiheal": False,
    }
    fake_ddragon._data["items"][3871] = {
        "name": "Zaz'Zak's Realmspike", "gold": 400, "purchasable": True, "sr": True,
        "starter": False, "complete": True, "boots": False, "tags": ["SpellDamage", "GoldPer"],
        "recipe": [], "quest": True, "antiheal": False,
    }
    # Incluso si scout trajera un rol "support" filtrado, build_context en ARAM lo limpia
    s_aram = {**scout(my_champ="Lux", my_role="support"), "game_mode": "ARAM"}
    ctx = GamePlanService.build_context(s_aram)
    assert ctx["me"]["role"] == ""
    assert all(p["role"] == "" for p in ctx["allies"] + ctx["enemies"])

    # En ARAM, los ítems de misión de support quedan bloqueados aunque estuvieran en el pool de Lolalytics
    assert GamePlanService.item_fits(3871, ctx["me"], pool={3871}, game_mode="ARAM") is False
    assert GamePlanService.item_fits(3865, ctx["me"], pool={3865}, game_mode="ARAM") is False
    # En la Grieta como support sí siguen permitidos
    assert GamePlanService.item_fits(3871, {"champion": "Lux", "role": "support", "damage": "ap"}, game_mode="CLASSIC") is True

    # _resolve_starting en ARAM rechaza World Atlas y acepta inicio con presupuesto de 1400g
    assert GamePlanService._resolve_starting(["World Atlas"], game_mode="ARAM") is None
    raw_items = {
        "starting": ["World Atlas"],
        "build_order": [{"name": "Zaz'Zak's Realmspike", "reason": "soporte"},
                        {"name": "Zhonya's Hourglass", "reason": "contra Zed"}],
        "situational": [],
        "skills": {"order": "Q > E > W", "reason": "poke"},
    }
    resolved = GamePlanService.resolve_items(raw_items, base=None, enemies=ctx["enemies"], me=ctx["me"], game_mode="ARAM")
    assert all(i["id"] != 3871 for i in resolved["core"])
    assert resolved["starting"] is None


def test_aram_starts_from_the_lolalytics_aram_build_and_mentions_mayhem():
    sr_roles = []
    aram_build = {"aram": True, "most_popular": {
        "items": {"starting": [{"name": "Lost Chapter"}], "core": [{"name": "Luden's Echo"}], "situational": []},
        "skills": {}}}
    svc = GamePlanService(build_provider=lambda champ, role: sr_roles.append(role) or {},
                          aram_build_provider=lambda champ: aram_build)
    ctx = GamePlanService.build_context({**scout(my_champ="Lux"), "game_mode": "ARAM", "game_variant": "MAYHEM"})
    base = svc._base_build(ctx)
    assert base["aram"] is True and base["starting"] == ["Lost Chapter"] and base["core"] == ["Luden's Echo"]
    assert sr_roles == []          # la de la Grieta (para Lux, la de support con World Atlas) ni se pide
    prompt = GamePlanService.format_prompt({**ctx, "base_build": base})
    assert "Build base de Lolalytics en ARAM para Lux" in prompt and "ARAM: Mayhem" in prompt

    # Sin build de ARAM en Lolalytics se usa la de la Grieta (con los filtros de ARAM)
    failing = GamePlanService(build_provider=lambda champ, role: sr_roles.append(role) or {},
                              aram_build_provider=lambda champ: 1 / 0)
    assert failing._base_build(ctx)["aram"] is False and sr_roles == [None]

    # En la Grieta, ni la build de ARAM ni el aviso de Mayhem
    sr_ctx = GamePlanService.build_context({**scout(my_champ="Lux"), "game_variant": "MAYHEM"})
    assert sr_ctx["game_variant"] == "" and svc._base_build(sr_ctx)["aram"] is False and sr_roles[-1] == "jungle"
    assert "Mayhem" not in GamePlanService.format_prompt(sr_ctx)


def test_prompt_says_when_the_matchup_rival_was_deduced():
    s = scout("champ_select")
    s["direct_matchup"] = {**s["direct_matchup"], "rival_inferred": True}
    prompt = GamePlanService.format_prompt(GamePlanService.build_context(s))
    assert "Matchup según Lolalytics contra Zed (rival de línea deducido por su campeón, sin confirmar): 48.5%" in prompt
    assert "deducido por su campeón" not in GamePlanService.format_prompt(GamePlanService.build_context(scout()))
    # En partida ya lo dice la línea del rival directo: no se repite
    s_game = scout(my_role="middle")
    s_game["direct_matchup"] = {**s_game["direct_matchup"], "rival_inferred": True}
    s_game["enemies"][0]["position_inferred"] = True
    prompt_game = GamePlanService.format_prompt(GamePlanService.build_context(s_game))
    assert "Rival directo de línea: Zed (posición deducida, sin confirmar)." in prompt_game
    assert "deducido por su campeón" not in prompt_game


def test_compact_plan_creates_classic_view_locally(service):
    data = {"timeline": [{"phase": p, "text": "Consejo " + p, "edge": "even"}
                         for p in game_plan.TIMELINE_PHASES],
            "summary": {"do": "Acción", "avoid": "Peligro", "goal": "Objetivo"},
            "items": {}, "power": {}}
    service.fake.response.content[-1].text = json.dumps(data)
    result = service.get_plan(scout())
    assert result["headline"] == "Objetivo"
    assert [i["kind"] for i in result["plan"]] == ["route", "rival", "objectives", "teamfight", "alert"]
    assert len(service.fake.calls) == 1
    assert "plan" not in service.fake.calls[0]["output_config"]["format"]["schema"]["properties"]


def test_draft_to_loading_requires_same_game_teams_and_opponent(service):
    draft = scout("champ_select", my_role="middle", enemies=("Zed", "Ashe", "Malphite", "Vi", "Nami"))
    draft["allies"] += [player("Wukong", "jungle"), player("Ornn", "top"), player("Lulu", "support")]
    draft["game_id"] = 777
    assert service.get_plan(draft, force=True)["status"] == "ok"
    assert service.get_plan(draft)["cached"]
    game = {**draft, "status": "in_game",
            "enemies": [player(p["champion_name"], role) for p, role in
                        zip(draft["enemies"], ["middle", "bottom", "top", "jungle", "support"])]}
    assert service.get_plan(game)["cached"] and len(service.fake.calls) == 1
    assert not service.get_plan({**game, "game_id": 888})["cached"]
    swapped = [player("Zed", "top"), player("Ashe", "bottom"), player("Malphite", "middle"), *game["enemies"][3:]]
    assert not service.get_plan({**game, "enemies": swapped})["cached"]
    assert not service.get_plan({**game, "enemies": game["enemies"][:-1]})["cached"]
    assert not service.get_plan(game, force=True)["cached"]
    assert len(service.fake.calls) == 5


def test_kit_detail_follows_matchup_and_bot_partner(service):
    ctx = service.build_context(scout(my_role="support"))
    ctx["kits"] = {champ: {"spells": [{"key": "Q", "name": "Normal"}, {"key": "R", "name": "Ulti"}]}
                   for champ in ["Lux", "Zed", "Jinx", "Malphite"]}
    prompt = service.format_prompt(ctx)
    for champ in ("Lux", "Zed", "Jinx"):
        assert f"- {champ}: Q Normal" in prompt
    assert "- Malphite: R Ulti" in prompt and "- Malphite: Q" not in prompt


def test_tactical_plan_same_call_account_scoped_and_local_review(service, monkeypatch):
    data = {"summary": {"do": "Protegé a Zyra.", "avoid": "Esquivá el control.", "goal": "Jugar con Varus."},
            "timeline": [{"phase": "0-3", "edge": "ally", "text": "Empezá en mid. Usá R."}],
            "power": {"ally": {"early": 2, "mid": 4, "late": 3}, "enemy": {"early": 4, "mid": 2, "late": 3}},
            "priority": {"ally": "Zyra", "threat": "Varus"}}
    service.fake.response.content[1].text = json.dumps(data)
    monkeypatch.setattr(service, "_kits", lambda *args: {})
    s = dict(status="in_game", game_id=80, game_mode="CLASSIC", account_key="local-account-key",
             allies=[player("Janna", "support", is_me=True), player("Varus", "bottom")],
             enemies=[player("Zyra", "support"), player("Shaco", "jungle")], personal_context="4 partidas en el rol")
    plan = service.get_plan(s)
    assert plan["status"] == "ok" and plan["filtered"]
    assert plan["priorities"][0]["champion"] == "Varus" and "Varus" in plan["summary"]["do"]
    assert plan["timeline"][0]["edge"] == "enemy" and "bot con Varus" in plan["plan"][0]["text"]
    assert service.get_plan(s)["cached"] and len(service.fake.calls) == 1
    sent = str(service.fake.calls[0]["messages"])
    assert "4 partidas en el rol" in sent and "local-account-key" not in sent
    assert not service.get_plan(dict(s, account_key="other", personal_context=""))["cached"]


def test_all_roles_each_phase_keeps_team_advice_separate_from_support(service, monkeypatch):
    monkeypatch.setattr(service, "_kits", lambda *args: {})
    allies = ["Sion", "Master Yi", "Ahri", "Varus", "Janna"]
    enemies = ["Mordekaiser", "Lee Sin", "Rek'Sai", "Vel'Koz", "Milio"]
    roles = ["top", "jungle", "mid", "adc", "utility"]
    game = dict(status="in_game", game_id=73, game_mode="CLASSIC",
                allies=[player(n, r, is_me=n == "Janna") for n, r in zip(allies, roles)],
                enemies=[player(n, r) for n, r in zip(enemies, roles)])
    data = dict(summary=dict(do="Escudá a Varus.", avoid="No te aísles.", goal="Jugar agrupados."),
                timeline=[dict(phase=p, team="Ahri empieza en mid y puede ayudar a Master Yi.", text="Empezá en bot con Varus.",
                               edge="even", lanes={lane: dict(edge="enemy", text="Cede si pierde la oleada.")
                                                  for lane in game_plan.LANES}) for p in game_plan.TIMELINE_PHASES],
                power=dict(ally=dict(early=4, mid=3, late=2), enemy=dict(early=2, mid=3, late=4)))
    service.fake.response.content[1].text = json.dumps(data)
    result = service.get_plan(game)
    assert result["status"] == "ok"
    assert [step["edge"] for step in result["timeline"]] == ["ally", "ally", "even", "enemy"]
    assert all(len(step["lanes"]) == 5 and step["lanes"]["top"]["edge"] == "enemy" for step in result["timeline"])
    assert result["timeline"][0]["team"].startswith("Ahri") and "Varus" in result["timeline"][0]["text"]
    assert result["matchups"]["bottom"]["enemy"] == "Vel'Koz"
    assert service.get_plan(game)["cached"] and len(service.fake.calls) == 1
    request = service.fake.calls[0]
    assert "middle: Ahri vs Rek'Sai" in request["messages"][0]["content"]
    assert "CADA fase" in request["system"][0]["text"]
    props = request["output_config"]["format"]["schema"]["properties"]["timeline"]["items"]
    assert {"text", "team", "lanes"} <= set(props["required"])
    assert props["properties"]["lanes"]["required"] == list(game_plan.LANES)


@pytest.mark.parametrize("mode", ["ARAM", "CHERRY"])
def test_non_rift_has_team_read_but_never_requests_five_duels(service, mode):
    service.get_plan(dict(scout(), game_mode=mode))
    request = service.fake.calls[0]
    fields = request["output_config"]["format"]["schema"]["properties"]["timeline"]["items"]["properties"]
    assert "team" in fields and "lanes" not in fields
    assert "Duelos actuales" not in request["messages"][0]["content"]


def test_clean_forecast_keeps_valid_cells_and_drops_invalid_edges():
    step = GamePlanService.clean_timeline([dict(phase="3-14", text="Acción", team="Lectura",
                    lanes={"top": dict(edge="ally", text="Presión"), "support": dict(edge="unknown", text=""),
                           "jungle": None, "middle": dict(edge="no", text="Inválido"), "other": {}})])[0]
    assert step["lanes"] == {"top": {"edge": "ally", "text": "Presión"}}
