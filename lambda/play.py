"""켜 둔 게임에 지시를 한 줄씩 보내는 실행 (지시형).

start_play가 QA 세션(Step Functions)을 라이브로 시작한다. 노드의 세션 실행기는 큐의 open 작업을 받으면 게임을 켜고,
stop 작업이 오거나 한동안 지시가 없을 때까지 끝내지 않는다. play는 지시 하나를 스텝 하나짜리 실행으로 큐에 넣고,
실행 에이전트(게임 설정에서 고른 모델)가 지금 화면에서 이어서 조작한 결과를 S3의 runs/<실행 id>/에서 읽는다.
"""
import json
import os
import time
import uuid

import boto3

import common
import kb
import models

_s3 = boto3.client("s3", region_name=common.REGION)
_sqs = boto3.client("sqs", region_name=common.REGION)
_sfn = boto3.client("stepfunctions", region_name=common.REGION)
SFN_ARN = os.environ.get("SFN_ARN", "")
IDLE_MINUTES = 20
PLAY_STEP_EXPECTED = "지시한 조작이 수행되고 그 결과가 화면에 보인다. 조작 뒤에 화면에 무엇이 보이는지 구체적으로 보고한다."
PLAY_PRECONDITION = ("게임은 이미 켜져 있다. 지금 화면에서 이어서 한다. 게임을 다시 시작하거나 끄지 않는다. "
                     "지시한 것만 하고, 지시에 없는 조작은 하지 않는다.")


def _read(key):
    try:
        return json.loads(_s3.get_object(Bucket=common.BUCKET, Key=key)["Body"].read())
    except Exception:
        return None


def _send(game, body, dedup):
    _sqs.send_message(QueueUrl=common.QUEUE_URL, MessageBody=json.dumps(body, ensure_ascii=False),
                      MessageGroupId=game, MessageDeduplicationId=dedup)


def _live(game):
    """게임의 라이브 세션 가운데 끝나지 않은 가장 최근 것."""
    ss = [s for s in common.plain(common.list_items(game, "session")) if s.get("live") and s.get("state") not in ("done", "failed")]
    return sorted(ss, key=lambda s: s.get("created_at", ""))[-1] if ss else None


def _shots(prefix, last=2):
    r = _s3.list_objects_v2(Bucket=common.BUCKET, Prefix=prefix)
    keys = sorted(o["Key"] for o in r.get("Contents", []) if o["Key"].endswith(".png"))
    return keys[-last:]


def _refresh(s):
    """노드가 S3에 쓰는 상태 파일로 세션 항목을 맞춘다."""
    sid = s["id"]
    if _read(f"sessions/{sid}/done.json"):
        new = "done"
    else:
        st = _read(f"sessions/{sid}/status.json") or {}
        # 끄는 중에는 노드의 상태 파일이 아직 live여도 되돌리지 않는다
        new = "live" if st.get("state") == "live" and st.get("game_ready") and s.get("state") != "stopping" else s.get("state")
        if st.get("last_shot"):
            s["last_shot"] = st["last_shot"]
        if st.get("feed"):
            s["feed"] = st["feed"]
    if new != s.get("state"):
        s["state"] = new
        common.put_item(s, bump=False)
    return s


def start_play(a):
    """노드를 켜고 게임을 실행한다. 켜지는 데 몇 분이 걸린다. 켜져 있는 동안 노드 요금이 든다.

    record가 참이면 세션 동안의 화면을 모아 sessions/<세션 id>/recording.zip으로 남긴다."""
    game = a["game"]
    cur = _live(game)
    if cur:
        cur = _refresh(cur)
        if cur["state"] != "done":
            return {"session_id": cur["id"], "state": cur["state"], "note": "이미 켜져 있거나 켜지는 중입니다."}
    cfg = kb.game_config(game)
    if not cfg.get("launch"):
        return {"error": f"게임 {game}의 설정에 실행 명령(launch)이 없습니다."}
    sid = "L" + time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    _send(game, {"control": "open", "session_id": sid, "game": game, "launch": cfg["launch"], "idle_minutes": IDLE_MINUTES,
                 "record": bool(a.get("record"))}, f"{sid}-open")
    inp = {"session_id": sid, "game": game, "manual_gate": False, "keep_running": False, "curate": False}
    common.put_item({"game": game, "type": "session", "id": sid, "state": "starting", "live": True, "input": inp,
                     "started_by": a.get("started_by", "chat")})
    _sfn.start_execution(stateMachineArn=SFN_ARN, name=sid, input=json.dumps(inp))
    return {"session_id": sid, "state": "starting",
            "note": f"노드를 켜고 게임을 실행합니다. 보통 3~5분 걸립니다. play_status로 준비됐는지 확인하세요. 지시가 {IDLE_MINUTES}분 동안 없으면 스스로 끝납니다."}


def play_status(a):
    s = _live(a["game"])
    if not s:
        return {"state": "off", "note": "켜진 게임이 없습니다. start_play로 켭니다."}
    s = _refresh(s)
    return {"session_id": s["id"], "state": s["state"], "last_shot": s.get("last_shot"), "started_at": s.get("created_at"),
            "feed": s.get("feed") if s["state"] == "live" else None,
            "plays": s.get("plays", [])[-8:]}


