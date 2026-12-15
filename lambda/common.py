"""QA 지식 저장소 공통 코드: 등록부(DynamoDB), 그래프(DynamoDB), 검색(OpenSearch), 임베딩(Bedrock).

등록부가 원본이다. OpenSearch 인덱스와 그래프 테이블은 등록부에서 다시 만들 수 있는 색인이다.
"""
import decimal
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid

import boto3
from boto3.dynamodb.conditions import Key
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

REGION = os.environ.get("AWS_REGION", "ap-northeast-2")
OS_ENDPOINT = os.environ.get("OS_ENDPOINT", "")
BUCKET = os.environ.get("EVIDENCE_BUCKET", "")
QUEUE_URL = os.environ.get("QUEUE_URL", "")
INDEX = "qa-knowledge"
PIPELINE = "qa-hybrid"
EMBED_MODEL = "amazon.titan-embed-text-v2:0"
EMBED_DIM = 1024

TYPES = ("scenario", "note", "screen", "transition", "run", "defect", "review", "session",
         "source", "build", "feature", "rule", "entity", "term")
# KB 빌드가 입력에서 뽑아 만드는 종류. 화면은 실행에서 본 화면과 구분해 design 표시를 단다.
BUILT_TYPES = ("feature", "rule", "entity", "term", "screen")
# 상태: 초안, 승인, 재검증 필요, 폐기
STATUSES = ("draft", "approved", "needs_recheck", "retired", "excluded")
STATUS_KO = {"draft": "초안", "approved": "승인", "needs_recheck": "재검증 필요", "retired": "폐기", "excluded": "제외"}
EMBEDDED_TYPES = ("scenario", "note", "screen", "defect", "review", "feature", "rule", "entity", "term")

# 사람만 정하는 화면. 지식 노트로 처리 방법을 정할 수 없다.
HUMAN_ONLY = ("약관", "동의", "결제", "구매", "계정 생성", "계정 만들", "로그인", "비밀번호", "닉네임", "인증",
              "terms", "agree", "consent", "payment", "purchase", "password", "sign in", "log in", "nickname")

_session = boto3.Session()
_ddb = _session.resource("dynamodb", region_name=REGION)
registry = _ddb.Table(os.environ.get("REGISTRY_TABLE", "qa-registry"))
graph = _ddb.Table(os.environ.get("GRAPH_TABLE", "qa-graph"))
_bedrock = None


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6]}"


def plain(obj):
    """DynamoDB의 Decimal을 JSON으로 내보낼 수 있게 바꾼다."""
    if isinstance(obj, list):
        return [plain(x) for x in obj]
    if isinstance(obj, dict):
        return {k: plain(v) for k, v in obj.items()}
    if isinstance(obj, decimal.Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, set):
        return sorted(plain(x) for x in obj)
    return obj


def for_ddb(obj):
    """float을 Decimal로, 빈 문자열 키를 없애 DynamoDB에 넣을 수 있게 바꾼다."""
    return json.loads(json.dumps(obj, ensure_ascii=False), parse_float=decimal.Decimal)


# ---- 등록부 ----

def key(game: str, type_: str, id_: str) -> dict:
    return {"pk": f"GAME#{game}", "sk": f"{type_.upper()}#{id_}"}


def get_item(game: str, type_: str, id_: str) -> dict | None:
    return registry.get_item(Key=key(game, type_, id_)).get("Item")


def list_items(game: str, type_: str | None = None, status: str | None = None) -> list[dict]:
    cond = Key("pk").eq(f"GAME#{game}")
    if type_:
        cond = cond & Key("sk").begins_with(f"{type_.upper()}#")
    items, kwargs = [], {"KeyConditionExpression": cond}
    while True:
        r = registry.query(**kwargs)
        items += r["Items"]
        if "LastEvaluatedKey" not in r:
            break
        kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    if status:
        items = [i for i in items if i.get("status") == status]
    return items


def put_item(item: dict, bump: bool = True) -> dict:
    """bump는 내용이 바뀐 것인지다. 실행 결과를 붙이는 것처럼 내용이 그대로면 버전을 올리지 않는다."""
    item = dict(item)
    item.update(key(item["game"], item["type"], item["id"]))
    if not item.get("created_at"):
        item["created_at"] = now()
    item["updated_at"] = now()
    item["version"] = int(item.get("version", 0)) + (1 if bump else 0) or 1
    registry.put_item(Item=for_ddb(item))
    return item


def node_id(item: dict) -> str:
    return f"{item['type']}:{item['id']}"


def human_only_hit(text: str) -> str | None:
    low = text.lower()
    for word in HUMAN_ONLY:
        if word in low:
            return word
    return None


