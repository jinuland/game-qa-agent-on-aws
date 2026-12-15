#!/usr/bin/env python3
"""QA 대화 콘솔의 로컬 서버 (데모용).

    QA_PROFILE=<AWS 프로필> python3 console/server.py        # http://127.0.0.1:8787

화면(static/)을 내주고, 화면의 요청을 Lambda qa-kb-ops 호출로 바꿔 준다. AWS 자격 증명은 이 PC의 프로필을 쓴다.
127.0.0.1에서만 듣고, 화면이 쓸 수 있는 액션만 통과시킨다. 게임의 실시간 화면(/api/frame)은 Lambda가 준 S3 주소에서 받아 전한다.
사람이 직접 조작할 때 쓰는 Amazon DCV(/api/tunnel)는 Systems Manager 포트 포워딩으로 이 PC의 포트에 연결한다. 노드에 들어오는 포트는 열지 않는다.
    QA_NODE_INSTANCE=<QA 노드의 인스턴스 id>   DCV 연결에 필요하다 (AWS CLI와 Session Manager 플러그인도 필요) 운영에서는 이 자리에 사내 로그인이 붙은 API Gateway와 Lambda가 온다.
"""
import atexit
import email.utils
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import boto3
import urllib3
from botocore.config import Config

REGION = os.environ.get("QA_REGION", "ap-northeast-2")
FUNCTION = os.environ.get("QA_OPS_FUNCTION", "qa-kb-ops")
PORT = int(os.environ.get("QA_CONSOLE_PORT", "8787"))
USER = os.environ.get("QA_USER") or os.environ.get("USER") or "qa"
GAMES = [g.strip() for g in os.environ.get("QA_GAMES", "supertuxkart").split(",") if g.strip()]
ROOT = Path(__file__).resolve().parent / "static"
MAX_UPLOAD = 20 * 1024 * 1024
# 화면이 부를 수 있는 액션. 삭제는 넣지 않았다. 검토(review)는 사람이 버튼을 눌러 시나리오를 승인하거나 반려하는 것만 통과시킨다.
ALLOWED = {"review", "source_list", "source_add", "source_set", "kb_build_start", "build_report", "ontology",
           "chat_start", "chat_send", "chat_events", "chat_confirm", "chat_interrupt",
           "start_play", "play_status", "stop_play", "shot_urls"}
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
NODE = os.environ.get("QA_NODE_INSTANCE", "")
DCV_PORT = int(os.environ.get("QA_DCV_PORT", "8443"))
TOOL_PATH = os.pathsep.join([os.environ.get("PATH", ""), "/usr/local/bin", "/opt/homebrew/bin", "/usr/local/sessionmanagerplugin/bin"])
_tunnel = None  # DCV로 가는 포트 포워딩 프로세스

_session = boto3.Session(profile_name=os.environ.get("QA_PROFILE") or None, region_name=REGION)
_lambda = _session.client("lambda", config=Config(read_timeout=120, connect_timeout=10, retries={"max_attempts": 1}))


_http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=5, read=10), retries=False)  # S3 연결을 이어서 쓴다
_feed_url: dict = {}   # 세션 id -> (받을 주소, 만든 때). 주소는 10분짜리라 8분마다 새로 받는다.
_feed_seen: dict = {}  # 세션 id -> 가장 최근 프레임이 올라온 때(S3의 Last-Modified)
SESSION_ID = re.compile(r"L\d{8}-\d{6}")


