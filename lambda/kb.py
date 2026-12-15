"""지식 도구와 운영 기능이 같이 쓰는 로직: 등록, 그래프 질의, 실행 요청, 증거 조회."""
import collections
import hashlib
import json
import re
import time
import uuid

import boto3

import common
import models

_sqs = boto3.client("sqs", region_name=common.REGION)
_s3 = boto3.client("s3", region_name=common.REGION)

AGENT_TYPES = ("scenario", "note", "screen", "transition")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _as_node(ref: str, default_type: str = "screen") -> str:
    return ref if ":" in ref else f"{default_type}:{ref}"


def brief(item: dict) -> dict:
    out = {k: item[k] for k in ("type", "id", "status", "basis", "area", "last_verified_build", "updated_at") if item.get(k)}
    out["title"] = common.title_of(item)
    out["author"] = (item.get("author") or {}).get("type", "")
    if item.get("trial_run"):
        out["trial_run"] = item["trial_run"]
    return out


# ---- 등록 ----

def register(game: str, type_: str, item: dict, author: dict, status: str = "draft", origin: str | None = None) -> dict:
    """항목을 등록부에 넣는다. 에이전트 경로는 status가 항상 draft다."""
    if type_ not in AGENT_TYPES + ("defect",):
        return {"error": f"등록할 수 있는 종류는 {', '.join(AGENT_TYPES)}입니다."}
    item = {k: v for k, v in dict(item).items() if k not in ("pk", "sk", "version", "created_at", "updated_at")}
    item.update(game=game, type=type_, status=status, author=author)
    if origin:
        item["origin"] = origin
    if type_ == "transition":
        for k in ("from", "to"):
            if item.get(k):
                item[k] = _as_node(item[k])
        if not item.get("id") and item.get("from") and item.get("to"):
            h = hashlib.sha1(f"{item['from']}|{item.get('action', '')}|{item['to']}".encode()).hexdigest()[:4]
            item["id"] = f"{item['from'].split(':', 1)[1]}--{item['to'].split(':', 1)[1]}-{h}"
    if type_ == "screen" and not item.get("id"):
        item["id"] = _slug(item.get("name", "")) or common.new_id("screen")
    if type_ == "scenario":
        item["passes_through"] = [_as_node(x) for x in item.get("passes_through", [])]
        item["verifies"] = [_as_node(x, "feature") for x in item.get("verifies", [])]
    if type_ == "note":
        item["applies_to"] = [_as_node(x) for x in item.get("applies_to", [])]
    if not item.get("id"):
        item["id"] = common.new_id({"scenario": "SC", "note": "note", "defect": "DF"}.get(type_, type_))
    problem = common.validate(item)
    if problem:
        return {"error": problem}
    existing = common.get_item(game, type_, item["id"])
    if existing:
        if author.get("type") == "agent" and existing.get("status") == "approved":
            return {"error": f"{type_}:{item['id']}은 승인된 항목이라 에이전트가 덮어쓸 수 없습니다. "
                             "수정안은 새 id의 초안으로 올리고 derived_from에 원래 id를 적으세요."}
        item["version"], item["created_at"] = existing.get("version", 0), existing.get("created_at")
    similar = []
    text = common.embed_text(item)
    if text and type_ in ("scenario", "note", "screen"):
        try:
            hits = common.search(game, text[:1500], types=[type_], limit=4)
            similar = [{"id": h["id"], "title": h["title"], "status": h["status"], "score": h["score"]}
                       for h in hits if h["id"] != item["id"]][:3]
        except Exception as e:
            similar = [{"warning": f"비슷한 항목 검색을 하지 못했습니다: {e}"}]
    saved = common.put_item(item)
    return {"registered": f"{type_}:{saved['id']}", "status": saved["status"], "version": saved["version"],
            "similar_existing": similar}


# ---- 그래프 질의 ----

