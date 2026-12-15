"""게임 QA 에이전트: Amazon Bedrock의 Claude computer use로 Windows 화면을 보고 조작한다.

노드 PC(또는 Windows EC2)의 로그인된 화면에서 실행한다. 테스트 케이스(JSON)를 읽어
모델에게 넘기고, 모델이 요청한 화면 캡처와 마우스, 키보드 입력을 실행해 돌려준다.
모델이 report_result 도구로 판정을 내면 끝난다.

    python qa_agent.py --tests tests/supertuxkart.json --test-id TC-01 --out C:\\qa-test\\runs

자격 증명은 인스턴스 역할(또는 IAM Roles Anywhere)에서 받는다. API 키는 쓰지 않는다.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import io
import json
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import anthropic
import pyautogui
from anthropic import AnthropicBedrock
from pyautogui import _pyautogui_win as _win
from PIL import Image, ImageGrab

# 모델에 보내는 스크린샷의 긴 변 최대 픽셀. 1600x900이면 스크린샷 한 장이 약 1,900 토큰이다.
MAX_LONG_EDGE = 1600
HALT_TEXT = "Not executed: an earlier computer action in this batch failed."

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.0

SYSTEM_PROMPT = """당신은 게임 QA 담당자입니다. Windows 화면에 떠 있는 게임을 직접 조작해 테스트 케이스 하나를 수행하고 결과를 판정합니다.

