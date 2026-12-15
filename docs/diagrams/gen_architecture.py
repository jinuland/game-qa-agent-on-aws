"""Draws the architecture figure in the AWS style, in Korean or English.

    python3 gen_architecture.py <AWS Architecture Icons package folder> ko architecture.ko.svg
    python3 gen_architecture.py <AWS Architecture Icons package folder> en architecture.en.svg
    rsvg-convert -o architecture.ko.png architecture.ko.svg

The icon package is the "Asset-Package_07312025" download from the AWS Architecture Icons page.
It has no AgentCore icon, so AgentCore and Claude Managed Agents use the Amazon Bedrock icon.
"""
import sys

from awsdraw import AI, GREY, INK, TEAL, Canvas

LANG = sys.argv[2]


def L(ko, en):
    return ko if LANG == "ko" else en


c = Canvas(sys.argv[1], 2080, 2010)
c.title(L("게임 QA 대화 콘솔: 입력으로 지식을 만들고, 대화로 묻고, Windows에서 보면서 테스트를 만들기",
          "Game QA console: build knowledge from inputs, ask in chat, and create tests while watching Windows"),
        L("시제품 구성입니다. 서울 리전의 계정 하나에 만들어 오픈소스 게임 SuperTuxKart로 돌렸습니다.",
          "Prototype layout. Built in one account in the Seoul Region and run with the open-source game SuperTuxKart."))

# ---- groups
c.group(330, 130, 1700, 1500, "AWS Cloud", INK, "g_cloud")
c.group(350, 172, 1660, 1443, L("서울 리전 (ap-northeast-2)", "Seoul Region (ap-northeast-2)"), TEAL, "g_region", dash="6 4")
for y, h, name in ((215, 225, L("입력: 넣고, 빼고, 다시 빌드", "Inputs: add, switch off, rebuild")),
                   (460, 435, L("대화: Claude Managed Agents (프리뷰)", "Chat: Claude Managed Agents (preview)")),
                   (915, 235, L("저장: QA 지식 저장소", "Store: QA knowledge")),
                   (1170, 425, L("Windows에서 보면서 테스트 만들기", "Create tests while watching Windows"))):
    c.group(375, y, 1620, h, "", GREY, dash="6 4")
    c.t(1620 if y == 1170 else 1983, y + 22, name, 15, True, INK, "end")
c.group(700, 500, 400, 380, L("Amazon Bedrock (AWS가 운영)", "Amazon Bedrock (run by AWS)"), AI, dash="5 4", tsize=13)

# ---- outside AWS
c.node("internet", 165, 320, L("입력", "Inputs"), L(["기획서 파일, 설명 글,", "이미지, Figma 링크"], ["design docs, notes,", "images, Figma links"]))
c.node("users", 165, 620, L("QA 담당자", "QA engineer"), L(["대화 콘솔", "(브라우저)"], ["chat console", "(browser)"]))
c.node("client", 165, 1470, L("담당자 PC", "Engineer's PC"), L(["DCV 화면으로", "직접 조작"], ["direct control", "in a DCV view"]))

# ---- inputs and build
c.node("lambda", 520, 320, "AWS Lambda  qa-kb-ops", L(["입력 넣기와 끄기,", "KB 빌드"], ["add and switch inputs,", "KB build"]))
c.node("s3", 830, 320, "Amazon S3  sources/", L(["원본을 판별로 보관,", "뽑은 결과도 보관"], ["originals by revision,", "extraction results kept"]))
c.node("bedrock", 1140, 320, "Amazon Bedrock  Claude Sonnet", L(["입력에서 기능, 규칙,", "요소, 용어, 화면을 뽑음"], ["extracts features, rules,", "entities, terms, screens"]))
c.group(1420, 245, 565, 180, L("넣고 빼기의 규칙", "Rules for inputs"), GREY, dash="4 3", tsize=13, tfill=INK)
for i, ln in enumerate(L(("끄는 것은 지우기가 아니라 빌드에서 제외", "원본과 뽑은 결과는 남음 (다시 켜면 모델 호출 없이 복원)",
                          "사람과 실행이 만든 지식은 건드리지 않음", "항목마다 출처 입력과 위치를 기록"),
                         ("Switching off excludes from the build; nothing is deleted", "Originals and results stay (switching on restores without model calls)",
                          "Knowledge made by people and runs is left untouched", "Every item records its source input and location"))):
    c.t(1432, 293 + i * 28, ln, 12, False, INK, "start")