def graph_query(game: str, op: str, node: str | None = None, target: str | None = None) -> dict:
    edges = common.game_edges(game)
    live = [e for e in edges if e.get("status") not in ("retired", "excluded")]
    if op == "neighbors":
        if not node:
            return {"error": "node가 필요합니다."}
        return {"node": node,
                "out": [{"rel": e["rel"], "to": e["to"], "action": e.get("action"), "status": e.get("status")} for e in live if e["frm"] == node],
                "in": [{"rel": e["rel"], "from": e["frm"], "action": e.get("action"), "status": e.get("status")} for e in live if e["to"] == node]}
    if op == "path":
        if not (node and target):
            return {"error": "node(출발 화면)와 target(도착 화면)이 필요합니다."}
        nxt = collections.defaultdict(list)
        for e in live:
            if e["rel"] == "goes_to":
                nxt[e["frm"]].append(e)
        seen, queue = {node: None}, collections.deque([node])
        while queue:
            cur = queue.popleft()
            if cur == target:
                break
            for e in nxt[cur]:
                if e["to"] not in seen:
                    seen[e["to"]] = e
                    queue.append(e["to"])
        if target not in seen:
            return {"found": False, "reason": "기록된 이동으로는 이어지지 않습니다."}
        steps, cur = [], target
        while seen[cur] is not None:
            e = seen[cur]
            steps.append({"from": e["frm"], "action": e.get("action"), "to": e["to"], "status": e.get("status")})
            cur = e["frm"]
        return {"found": True, "steps": steps[::-1]}
    if op == "notes_for":
        if not node:
            return {"error": "node가 필요합니다."}
        notes = []
        for e in live:
            if e["rel"] == "applies_to" and e["to"] == node:
                n = common.get_item(game, "note", e["frm"].split(":", 1)[1])
                if n:
                    notes.append({"id": n["id"], "status": n.get("status"), "text": n.get("text"),
                                  "author": (n.get("author") or {}).get("type")})
        return {"node": node, "notes": notes}
    if op == "coverage_gaps":
        screens = [s for s in common.plain(common.list_items(game, "screen")) if s.get("status") not in ("retired", "excluded")]
        by_screen = collections.defaultdict(lambda: {"approved": [], "draft": []})
        for e in live:
            if e["rel"] == "passes_through":
                by_screen[e["to"]]["approved" if e.get("status") == "approved" else "draft"].append(e["frm"])
        none, only_draft = [], []
        for s in screens:
            c = by_screen.get(f"screen:{s['id']}")
            row = {"screen": f"screen:{s['id']}", "name": s.get("name")}
            if not c:
                none.append(row)
            elif not c["approved"]:
                only_draft.append(dict(row, drafts=c["draft"]))
        covered = {(a, b) for sc in {e["frm"] for e in live if e["rel"] == "passes_through"}
                   for a in [x["to"] for x in live if x["frm"] == sc and x["rel"] == "passes_through"]
                   for b in [x["to"] for x in live if x["frm"] == sc and x["rel"] == "passes_through"]}
        moves = [{"from": e["frm"], "action": e.get("action"), "to": e["to"]}
                 for e in live if e["rel"] == "goes_to" and (e["frm"], e["to"]) not in covered]
        return {"screens_total": len(screens), "screens_without_scenarios": none,
                "screens_with_only_drafts": only_draft, "transitions_without_scenarios": moves[:50]}
    if op == "defect_hotspots":
        count = collections.Counter(e["to"] for e in live if e["rel"] == "found_in")
        return {"hotspots": [{"node": n, "defects": c} for n, c in count.most_common(20)]}
    if op == "rule_gaps":
        rules = [r for r in common.plain(common.list_items(game, "rule")) if r.get("status") not in ("retired", "excluded")]
        by_rule = collections.defaultdict(lambda: {"approved": [], "draft": []})
        for e in live:
            if e["rel"] == "verifies":
                by_rule[e["to"]]["approved" if e.get("status") == "approved" else "draft"].append(e["frm"])
        none, only_draft, covered = [], [], 0
        for r in rules:
            c = by_rule.get(f"rule:{r['id']}")
            row = {"rule": f"rule:{r['id']}", "title": r.get("title"), "feature": r.get("feature_name")}
            if not c:
                none.append(row)
            elif not c["approved"]:
                only_draft.append(dict(row, drafts=c["draft"]))
            else:
                covered += 1
        return {"rules_total": len(rules), "rules_with_approved_scenarios": covered,
                "rules_without_scenarios": none[:80], "rules_with_only_drafts": only_draft[:80]}
    return {"error": "op는 neighbors, path, notes_for, coverage_gaps, rule_gaps, defect_hotspots 중 하나입니다."}


# ---- 실행 요청과 증거 ----

def game_config(game: str) -> dict:
    return common.plain(common.get_item(game, "config", "game") or {})


def approved_knowledge(game: str) -> str:
    """승인된 지식 노트만 실행에 넘긴다. 초안 노트는 다른 실행에 퍼뜨리지 않는다."""
    notes = common.plain(common.list_items(game, "note", "approved"))
    return " ".join(n["text"].rstrip(".") + "." for n in sorted(notes, key=lambda n: n["id"]) if n.get("text"))


