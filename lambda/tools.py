"""AgentCore Gateway의 Lambda 대상: 에이전트가 쓰는 지식 도구.

에이전트는 이 도구로 찾고, 읽고, 초안을 등록하고, 실행을 요청한다. 승인과 반려는 여기에 없다(사람만 한다, ops.py).
"""
import json

import common
import kb
import play as live
import sources


def search_knowledge(a):
    hits = common.search(a["game"], a["query"], a.get("types"), a.get("statuses"), int(a.get("limit", 8)))
    # 본문은 앞부분만 준다. 전체는 get_item으로 읽는다.
    return {"results": [dict({k: h.get(k) for k in ("type", "id", "status", "title", "author_type", "score")},
                             text=(h.get("text") or "")[:300]) for h in hits]}


def graph_query(a):
    return kb.graph_query(a["game"], a["op"], a.get("node"), a.get("target"))


def get_item(a):
    item = common.plain(common.get_item(a["game"], a["type"], a["id"]) or {})
    if not item:
        return {"error": f"{a['type']}:{a['id']}이 없습니다."}
    item.pop("pk", None), item.pop("sk", None)
    return {"item": item}


def list_items(a):
    items = common.plain(common.list_items(a["game"], a["type"], a.get("status")))
    return {"count": len(items), "items": [kb.brief(i) for i in items[: int(a.get("limit", 50))]]}


def register_draft(a):
    author = {"type": "agent", "name": a.get("agent", "unknown")}
    return kb.register(a["game"], a["type"], a["item"], author, status="draft", origin=a.get("origin"))


def request_run(a):
    return kb.enqueue_runs(a["game"], a["scenario_ids"], a.get("purpose", "trial"), requested_by="agent")


def get_evidence(a):
    return kb.evidence(a["game"], a["run_id"])


# ---- 입력과 빌드, 켜 둔 게임에 지시. 대화 에이전트가 쓴다. ----

def list_sources(a):
    return sources.source_list(a)


def add_source(a):
    return sources.source_add({"game": a["game"], "kind": "text", "title": a.get("title"), "text": a["text"], "added_by": "chat"})


def set_source(a):
    return sources.source_set(a)


def build_kb(a):
    return sources.kb_build_start({"game": a["game"], "started_by": "chat"})


def build_report(a):
    r = sources.build_report(dict(a, wait_seconds=min(int(a.get("wait_seconds", 0)), 25)))
    for k, v in ((r.get("build") or {}).get("diff") or {}).items():  # 긴 목록은 앞부분만 준다. 개수는 diff_counts에 있다.
        r["build"]["diff"][k] = v[:12]
    return r


def start_play(a):
    return live.start_play(dict(a, started_by="chat"))


def play_status(a):
    return live.play_status(a)


def play(a):
    return live.play(dict(a, wait_seconds=25))


def play_result(a):
    return live.play_result(dict(a, wait_seconds=min(int(a.get("wait_seconds", 20)), 25)))


def stop_play(a):
    return live.stop_play(a)


TOOLS = {f.__name__: f for f in (search_knowledge, graph_query, get_item, list_items, register_draft, request_run, get_evidence,
                                 list_sources, add_source, set_source, build_kb, build_report,
                                 start_play, play_status, play, play_result, stop_play)}


def handler(event, context):
    name = None
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    if custom.get("bedrockAgentCoreToolName"):
        name = custom["bedrockAgentCoreToolName"].split("___", 1)[-1]
        args = event
    else:  # 시험용 직접 호출: {"tool": "...", "args": {...}}
        name, args = event.get("tool"), event.get("args", {})
    if name not in TOOLS:
        return {"error": f"알 수 없는 도구: {name}"}
    try:
        return json.loads(json.dumps(TOOLS[name](args), ensure_ascii=False, default=str))
    except KeyError as e:
        return {"error": f"필수 인자가 없습니다: {e}"}
    except Exception as e:
        print(f"{name} 실패: {type(e).__name__}: {e}")
        return {"error": f"{type(e).__name__}: {e}"}