- 테스트 케이스의 스텝을 순서대로 수행합니다. 스텝에 없는 조작은 스텝을 수행하는 데 필요한 것만 합니다.
- 각 스텝의 기대 결과는 조작 뒤의 화면을 보고 확인합니다. 화면에서 확인하지 못한 것을 통과로 판정하지 않습니다.
- 게임은 화면 전환과 로딩에 시간이 걸립니다. 화면이 바뀌는 중이면 wait로 기다린 뒤 다시 확인합니다.
- 같은 조작을 세 번 해도 화면이 기대대로 바뀌지 않으면 그 스텝을 실패로 기록하고, 이어서 할 수 있으면 다음 스텝으로 갑니다. 이어갈 수 없으면 blocked로 판정합니다.
- 시작 화면이 사전 조건과 다르면, 테스트 대상 기능을 건드리지 않고 사전 조건 상태로 갈 수 있을 때는 먼저 그 상태로 간 뒤 시작합니다. 갈 수 없으면 blocked로 판정합니다.
- 참고 지식에 처리 방법이 적힌 화면은 그대로 처리합니다. 참고 지식은 QA 담당자가 미리 정해 둔 결정입니다.
- 테스트와 관계없는 창이나 대화 상자가 조작을 막으면 닫고 계속합니다. 약관 동의, 결제, 계정 생성처럼 사람의 결정이 필요한 화면이 나오면 조작하지 말고 blocked로 판정합니다.
- 모든 스텝을 마쳤거나 더 진행할 수 없으면 report_result 도구를 한 번 호출해 판정을 보고합니다. 보고에는 화면에서 실제로 본 내용을 적습니다."""

REPORT_TOOL = {
    "name": "report_result",
    "description": "테스트 케이스의 최종 판정을 보고한다. 테스트가 끝났거나 더 진행할 수 없을 때 한 번만 호출한다.",
    "strict": True,
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["verdict", "steps", "summary"],
        "properties": {
            "verdict": {"type": "string", "enum": ["pass", "fail", "blocked"]},
            "steps": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["step", "result", "observed"],
                    "properties": {
                        "step": {"type": "integer"},
                        "result": {"type": "string", "enum": ["pass", "fail", "not_run"]},
                        "observed": {"type": "string"},
                    },
                },
            },
            "summary": {"type": "string"},
        },
    },
}

# 모델이 쓰는 키 이름(xdotool 방식)을 pyautogui 이름으로 바꾼다.
KEY_ALIASES = {
    "return": "enter", "enter": "enter", "kp_enter": "enter",
    "escape": "esc", "esc": "esc",
    "backspace": "backspace", "delete": "delete", "tab": "tab", "space": "space",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "home": "home", "end": "end",
    "page_up": "pageup", "pageup": "pageup", "prior": "pageup",
    "page_down": "pagedown", "pagedown": "pagedown", "next": "pagedown",
    "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift",
    "super": "win", "cmd": "win", "win": "win", "meta": "win",
    "insert": "insert", "print": "printscreen", "caps_lock": "capslock",
}


def to_pyautogui_keys(combo: str) -> list[str]:
    keys = []
    for part in combo.split("+"):
        name = part.strip()
        low = name.lower()
        if low in KEY_ALIASES:
            keys.append(KEY_ALIASES[low])
        elif low in pyautogui.KEYBOARD_KEYS:
            keys.append(low)
        elif len(name) == 1:
            keys.append(low)
        else:
            raise ValueError(f"알 수 없는 키 이름: {name}")
    return keys


# ---- 유니코드 문자 입력 (한글 포함). pyautogui.write는 ASCII만 된다. ----

class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def type_unicode(text: str) -> None:
    KEYEVENTF_UNICODE, KEYEVENTF_KEYUP, INPUT_KEYBOARD = 0x0004, 0x0002, 1
    data = text.encode("utf-16-le")
    for i in range(0, len(data), 2):
        code = int.from_bytes(data[i:i + 2], "little")
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = _INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=_KEYBDINPUT(0, code, flags, 0, None)))
            ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
        time.sleep(0.02)


# ---- 키 누름과 뗌. 게임은 가상 키 코드가 아니라 스캔 코드를 읽는 경우가 많다.
# pyautogui.keyDown은 스캔 코드를 0으로 보내서 게임 화면에서 Esc 같은 키가 먹지 않았다.

_EXTENDED_KEYS = {"up", "down", "left", "right", "home", "end", "pageup", "pagedown",
                  "insert", "delete", "win", "printscreen"}


def _send_vk(vk: int, down: bool, extended: bool = False) -> None:
    KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, INPUT_KEYBOARD, MAPVK_VK_TO_VSC = 0x0001, 0x0002, 1, 0
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    flags = (0 if down else KEYEVENTF_KEYUP) | (KEYEVENTF_EXTENDEDKEY if extended else 0)
    inp = _INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=_KEYBDINPUT(vk, scan, flags, 0, None)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def _key_event(name: str, down: bool) -> None:
    code = _win.keyboardMapping.get(name)
    if code is None:
        raise ValueError(f"보낼 수 없는 키: {name}")
    vk, needs_shift = code & 0xFF, bool(code & 0x100)
    if needs_shift and down:
        _send_vk(0x10, True)
    _send_vk(vk, down, name in _EXTENDED_KEYS)
    if needs_shift and not down:
        _send_vk(0x10, False)


def key_down(name: str) -> None:
    _key_event(name, True)


def key_up(name: str) -> None:
    _key_event(name, False)


class Screen:
    """화면 캡처와 입력. 모델 좌표(스크린샷 픽셀)와 실제 화면 좌표 사이를 변환한다."""

    def __init__(self, out_dir: Path):
        ctypes.windll.user32.SetProcessDPIAware()
        self.out_dir = out_dir
        self.width, self.height = pyautogui.size()
        self.scale = min(1.0, MAX_LONG_EDGE / max(self.width, self.height))
        self.shot_count = 0

    def _encode(self, img: Image.Image, label: str) -> dict:
        self.shot_count += 1
        img.save(self.out_dir / f"{self.shot_count:03d}_{label}.png")
        # 증거용 파일은 PNG로 남기고 모델에는 JPEG로 보낸다. 게임 화면은 PNG가 1MB를 넘어서
        # 스크린샷 25장쯤에서 요청 본문이 너무 커져 "Input is too long"(400)이 났다.
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=80)
        data = base64.standard_b64encode(buf.getvalue()).decode()
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}

    def screenshot(self) -> dict:
        img = ImageGrab.grab()
        if self.scale < 1.0:
            img = img.resize((round(self.width * self.scale), round(self.height * self.scale)), Image.LANCZOS)
        return self._encode(img, "screen")

    def zoom(self, region: list[int]) -> dict:
        x0, y0, x1, y1 = (round(v / self.scale) for v in region)
        img = ImageGrab.grab(bbox=(x0, y0, x1, y1))
        fit = min(MAX_LONG_EDGE / max(img.size), 4.0)
        img = img.resize((max(1, round(img.width * fit)), max(1, round(img.height * fit))), Image.LANCZOS)
        return self._encode(img, "zoom")

    def to_screen(self, coordinate: list[int]) -> tuple[int, int]:
        x, y = coordinate
        return (min(self.width - 1, max(0, round(x / self.scale))),
                min(self.height - 1, max(0, round(y / self.scale))))

    def move(self, coordinate: list[int] | None) -> None:
        if coordinate is not None:
            pyautogui.moveTo(*self.to_screen(coordinate))
            time.sleep(0.05)

    def click(self, coordinate, button="left", clicks=1, modifiers: str | None = None) -> None:
        self.move(coordinate)
        held = to_pyautogui_keys(modifiers) if modifiers else []
        for k in held:
            key_down(k)
        try:
            for _ in range(clicks):
                # 게임은 한 프레임 안에 눌렀다 떼면 입력을 놓칠 수 있어 잠깐 누르고 있는다.
                pyautogui.mouseDown(button=button)
                time.sleep(0.06)
                pyautogui.mouseUp(button=button)
                time.sleep(0.06)
        finally:
            for k in reversed(held):
                key_up(k)

    def press(self, combo: str, repeat: int = 1, hold: float = 0.06) -> None:
        keys = to_pyautogui_keys(combo)
        for _ in range(repeat):
            for k in keys:
                key_down(k)
            time.sleep(hold)
            for k in reversed(keys):
                key_up(k)
            time.sleep(0.05)


def run_action(screen: Screen, name: str, args: dict) -> list[dict]:
    """computer 도구 묶음의 멤버 하나를 실행하고 tool_result의 content를 돌려준다."""
    ok = [{"type": "text", "text": "OK"}]
    if name == "screenshot":
        return [screen.screenshot()]
    if name == "zoom":
        return [screen.zoom(args["region"])]
    if name in ("left_click", "right_click", "middle_click", "double_click", "triple_click"):
        button = {"right_click": "right", "middle_click": "middle"}.get(name, "left")
        clicks = {"double_click": 2, "triple_click": 3}.get(name, 1)
        screen.click(args.get("coordinate"), button, clicks, args.get("text"))
        return ok
    if name == "left_click_drag":
        screen.move(args["start_coordinate"])
        pyautogui.mouseDown()
        time.sleep(0.1)
        pyautogui.moveTo(*screen.to_screen(args["coordinate"]), duration=0.4)
        time.sleep(0.1)
        pyautogui.mouseUp()
        return ok
    if name == "mouse_move":
        screen.move(args["coordinate"])
        return ok
    if name == "left_mouse_down":
        pyautogui.mouseDown()
        return ok
    if name == "left_mouse_up":
        pyautogui.mouseUp()
        return ok
    if name == "cursor_position":
        x, y = pyautogui.position()
        return [{"type": "text", "text": f"X={round(x * screen.scale)}, Y={round(y * screen.scale)}"}]
    if name == "scroll":
        screen.move(args.get("coordinate"))
        amount = int(args.get("scroll_amount", 3))
        direction = args["scroll_direction"]
        held = to_pyautogui_keys(args["text"]) if args.get("text") else []
        for k in held:
            key_down(k)
        try:
            for _ in range(amount):
                if direction in ("up", "down"):
                    pyautogui.scroll(120 if direction == "up" else -120)
                else:
                    pyautogui.hscroll(120 if direction == "right" else -120)
                time.sleep(0.03)
        finally:
            for k in reversed(held):
                key_up(k)
        return ok
    if name == "type":
        type_unicode(args["text"])
        return ok
    if name == "key":
        screen.press(args["text"], int(args.get("repeat", 1)))
        return ok
    if name == "hold_key":
        screen.press(args["text"], 1, hold=float(args["duration"]))
        return ok
    if name == "wait":
        time.sleep(min(float(args["duration"]), 60.0))
        return ok
    raise ValueError(f"구현하지 않은 동작: {name}")


def build_task(test: dict, common_knowledge: str | None = None) -> str:
    lines = [f"테스트 케이스 {test['id']}: {test['title']}", ""]
    if test.get("precondition"):
        lines += [f"사전 조건: {test['precondition']}", ""]
    lines.append("스텝과 기대 결과:")
    for i, step in enumerate(test["steps"], 1):
        lines.append(f"{i}. {step['action']}")
        lines.append(f"   기대 결과: {step['expected']}")
    knowledge = [k for k in (common_knowledge, test.get("knowledge")) if k]
    if knowledge:
        lines += ["", "참고 지식:"] + [f"- {k}" for k in knowledge]
    lines += ["", "먼저 화면을 확인하고 시작하세요."]
    return "\n".join(lines)


def run_test(client: AnthropicBedrock, test: dict, args: argparse.Namespace, out_dir: Path,
             common_knowledge: str | None = None) -> dict:
    screen = Screen(out_dir)
    messages: list[dict] = [{"role": "user", "content": build_task(test, common_knowledge)}]
    calls: list[dict] = []
    report: dict | None = None
    error: str | None = None
    nudges = 0
    started = time.time()

    for turn in range(1, args.max_turns + 1):
        t0 = time.time()
        try:
            response = client.messages.create(
                model=args.model,
                max_tokens=8000,
                system=SYSTEM_PROMPT,
                tools=[{"type": "computer_toolset_20260801"}, REPORT_TOOL],
                thinking={"type": "adaptive"},
                output_config={"effort": args.effort},
                cache_control={"type": "ephemeral"},
                messages=messages,
            )
        except anthropic.RateLimitError as e:
            error = f"요청 한도 초과: {e}"
            break
        except anthropic.APIStatusError as e:
            error = f"API 오류 {e.status_code}: {e.message}"
            break
        except anthropic.APIConnectionError as e:
            error = f"연결 오류: {e}"
            break
        latency = time.time() - t0
        usage = response.usage
        tool_uses = [b for b in response.content if b.type == "tool_use"]
        calls.append({
            "turn": turn,
            "model_seconds": round(latency, 2),
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
            "stop_reason": response.stop_reason,
            "actions": [{"name": b.name, "input": b.input} for b in tool_uses],
            "text": " ".join(b.text for b in response.content if b.type == "text")[:500],
        })
        print(f"[{turn}] {latency:.1f}s {response.stop_reason} "
              f"{[b.name for b in tool_uses]}", flush=True)

        if response.stop_reason == "refusal":
            error = "모델이 요청을 거절했습니다(refusal)."
            break
        if response.stop_reason == "max_tokens":
            error = "응답이 max_tokens에서 잘렸습니다."
            break

        # 응답 블록은 받은 그대로 되돌려 보낸다(생각 블록과 toolset_name 포함).
        messages.append({"role": "assistant", "content": [b.to_dict() for b in response.content]})

        if not tool_uses:
            if nudges >= 2:
                error = "모델이 판정을 보고하지 않고 끝냈습니다."
                break
            nudges += 1
            messages.append({"role": "user", "content": "테스트가 끝났다면 report_result 도구로 판정을 보고하세요. 아니면 계속 진행하세요."})
            continue

        results: list[dict] = []
        failed = False
        for block in tool_uses:
            toolset = getattr(block, "toolset_name", None)
            result: dict = {"type": "tool_result", "tool_use_id": block.id}
            if toolset:
                result["toolset_name"] = toolset
            if block.name == "report_result" and toolset is None:
                report = block.input
                result["content"] = "보고를 받았습니다."
            elif toolset == "computer":
                if failed:
                    result.update(is_error=True, content=HALT_TEXT)
                else:
                    try:
                        result["content"] = run_action(screen, block.name, block.input)
                    except Exception as e:  # 동작 하나의 실패는 모델에 알리고 계속한다
                        failed = True
                        result.update(is_error=True, content=f"{type(e).__name__}: {e}")
            else:
                result.update(is_error=True, content=f"알 수 없는 도구: {block.name}")
            results.append(result)
        if report is not None:
            break
        messages.append({"role": "user", "content": results})
    else:
        error = f"최대 반복 횟수({args.max_turns})에 도달했습니다."

    model_seconds = sum(c["model_seconds"] for c in calls)
    summary = {
        "test_id": test["id"],
        "title": test["title"],
        "model": args.model,
        "effort": args.effort,
        "verdict": report["verdict"] if report else "error",
        "report": report,
        "error": error,
        "wall_seconds": round(time.time() - started, 1),
        "model_calls": len(calls),
        "model_seconds_total": round(model_seconds, 1),
        "model_seconds_avg": round(model_seconds / len(calls), 2) if calls else None,
        "actions_total": sum(len(c["actions"]) for c in calls),
        "input_tokens": sum(c["input_tokens"] for c in calls),
        "output_tokens": sum(c["output_tokens"] for c in calls),
        "cache_read_input_tokens": sum(c["cache_read_input_tokens"] for c in calls),
        "cache_creation_input_tokens": sum(c["cache_creation_input_tokens"] for c in calls),
        "screenshots": screen.shot_count,
        "screen": {"width": screen.width, "height": screen.height, "scale": round(screen.scale, 3)},
        "calls": calls,
    }
    return summary


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--tests", required=True, help="테스트 케이스 JSON 파일")
    p.add_argument("--test-id", action="append", help="수행할 테스트 ID. 여러 번 줄 수 있고, 없으면 전부 수행")
    p.add_argument("--out", required=True, help="결과와 스크린샷을 둘 폴더")
    p.add_argument("--model", default="global.anthropic.claude-opus-5-5")
    p.add_argument("--region", default="ap-northeast-2")
    p.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--max-turns", type=int, default=60)
    args = p.parse_args()

    suite = json.loads(Path(args.tests).read_text(encoding="utf-8"))
    tests = [t for t in suite["tests"] if not args.test_id or t["id"] in args.test_id]
    if not tests:
        print("수행할 테스트가 없습니다.", file=sys.stderr)
        return 2

    client = AnthropicBedrock(aws_region=args.region)
    run_dir = Path(args.out) / time.strftime("%Y%m%d-%H%M%S")
    game = None
    summaries = []
    try:
        if suite.get("launch"):
            game = subprocess.Popen(suite["launch"]["command"], cwd=suite["launch"].get("cwd"))
            time.sleep(suite["launch"].get("wait_seconds", 20))
        for test in tests:
            out_dir = run_dir / test["id"]
            out_dir.mkdir(parents=True, exist_ok=True)
            print(f"=== {test['id']} {test['title']}", flush=True)
            summary = run_test(client, test, args, out_dir, suite.get("knowledge"))
            (out_dir / "result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            summaries.append({k: v for k, v in summary.items() if k != "calls"})
            print(f"=== {test['id']} {summary['verdict']} "
                  f"({summary['model_calls']}회 호출, {summary['wall_seconds']}초)", flush=True)
    finally:
        if game is not None and suite.get("launch", {}).get("kill_on_exit", True):
            # 창 닫기 요청을 먼저 보낸다. 강제 종료하면 설정을 저장하지 않는 게임이 있다.
            subprocess.run(["taskkill", "/PID", str(game.pid)], capture_output=True)
            try:
                game.wait(timeout=15)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(game.pid)], capture_output=True)
    (run_dir / "summary.json").write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all(s["verdict"] == "pass" for s in summaries) else 1


if __name__ == "__main__":
    sys.exit(main())