def validate(item: dict) -> str | None:
    """등록할 수 없는 이유를 돌려준다. 문제가 없으면 None."""
    t = item.get("type")
    if t == "scenario":
        if not item.get("title") or not item.get("steps"):
            return "시나리오에는 title과 steps가 있어야 합니다."
        for i, s in enumerate(item["steps"], 1):
            if not s.get("action") or not s.get("expected"):
                return f"스텝 {i}에 action과 expected가 있어야 합니다."
            if s.get("basis") not in ("observed", "inferred", "doc"):
                return f"스텝 {i}의 basis는 observed(실제로 본 동작), inferred(추론), doc(기획 문서) 중 하나여야 합니다."
    elif t == "note":
        if not item.get("text"):
            return "지식 노트에는 text가 있어야 합니다."
        hit = human_only_hit(item["text"])
        if hit and not item.get("policy_stop"):
            return (f"'{hit}'에 관한 처리는 사람만 정하는 화면이라 지식 노트로 정할 수 없습니다. "
                    "이런 화면에서 멈춘다는 내용이면 policy_stop을 true로 주세요.")
    elif t == "screen":
        if not item.get("name") or not item.get("description"):
            return "화면에는 name과 description이 있어야 합니다."
    elif t == "transition":
        if not (item.get("from") and item.get("to") and item.get("action")):
            return "이동에는 from, to, action이 있어야 합니다."
    elif t in ("feature", "entity", "term"):
        if not item.get("name"):
            return f"{t}에는 name이 있어야 합니다."
    elif t == "rule":
        if not item.get("title") or not item.get("expected"):
            return "규칙에는 title과 expected가 있어야 합니다."
    return None


# ---- 임베딩과 검색 ----

def embed_text(item: dict) -> str | None:
    t = item.get("type")
    if t == "scenario":
        parts = [item.get("title", ""), item.get("area", ""), item.get("precondition", "")]
        parts += [f"{s.get('action', '')} → {s.get('expected', '')}" for s in item.get("steps", [])]
    elif t == "note":
        parts = [item.get("text", ""), " ".join(item.get("applies_to", []))]
    elif t == "screen":
        parts = [item.get("name", ""), item.get("description", ""), ", ".join(item.get("elements", []))]
    elif t == "defect":
        parts = [item.get("title", ""), item.get("summary", "")]
    elif t == "review":
        parts = [item.get("target_title", ""), item.get("decision", ""), item.get("reason", "")]
    elif t == "feature":
        parts = [item.get("name", ""), item.get("description", "")]
    elif t == "rule":
        parts = [item.get("title", ""), item.get("feature_name", ""), item.get("condition", ""), item.get("expected", "")]
    elif t == "entity":
        parts = [item.get("name", ""), item.get("kind", ""), item.get("description", "")]
    elif t == "term":
        parts = [item.get("name", ""), ", ".join(item.get("aliases", [])), item.get("description", "")]
    else:
        return None
    return "\n".join(p for p in parts if p)[:20000]


def title_of(item: dict) -> str:
    return item.get("title") or item.get("name") or (item.get("text") or item.get("reason") or "")[:80]


def embed(text: str) -> list[float]:
    global _bedrock
    if _bedrock is None:
        _bedrock = _session.client("bedrock-runtime", region_name=REGION)
    r = _bedrock.invoke_model(modelId=EMBED_MODEL, body=json.dumps(
        {"inputText": text, "dimensions": EMBED_DIM, "normalize": True}))
    return json.loads(r["body"].read())["embedding"]