# ---- chat
c.node("lambda", 520, 620, "AWS Lambda  qa-kb-ops", L(["대화 중계, 확인 버튼,", "화면 그림 첨부"], ["chat relay, confirm buttons,", "screen image attach"]))
c.node("bedrock", 900, 620, "Claude Managed Agents", L(["대화 세션: 여러 턴, 그림 입력,", "도구 실행 전 사람 확인"], ["chat session: turns, images,", "human confirm before tools"]))
c.node("bedrock", 900, 790, L("Claude Opus (대화 모델)", "Claude Opus (chat model)"), L(["global 추론 프로필"], ["global inference profile"]))
c.node("bedrock", 1190, 620, "AgentCore Gateway", L(["MCP, IAM 인증"], ["MCP, IAM auth"]))
c.node("lambda", 1450, 620, "AWS Lambda  qa-kb-tools", L(["도구 17개: 지식, 입력과", "빌드, 게임 지시"], ["17 tools: knowledge, inputs", "and build, game play"]))
c.group(1650, 520, 335, 180, L("대화 에이전트의 도구 권한", "Tool permissions of the chat agent"), GREY, dash="4 3", tsize=13, tfill=INK)
for i, ln in enumerate(L(("읽기, 검색, 초안 등록, 지시: 항상 허용", "입력 넣기와 끄기, 빌드: 사람 확인",
                          "게임 켜기와 끄기(노드 요금): 사람 확인", "승인 도구는 주지 않음"),
                         ("Read, search, draft, play: always allowed", "Add or switch inputs, build: human confirm",
                          "Start or stop the game (node cost): human confirm", "No approval tool is given"))):
    c.t(1662, 568 + i * 28, ln, 12, i == 3, INK, "start")

# ---- store
c.node("opensearch", 520, 1020, "OpenSearch  qa-knowledge", L(["하이브리드 검색"], ["hybrid search"]))
c.node("dynamodb", 830, 1020, "DynamoDB  qa-graph", L(["항목 사이의 연결"], ["links between items"]))
c.node("lambda", 1140, 1020, "AWS Lambda  qa-kb-index", L(["검색과 그래프를 갱신"], ["updates search and graph"]))
c.node("dynamodb", 1450, 1020, "DynamoDB  qa-registry", L(["지식 항목, 시나리오, 실행,", "입력 목록, 빌드 기록"], ["knowledge, scenarios, runs,", "input list, build records"]))
c.node("s3", 1800, 1020, "Amazon S3  runs/, sessions/", L(["스크린샷과 결과,", "실시간 화면 프레임"], ["screenshots and results,", "live screen frames"]))

# ---- Windows
c.node("sfn", 520, 1275, "AWS Step Functions  qa-session", L(["노드를 켜고 게임을 실행,", "끝나면 노드를 중지"], ["starts the node and game,", "stops the node at the end"]))
c.node("sqs", 830, 1275, "Amazon SQS (FIFO)", L(["지시를 한 줄씩"], ["one instruction at a time"]))
c.node("client", 1140, 1275, L("QA 노드 (EC2, Windows, GPU)", "QA node (EC2, Windows, GPU)"),
       L(["게임과 실행 에이전트.", "인바운드 규칙 없음"], ["game and execution agent.", "no inbound rules"]))
c.node("bedrock", 1450, 1275, "Amazon Bedrock", L(["실행 모델", "(게임별로 고름)"], ["execution model", "(chosen per game)"]))
c.node("ssm", 520, 1470, "AWS Systems Manager", L(["Run Command (세션의 명령),", "포트 포워딩 (DCV)"], ["Run Command (session steps),", "port forwarding (DCV)"]))
c.node("dcv", 1140, 1470, L("Amazon DCV 서버 (노드 안)", "Amazon DCV server (on the node)"),
       L(["게임이 떠 있는 콘솔 세션을 공유.", "사람이 보고 직접 조작"], ["shares the console session", "for people to watch and control"]))
c.group(1650, 1245, 335, 300, L("화면을 보는 두 가지 길", "Two ways to see the screen"), GREY, dash="4 3", tsize=13, tfill=INK)
for i, ln in enumerate(L(("실시간 화면 (콘솔 안)", "  노드가 0.3초마다 S3에 한 장씩 올림", "  초당 약 3장, 보기만 함", "  대화에 지금 화면을 붙여 보냄", "",
                          "Amazon DCV (새 탭)", "  매끄러운 영상, 마우스와 키보드", "  Systems Manager 포트 포워딩으로 연결", "  Windows 계정으로 로그인"),
                         ("Live screen (inside the console)", "  the node uploads a frame to S3 every 0.3 s", "  about 3 frames a second, view only", "  the current frame is attached to chat", "",
                          "Amazon DCV (new tab)", "  smooth video, mouse and keyboard", "  connected by Systems Manager port forwarding", "  sign in with the Windows account"))):
    c.t(1662, 1290 + i * 26, ln, 12, ln[:1] not in (" ", ""), INK, "start")

