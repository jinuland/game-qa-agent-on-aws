"""운영과 사람의 경로: 검토(승인, 반려, 수정), 사람이 쓰는 항목, QA 세션 시작과 재개, 실행 결과 반영, 색인 관리.

AgentCore Gateway에 올리지 않는다. 에이전트는 이 기능을 부를 수 없다.
호출: {"action": "...", ...}
"""
import json
import os
import re
import time
import uuid

import boto3
from botocore.config import Config

import cma
import common
import kb
import models
import play
import sources

_s3 = boto3.client("s3", region_name=common.REGION)
_sns = boto3.client("sns", region_name=common.REGION)
_sfn = boto3.client("stepfunctions", region_name=common.REGION)
SFN_ARN = os.environ.get("SFN_ARN", "")
TOPIC_ARN = os.environ.get("TOPIC_ARN", "")
RUNTIME_ARN = os.environ.get("RUNTIME_ARN", "")
EDITABLE = ("title", "area", "precondition", "steps", "passes_through", "verifies", "knowledge", "text", "applies_to",
            "name", "description", "elements", "from", "to", "action", "summary", "found_in", "policy_stop")


def _read_json(key: str):
    try:
        return json.loads(_s3.get_object(Bucket=common.BUCKET, Key=key)["Body"].read())
    except Exception:
        return None


def _alert(subject: str, message: str) -> None:
    if TOPIC_ARN:
        _sns.publish(TopicArn=TOPIC_ARN, Subject=subject[:99], Message=message)


# ---- 색인 관리 ----

def os_setup(a):
    out = {}
    out["pipeline"] = common.os_request("PUT", f"/_search/pipeline/{common.PIPELINE}", {
        "description": "키워드와 벡터 점수를 0~1로 맞춰 섞는다",
        "phase_results_processors": [{"normalization-processor": {
            "normalization": {"technique": "min_max"},
            "combination": {"technique": "arithmetic_mean", "parameters": {"weights": [0.4, 0.6]}}}}]})
    code, _ = common.os_request("HEAD", f"/{common.INDEX}")
    if code == 200 and not a.get("recreate"):
        out["index"] = "exists"
        return out
    if code == 200:
        common.os_request("DELETE", f"/{common.INDEX}")

    def body(analyzer):
        text = {"type": "text", "analyzer": analyzer}
        return {"settings": {"index": {"knn": True, "number_of_shards": 1, "number_of_replicas": 0}},
                "mappings": {"properties": {
                    "game": {"type": "keyword"}, "type": {"type": "keyword"}, "id": {"type": "keyword"},
                    "status": {"type": "keyword"}, "author_type": {"type": "keyword"},
                    "last_verified_build": {"type": "keyword"}, "updated_at": {"type": "keyword"},
                    "title": text, "text": text,
                    "vector": {"type": "knn_vector", "dimension": common.EMBED_DIM,
                               "method": {"name": "hnsw", "engine": "lucene", "space_type": "cosinesimil"}}}}}
    # 한국어 형태소 분석기(nori)를 먼저 시도하고, 없으면 기본 분석기로 만든다.
    code, res = common.os_request("PUT", f"/{common.INDEX}", body("nori"))
    out["index"] = {"analyzer": "nori", "code": code, "res": res}
    if code >= 300:
        code, res = common.os_request("PUT", f"/{common.INDEX}", body("standard"))
        out["index_fallback"] = {"analyzer": "standard", "code": code, "res": res}
    return out


def os_info(a):
    return {"health": common.os_request("GET", "/_cluster/health"),
            "count": common.os_request("GET", f"/{common.INDEX}/_count"),
            "mapping": common.os_request("GET", f"/{common.INDEX}/_mapping") if a.get("mapping") else None}


def reindex(a):
    """등록부에서 검색 인덱스와 그래프를 다시 만든다."""
    done = {"indexed": 0, "edges": 0, "errors": []}
    for item in common.plain(common.list_items(a["game"])):
        if "type" not in item:
            continue
        for e in common.edges_of(item).values():
            common.graph.put_item(Item=common.for_ddb(e))
            done["edges"] += 1
        if item["type"] in common.EMBEDDED_TYPES:
            try:
                common.index_item(item)
                done["indexed"] += 1
            except Exception as e:
                done["errors"].append(f"{item['type']}:{item['id']}: {e}")
    return done