def pick_model(cfg: dict, purpose: str, requested: str | None = None) -> tuple[str | None, str]:
    """실행에 쓸 모델 이름과 그것이 어디서 정해졌는지(request, purpose, game, default)."""
    if requested:
        return requested, "request"
    by_purpose = (cfg.get("purpose_models") or {}).get(purpose)
    if by_purpose:
        return by_purpose, "purpose"
    if cfg.get("model"):
        return cfg["model"], "game"
    return models.DEFAULT, "default"


def enqueue_runs(game: str, scenario_ids: list[str], purpose: str = "regression", requested_by: str = "agent",
                 model: str | None = None, effort: str | None = None, fresh_start: bool = False, force: bool = False) -> dict:
    """model은 models.py 목록의 이름이다. 주지 않으면 게임 설정의 목적별 모델(purpose_models), 게임의 기본 모델(model),
    목록의 기본값 순으로 쓴다. 권장 모델이 아니면 force가 있어야 한다.
    fresh_start면 실행마다 게임을 껐다 켜고 설정을 세션 처음 상태로 되돌린다(모델 비교용)."""
    cfg = game_config(game)
    name, source = pick_model(cfg, purpose, model)
    spec = models.resolve(name)
    if spec is None:
        return {"error": f"모르는 모델입니다: {name}", "models": [m["key"] for m in models.selectable()]}
    problem = models.gate(spec, force)
    if problem:
        return {"error": problem, "note": spec.get("note")}
    knowledge = approved_knowledge(game)
    queued, skipped = [], []
    for sid in scenario_ids:
        sc = common.plain(common.get_item(game, "scenario", sid) or {})
        if not sc:
            skipped.append({"id": sid, "reason": "없는 시나리오"})
            continue
        if sc.get("status") == "retired":
            skipped.append({"id": sid, "reason": "폐기된 시나리오"})
            continue
        if purpose != "trial" and sc.get("status") != "approved":
            skipped.append({"id": sid, "reason": "승인되지 않은 시나리오는 purpose가 trial일 때만 실행합니다"})
            continue
        run_id = f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{sid}-{uuid.uuid4().hex[:4]}"
        job = {
            "run_id": run_id, "game": game, "purpose": purpose, "build": cfg.get("build"),
            "scenario": {"id": sc["id"], "title": sc["title"], "precondition": sc.get("precondition"),
                         "steps": [{"action": s["action"], "expected": s["expected"]} for s in sc["steps"]],
                         "knowledge": sc.get("knowledge")},
            "knowledge": knowledge, "launch": cfg.get("launch"),
            "model": spec["model_id"], "engine": spec["engine"], "model_key": spec["key"], "coords": spec.get("coords"), "request_fields": spec.get("request_fields"),
            "effort": effort or cfg.get("effort", "low"), "max_turns": int(cfg.get("max_turns", 40)),
            "fresh_start": bool(fresh_start),
        }
        common.put_item({"game": game, "type": "run", "id": run_id, "scenario_id": sid, "scenario_title": sc["title"],
                         "scenario_version": sc.get("version"), "scenario_status": sc.get("status"), "purpose": purpose,
                         "state": "queued", "verdict": "queued", "requested_by": requested_by, "build": cfg.get("build"),
                         "model": job["model"], "model_key": spec["key"], "model_source": source, "engine": spec["engine"],
                         "effort": job["effort"]})
        _sqs.send_message(QueueUrl=common.QUEUE_URL, MessageBody=json.dumps(job, ensure_ascii=False),
                          MessageGroupId=game, MessageDeduplicationId=run_id)
        queued.append({"scenario": sid, "run_id": run_id})
    return {"queued": queued, "skipped": skipped, "model": spec["key"], "model_source": source,
            "note": "작업 큐에 넣었습니다. QA 노드는 QA 세션이 켜져 있을 때 큐를 비웁니다. 세션 시작은 사람이 합니다."}


def evidence(game: str, run_id: str) -> dict:
    run = common.plain(common.get_item(game, "run", run_id) or {})
    if not run:
        return {"error": f"run:{run_id}이 없습니다."}
    keys = []
    if run.get("evidence_prefix") and common.BUCKET:
        r = _s3.list_objects_v2(Bucket=common.BUCKET, Prefix=run["evidence_prefix"])
        keys = sorted(o["Key"] for o in r.get("Contents", []) if o["Key"].endswith((".png", ".jpg")))
    run.pop("pk", None), run.pop("sk", None)
    return {"run": run, "screenshots": keys}
