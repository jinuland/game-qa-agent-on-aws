"""QA 시나리오 에이전트. Amazon Bedrock AgentCore Runtime에서 돈다.

요청 한 건이 세션 하나다. AgentCore Gateway의 지식 도구(MCP)로 등록부를 읽고 초안을 등록하며,
모델은 Amazon Bedrock의 Claude를 실행 역할의 자격 증명으로 부른다. 게임 화면은 조작하지 않는다.

입력(JSON):
  {"mode": "generate", "game": "supertuxkart", "request": "우편함 쪽 테스트를 만들어 줘", "trial": false}
  {"mode": "curate", "game": "supertuxkart", "run_id": "..."}        실행 결과에서 화면, 이동, 지식 노트 후보를 뽑는다
  {"mode": "formalize", "game": "supertuxkart", "text": "...", "author": "..."}  사람이 쓴 글을 시나리오 형식으로 정리한다
  {"prompt": "..."}                                                    자유 요청 (콘솔의 시험 화면)

AgentCore Runtime의 HTTP 규약대로 8080 포트에서 POST /invocations와 GET /ping을 받는다.
"""
import itertools
import json
import os
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config

REGION = os.environ.get("QA_REGION") or os.environ.get("AWS_REGION") or "ap-northeast-2"
GATEWAY_URL = os.environ.get("GATEWAY_URL", "")
MODEL = os.environ.get("MODEL_ID", "global.anthropic.claude-opus-5-5")
EFFORT = os.environ.get("EFFORT", "medium")
AGENT_NAME = os.environ.get("AGENT_NAME", "qa_scenario_agent")
MAX_TURNS = int(os.environ.get("MAX_TURNS", "30"))

SYSTEM = """당신은 게임 QA 팀의 시나리오 담당 에이전트입니다. QA 지식 저장소의 도구로 테스트 시나리오와 지식을 찾고, 초안을 써서 등록합니다. 게임 화면을 직접 조작하지는 않습니다. 화면 조작은 QA 노드의 실행 에이전트가 하고, 그 결과가 저장소에 실행 결과로 남습니다.

저장소에 있는 것
- scenario(시나리오), note(지식 노트), screen(화면), transition(화면 이동), run(실행 결과), defect(결함), review(검토 기록)
- 상태: draft(초안), approved(승인), needs_recheck(재검증 필요), retired(폐기). 에이전트가 등록한 것은 항상 초안이고 승인은 사람이 합니다.
- 노드 id는 "종류:id"입니다. 예: screen:title, scenario:TC-03, feature:story-skip

시나리오를 만드는 순서
1. 대상을 정합니다. 요청에 대상이 있으면 그것을 씁니다. 없으면 graph_query의 coverage_gaps(시나리오가 없는 화면과 이동)와 defect_hotspots에서 고릅니다.
2. 대상 주변의 사실을 모읍니다. 화면의 요소와 설명(get_item), 들어오고 나가는 이동(graph_query neighbors), 그 화면에 연결된 지식 노트(notes_for), 관련 실행 결과입니다.
3. 비슷한 승인 시나리오와 검토 기록을 search_knowledge로 찾습니다. 승인된 것은 형식과 기대 수준의 예시이고, 검토 기록의 반려와 수정 사유는 피해야 할 것입니다.
4. 초안을 씁니다. 스텝마다 action, expected, basis를 적습니다. basis는 observed(실행 결과나 화면 기록에서 실제로 확인된 동작), inferred(화면에서 추론), doc(기획 문서) 중 하나입니다. 근거가 된 실행이나 화면의 id를 evidence에 적습니다.
5. 중복을 봅니다. 같은 것을 검증하는 시나리오가 이미 있으면 새로 만들지 않습니다. 고칠 점이 있으면 새 id의 초안으로 올리고 derived_from에 원래 id를 적습니다.
6. register_draft로 등록합니다. 결과의 similar_existing에 거의 같은 항목이 나오면 보고에 적습니다.
7. 요청에 시험 실행이 있을 때만 request_run을 purpose trial로 부릅니다.

지킬 것
- 저장소에 근거가 없는 화면이나 동작을 지어내지 않습니다. 근거가 부족하면 만들 수 있는 만큼만 만들고, 부족한 것을 보고에 적습니다.
- 기대 결과는 화면에서 확인할 수 있는 것으로 씁니다(표시되는 글자, 수치, 화면 전환).
- 추론한 기대 결과를 observed로 적지 않습니다. 추론이 실패하면 결함이 아니라 시나리오 확인 대상이 됩니다.
- 사람만 정하는 화면(약관 동의, 결제와 구매, 계정 생성과 로그인, 닉네임 같은 되돌릴 수 없는 입력)은 조작하는 스텝을 쓰지 않고, 처리 방법을 지식 노트로 쓰지도 않습니다.
- 도구가 오류를 돌려주면 내용을 읽고 고쳐서 다시 부릅니다. 같은 오류가 두 번 나면 멈추고 보고합니다.

보고는 한국어로 짧게 씁니다. 등록한 항목의 id와 제목, 근거로 쓴 것, 사람이 확인해야 할 점을 적습니다. 등록하지 못한 것이 있으면 이유를 적습니다."""

