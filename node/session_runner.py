"""QA 노드의 세션 실행기. 로그인된 화면 세션에서 돌면서 작업 큐(SQS)를 비운다.

    pythonw runner.py <로그> session_runner.py <세션 id>

작업 하나는 시나리오 한 건이다. 실행은 작업의 engine에 따라 qa_agent.py(Claude 전용 computer use 도구)나
qa_agent_converse.py(Converse API와 직접 정의한 도구, 모델 공통)의 run_test가 맡고,
결과와 스크린샷을 S3의 runs/<실행 id>/에 올린다. 큐가 비면 sessions/<세션 id>/done.json을 올리고 끝난다.

라이브 모드(대화로 테스트 만들기): 큐에서 {"control": "open"} 작업을 받으면 게임을 켜고,
큐가 비어도 끝내지 않는다. 지시 하나가 스텝 하나짜리 작업으로 오고, 게임을 켜 둔 채 지금 화면에서 이어서 돈다.
{"control": "stop"}이 오거나 idle_minutes 동안 작업이 없으면 끝난다.
라이브 모드에서는 화면을 약 0.3초마다 sessions/<세션 id>/live.jpg로 올린다(LiveFeed). 콘솔이 이것을 받아 실시간 화면으로 보여 준다.
노드에 들어오는 포트를 열지 않고 화면을 보여 주려는 것이다.
등록부에는 쓰지 않는다. 등록부 반영은 세션이 끝난 뒤 Lambda(ops.ingest_session)가 한다.
"""
import argparse
import ctypes
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import boto3
from anthropic import AnthropicBedrock

import qa_agent
import qa_agent_converse

REGION = "ap-northeast-2"
ACCOUNT = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
QUEUE_URL = f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/qa-jobs.fifo"
BUCKET = f"qa-windows-gpu-test-{ACCOUNT}-apne2"
RUNS = Path(r"C:\qa-test\runs")
STATE = Path(r"C:\qa-test\state")
EMPTY_POLLS = 2  # 연속으로 이만큼 비어 있으면 큐가 비었다고 본다

sqs = boto3.client("sqs", region_name=REGION)
s3 = boto3.client("s3", region_name=REGION)


class Game:
    """실행 명령이 같은 작업끼리는 게임을 켜 둔 채 이어서 돌린다."""

    def __init__(self):
        self.launch, self.proc, self.saved = None, None, set()

    def ensure(self, launch: dict | None, fresh: bool = False) -> None:
        """fresh면 게임을 껐다 켜고, launch에 state_dir이 있으면 세션 처음의 상태로 되돌린 뒤 켠다."""
        if not fresh and launch == self.launch and (self.proc is None or self.proc.poll() is None):
            return
        self.close()
        self.launch = launch
        if launch:
            if fresh and launch.get("state_dir"):
                self.restore(os.path.expandvars(launch["state_dir"]))
            self.proc = subprocess.Popen(launch["command"], cwd=launch.get("cwd"))
            time.sleep(launch.get("wait_seconds", 20))

    def restore(self, state_dir: str) -> None:
        """게임 설정 폴더를 세션에서 처음 봤을 때의 내용으로 되돌린다(모든 실행이 같은 상태에서 시작하도록)."""
        src = Path(state_dir)
        keep = STATE / src.name
        if state_dir not in self.saved:
            self.saved.add(state_dir)
            if src.is_dir():
                shutil.rmtree(keep, ignore_errors=True)
                shutil.copytree(src, keep)
            return
        if keep.is_dir():
            time.sleep(1)
            shutil.rmtree(src, ignore_errors=True)
            shutil.copytree(keep, src, dirs_exist_ok=True)

    def close(self) -> None:
        if self.proc is not None and self.proc.poll() is None and (self.launch or {}).get("kill_on_exit", True):
            subprocess.run(["taskkill", "/PID", str(self.proc.pid)], capture_output=True)
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True)
        self.proc = None


def upload(folder: Path, prefix: str) -> int:
    n = 0
    for f in folder.rglob("*"):
        if f.is_file():
            s3.upload_file(str(f), BUCKET, f"{prefix}/{f.relative_to(folder).as_posix()}")
            n += 1
    return n


