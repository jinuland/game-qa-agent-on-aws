"""실행 에이전트가 쓸 수 있는 모델 목록. 실행을 요청할 때 여기 있는 이름(key)으로 모델을 고른다.

engine
- anthropic: Claude 전용 computer use 도구(qa_agent.py). Claude만 된다. 프롬프트 캐시를 쓴다.
- converse:  Bedrock Converse API와 직접 정의한 도구(qa_agent_converse.py). 그림 입력과 도구 호출이 되는 모델이면 된다.

status
- recommended:      비교에서 모두 통과했고 속도와 비용이 기본값으로 쓸 만하다.
- usable:           비교에서 돌기는 했지만 note에 적은 단점이 있어 권장에서 뺐다(비싸다, 느리다, 판정이 흔들렸다). force로만 돈다.
- not_recommended:  비교에서 조작이나 판정이 틀렸다. force로만 돈다.
- candidate:        아직 비교하지 않았다.

고르는 규칙: 평소에 고를 수 있는 것은 recommended뿐이다(selectable). 그 밖의 모델은 비교나 실험으로 돌릴 때만
force를 줘서 쓴다. 모델은 실행 요청 > 게임 설정의 목적별 모델 > 게임 설정의 기본 모델 > DEFAULT 순으로 정해진다.

price는 서울 리전에서 요금 API로 조회한 온디맨드 요금이다(100만 토큰당 USD, 2026-12-10).
bench는 2026-12-10에 SuperTuxKart TC-01~04를 같은 조건으로 돌린 결과다(README 4장 "모델 비교").
  runs 실행 수, passed 통과 수, avg_seconds 건당 평균 시간, avg_cost_usd 건당 평균 비용.
"""

MODELS = {
    "claude-sonnet-5-5": {
        "label": "Claude Sonnet 5.5", "provider": "Anthropic", "model_id": "global.anthropic.claude-sonnet-5-5",
        "engine": "anthropic", "status": "recommended",
        "price": {"input": 2.0, "output": 10.0, "cache_read": 0.1, "cache_write": 2.5},
        "bench": {"runs": 9, "passed": 9, "avg_seconds": 32.1, "avg_cost_usd": 0.0747},
        "note": "기본값. 메뉴 조작 밖의 실제 게임 화면(튜토리얼 전투)에서도 돌려 본 유일한 모델이다.",
    },
    "claude-haiku-5-5": {
        "label": "Claude Haiku 5.5", "provider": "Anthropic", "model_id": "global.anthropic.claude-haiku-5-5",
        "engine": "anthropic", "status": "recommended",
        "price": {"input": 0.1, "output": 0.5, "cache_read": 0.01, "cache_write": 0.125},
        "bench": {"runs": 9, "passed": 9, "avg_seconds": 33.9, "avg_cost_usd": 0.0048},
        "note": "가장 싸다(Sonnet의 16분의 1). 메뉴가 단순한 게임에서만 확인했다.",
    },
    "claude-sonnet-5-5-generic": {
        "label": "Claude Sonnet 5.5 (공통 도구)", "provider": "Anthropic", "model_id": "global.anthropic.claude-sonnet-5-5",
        "engine": "converse", "status": "usable", "control": True,
        "price": {"input": 2.0, "output": 10.0, "cache_read": 0.1, "cache_write": 2.5},
        "bench": {"runs": 9, "passed": 9, "avg_seconds": 41.5, "avg_cost_usd": 0.1356},
        "note": "전용 도구와 공통 도구의 차이를 보려는 대조군. 공통 도구 쪽은 프롬프트 캐시를 쓰지 않아 건당 비용이 1.8배다. 평소에는 claude-sonnet-5-5를 쓴다.",
    },
    "gpt-6.2-sol": {
        "label": "OpenAI GPT-6.2 Sol", "provider": "OpenAI", "model_id": "global.openai.gpt-6.2-sol",
        "engine": "converse", "status": "usable",
        "price": {"input": 2.0, "output": 10.0, "cache_read": 0.1, "cache_write": 2.5},
        "bench": {"runs": 9, "passed": 9, "avg_seconds": 37.5, "avg_cost_usd": 0.1017},
        "note": "모두 통과했지만 이 시나리오에서는 GPT-6.1 Terra보다 나은 점 없이 비용이 2.5배였다.",
    },
    "gpt-6.1-terra": {
        "label": "OpenAI GPT-6.1 Terra", "provider": "OpenAI", "model_id": "global.openai.gpt-6.1-terra",
        "engine": "converse", "status": "recommended",
        "price": {"input": 1.0, "output": 5.0, "cache_read": 0.05, "cache_write": 1.25},
        "bench": {"runs": 9, "passed": 9, "avg_seconds": 32.4, "avg_cost_usd": 0.0401},
        "note": "Claude가 아닌 모델 가운데 속도, 비용, 판정이 가장 고르다.",
    },
    "gpt-6-luna": {
        "label": "OpenAI GPT-6 Luna", "provider": "OpenAI", "model_id": "global.openai.gpt-6-luna",
        "engine": "converse", "status": "usable",
        "price": {"input": 0.1, "output": 0.5, "cache_read": 0.01, "cache_write": 0.125},
        "bench": {"runs": 9, "passed": 8, "avg_seconds": 45.5, "avg_cost_usd": 0.0088},
        "note": "싸지만 판정이 흔들렸다. TC-03에서 한 번은 22회 헤맨 끝에 통과, 한 번은 제대로 도착한 화면을 실패로 보고했다(틀린 실패).",
    },
    "grok-4.7": {
        "label": "xAI Grok 4.7", "provider": "xAI", "model_id": "global.xai.grok-4.7",
        "engine": "converse", "status": "not_recommended",
        "price": {"input": 2.0, "output": 6.0, "cache_read": 0.5, "cache_write": 2.0},
        "bench": {"runs": 5, "passed": 4, "avg_seconds": 109.9, "avg_cost_usd": 0.4242},
        "note": "리즈닝이 기본으로 켜져 있어 느리고 비싸다. 클릭 좌표가 자주 빗나갔고 TC-02는 25회 안에 끝내지 못했다. 리즈닝을 낮춘 grok-4.7-low도 같은 곳에서 실패했다.",
    },
    "grok-4.7-low": {
        "label": "xAI Grok 4.7 (리즈닝 low)", "provider": "xAI", "model_id": "global.xai.grok-4.7",
        "engine": "converse", "status": "not_recommended", "request_fields": {"reasoning": {"effort": "low"}},
        "price": {"input": 2.0, "output": 6.0, "cache_read": 0.5, "cache_write": 2.0},
        "bench": {"runs": 4, "passed": 3, "avg_seconds": 66.1, "avg_cost_usd": 0.2657},
        "note": ("Grok 4.7은 리즈닝을 끌 수 없다(none은 거절, low가 가장 낮다). low로 내리면 호출당 응답이 5.8초에서 3.5초로 줄지만 "
                 "클릭 좌표가 빗나가는 것은 그대로여서 TC-02를 또 25회 안에 끝내지 못했고, 체크박스 대신 음량을 바꿨다."),
    },
    "nova-pro": {
        "label": "Amazon Nova Pro", "provider": "Amazon", "model_id": "apac.amazon.nova-pro-v1:0",
        "engine": "converse", "status": "not_recommended",
        "price": {"input": 0.95, "output": 3.8, "cache_read": 0.2375, "cache_write": 0.95},
        "bench": {"runs": 2, "passed": 0, "avg_seconds": 14.7, "avg_cost_usd": 0.04},
        "note": "좌표를 맞히지 못했다. 픽셀 좌표와 0~1000 비율 좌표 둘 다 엉뚱한 곳을 눌렀고, 비율 좌표 때는 다른 메뉴를 누르고도 도움말을 열었다고 보고했다.",
    },
    "nova-2-lite": {
        "label": "Amazon Nova 2 Lite", "provider": "Amazon", "model_id": "global.amazon.nova-2-lite-v1:0",
        "engine": "converse", "status": "not_recommended",
        "price": {"input": 0.36, "output": 2.96, "cache_read": 0.09, "cache_write": 0.36},
        "bench": {"runs": 2, "passed": 0, "avg_seconds": 132.2, "avg_cost_usd": 0.043},
        "note": "좌표를 맞히지 못했다. 픽셀 좌표와 0~1000 비율 좌표 둘 다 같은 자리를 25회 누르다 끝났다.",
    },
}