MODES = {
    "generate": """게임 {game}의 테스트 시나리오 초안을 만들어 등록하세요.

요청: {request}

register_draft의 origin은 "{origin}", agent는 "{agent}"로 주세요. {trial}""",
    "curate": """게임 {game}의 실행 {run_id}의 결과를 읽고 지식으로 정리하세요.

1. get_evidence로 판정과 스텝별 관찰을 읽습니다. get_item으로 그 실행의 시나리오도 읽습니다.
2. 관찰에 나온 화면 중 저장소에 없는 것을 screen 초안으로 등록합니다. 먼저 search_knowledge(types: screen)와 list_items로 이미 있는지 확인하고, 있으면 등록하지 않습니다. id는 영문 소문자와 하이픈으로 짓습니다.
3. 관찰에서 화면 사이의 이동이 확인되면 transition 초안으로 등록합니다(from, to, action). 이미 있는 이동은 등록하지 않습니다.
4. 실행이 막혔거나 헤맨 곳이 있고, 다음 실행에 도움이 될 처리 방법이 관찰에 드러나 있으면 note 초안으로 등록합니다(applies_to에 화면, origin_run에 실행 id).
5. 시나리오의 passes_through가 비어 있고 지나간 화면이 분명하면 보고에 적습니다(시나리오는 고치지 않습니다).

관찰에 없는 것은 쓰지 않습니다. register_draft의 origin은 "curate", agent는 "{agent}"로 주세요. 등록할 것이 없으면 없다고 보고하세요.""",
    "formalize": """QA 담당자({author})가 게임 {game}에 대해 쓴 글을 테스트 시나리오 형식으로 정리해 초안으로 등록하세요.

글:
{text}

- 사전 조건, 스텝(action), 기대 결과(expected)로 나눕니다. 글에 있는 기대 결과의 basis는 doc, 글에 없어 채운 것은 inferred로 적습니다.
- 비슷한 기존 시나리오를 search_knowledge로 찾아 보고에 알려 줍니다.
- 시작 화면이 저장소에 있으면 graph_query path로 타이틀 같은 시작 화면에서 사전 조건 화면까지의 경로를 찾아 precondition에 적습니다.
- item에 requested_by: "{author}"를 넣고, register_draft의 origin은 "written", agent는 "{agent}"로 주세요.""",
}


# ---- AgentCore Gateway (MCP) ----

_session = boto3.Session(region_name=REGION)
_ids = itertools.count(1)


def mcp(method: str, params: dict | None = None) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params or {}}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    req = AWSRequest(method="POST", url=GATEWAY_URL, data=body, headers=headers)
    SigV4Auth(_session.get_credentials().get_frozen_credentials(), "bedrock-agentcore", REGION).add_auth(req)
    http = urllib.request.Request(GATEWAY_URL, data=body, method="POST", headers=dict(req.headers))
    try:
        with urllib.request.urlopen(http, timeout=120) as resp:
            raw, ctype = resp.read().decode("utf-8"), resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Gateway {e.code}: {e.read().decode('utf-8', 'replace')[:500]}") from None
    if "text/event-stream" in ctype:
        data = [line[5:].strip() for line in raw.splitlines() if line.startswith("data:")]
        raw = data[-1] if data else "{}"
    msg = json.loads(raw)
    if "error" in msg:
        raise RuntimeError(f"Gateway 오류: {json.dumps(msg['error'], ensure_ascii=False)[:500]}")
    return msg.get("result", {})


