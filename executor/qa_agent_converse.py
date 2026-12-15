"""모델에 상관없이 도는 실행 에이전트: Bedrock Converse API와 직접 정의한 도구.

qa_agent.py는 Claude 전용 computer use 도구(computer_toolset_20260801)를 쓴다. 이 파일은 같은 반복을
Converse API의 일반 도구 호출로 돌려서, 그림을 입력으로 받고 도구 호출을 지원하는 모델이면 무엇이든 같은
시나리오를 실행하게 한다. 화면 캡처와 입력 넣기는 qa_agent.py의 것을 그대로 쓴다.

qa_agent.py와 다른 점
- 도구는 computer(조작 하나)와 report_result(판정) 둘이다. 좌표는 스크린샷의 픽셀로 받는다.
- 조작을 실행하면 그 뒤의 화면을 자동으로 찍어 돌려준다(모델이 스크린샷을 따로 요청하지 않는다).
- 요청이 커지지 않도록 최근 스크린샷 몇 장만 남기고 그 전 것은 글로 바꾼다.
- 프롬프트 캐시를 쓰지 않는다(모델마다 지원이 달라서).
- 모델마다 받는 요청 모양이 조금씩 달라서, 요청이 형식 오류로 거절되면 모양을 바꿔 다시 부른다(adapt).
  바꾼 내용은 결과의 adaptations에 남긴다.
"""
from __future__ import annotations

import argparse
import base64
import json
import time
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from qa_agent import REPORT_TOOL, SYSTEM_PROMPT, Screen, build_task, run_action

KEEP_IMAGES = 6      # 요청에 남기는 최근 스크린샷 수
OMITTED = "(이전 화면의 스크린샷은 생략했습니다.)"
AFTER_TEXT = "조작 뒤의 화면입니다."
SETTLE_SECONDS = 1.0  # 조작 뒤 화면을 찍기 전에 기다리는 시간
ACTIONS = ["left_click", "right_click", "double_click", "mouse_move", "left_click_drag", "scroll", "type", "key", "wait"]

COMPUTER_TOOL = {"toolSpec": {
    "name": "computer",
    "description": ("Windows 화면에 마우스나 키보드 조작 하나를 실행한다. 실행한 뒤의 화면 스크린샷이 자동으로 돌아온다. "
                    "left_click, right_click, double_click, mouse_move는 coordinate가 필요하다. "
                    "left_click_drag는 start_coordinate에서 coordinate까지 끈다. "
                    "scroll은 coordinate 위에서 scroll_direction으로 scroll_amount만큼 굴린다. "
                    "type은 text를 입력한다. key는 text에 키 이름을 준다(예: Escape, Return, Tab, Up, ctrl+a). "
                    "wait는 duration초 동안 기다린다."),
    "inputSchema": {"json": {
        "type": "object",
        "required": ["action"],
        "properties": {
            "action": {"type": "string", "enum": ACTIONS},
            "coordinate": {"type": "array", "items": {"type": "integer"}, "description": "[x, y]. 스크린샷의 픽셀 좌표. 왼쪽 위가 [0, 0]."},
            "start_coordinate": {"type": "array", "items": {"type": "integer"}, "description": "left_click_drag의 시작 [x, y]."},
            "text": {"type": "string", "description": "type에서는 입력할 글, key에서는 키 이름."},
            "scroll_direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
            "scroll_amount": {"type": "integer"},
            "duration": {"type": "number", "description": "wait에서 기다릴 초."},
        },
    }},
}}


def _plain_schema(node):
    """strict, additionalProperties처럼 일부 모델이 받지 않는 키를 뺀 스키마."""
    if isinstance(node, dict):
        return {k: _plain_schema(v) for k, v in node.items() if k != "additionalProperties"}
    if isinstance(node, list):
        return [_plain_schema(v) for v in node]
    return node


REPORT = {"toolSpec": {"name": REPORT_TOOL["name"], "description": REPORT_TOOL["description"],
                       "inputSchema": {"json": _plain_schema(REPORT_TOOL["input_schema"])}}}