DEFAULT = "claude-sonnet-5-5"


def resolve(name: str | None) -> dict | None:
    """목록의 이름이나 Bedrock 모델 id를 받아 실행에 쓸 값을 돌려준다. 모르는 이름이면 None."""
    name = name or DEFAULT
    if name in MODELS:
        return {"key": name, **MODELS[name]}
    for key, m in MODELS.items():  # 모델 id로 준 경우(예전 방식). 같은 id가 둘이면 대조군이 아닌 쪽
        if m["model_id"] == name and not m.get("control") and not m.get("coords") and not m.get("request_fields"):
            return {"key": key, **m}
    return None


def catalog() -> list[dict]:
    return [{"key": k, **m} for k, m in MODELS.items()]


def selectable() -> list[dict]:
    """평소에 고를 수 있는 모델: 비교에서 권장으로 분류한 것."""
    return [m for m in catalog() if m["status"] == "recommended"]


def gate(spec: dict, force: bool = False) -> str | None:
    """권장 모델이면 None, 아니면 거절하는 이유. force를 주면 통과시킨다(비교와 실험용)."""
    if spec["status"] == "recommended" or force:
        return None
    names = ", ".join(m["key"] for m in selectable())
    if spec["status"] == "not_recommended":
        return f"{spec['key']}는 비교에서 실패해 권하지 않는 모델입니다. 권장 모델은 {names}입니다. 그래도 돌리려면 force를 주세요."
    return f"{spec['key']}는 권장 목록에 없는 모델입니다. 권장 모델은 {names}입니다. 비교나 실험으로 돌리려면 force를 주세요."


def cost_usd(key: str | None, summary: dict) -> float | None:
    """실행 한 건의 토큰 수에 요금을 곱한 값. input_tokens는 캐시를 뺀 입력이다."""
    price = (MODELS.get(key or "") or {}).get("price")
    if not price:
        return None
    n = lambda k: float(summary.get(k) or 0)  # noqa: E731
    usd = (n("input_tokens") * price["input"] + n("output_tokens") * price["output"]
           + n("cache_read_input_tokens") * price["cache_read"] + n("cache_creation_input_tokens") * price["cache_write"]) / 1e6
    return round(usd, 5)