# ---- 사람이 넣고 검토하는 길 ----

def seed(a):
    """기존 테스트와 지식을 한꺼번에 등록한다(일괄 등록). 항목의 status와 author를 그대로 둔다."""
    done, errors = 0, []
    for item in a.get("items") or _read_json(a["s3_key"]):
        if item.get("type") != "config":
            problem = common.validate(item)
            if problem:
                errors.append(f"{item.get('type')}:{item.get('id')}: {problem}")
                continue
        existing = common.get_item(item["game"], item["type"], item["id"])
        if existing:
            item = dict(item, version=existing.get("version", 0), created_at=existing.get("created_at"))
        common.put_item(item)
        done += 1
    return {"put": done, "errors": errors}


def add_item(a):
    """사람이 직접 쓴 항목. 바로 승인 상태로 넣을 수 있다."""
    author = {"type": "human", "name": a["author_name"]}
    return kb.register(a["game"], a["type"], a["item"], author, status=a.get("status", "approved"), origin=a.get("origin", "written"))


def review(a):
    """초안을 승인, 반려, 수정한다. 고치기 전과 후, 사유를 검토 기록으로 남긴다."""
    game, type_, id_, decision = a["game"], a["type"], a["id"], a["decision"]
    item = common.plain(common.get_item(game, type_, id_) or {})
    if not item:
        return {"error": f"{type_}:{id_}이 없습니다."}
    if decision not in ("approve", "reject", "edit", "recheck"):
        return {"error": "decision은 approve, reject, edit, recheck 중 하나입니다."}
    patch = {k: v for k, v in (a.get("patch") or {}).items() if k in EDITABLE}
    before = {k: item.get(k) for k in patch}
    item.update(patch)
    old_status = item.get("status")
    item["status"] = {"approve": "approved", "reject": "retired", "recheck": "needs_recheck"}.get(decision, old_status)
    problem = common.validate(item)
    if problem:
        return {"error": problem}
    item["reviewed_by"], item["reviewed_at"] = a["reviewer"], common.now()
    saved = common.put_item(item, bump=bool(patch))
    record = common.put_item({
        "game": game, "type": "review", "id": common.new_id("RV"), "status": "approved",
        "author": {"type": "human", "name": a["reviewer"]}, "target": f"{type_}:{id_}", "target_title": common.title_of(item),
        "decision": decision, "reason": a.get("reason", ""), "status_before": old_status, "status_after": saved["status"],
        "before": before, "after": patch, "edited": bool(patch)})
    return {"reviewed": f"{type_}:{id_}", "status": saved["status"], "version": saved["version"], "review": record["id"]}


def delete_item(a):
    """항목을 등록부에서 지운다(관리용). 검색 인덱스와 그래프의 연결은 스트림이 따라 지운다."""
    common.registry.delete_item(Key=common.key(a["game"], a["type"], a["id"]))
    return {"deleted": f"{a['type']}:{a['id']}"}


def enqueue(a):
    return kb.enqueue_runs(a["game"], a["scenario_ids"], a.get("purpose", "regression"),
                           requested_by=a.get("requested_by", "human"), model=a.get("model"), effort=a.get("effort"),
                           fresh_start=bool(a.get("fresh_start")), force=bool(a.get("force")))


def list_models(a):
    """고를 수 있는 실행 모델(권장)과 게임의 지금 설정. all을 주면 권장이 아닌 모델도 함께 보여 준다."""
    out = {"selectable": models.selectable(), "default": models.DEFAULT,
           "rule": "실행 요청의 model > 게임의 목적별 모델 > 게임의 기본 모델 > default 순으로 정해집니다. 권장이 아닌 모델은 force가 있어야 돕니다."}
    if a.get("all"):
        out["others"] = [m for m in models.catalog() if m["status"] != "recommended"]
    if a.get("game"):
        cfg = kb.game_config(a["game"])
        out["game"] = {"model": (models.resolve(cfg.get("model")) or {}).get("key"), "purpose_models": cfg.get("purpose_models") or {}}
    return out