COORD_PROMPTS = {
    "pixel": "좌표는 받은 스크린샷의 픽셀 기준입니다. 스크린샷은 가로 {w}, 세로 {h} 픽셀이고 왼쪽 위가 (0, 0), 오른쪽 아래가 ({w}, {h})입니다.",
    # 그림 속 위치를 0~1000 비율로 답하도록 학습된 모델용(Amazon Nova).
    "norm1000": "좌표는 스크린샷의 가로와 세로를 각각 0에서 1000으로 본 비율 값입니다. 왼쪽 위가 (0, 0), 오른쪽 아래가 (1000, 1000), 한가운데가 (500, 500)입니다. 픽셀 값을 쓰지 않습니다.",
}

GENERIC_PROMPT = """조작은 computer 도구로 합니다.
- {coords}
- computer 도구를 실행하면 그 뒤의 화면 스크린샷이 자동으로 옵니다. 그 화면을 보고 다음 조작을 정합니다.
- 화면을 보지 않고 여러 조작을 미리 정하지 않습니다. 한 번의 응답에는 화면을 다시 볼 필요가 없는 조작만 묶습니다."""


def extra_fields(model: str, effort: str) -> dict | None:
    """모델별 추가 요청 값. Claude는 qa_agent.py와 같은 생각 설정을 준다. 다른 모델은 기본값으로 둔다."""
    if "anthropic.claude" in model:
        return {"thinking": {"type": "adaptive"}, "output_config": {"effort": effort}}
    return None


def image_block(screen: Screen) -> dict:
    shot = screen.screenshot()
    return {"image": {"format": "jpeg", "source": {"bytes": base64.standard_b64decode(shot["source"]["data"])}}}


def trim_images(messages: list[dict]) -> None:
    """최근 KEEP_IMAGES장을 뺀 스크린샷을 글로 바꾼다."""
    seen = 0

    def walk(blocks: list[dict]) -> None:
        nonlocal seen
        for i in range(len(blocks) - 1, -1, -1):
            if "image" in blocks[i]:
                seen += 1
                if seen > KEEP_IMAGES:
                    blocks[i] = {"text": OMITTED}
            elif "toolResult" in blocks[i]:
                walk(blocks[i]["toolResult"]["content"])

    for msg in reversed(messages):
        if msg["role"] == "user":
            walk(msg["content"])


def images_into_tool_results(messages: list[dict]) -> bool:
    """toolResult 옆에 따로 붙인 스크린샷을 마지막 toolResult 안으로 옮긴다. 바꾼 것이 있으면 True."""
    changed = False
    for msg in messages:
        if msg["role"] != "user" or not any("toolResult" in b for b in msg["content"]):
            continue
        results = [b for b in msg["content"] if "toolResult" in b]
        extra = [b for b in msg["content"] if "toolResult" not in b and b.get("text") != AFTER_TEXT]
        if len(results) + len(extra) == len(msg["content"]) and not extra:
            continue
        results[-1]["toolResult"]["content"] += extra
        msg["content"] = results
        changed = True
    return changed


def drop_reasoning(messages: list[dict]) -> bool:
    """모델이 돌려준 생각 블록을 대화 기록에서 뺀다. 바꾼 것이 있으면 True."""
    changed = False
    for msg in messages:
        if msg["role"] == "assistant" and any("reasoningContent" in b for b in msg["content"]):
            msg["content"] = [b for b in msg["content"] if "reasoningContent" not in b] or [{"text": "(계속)"}]
            changed = True
    return changed


def do_action(screen: Screen, args: dict, coords: str = "pixel", size: tuple[int, int] = (0, 0)) -> str:
    action = args.get("action")
    if action not in ACTIONS:
        raise ValueError(f"알 수 없는 action: {action}")
    for key in ("coordinate", "start_coordinate"):
        if args.get(key) is not None:
            if not (isinstance(args[key], (list, tuple)) and len(args[key]) == 2):
                raise ValueError(f"{key}는 [x, y] 두 수여야 합니다.")
            args[key] = [int(round(float(v))) for v in args[key]]
            if coords == "norm1000":
                args[key] = [round(args[key][0] / 1000 * size[0]), round(args[key][1] / 1000 * size[1])]
    if action in ("left_click", "right_click", "double_click", "mouse_move") and args.get("coordinate") is None:
        raise ValueError(f"{action}에는 coordinate가 필요합니다.")
    if action == "wait":
        args["duration"] = float(args.get("duration", 2))
    if action == "scroll":
        args.setdefault("scroll_direction", "down")
    run_action(screen, action, {k: v for k, v in args.items() if k != "action"})
    return "실행했습니다."


