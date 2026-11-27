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
    assert GamePlanService().status(validate=True) == {"configured": False, "provider": None, "model": None,
                                                       "valid": False}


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