# ---- arrows and numbers
c.line([(197, 320), (488, 320)]); c.num(340, 320, 1)                                    # inputs -> ops
c.line([(552, 320), (798, 320)])                                                        # ops -> S3
c.line([(862, 320), (1108, 320)], both=True); c.num(985, 320, 2)                        # S3 <-> Claude
c.line([(540, 412), (540, 445), (1600, 445), (1600, 1020), (1482, 1020)]); c.num(1600, 540, 3)  # build -> registry
c.line([(197, 620), (488, 620)], both=True); c.num(340, 620, 4)                         # engineer <-> backend
c.line([(552, 620), (868, 620)], both=True)                                             # backend <-> Managed Agents
c.line([(900, 712), (900, 758)], both=True); c.num(935, 735, 5)                         # Managed Agents <-> Claude
c.line([(932, 620), (1158, 620)], both=True); c.num(1130, 590, 6)                       # Managed Agents <-> Gateway
c.line([(1222, 620), (1418, 620)])                                                      # Gateway -> tools
c.line([(1450, 712), (1450, 988)], both=True)                                           # tools <-> registry
c.line([(1418, 1020), (1172, 1020)])                                                    # registry -> index
c.line([(1108, 1020), (862, 1020)])                                                     # index -> graph
c.line([(1140, 988), (1140, 963), (520, 963), (520, 988)])                              # index -> search
c.line([(1482, 635), (1630, 635), (1630, 1160), (520, 1160), (520, 1243)]); c.num(1630, 800, 7)   # tools -> session
c.line([(830, 1160), (830, 1243)])                                                      # tools -> SQS
c.line([(552, 1275), (798, 1275)])                                                      # session -> SQS
c.line([(862, 1275), (1108, 1275)])                                                     # SQS -> node
c.line([(1172, 1275), (1418, 1275)], both=True); c.num(1295, 1275, 8)                   # node <-> execution model
c.line([(1155, 1243), (1155, 1218), (1800, 1218), (1800, 1112)]); c.num(1560, 1218, 9)  # node -> S3
c.line([(1140, 1438), (1140, 1372)], both=True)                                         # DCV <-> node
c.line([(197, 1470), (488, 1470)], both=True); c.num(340, 1470, 10)                     # PC <-> Systems Manager
c.line([(552, 1470), (1108, 1470)], both=True)                                          # Systems Manager <-> DCV
c.line([(400, 1275), (400, 1440), (488, 1440)], arrow=True); c.line([(488, 1275), (400, 1275)], arrow=False)  # session -> Run Command

c.legend(L([
    "담당자가 콘솔에서 입력(기획서 파일, 설명 글, 이미지, Figma 링크)을 넣거나 끕니다. 원본은 S3에 판별로 남습니다.",
    "KB 빌드가 바뀐 입력만 Claude로 읽어 기능, 규칙, 게임 요소, 용어, 화면을 뽑습니다. 뽑은 결과는 보관해 다시 쓰입니다.",
    "켜진 입력의 결과를 합쳐 등록부에 초안으로 씁니다. 등록부가 바뀌면 검색 인덱스와 그래프가 따라 갱신됩니다.",
    "담당자가 콘솔에서 대화합니다. 게임이 켜져 있으면 지금 게임 화면이 말에 그림으로 붙어 갑니다.",
    "대화 세션이 Claude를 부르며 여러 턴을 이어 갑니다. 세션이 앞의 대화를 기억합니다.",
    "대화 에이전트는 Gateway의 도구로 지식을 읽고 초안을 등록합니다. 입력 끄기, 빌드, 게임 켜고 끄기는 확인을 눌러야 실행됩니다.",
    "게임을 올리면 QA 세션이 노드를 켜고 게임을 실행합니다. 지시는 작업 큐로 한 줄씩 갑니다.",
    "노드의 실행 에이전트가 화면을 찍어 모델에 보내고, 모델이 정한 조작을 Windows 입력으로 넣습니다.",
    "노드가 화면을 0.3초마다 S3에 올리고(실시간 화면), 지시마다 스크린샷과 결과를 남깁니다. 콘솔이 이것을 보여 줍니다.",
    "사람이 직접 조작할 때는 Systems Manager 포트 포워딩으로 노드의 Amazon DCV에 붙습니다. 노드의 인바운드 포트는 열지 않습니다.",
], [
    "The engineer adds or switches inputs (design docs, notes, images, Figma links) in the console. Originals stay in S3 by revision.",
    "The KB build reads only changed inputs with Claude and extracts features, rules, entities, terms and screens. Results are kept and reused.",
    "Results of the enabled inputs are merged into the registry as drafts. Search index and graph follow every registry change.",
    "The engineer chats in the console. While the game is running, the current game screen is attached to each message.",
    "The chat session calls Claude across turns and remembers the earlier conversation.",
    "The chat agent reads knowledge and registers drafts through Gateway tools. Switching inputs, building and starting the game need a confirm click.",
    "Starting the game makes the QA session start the node and launch the game. Instructions go through the queue one at a time.",
    "The execution agent on the node sends screenshots to the model and applies the chosen actions as Windows input.",
    "The node uploads the screen to S3 every 0.3 s (live screen) and keeps screenshots and results per instruction. The console shows them.",
    "For direct control, a person connects to Amazon DCV on the node through Systems Manager port forwarding. No inbound port is opened.",
]), 1690, cols=1, size=14, gap=30)
c.save(sys.argv[3])