def play(a):
    """켜 둔 게임에 지시 하나를 보낸다. 실행 에이전트가 지금 화면에서 조작하고 관찰을 돌려준다."""
    game, text = a["game"], (a.get("instruction") or "").strip()
    if not text:
        return {"error": "instruction이 비어 있습니다."}
    hit = common.human_only_hit(text)
    if hit:
        return {"error": f"'{hit}'에 관한 조작은 사람만 합니다. 지시로 보낼 수 없습니다."}
    s = _live(game)
    s = _refresh(s) if s else None
    if not s or s["state"] != "live":
        return {"state": (s or {}).get("state", "off"), "error": "게임이 아직 준비되지 않았습니다. play_status가 live가 된 뒤에 지시하세요."}
    cfg = kb.game_config(game)
    name, source = kb.pick_model(cfg, "play", a.get("model"))
    spec = models.resolve(name)
    if spec is None:
        return {"error": f"모르는 모델입니다: {name}"}
    run_id = f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-PLAY-{uuid.uuid4().hex[:4]}"
    job = {"run_id": run_id, "game": game, "purpose": "play", "build": cfg.get("build"),
           "scenario": {"id": "PLAY", "title": text[:80], "precondition": PLAY_PRECONDITION,
                        "steps": [{"action": text, "expected": PLAY_STEP_EXPECTED}], "knowledge": None},
           "knowledge": kb.approved_knowledge(game), "launch": cfg.get("launch"),
           "model": spec["model_id"], "engine": spec["engine"], "model_key": spec["key"], "coords": spec.get("coords"),
           "request_fields": spec.get("request_fields"), "effort": cfg.get("effort", "low"), "max_turns": int(a.get("max_turns", 16)),
           "fresh_start": False}
    common.put_item({"game": game, "type": "run", "id": run_id, "scenario_id": "PLAY", "scenario_title": text[:120], "instruction": text,
                     "purpose": "play", "state": "queued", "verdict": "queued", "requested_by": a.get("requested_by", "chat"),
                     "build": cfg.get("build"), "model": job["model"], "model_key": spec["key"], "model_source": source,
                     "engine": spec["engine"], "session_id": s["id"]})
    _send(game, job, run_id)
    s["plays"] = (s.get("plays") or [])[-30:] + [{"run_id": run_id, "instruction": text[:200], "at": common.now()}]
    common.put_item(s, bump=False)
    return play_result({"game": game, "run_id": run_id, "wait_seconds": a.get("wait_seconds", 45)})


def play_result(a):
    """지시의 결과. 아직 실행 중이면 state가 running이다. wait_seconds만큼 기다린다(최대 50초)."""
    game, run_id = a["game"], a["run_id"]
    deadline = time.time() + min(int(a.get("wait_seconds", 0)), 50)
    while True:
        summary = _read(f"runs/{run_id}/result.json")
        if summary or time.time() >= deadline:
            break
        time.sleep(3)
    if not summary:
        return {"state": "running", "run_id": run_id, "note": "아직 실행 중입니다. 잠시 뒤 play_result로 다시 확인하세요."}
    report = summary.get("report") or {}
    run = common.plain(common.get_item(game, "run", run_id) or {"game": game, "type": "run", "id": run_id, "purpose": "play"})
    if run.get("state") != "done":
        run.update(state="done", verdict=summary.get("verdict"), summary=report.get("summary"), steps=report.get("steps"),
                   error=summary.get("error"), evidence_prefix=f"runs/{run_id}/", finished_at=common.now(),
                   cost_usd=models.cost_usd(summary.get("model_key") or run.get("model_key"), summary),
                   **{k: summary.get(k) for k in ("wall_seconds", "model_calls", "actions_total", "input_tokens", "output_tokens", "screenshots")})
        common.put_item(run, bump=False)
    shots = _shots(f"runs/{run_id}/")
    return {"state": "done", "run_id": run_id, "verdict": summary.get("verdict"), "summary": report.get("summary"),
            "steps": report.get("steps"), "error": summary.get("error"), "seconds": summary.get("wall_seconds"),
            "model_calls": summary.get("model_calls"), "screenshots": shots,
            "note": "관찰은 실행 에이전트가 화면에서 본 것입니다. 시나리오 스텝의 근거로 쓸 때 evidence에 이 run_id를 적으세요."}


def stop_play(a):
    """게임을 끄고 노드를 중지하게 한다."""
    s = _live(a["game"])
    if not s:
        return {"state": "off"}
    _send(a["game"], {"control": "stop", "session_id": s["id"]}, f"{s['id']}-stop-{uuid.uuid4().hex[:4]}")
    s["state"] = "stopping"
    common.put_item(s, bump=False)
    return {"session_id": s["id"], "state": "stopping", "note": "세션 실행기가 끝나면 QA 세션이 결과를 반영하고 노드를 중지합니다."}


def shot_urls(a):
    """스크린샷을 화면에 보여 줄 주소(10분). runs/와 sessions/ 아래의 그림만."""
    out = {}
    for k in (a.get("keys") or [])[:12]:
        if k.startswith(("runs/", "sessions/")) and k.endswith((".png", ".jpg")):
            out[k] = _s3.generate_presigned_url("get_object", Params={"Bucket": common.BUCKET, "Key": k}, ExpiresIn=600)
    return {"urls": out}