def set_model(a):
    """게임의 실행 모델을 정한다. purpose를 주면 그 목적(regression, trial 등)의 실행에만 쓰는 모델을, 주지 않으면 기본 모델을 바꾼다.
    clear를 주면 목적별 모델을 지워 기본 모델을 따르게 한다."""
    cfg = common.plain(common.get_item(a["game"], "config", "game") or {})
    if not cfg:
        return {"error": f"{a['game']}의 설정(config:game)이 없습니다."}
    purpose = a.get("purpose")
    by_purpose = dict(cfg.get("purpose_models") or {})
    if a.get("clear"):
        if not purpose:
            return {"error": "clear는 purpose와 함께 줍니다."}
        before = by_purpose.pop(purpose, None)
        cfg["purpose_models"] = by_purpose
        common.put_item(cfg, bump=False)
        return {"game": a["game"], "purpose": purpose, "model": None, "before": before}
    spec = models.resolve(a["model"])
    if spec is None:
        return {"error": f"모르는 모델입니다: {a['model']}", "models": [m["key"] for m in models.selectable()]}
    problem = models.gate(spec, bool(a.get("force")))
    if problem:
        return {"error": problem, "note": spec.get("note")}
    if purpose:
        before, by_purpose[purpose] = by_purpose.get(purpose), spec["key"]
        cfg["purpose_models"] = by_purpose
    else:
        before, cfg["model"] = cfg.get("model"), spec["key"]
        if a.get("effort"):
            cfg["effort"] = a["effort"]
    common.put_item(cfg, bump=False)
    return {"game": a["game"], "purpose": purpose, "model": spec["key"], "before": before, "by": a.get("by", "human")}


def model_stats(a):
    """등록부의 실행 기록을 모델별로 모은다: 판정 수, 평균 시간과 비용, 시나리오별 성적,
    같은 시나리오와 빌드에서 모델끼리 판정이 갈린 건. 모델을 고르는 근거로 쓴다. purpose나 session_ids로 좁힐 수 있다."""
    runs = [r for r in common.plain(common.list_items(a["game"], "run")) if r.get("state") == "done"]
    if a.get("purpose"):
        runs = [r for r in runs if r.get("purpose") == a["purpose"]]
    if a.get("session_ids"):
        runs = [r for r in runs if r.get("session_id") in a["session_ids"]]

    def agg(rs):
        def avg(k):  # 값이 없는 실행은 평균에서 뺀다
            vals = [float(r[k]) for r in rs if r.get(k) is not None]
            return round(sum(vals) / len(vals), 4) if vals else None
        return {"runs": len(rs), **{v: sum(r.get("verdict") == v for r in rs) for v in ("pass", "fail", "blocked", "error")},
                "avg_seconds": avg("wall_seconds"), "avg_model_calls": avg("model_calls"), "avg_cost_usd": avg("cost_usd"),
                "total_cost_usd": round(sum(float(r.get("cost_usd") or 0) for r in rs), 4)}

    by_model, by_case = {}, {}
    for r in runs:
        # 모델 고르기를 넣기 전의 실행 기록에는 모델 id만 있다. 목록의 이름으로 바꾸고 비용을 지금 요금으로 계산한다.
        key = r.get("model_key") or (models.resolve(r.get("model")) or {}).get("key") or r.get("model") or "unknown"
        r["model_key"] = key
        if r.get("cost_usd") is None:
            r["cost_usd"] = models.cost_usd(key, r)
        by_model.setdefault(key, []).append(r)
        by_case.setdefault((r.get("scenario_id"), r.get("build")), []).append(r)
    out_models = []
    for key, rs in by_model.items():
        spec = models.MODELS.get(key, {})
        per = {}
        for r in rs:
            per.setdefault(r.get("scenario_id"), []).append(r)
        out_models.append({"model": key, "label": spec.get("label", key), "status": spec.get("status"), **agg(rs),
                           "by_scenario": {sid: agg(x) for sid, x in sorted(per.items(), key=lambda kv: str(kv[0]))}})
    out_models.sort(key=lambda m: (-(m["pass"] / m["runs"]), m["avg_cost_usd"] or 0))
    disagreements = []
    for (sid, build), rs in by_case.items():
        if {"pass", "fail"} <= {r.get("verdict") for r in rs}:
            disagreements.append({
                "scenario": sid, "build": build,
                "pass": sorted({r.get("model_key") or "unknown" for r in rs if r.get("verdict") == "pass"}),
                "fail": [{"model": r.get("model_key"), "run_id": r["id"], "classification": r.get("classification"),
                          "summary": (r.get("summary") or "")[:200]} for r in rs if r.get("verdict") == "fail"],
                "note": "같은 시나리오와 빌드에서 판정이 갈렸습니다. 게임 결함인지 모델의 판정 오류인지 사람이 증거를 보고 정합니다."})
    return {"game": a["game"], "runs": len(runs), "models": out_models, "disagreements": disagreements}