def os_request(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    if not OS_ENDPOINT:
        raise RuntimeError("OS_ENDPOINT가 설정되지 않았습니다.")
    url = f"https://{OS_ENDPOINT}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = AWSRequest(method=method, url=url, data=data, headers={"Content-Type": "application/json"})
    SigV4Auth(_session.get_credentials().get_frozen_credentials(), "es", REGION).add_auth(req)
    http = urllib.request.Request(url, data=data, method=method, headers=dict(req.headers))
    try:
        with urllib.request.urlopen(http, timeout=25) as resp:
            raw, code = resp.read(), resp.status
    except urllib.error.HTTPError as e:
        raw, code = e.read(), e.code
    try:
        return code, json.loads(raw or b"{}")
    except ValueError:
        return code, {"raw": raw.decode("utf-8", "replace")[:2000]}


def doc_id(item: dict) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", f"{item['game']}.{item['type']}.{item['id']}")


def index_item(item: dict) -> None:
    text = embed_text(item)
    if text is None:
        return
    if item.get("status") == "excluded":  # 빌드에서 빠진 항목은 검색되지 않게 한다
        unindex_item(item)
        return
    doc = {
        "game": item["game"], "type": item["type"], "id": item["id"], "status": item.get("status", "draft"),
        "author_type": (item.get("author") or {}).get("type", ""), "title": title_of(item), "text": text,
        "last_verified_build": item.get("last_verified_build") or "", "updated_at": item.get("updated_at", ""),
        "vector": embed(text),
    }
    code, body = os_request("PUT", f"/{INDEX}/_doc/{doc_id(item)}", doc)
    if code >= 300:
        raise RuntimeError(f"색인 실패 {code}: {json.dumps(body)[:500]}")


def unindex_item(item: dict) -> None:
    os_request("DELETE", f"/{INDEX}/_doc/{doc_id(item)}")


def search(game: str, query: str, types: list[str] | None = None, statuses: list[str] | None = None,
           limit: int = 8) -> list[dict]:
    """키워드와 벡터를 섞은 하이브리드 검색. 점수는 0~1로 정규화된 값이다."""
    filters = [{"term": {"game": game}}]
    if types:
        filters.append({"terms": {"type": types}})
    if statuses:
        filters.append({"terms": {"status": statuses}})
    body = {
        "size": limit, "_source": {"excludes": ["vector"]},
        "query": {"hybrid": {"queries": [
            {"bool": {"must": [{"multi_match": {"query": query, "fields": ["title^2", "text"]}}], "filter": filters}},
            {"knn": {"vector": {"vector": embed(query), "k": limit, "filter": {"bool": {"filter": filters}}}}},
        ]}},
    }
    code, res = os_request("POST", f"/{INDEX}/_search?search_pipeline={PIPELINE}", body)
    if code >= 300:
        raise RuntimeError(f"검색 실패 {code}: {json.dumps(res)[:500]}")
    return [dict(h["_source"], score=round(h["_score"], 3)) for h in res["hits"]["hits"]]


# ---- 그래프 ----

def edges_of(item: dict | None) -> dict[str, dict]:
    """등록부 항목 하나에서 나오는 연결. 키는 그래프 테이블의 (pk, sk)를 이은 문자열."""
    if not item:
        return {}
    game, t, me = item["game"], item["type"], node_id(item)
    triples: list[tuple[str, str, str, dict]] = []
    if t == "scenario":
        triples += [(me, "passes_through", x, {}) for x in item.get("passes_through", [])]
        triples += [(me, "verifies", x, {}) for x in item.get("verifies", [])]
    elif t == "note":
        triples += [(me, "applies_to", x, {}) for x in item.get("applies_to", [])]
    elif t == "transition":
        triples.append((item["from"], "goes_to", item["to"], {
            "action": item["action"], "transition": item["id"], "success_count": int(item.get("success_count", 0))}))
    elif t == "run":
        if item.get("scenario_id"):
            triples.append((me, "ran", f"scenario:{item['scenario_id']}", {"verdict": item.get("verdict", "")}))
        if item.get("build"):
            triples.append((me, "on_build", f"build:{item['build']}", {}))
    elif t == "defect":
        triples += [(me, "found_in", x, {}) for x in item.get("found_in", [])]
    elif t == "review":
        if item.get("target"):
            triples.append((me, "reviews", item["target"], {"decision": item.get("decision", "")}))
    elif t == "rule":
        if item.get("feature"):
            triples.append((item["feature"], "has_rule", me, {}))
        triples += [(me, "on_screen", x, {}) for x in item.get("screens", [])]
        triples += [(me, "about", x, {}) for x in item.get("entities", [])]
    # 입력에서 온 항목은 출처 입력에 잇는다
    triples += [(me, "from_source", f"source:{x['id']}", {"version": int(x.get("version", 1))})
                for x in item.get("sources", []) if isinstance(x, dict) and x.get("id")]
    out = {}
    for frm, rel, to, props in triples:
        suffix = f"#{item['id']}" if t == "transition" else ""
        edge = {
            "pk": f"{game}#{frm}", "sk": f"{rel}#{to}{suffix}", "rpk": f"{game}#{to}", "rsk": f"{rel}#{frm}{suffix}",
            "game": game, "edge": f"{frm}#{rel}#{to}{suffix}", "frm": frm, "rel": rel, "to": to,
            "source": f"{t}:{item['id']}", "status": item.get("status", ""), **props,
        }
        out[edge["pk"] + "|" + edge["sk"]] = edge
    return out


def game_edges(game: str) -> list[dict]:
    """게임 하나의 연결을 모두 읽는다. 게임 하나의 연결은 수천 개 수준이라고 가정했다(8.4)."""
    items, kwargs = [], {"IndexName": "by-game", "KeyConditionExpression": Key("game").eq(game)}
    while True:
        r = graph.query(**kwargs)
        items += r["Items"]
        if "LastEvaluatedKey" not in r:
            break
        kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    return plain(items)