def contact_sheet(folder: Path, cols: int = 4, width: int = 480) -> None:
    """실행의 스크린샷을 순서대로 한 장에 모은다(frames.jpg). 사람이 실행 하나를 한눈에 훑어볼 때 쓴다."""
    from PIL import Image, ImageDraw
    files = sorted(folder.glob("[0-9][0-9][0-9]_*.png"))
    if not files:
        return
    thumbs = []
    for f in files:
        with Image.open(f) as im:
            im = im.convert("RGB")
            im.thumbnail((width, width))
            ImageDraw.Draw(im).rectangle((0, 0, 92, 15), fill=(0, 0, 0))
            ImageDraw.Draw(im).text((3, 2), f.stem[:14], fill=(255, 255, 255))
            thumbs.append(im)
    h = max(t.height for t in thumbs)
    sheet = Image.new("RGB", (cols * width, -(-len(thumbs) // cols) * h), (40, 40, 40))
    for i, t in enumerate(thumbs):
        sheet.paste(t, ((i % cols) * width, (i // cols) * h))
    sheet.save(folder / "frames.jpg", quality=70)


def put_json(key: str, obj) -> None:
    s3.put_object(Bucket=BUCKET, Key=key, Body=json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"),
                  ContentType="application/json")


def live_shot(session_id: str, n: int) -> str | None:
    """지금 화면을 찍어 sessions/<세션 id>/live_<n>.png로 올린다. 대화 화면이 게임 화면을 보여 줄 때 쓴다."""
    try:
        from PIL import ImageGrab
        path = RUNS / f"live-{session_id}.png"
        img = ImageGrab.grab()
        img.thumbnail((1280, 1280))
        img.save(path)
        key = f"sessions/{session_id}/live_{n:03d}.png"
        s3.upload_file(str(path), BUCKET, key)
        return key
    except Exception:
        traceback.print_exc()
        return None


class LiveFeed(threading.Thread):
    """화면을 주기마다 찍어 sessions/<세션 id>/live.jpg에 덮어쓴다. 화면이 그대로면 5초에 한 번만 올린다(살아 있다는 표시).

    마우스 위치에 주황색 고리를 그린다. 화면 캡처에는 마우스 커서가 찍히지 않아서, 보는 사람이 에이전트가 어디를 누르는지 알 수 없기 때문이다.
    """
    WIDTH, QUALITY, HEARTBEAT = 1280, 60, 5.0

    def __init__(self, session_id: str, interval: float = 0.3, record: bool = False):
        super().__init__(daemon=True)
        self.key, self.interval = f"sessions/{session_id}/live.jpg", interval
        # record면 바뀐 프레임을 모아 두었다가 끝날 때 sessions/<세션 id>/recording.zip으로 올린다(파일 이름이 시작부터 지난 밀리초)
        self.rec_dir, self.rec_key, self.began = (RUNS / f"rec-{session_id}") if record else None, f"sessions/{session_id}/recording.zip", time.time()
        if self.rec_dir:
            self.rec_dir.mkdir(parents=True, exist_ok=True)
        self.halt, self.frames, self.failed, self.spent = threading.Event(), 0, False, 0.0

    def frame(self) -> bytes:
        from PIL import Image, ImageDraw, ImageGrab
        img = ImageGrab.grab().convert("RGB")
        k = min(1.0, self.WIDTH / img.width)
        if k < 1:
            img = img.resize((round(img.width * k), round(img.height * k)), Image.BILINEAR)
        pt = (ctypes.c_long * 2)()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            x, y = pt[0] * k, pt[1] * k
            d = ImageDraw.Draw(img)
            d.ellipse((x - 13, y - 13, x + 13, y + 13), outline=(20, 20, 20), width=5)
            d.ellipse((x - 12, y - 12, x + 12, y + 12), outline=(255, 140, 0), width=3)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=self.QUALITY)
        return buf.getvalue()

    def run(self) -> None:
        last, sent = None, 0.0
        while not self.halt.is_set():
            t0 = time.time()
            try:
                data = self.frame()
                digest = hashlib.md5(data).digest()
                if self.rec_dir and digest != last:
                    (self.rec_dir / f"{int((t0 - self.began) * 1000):08d}.jpg").write_bytes(data)
                if digest != last or t0 - sent >= self.HEARTBEAT:
                    s3.put_object(Bucket=BUCKET, Key=self.key, Body=data, ContentType="image/jpeg", CacheControl="no-store")
                    last, sent, self.frames, self.spent = digest, t0, self.frames + 1, self.spent + time.time() - t0
            except Exception:
                if not self.failed:  # 같은 오류로 로그를 채우지 않는다
                    self.failed = True
                    traceback.print_exc()
            self.halt.wait(max(0.05, self.interval - (time.time() - t0)))

    def stop(self) -> None:
        self.halt.set()
        self.join(timeout=5)
        print(f"=== live feed {self.frames} frames, {self.spent / max(self.frames, 1):.3f}s per upload", flush=True)
        if self.rec_dir:
            try:
                zip_path = shutil.make_archive(str(self.rec_dir), "zip", self.rec_dir)
                s3.upload_file(zip_path, BUCKET, self.rec_key)
                print(f"=== recording {self.rec_key} {len(list(self.rec_dir.glob('*.jpg')))} frames", flush=True)
            except Exception:
                traceback.print_exc()


def main() -> int:
    session_id = sys.argv[1]
    client = AnthropicBedrock(aws_region=REGION)
    brt = qa_agent_converse.client(REGION)
    game, done, empty = Game(), [], 0
    live, idle, deadline, shots, feed = False, 0, 0.0, 0, None
    try:
        while True:
            r = sqs.receive_message(QueueUrl=QUEUE_URL, MaxNumberOfMessages=1, WaitTimeSeconds=10, VisibilityTimeout=1800)
            if not r.get("Messages"):
                if live:
                    if time.time() > deadline:
                        print("=== live idle timeout", flush=True)
                        break
                    continue
                empty += 1
                if empty >= EMPTY_POLLS:
                    break
                continue
            empty = 0
            msg = r["Messages"][0]
            job = json.loads(msg["Body"])
            if job.get("control"):
                sqs.delete_message(QueueUrl=QUEUE_URL, ReceiptHandle=msg["ReceiptHandle"])
                print(f"=== control {job['control']}", flush=True)
                if job["control"] == "stop":
                    break
                if job["control"] == "open":
                    live, idle = True, int(job.get("idle_minutes", 20)) * 60
                    game.ensure(job.get("launch"))
                    deadline, shots = time.time() + idle, shots + 1
                    if feed is None:
                        feed = LiveFeed(session_id, record=bool(job.get("record")))
                        feed.start()
                    put_json(f"sessions/{session_id}/status.json", {"state": "live", "game_ready": True, "runs": done, "feed": feed.key,
                                                                    "last_shot": live_shot(session_id, shots)})
                continue
            run_id, test = job["run_id"], job["scenario"]
            out_dir = RUNS / run_id
            out_dir.mkdir(parents=True, exist_ok=True)
            print(f"=== {run_id} {test['id']} {test['title']}", flush=True)
            entry = {"run_id": run_id, "scenario_id": test["id"]}
            try:
                game.ensure(job.get("launch"), fresh=bool(job.get("fresh_start")))
                args = argparse.Namespace(model=job["model"], effort=job["effort"], max_turns=job["max_turns"], coords=job.get("coords"),
                                          request_fields=job.get("request_fields"))
                if job.get("engine") == "converse":
                    summary = qa_agent_converse.run_test(brt, test, args, out_dir, job.get("knowledge") or None)
                else:
                    summary = qa_agent.run_test(client, test, args, out_dir, job.get("knowledge") or None)
                    summary["engine"] = "anthropic"
                summary.update(run_id=run_id, session_id=session_id, purpose=job.get("purpose"), build=job.get("build"),
                               model_key=job.get("model_key"), fresh_start=bool(job.get("fresh_start")))
                (out_dir / "result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
                entry["verdict"] = summary["verdict"]
                print(f"=== {run_id} {summary['verdict']} ({summary['model_calls']}회 호출, {summary['wall_seconds']}초)", flush=True)
            except Exception as e:
                traceback.print_exc()
                entry.update(verdict="error", error=f"{type(e).__name__}: {e}")
            try:
                contact_sheet(out_dir)
            except Exception:
                traceback.print_exc()
            entry["files"] = upload(out_dir, f"runs/{run_id}")
            sqs.delete_message(QueueUrl=QUEUE_URL, ReceiptHandle=msg["ReceiptHandle"])
            done.append(entry)
            if live:
                deadline, shots = time.time() + idle, shots + 1
                put_json(f"sessions/{session_id}/status.json", {"state": "live", "game_ready": True, "runs": done, "feed": feed and feed.key,
                                                                "last_shot": live_shot(session_id, shots)})
            else:
                put_json(f"sessions/{session_id}/status.json", {"state": "running", "runs": done})
    finally:
        if feed is not None:
            feed.stop()
        game.close()
        put_json(f"sessions/{session_id}/done.json", {"session_id": session_id, "runs": done, "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        (RUNS / f"session-{session_id}.done").write_text("done", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