# ---- QA 세션 ----

def start_session(a):
    """QA 세션(Step Functions)을 시작한다. 노드를 켜고, 환경을 맞추고, 큐를 비우고, 끈다."""
    sid = a.get("session_id") or "S" + time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    inp = {"session_id": sid, "game": a["game"], "manual_gate": bool(a.get("manual_gate", False)),
           "keep_running": bool(a.get("keep_running", False)), "curate": bool(a.get("curate", True))}
    common.put_item({"game": a["game"], "type": "session", "id": sid, "state": "starting", "input": inp,
                     "started_by": a.get("started_by", "human")})
    r = _sfn.start_execution(stateMachineArn=SFN_ARN, name=sid, input=json.dumps(inp))
    return {"session_id": sid, "execution": r["executionArn"]}


def hold_session(a):
    """Step Functions가 사람을 기다릴 때 부른다(로그인, 수동 QA). 작업 토큰을 세션에 적어 둔다."""
    s = common.plain(common.get_item(a["game"], "session", a["session_id"]) or
                     {"game": a["game"], "type": "session", "id": a["session_id"]})
    s.update(state="waiting_for_human", task_token=a["task_token"], waiting_since=common.now())
    common.put_item(s, bump=False)
    _alert(f"[QA] {a['game']} 노드 준비됨: 사람 차례",
           f"QA 세션 {a['session_id']}의 노드가 켜지고 화면이 맞춰졌습니다.\n"
           "로그인이나 수동 QA를 마친 뒤 resume_session으로 이어가세요(then: run 또는 stop).")
    return {"held": True}


def resume_session(a):
    s = common.plain(common.get_item(a["game"], "session", a["session_id"]) or {})
    if not s.get("task_token"):
        return {"error": "기다리는 세션이 아닙니다."}
    then = a.get("then", "run")
    _sfn.send_task_success(taskToken=s["task_token"], output=json.dumps({"then": then, "by": a.get("by", "human")}))
    s.pop("task_token")
    s.update(state="running" if then == "run" else "stopping", resumed_at=common.now(), resumed_by=a.get("by", "human"))
    common.put_item(s, bump=False)
    return {"resumed": a["session_id"], "then": then}