def frame(game: str, sid: str, etag: str | None):
    """실시간 화면 한 장. (상태 코드, 헤더, 내용)을 돌려준다. 화면이 그대로면 304다."""
    key = f"sessions/{sid}/live.jpg"
    url, made = _feed_url.get(sid, (None, 0))
    if not url or time.time() - made > 480:
        url = (call({"action": "shot_urls", "game": game, "keys": [key]}).get("urls") or {}).get(key)
        if not url:
            return 404, {}, b""
        _feed_url[sid] = (url, time.time())
    r = _http.request("GET", url, headers={"If-None-Match": etag} if etag else {})
    if r.status not in (200, 304):
        if r.status == 403:
            _feed_url.pop(sid, None)
        return 404, {}, b""
    def stamp(h):
        t = email.utils.parsedate_to_datetime(r.headers[h]).timestamp() if r.headers.get(h) else None
        return t
    if stamp("Last-Modified"):
        _feed_seen[sid] = stamp("Last-Modified")
    # 얼마나 지난 화면인지는 S3의 시계로 잰다(이 PC의 시계가 틀려도 맞도록)
    age = max(0.0, (stamp("Date") or time.time()) - _feed_seen.get(sid, 0)) if sid in _feed_seen else 0.0
    head = {"ETag": r.headers.get("ETag", ""), "X-Frame-Age": f"{age:.1f}"}
    return r.status, head, r.data if r.status == 200 else b""


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def tunnel(action: str) -> dict:
    """QA 노드의 DCV 포트(8443)를 이 PC의 포트로 잇는다. Systems Manager 포트 포워딩이라 노드의 인바운드 규칙을 열지 않는다."""
    global _tunnel
    url = f"https://localhost:{DCV_PORT}/"
    alive = _tunnel is not None and _tunnel.poll() is None
    if action == "stop":
        if alive:
            _tunnel.terminate()
        _tunnel = None
        return {"open": False}
    if action != "start":
        return {"open": alive and _port_open(DCV_PORT), "url": url}
    if alive and _port_open(DCV_PORT):
        return {"open": True, "url": url}
    if not NODE:
        return {"error": "QA_NODE_INSTANCE에 QA 노드의 인스턴스 id를 넣고 콘솔을 다시 띄워 주세요."}
    aws, plugin = shutil.which("aws", path=TOOL_PATH), shutil.which("session-manager-plugin", path=TOOL_PATH)
    if not aws or not plugin:
        missing = " ".join(n for n, f in (("AWS CLI", aws), ("Session Manager 플러그인", plugin)) if not f)
        return {"error": f"이 PC에 {missing}이(가) 없습니다. 설치한 뒤 다시 눌러 주세요. (macOS: brew install --cask session-manager-plugin)"}
    if alive:
        _tunnel.terminate()
    cmd = [aws, "ssm", "start-session", "--target", NODE, "--document-name", "AWS-StartPortForwardingSession",
           "--parameters", json.dumps({"portNumber": ["8443"], "localPortNumber": [str(DCV_PORT)]}), "--region", REGION]
    if os.environ.get("QA_PROFILE"):
        cmd += ["--profile", os.environ["QA_PROFILE"]]
    _tunnel = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               env=dict(os.environ, PATH=TOOL_PATH))
    for _ in range(40):  # 연결될 때까지 10초쯤 기다린다
        if _tunnel.poll() is not None:
            out = (_tunnel.stdout.read() or "")[-400:]
            _tunnel = None
            return {"error": f"포트 포워딩을 시작하지 못했습니다: {out.strip()}"}
        if _port_open(DCV_PORT):
            return {"open": True, "url": url}
        time.sleep(0.25)
    return {"error": "포트 포워딩이 10초 안에 연결되지 않았습니다. 노드가 켜져 있는지 확인해 주세요."}


atexit.register(lambda: _tunnel and _tunnel.poll() is None and _tunnel.terminate())