def load_tools() -> list[dict]:
    mcp("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": AGENT_NAME, "version": "0.1"}})
    tools, cursor = [], None
    while True:
        res = mcp("tools/list", {"cursor": cursor} if cursor else {})
        tools += res.get("tools", [])
        cursor = res.get("nextCursor")
        if not cursor:
            break
    return [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["inputSchema"]} for t in tools]


def call_tool(name: str, args: dict) -> tuple[str, bool]:
    try:
        res = mcp("tools/call", {"name": name, "arguments": args})
    except Exception as e:
        return f"{type(e).__name__}: {e}", True
    text = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    return text or json.dumps(res, ensure_ascii=False), bool(res.get("isError"))


# ---- 모델 호출과 도구 반복 ----

_bedrock = _session.client("bedrock-runtime", config=Config(read_timeout=600, retries={"max_attempts": 3, "mode": "adaptive"}))


def build_task(p: dict) -> str:
    mode = p.get("mode") or ("generate" if p.get("request") else "chat")
    if mode == "chat" or mode not in MODES:
        text = p.get("prompt") or p.get("request") or json.dumps(p, ensure_ascii=False)
        game = f"\n\n게임: {p['game']}" if p.get("game") else ""
        return f"{text}{game}\n\nregister_draft를 쓸 때 agent는 \"{AGENT_NAME}\"로 주세요."
    return MODES[mode].format(
        game=p.get("game", ""), request=p.get("request", "시나리오가 없는 화면과 이동을 찾아 초안을 만드세요."),
        origin=p.get("origin", "request" if p.get("request") else "explore"), agent=AGENT_NAME,
        trial="등록한 초안을 request_run으로 시험 실행 큐에 넣으세요." if p.get("trial") else "시험 실행은 요청하지 마세요.",
        run_id=p.get("run_id", ""), author=p.get("author", "QA 담당자"), text=p.get("text", ""))


def run(payload: dict) -> dict:
    started = time.time()
    tools = load_tools()
    messages = [{"role": "user", "content": build_task(payload)}]
    usage = {"input_tokens": 0, "output_tokens": 0}
    registered, tool_calls, final, error = [], [], "", None
    for turn in range(1, MAX_TURNS + 1):
        body = {"anthropic_version": "bedrock-2023-05-31", "max_tokens": 16000, "system": SYSTEM, "messages": messages,
                "tools": tools, "thinking": {"type": "adaptive"}, "output_config": {"effort": EFFORT}}
        resp = json.loads(_bedrock.invoke_model(modelId=MODEL, body=json.dumps(body, ensure_ascii=False))["body"].read())
        for k in usage:
            usage[k] += resp.get("usage", {}).get(k, 0)
        content, stop = resp.get("content", []), resp.get("stop_reason")
        messages.append({"role": "assistant", "content": content})  # 생각 블록을 포함해 받은 그대로 돌려보낸다
        text = "\n".join(b["text"] for b in content if b.get("type") == "text").strip()
        if text:
            final = text
        if stop == "refusal":
            error = "모델이 요청을 거절했습니다."
            break
        if stop == "max_tokens":
            error = "응답이 max_tokens에서 잘렸습니다."
            break
        uses = [b for b in content if b.get("type") == "tool_use"]
        if not uses:
            if stop == "pause_turn":
                continue
            break
        results = []
        for b in uses:
            out, is_error = call_tool(b["name"], b.get("input") or {})
            short = b["name"].split("___", 1)[-1]
            tool_calls.append({"tool": short, "error": is_error or '"error"' in out[:200]})
            if short == "register_draft":
                try:
                    reg = json.loads(out).get("registered")
                    if reg:
                        registered.append(reg)
                except ValueError:
                    pass
            results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out[:60000], "is_error": is_error})
        messages.append({"role": "user", "content": results})
    else:
        error = f"최대 반복 횟수({MAX_TURNS})에 도달했습니다."
    return {"result": final, "registered": registered, "tool_calls": tool_calls, "turns": turn, "usage": usage,
            "model": MODEL, "seconds": round(time.time() - started, 1), "error": error}


# ---- AgentCore Runtime HTTP 규약 ----

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/ping"):
            self._send(200, {"status": "Healthy"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.startswith("/invocations"):
            self._send(404, {"error": "not found"})
            return
        try:
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
            payload = json.loads(raw or b"{}")
            if isinstance(payload, str):
                payload = {"prompt": payload}
            self._send(200, run(payload))
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    print(f"{AGENT_NAME} 시작: model={MODEL} region={REGION} gateway={GATEWAY_URL}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