def ingest_session(a):
    """노드가 S3에 올린 실행 결과를 등록부에 반영하고, 노드를 꺼도 되는지 돌려준다."""
    game, sid = a["game"], a["session_id"]
    m = re.search(r"REMOTE_SESSIONS=(\d+)", a.get("output") or "")
    remote = int(m.group(1)) if m else 0
    done = _read_json(f"sessions/{sid}/done.json") or {"runs": []}
    results, alerts = [], []
    for r in done["runs"]:
        run_id = r["run_id"]
        summary = _read_json(f"runs/{run_id}/result.json") or {"verdict": "error", "error": r.get("error") or "result.json이 없습니다."}
        report = summary.get("report") or {}
        run = common.plain(common.get_item(game, "run", run_id) or
                           {"game": game, "type": "run", "id": run_id, "scenario_id": r.get("scenario_id")})
        sc = common.plain(common.get_item(game, "scenario", run.get("scenario_id", "")) or {})
        verdict = summary["verdict"]
        cls = None
        if verdict == "fail":
            failed = [s["step"] for s in report.get("steps", []) if s.get("result") == "fail"]
            bases = [sc["steps"][i - 1].get("basis") for i in failed if sc and 0 < i <= len(sc["steps"])]
            # 추론한 기대 결과가 실패하면 결함이 아니라 시나리오 확인 필요다.
            cls = "scenario_check_needed" if (not sc or sc.get("status") != "approved" or "inferred" in bases) else "defect_candidate"
        elif verdict in ("blocked", "error"):
            cls = "needs_human"
        if run.get("purpose") == "play":
            cls = None
        key = summary.get("model_key") or run.get("model_key")
        run.update(engine=summary.get("engine") or run.get("engine"), cost_usd=models.cost_usd(key, summary),
                   adaptations=summary.get("adaptations"), total_tokens=summary.get("total_tokens"))
        run.update(state="done", verdict=verdict, classification=cls, summary=report.get("summary"), steps=report.get("steps"),
                   error=summary.get("error"), session_id=sid, evidence_prefix=f"runs/{run_id}/", finished_at=common.now(),
                   **{k: summary.get(k) for k in ("wall_seconds", "model_calls", "model_seconds_total", "actions_total", "input_tokens",
                                                   "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "screenshots")})
        common.put_item(run, bump=False)
        if sc:
            if run.get("purpose") == "trial" or sc.get("status") != "approved":
                sc["trial_run"] = {"run_id": run_id, "verdict": verdict, "at": common.now()}
            if verdict == "pass":
                sc["last_verified_build"], sc["last_pass_run"] = run.get("build") or sc.get("last_verified_build"), run_id
            sc["last_run"] = {"run_id": run_id, "verdict": verdict, "classification": cls, "at": common.now()}
            common.put_item(sc, bump=False)
        results.append({"run_id": run_id, "scenario": run.get("scenario_id"), "verdict": verdict, "classification": cls})
        if cls:
            alerts.append(f"- {run.get('scenario_id')} ({run_id}): {verdict}, {cls}\n  {report.get('summary') or summary.get('error') or ''}")
    if alerts:
        _alert(f"[QA] {game} 세션 {sid}: 확인이 필요한 실행 {len(alerts)}건", "\n".join(alerts))
    stop = remote == 0 and not a.get("keep_running")
    s = common.plain(common.get_item(game, "session", sid) or {"game": game, "type": "session", "id": sid})
    s.update(state="done", finished_at=common.now(), runs=results, remote_sessions=remote, node_stopped=stop,
             command_status=a.get("command_status"))
    common.put_item(s, bump=False)
    return {"runs": results, "remote_sessions": remote, "stop_node": stop, "run_count": len(results)}


def invoke_agent(a):
    """AgentCore Runtime의 에이전트를 부른다. payload는 에이전트의 입력이다."""
    client = boto3.client("bedrock-agentcore", region_name=common.REGION, config=Config(read_timeout=880, retries={"max_attempts": 1}))
    r = client.invoke_agent_runtime(agentRuntimeArn=a.get("runtime_arn") or RUNTIME_ARN, qualifier="DEFAULT",
                                    runtimeSessionId=a.get("runtime_session_id") or f"qa-{uuid.uuid4().hex}-{uuid.uuid4().hex[:8]}",
                                    payload=json.dumps(a["payload"], ensure_ascii=False).encode("utf-8"),
                                    contentType="application/json", accept="application/json")
    raw = r["response"].read().decode("utf-8", "replace")
    try:
        return json.loads(raw)
    except ValueError:
        return {"raw": raw[:20000]}


def curate_session(a):
    """세션의 실행 결과에서 화면, 이동, 지식 노트 후보를 뽑게 한다(탐색과 정리 에이전트)."""
    s = common.plain(common.get_item(a["game"], "session", a["session_id"]) or {})
    out = []
    for r in s.get("runs", []):
        if r["verdict"] not in ("pass", "fail", "blocked"):
            continue
        try:
            res = invoke_agent({"payload": {"mode": "curate", "game": a["game"], "run_id": r["run_id"]}})
            out.append({"run_id": r["run_id"], "registered": res.get("registered"), "result": (res.get("result") or "")[:600]})
        except Exception as e:
            out.append({"run_id": r["run_id"], "error": f"{type(e).__name__}: {e}"})
    return {"curated": out}


def dashboard(a):
    items = [i for i in common.plain(common.list_items(a["game"])) if "type" in i]
    for i in items:
        i.pop("pk", None), i.pop("sk", None), i.pop("task_token", None)
    return {"game": a["game"], "items": items, "edges": common.game_edges(a["game"])}


def export(a):
    """현황 페이지를 만들 자료를 deploy/export.zip으로 묶는다: 게임별 등록부와 그래프, 최근 실행의 마지막 스크린샷."""
    import io
    import zipfile
    buf, shots = io.BytesIO(), 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for game in a["games"]:
            d = dashboard({"game": game})
            runs = sorted((i for i in d["items"] if i["type"] == "run" and i.get("evidence_prefix")), key=lambda i: i["id"])
            for run in runs[-int(a.get("runs", 8)):]:
                r = _s3.list_objects_v2(Bucket=common.BUCKET, Prefix=run["evidence_prefix"])
                keys = sorted(o["Key"] for o in r.get("Contents", []) if o["Key"].endswith("_screen.png"))
                run["shots"] = []
                for k in keys[-int(a.get("shots", 2)):]:
                    name = f"shots/{run['id']}/{k.rsplit('/', 1)[-1]}"
                    z.writestr(name, _s3.get_object(Bucket=common.BUCKET, Key=k)["Body"].read())
                    run["shots"].append(name)
                    shots += 1
            z.writestr(f"{game}.json", json.dumps(d, ensure_ascii=False))
    _s3.put_object(Bucket=common.BUCKET, Key="deploy/export.zip", Body=buf.getvalue())
    return {"key": "deploy/export.zip", "bytes": buf.tell(), "shots": shots}


def export_runs(a):
    """실행들의 결과(result.json)와 스크린샷 모음(frames.jpg)을 한 묶음으로 만든다. session_ids나 run_ids를 준다."""
    import io
    import zipfile
    run_ids = list(a.get("run_ids") or [])
    for sid in a.get("session_ids") or []:
        run_ids += [r["run_id"] for r in (_read_json(f"sessions/{sid}/done.json") or {"runs": []})["runs"]]
    buf, missing = io.BytesIO(), []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rid in run_ids:
            for name in ("result.json", "frames.jpg"):
                try:
                    z.writestr(f"{rid}/{name}", _s3.get_object(Bucket=common.BUCKET, Key=f"runs/{rid}/{name}")["Body"].read())
                except _s3.exceptions.NoSuchKey:
                    missing.append(f"{rid}/{name}")
    key = a.get("key", "deploy/runs.zip")
    _s3.put_object(Bucket=common.BUCKET, Key=key, Body=buf.getvalue())
    return {"key": key, "bytes": buf.tell(), "runs": len(run_ids), "missing": missing}


def tool(a):
    """지식 도구를 Gateway를 거치지 않고 부른다(시험용)."""
    import tools
    return tools.TOOLS[a["tool"]](a.get("args", {}))


ACTIONS = {f.__name__: f for f in (os_setup, os_info, reindex, seed, add_item, review, delete_item, enqueue, list_models, set_model, model_stats,
                                   start_session, hold_session,
                                   resume_session, ingest_session, invoke_agent, curate_session, dashboard, export, export_runs, tool,
                                   cma.cma_api, cma.cma_turn, cma.chat_agent, cma.chat_start, cma.chat_send, cma.chat_confirm,
                                   cma.chat_interrupt, cma.chat_events,
                                   sources.source_list, sources.source_upload_url, sources.source_add, sources.source_set,
                                   sources.kb_build, sources.kb_build_start, sources.build_report, sources.ontology,
                                   play.start_play, play.play_status, play.play, play.play_result, play.stop_play, play.shot_urls)}


def handler(event, context):
    action = event.get("action")
    if action not in ACTIONS:
        return {"error": f"알 수 없는 action: {action}", "actions": sorted(ACTIONS)}
    try:
        res = json.loads(json.dumps(ACTIONS[action](event), ensure_ascii=False, default=str))
    except KeyError as e:
        res = {"error": f"필수 값이 없습니다: {e}"}
    except Exception as e:
        if not event.get("save_as"):
            raise
        res = {"error": f"{type(e).__name__}: {e}"}
    # 오래 걸리는 호출(에이전트 호출 등)은 비동기로 부르고 결과를 등록부의 _system에 남긴다.
    if event.get("save_as"):
        common.put_item({"game": "_system", "type": "call", "id": event["save_as"], "action": action, "result": res}, bump=False)
    return res