def call(payload: dict) -> dict:
    r = _lambda.invoke(FunctionName=FUNCTION, Payload=json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    body = json.loads(r["Payload"].read() or b"{}")
    if r.get("FunctionError"):
        return {"error": (body.get("errorMessage") or "Lambda 오류")[:600]}
    return body


class Handler(BaseHTTPRequestHandler):
    server_version = "qa-console"

    def log_message(self, fmt, *args):
        if args and isinstance(args[0], str) and "/api/" in args[0]:
            return
        super().log_message(fmt, *args)

    def _json(self, code: int, obj) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _local(self) -> bool:
        # 다른 사이트가 이 서버를 부르지 못하게 한다: Host가 이 서버여야 하고, 쓰기 요청에는 화면만 붙이는 헤더가 있어야 한다.
        return self.headers.get("Host") in HOSTS

    def do_HEAD(self):
        self.send_response(200 if self._local() else 403)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if not self._local():
            return self._json(403, {"error": "forbidden"})
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/whoami":
            return self._json(200, {"user": USER, "games": GAMES, "region": REGION, "function": FUNCTION})
        if path == "/api/frame":
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            if self.headers.get("X-QA-Console") != "1" or q.get("game") not in GAMES or not SESSION_ID.fullmatch(q.get("sid", "")):
                return self._json(403, {"error": "forbidden"})
            try:
                code, head, data = frame(q["game"], q["sid"], self.headers.get("If-None-Match"))
            except Exception as e:
                return self._json(502, {"error": f"{type(e).__name__}: {e}"[:300]})
            self.send_response(code)
            for k, v in head.items():
                self.send_header(k, v)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (ROOT / rel).resolve()
        if ROOT not in f.parents and f != ROOT or not f.is_file():
            return self._json(404, {"error": "not found"})
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(f.name)[0] or "application/octet-stream") + ("; charset=utf-8" if f.suffix in (".html", ".js", ".css") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not self._local() or self.headers.get("X-QA-Console") != "1":
            return self._json(403, {"error": "forbidden"})
        url = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            return self._json(413, {"error": "20MB까지 올릴 수 있습니다."})
        body = self.rfile.read(length)
        try:
            if url.path == "/api/call":
                req = json.loads(body or b"{}")
                if req.get("action") not in ALLOWED:
                    return self._json(400, {"error": f"쓸 수 없는 액션: {req.get('action')}"})
                req.pop("save_as", None)
                if req.get("game") not in GAMES:
                    return self._json(400, {"error": f"이 콘솔에 없는 게임: {req.get('game')}"})
                if req["action"] == "review":
                    if req.get("type") != "scenario" or req.get("decision") not in ("approve", "reject"):
                        return self._json(400, {"error": "이 화면에서는 시나리오의 승인과 반려만 할 수 있습니다."})
                    req.pop("patch", None)
                    req["reviewer"] = USER
                return self._json(200, call(req))
            if url.path == "/api/tunnel":
                return self._json(200, tunnel(json.loads(body or b"{}").get("action", "status")))
            if url.path == "/api/upload":
                q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                if q.get("game") not in GAMES:
                    return self._json(400, {"error": f"이 콘솔에 없는 게임: {q.get('game')}"})
                return self._json(200, self._upload(q, body))
            return self._json(404, {"error": "not found"})
        except Exception as e:  # 자격 증명이 없거나 만료된 경우가 가장 흔하다
            return self._json(502, {"error": f"{type(e).__name__}: {e}"[:600]})

    def _upload(self, q: dict, body: bytes) -> dict:
        """파일이나 이미지를 입력으로 올린다: 올릴 주소를 받고, S3에 올리고, 입력으로 등록한다."""
        ctype = self.headers.get("Content-Type") or "application/octet-stream"
        kind = "image" if ctype.startswith("image/") else "file"
        up = call({"action": "source_upload_url", "game": q["game"], "filename": q.get("filename", "upload.bin"), "content_type": ctype,
                   **({"source_id": q["source_id"]} if q.get("source_id") else {})})
        if "url" not in up:
            return up
        put = urllib.request.Request(up["url"], data=body, method="PUT", headers={"Content-Type": ctype})
        with urllib.request.urlopen(put, timeout=120) as resp:
            if resp.status >= 300:
                return {"error": f"S3 올리기 실패 {resp.status}"}
        return call({"action": "source_add", "game": q["game"], "kind": kind, "source_id": up["source_id"], "key": up["key"],
                     "title": q.get("title") or q.get("filename"), "filename": q.get("filename"), "media_type": ctype, "added_by": USER})


if __name__ == "__main__":
    print(f"QA 대화 콘솔: http://127.0.0.1:{PORT}  (Lambda {FUNCTION}, {REGION}, 프로필 {os.environ.get('QA_PROFILE') or '기본'})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