def run_test(brt, test: dict, args: argparse.Namespace, out_dir: Path, common_knowledge: str | None = None) -> dict:
    screen = Screen(out_dir)
    w, h = round(screen.width * screen.scale), round(screen.height * screen.scale)
    coords = getattr(args, "coords", None) or "pixel"
    system = [{"text": SYSTEM_PROMPT + "\n\n" + GENERIC_PROMPT.format(coords=COORD_PROMPTS[coords].format(w=w, h=h))}]
    tools = [COMPUTER_TOOL, REPORT]
    if coords == "norm1000":
        tools = json.loads(json.dumps(tools, ensure_ascii=False).replace("스크린샷의 픽셀 좌표", "가로와 세로를 0~1000으로 본 비율 좌표"))
    messages: list[dict] = [{"role": "user", "content": [
        {"text": build_task(test, common_knowledge) + "\n현재 화면의 스크린샷을 붙였습니다."}, image_block(screen)]}]
    # 모델 목록(models.py)에서 준 추가 요청 값이 있으면 그것을 쓴다(예: Grok의 reasoning.effort).
    extra = getattr(args, "request_fields", None) or extra_fields(args.model, args.effort)
    calls: list[dict] = []
    report: dict | None = None
    error: str | None = None
    nudges = 0
    adaptations: list[dict] = []
    inline_images = False  # True면 조작 뒤 스크린샷을 toolResult 안에 넣는다
    started = time.time()

    for turn in range(1, args.max_turns + 1):
        trim_images(messages)
        kwargs = dict(modelId=args.model, system=system, messages=messages,
                      toolConfig={"tools": tools}, inferenceConfig={"maxTokens": 4000})
        if extra:
            kwargs["additionalModelRequestFields"] = extra
        t0 = time.time()
        response = None
        while response is None:
            try:
                response = brt.converse(**kwargs)
            except ClientError as e:
                code, text = e.response["Error"]["Code"], e.response["Error"]["Message"]
                # 형식 오류면 요청 모양을 하나씩 바꿔 다시 부른다. 더 바꿀 것이 없으면 오류로 끝낸다.
                if code != "ValidationException":
                    error = f"{code}: {text}"[:500]
                elif extra and turn == 1:
                    extra = None
                    kwargs.pop("additionalModelRequestFields")
                    adaptations.append({"turn": turn, "change": "추가 요청 값(thinking, effort)을 뺌", "error": text[:300]})
                elif not inline_images and images_into_tool_results(messages):
                    inline_images = True
                    adaptations.append({"turn": turn, "change": "스크린샷을 toolResult 안으로 옮김", "error": text[:300]})
                elif "anthropic.claude" not in args.model and drop_reasoning(messages):
                    adaptations.append({"turn": turn, "change": "생각 블록을 대화 기록에서 뺌", "error": text[:300]})
                else:
                    error = f"{code}: {text}"[:500]
            except Exception as e:  # 연결 오류, 응답 파싱 오류 등
                error = f"{type(e).__name__}: {e}"[:500]
            if error:
                break
        if error:
            break
        latency = time.time() - t0
        usage = response.get("usage", {})
        message = response["output"]["message"]
        tool_uses = [b["toolUse"] for b in message["content"] if "toolUse" in b]
        calls.append({
            "turn": turn,
            "model_seconds": round(latency, 2),
            "input_tokens": usage.get("inputTokens", 0),
            "output_tokens": usage.get("outputTokens", 0),
            "total_tokens": usage.get("totalTokens", 0),
            "cache_read_input_tokens": usage.get("cacheReadInputTokens", 0) or 0,
            "cache_creation_input_tokens": usage.get("cacheWriteInputTokens", 0) or 0,
            "stop_reason": response.get("stopReason"),
            "actions": [{"name": t["name"], "input": t.get("input")} for t in tool_uses],
            "text": " ".join(b["text"] for b in message["content"] if "text" in b)[:500],
        })
        print(f"[{turn}] {latency:.1f}s {response.get('stopReason')} "
              f"{[(t.get('input') or {}).get('action', t['name']) for t in tool_uses]}", flush=True)

        if response.get("stopReason") in ("content_filtered", "guardrail_intervened"):
            error = f"모델 응답이 막혔습니다({response.get('stopReason')})."
            break
        if response.get("stopReason") == "max_tokens" and not tool_uses:
            error = "응답이 maxTokens에서 잘렸습니다."
            break
        # 빈 글 블록을 그대로 돌려보내면 거절하는 모델이 있다.
        message["content"] = [b for b in message["content"] if b.get("text", "x").strip()] or [{"text": "(계속)"}]
        messages.append(message)

        if not tool_uses:
            if nudges >= 2:
                error = "모델이 판정을 보고하지 않고 끝냈습니다."
                break
            nudges += 1
            messages.append({"role": "user", "content": [{"text": "테스트가 끝났다면 report_result 도구로 판정을 보고하세요. 아니면 computer 도구로 계속 진행하세요."}]})
            continue

        results: list[dict] = []
        failed = acted = False
        for use in tool_uses:
            status, text = "success", ""
            if use["name"] == "report_result":
                report = use.get("input") or {}
                text = "보고를 받았습니다."
            elif use["name"] == "computer":
                if failed:
                    status, text = "error", "앞의 조작이 실패해서 실행하지 않았습니다."
                else:
                    try:
                        text = do_action(screen, dict(use.get("input") or {}), coords, (w, h))
                        acted = True
                    except Exception as e:  # 조작 하나의 실패는 모델에 알리고 계속한다
                        failed = True
                        status, text = "error", f"{type(e).__name__}: {e}"
            else:
                status, text = "error", f"알 수 없는 도구: {use['name']}"
            results.append({"toolResult": {"toolUseId": use["toolUseId"], "content": [{"text": text}], "status": status}})
        if report is not None:
            break
        if acted:
            time.sleep(SETTLE_SECONDS)
        if inline_images:
            results[-1]["toolResult"]["content"].append(image_block(screen))
        else:
            results += [{"text": AFTER_TEXT}, image_block(screen)]
        messages.append({"role": "user", "content": results})
    else:
        error = f"최대 반복 횟수({args.max_turns})에 도달했습니다."

    verdict = (report or {}).get("verdict")
    model_seconds = sum(c["model_seconds"] for c in calls)
    return {
        "test_id": test["id"],
        "title": test["title"],
        "model": args.model,
        "engine": "converse",
        "coords": coords,
        "effort": args.effort if extra and "anthropic.claude" in args.model else None,
        "request_fields": extra if "anthropic.claude" not in args.model else None,
        "verdict": verdict if verdict in ("pass", "fail", "blocked") else "error",
        "report": report,
        "error": error or (None if verdict in ("pass", "fail", "blocked") else "판정 보고의 형식이 맞지 않습니다."),
        "wall_seconds": round(time.time() - started, 1),
        "model_calls": len(calls),
        "model_seconds_total": round(model_seconds, 1),
        "model_seconds_avg": round(model_seconds / len(calls), 2) if calls else None,
        "actions_total": sum(len(c["actions"]) for c in calls),
        "adaptations": adaptations,
        "input_tokens": sum(c["input_tokens"] for c in calls),
        "output_tokens": sum(c["output_tokens"] for c in calls),
        "total_tokens": sum(c["total_tokens"] for c in calls),
        "cache_read_input_tokens": sum(c["cache_read_input_tokens"] for c in calls),
        "cache_creation_input_tokens": sum(c["cache_creation_input_tokens"] for c in calls),
        "screenshots": screen.shot_count,
        "screen": {"width": screen.width, "height": screen.height, "scale": round(screen.scale, 3)},
        "calls": calls,
    }


def client(region: str):
    return boto3.client("bedrock-runtime", region_name=region,
                        config=Config(read_timeout=300, retries={"max_attempts": 6, "mode": "adaptive"}))
