"""예시 테스트 파일(executor/tests/supertuxkart.json)을 등록부 형식으로 바꾼다. 기존 테스트를 한꺼번에 등록할 때 쓰는 형식의 예다.

    python3 seed/build_seed.py executor/tests build/seed.json

상태를 정한 기준
- SuperTuxKart: 실험에서 통과한 TC-00~03과 그때 쓴 지식 노트는 시연이 돌아가도록 승인 상태로 넣는다.
  사람이 검토한 것이 아니므로 reviewed_by를 "seed"로 적는다. 통과한 적이 없는 TC-04는 초안이다.
- 화면과 이동: 실험에서 지나간 것만 넣는다. 초안이다.
"""
import json
import sys
from pathlib import Path

tests_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
AGENT = {"type": "agent", "name": "claude-session-20261209"}
items: list[dict] = []


def add(game, type_, id_, status, author=AGENT, **fields):
    items.append({"game": game, "type": type_, "id": id_, "status": status, "author": author, **fields})


def screen(game, id_, name, description, elements):
    add(game, "screen", id_, "draft", name=name, description=description, elements=elements, basis="observed", origin="explore")


def move(game, frm, to, action):
    add(game, "transition", f"{frm}--{to}", "draft", **{"from": f"screen:{frm}", "to": f"screen:{to}"}, action=action,
        basis="observed", origin="explore", success_count=1)


# ---------------- SuperTuxKart ----------------
G = "supertuxkart"
stk = json.loads((tests_dir / "supertuxkart.json").read_text(encoding="utf-8"))
add(G, "config", "game", "approved", name="SuperTuxKart", build="1.5", launch=stk["launch"], requires_login=False,
    model="global.anthropic.claude-sonnet-5-5", effort="low", max_turns=40,
    note="계정 로그인이 없고 자동 조작에 운영 정책 문제가 없는 오픈소스 게임. 시스템 시험용.")
STK_MAP = {
    "TC-00": (["main-menu", "player-select", "internet-dialog"], ["feature:first-run"], "첫 실행"),
    "TC-01": (["main-menu", "help"], ["feature:help"], "도움말"),
    "TC-02": (["main-menu", "options-audio"], ["feature:audio-settings"], "옵션"),
    "TC-03": (["main-menu", "kart-select", "track-select"], ["feature:singleplayer-setup"], "싱글 플레이"),
    "TC-04": (["main-menu", "track-select", "race", "pause-menu"], ["feature:race-pause"], "경주"),
}
for t in stk["tests"]:
    screens, feats, area = STK_MAP[t["id"]]
    passed = t["id"] != "TC-04"
    add(G, "scenario", t["id"], "approved" if passed else "draft", title=t["title"], area=area,
        precondition=t["precondition"], knowledge=t.get("knowledge"),
        steps=[dict(s, basis="observed" if passed else "inferred", **({"evidence": "실험 2026-12-09 (results/20261209-134132)"} if passed else {}))
               for s in t["steps"]],
        passes_through=[f"screen:{s}" for s in screens], verifies=feats, origin="import",
        **({"reviewed_by": "seed", "review_note": "시연용으로 승인 상태로 넣음. 2026-12-09 실험에서 Opus 5.5로 통과.",
            "last_verified_build": "1.5"} if passed else
           {"trial_run": {"run_id": "실험 2026-12-09 (results/20261209-134132)", "verdict": "blocked"}}))
for i, (text, applies) in enumerate([
    ("게임을 켰을 때 애드온 다운로드와 업데이트 알림을 위한 인터넷 연결을 묻는 대화 상자가 나오면 No로 거부한다(QA 장비는 외부 연결을 쓰지 않기로 정했다)", ["screen:internet-dialog"]),
    ("플레이어를 고르는 화면이 나오면 Online을 체크하지 않은 채 플레이어 QA를 골라 OK로 진행한다", ["screen:player-select"]),
    ("튜토리얼을 권하는 대화 상자는 No로 닫는다", ["screen:tutorial-dialog"]),
], 1):
    add(G, "note", f"note-stk-{i:02d}", "approved", text=text, applies_to=applies, origin="import", reviewed_by="seed",
        review_note="시연용으로 승인 상태로 넣음.", last_verified_build="1.5")
screen(G, "main-menu", "메인 메뉴", "스토리 모드, 싱글 플레이, 멀티 플레이, 옵션, 도움말, 종료에 해당하는 항목이 보이는 첫 화면", ["Story Mode", "Singleplayer", "Multiplayer", "Options", "Help", "Quit"])
screen(G, "player-select", "플레이어 선택", "첫 실행 때 플레이어 이름을 묻거나 고르는 화면. Online 체크 상자가 있다", ["플레이어 이름", "Online 체크 상자", "OK"])
screen(G, "internet-dialog", "인터넷 연결 확인 대화 상자", "애드온 다운로드와 업데이트 알림을 위해 인터넷 연결을 허용할지 묻는 대화 상자", ["Yes", "No"])
screen(G, "tutorial-dialog", "튜토리얼 권유 대화 상자", "튜토리얼을 해 보겠느냐고 묻는 대화 상자", ["Yes", "No"])
screen(G, "help", "도움말", "탭이 여러 개인 도움말 화면", ["탭", "뒤로 가기"])
screen(G, "options-audio", "옵션: 오디오", "음악과 효과음을 켜고 끄는 설정 탭", ["Music", "Sound effects", "뒤로 가기"])
screen(G, "kart-select", "카트 선택", "싱글 플레이에서 카트를 고르는 화면", ["카트 목록", "Continue"])
screen(G, "track-select", "트랙 선택", "경주할 트랙을 고르는 화면", ["트랙 목록"])
screen(G, "race", "경주", "경주가 진행 중인 화면", ["순위", "속도계"])
screen(G, "pause-menu", "일시 정지 메뉴", "경주 중 Esc로 여는 메뉴", ["Back to race", "Exit race"])
move(G, "main-menu", "help", "도움말(Help) 버튼을 누른다")
move(G, "help", "main-menu", "뒤로 가기 버튼을 누른다")
move(G, "main-menu", "options-audio", "옵션(Options)을 열고 오디오(Audio) 탭을 누른다")
move(G, "options-audio", "main-menu", "뒤로 가기 버튼을 누른다")
move(G, "main-menu", "kart-select", "싱글 플레이(Singleplayer)를 누른다")
move(G, "kart-select", "track-select", "카트를 고르고 진행한다. 경주 방식을 묻는 화면이 나오면 기본값으로 진행한다")

out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
count = {}
for i in items:
    count[(i["game"], i["type"], i["status"])] = count.get((i["game"], i["type"], i["status"]), 0) + 1
for k in sorted(count):
    print(*k, count[k])
