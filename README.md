# 게임 QA 에이전트 on AWS (시제품)

[English](README.en.md)

기획서에서 QA 지식을 만들고, 대화로 묻고, Windows에서 실제로 게임을 띄워 **화면을 보면서** 테스트를 만드는 시제품입니다. AWS 계정 하나(서울 리전)에 만들어 오픈소스 게임 [SuperTuxKart](https://supertuxkart.net)로 돌려 본 코드와 결과를 담았습니다.

> 이 저장소는 동작을 확인하기 위한 시제품입니다. 운영 환경에 그대로 올릴 수 있는 수준이 아니며, [하지 않은 것과 한계](#하지-않은-것과-한계)를 먼저 읽어 주세요.

![콘솔 시연](docs/media/console-walkthrough.gif)

*QA 대화 콘솔. 지식을 묻고, 게임을 올리고, 화면을 보며 테스트 후보를 뽑고, 실제로 눌러 본 뒤 초안으로 저장하기까지 (실제 실행을 줄여 이어 붙인 것, 약 35초)*

## 무엇을 할 수 있나

| 하는 일 | 설명 |
|---|---|
| 입력으로 QA 지식 만들기 | 기획서 파일(PDF, Markdown), 설명 글, 이미지, Figma 링크를 입력으로 넣습니다. KB 빌드가 입력에서 기능, 규칙, 게임 요소, 용어, 화면을 뽑아 서로 이어 둡니다. 입력은 지우지 않고 켜고 끄며, 끄면 그 입력에서만 나온 항목이 다음 빌드에서 빠집니다. |
| 대화로 묻기 | "일시 정지 규칙을 설명해 줘", "테스트가 없는 규칙은 뭐야?" 같은 질문에 출처(어느 입력의 어느 위치)와 함께 답합니다. |
| 게임을 보면서 테스트 만들기 | 대화에서 게임을 올리면 Windows 노드가 켜지고 게임이 뜹니다. 콘솔에 실시간 화면이 보이고, 말을 보낼 때 지금 화면이 함께 갑니다. "이 화면으로 테스트 후보 뽑기"를 누르면 화면에 걸린 규칙 가운데 테스트가 없는 것을 골라 후보를 냅니다. |
| 실제로 눌러 보고 저장하기 | 후보를 고르면 에이전트가 한 단계씩 게임을 조작하고, 본 것을 근거로 시나리오 초안을 등록합니다. 승인은 사람이 콘솔에서 합니다. |
| 사람이 직접 조작하기 | "직접 조작 (DCV)"를 누르면 Amazon DCV로 같은 화면에 붙어 마우스와 키보드로 조작합니다. |

| 에이전트가 조작하는 게임 화면 | 실시간 화면으로 본 경주 |
|---|---|
| ![게임 세션](docs/media/game-session.gif) | ![경주](docs/media/game-race-live.gif) |
| 메인 메뉴에서 경주 시작, 일시 정지, 메인 메뉴 복귀까지. 1.5배속. 주황색 고리가 에이전트의 커서입니다. | 콘솔의 실시간 화면에 들어오는 프레임 그대로(초당 약 3장). |

![DCV 세션](docs/media/dcv-session.gif)

*Amazon DCV 웹 클라이언트로 본 같은 화면. 에이전트가 메인 메뉴에서 경주 시작, 일시 정지, 메인 메뉴 복귀까지 조작하는 동안 2~3초 간격으로 찍어 이어 붙인 것입니다. 실제 DCV 화면은 끊김 없는 영상이고, 이 창에서 사람이 마우스와 키보드로 바로 조작할 수 있습니다.*

| | |
|---|---|
| ![지식 묻기](docs/media/console-knowledge-trace.png) | ![테스트 후보](docs/media/console-test-candidates.png) |
| 답에 붙은 출처를 누르면 오른쪽 지도에서 입력, 기능, 규칙, 테스트, 화면이 이어진 줄이 보입니다. | 지금 게임 화면을 보고 뽑은 테스트 후보. |
| ![실시간 화면](docs/media/console-live-race.png) | ![초안 저장](docs/media/console-saved-draft.png) |
| 에이전트가 조작하는 동안의 실시간 화면과 보낸 지시. | 실제로 확인한 단계만 근거로 적어 초안으로 등록한 결과. |

## 아키텍처

![아키텍처](docs/diagrams/architecture.ko.png)

구성 요소별 설명과 설계 판단은 [docs/architecture.md](docs/architecture.md)에 있습니다. 요약하면 다음과 같습니다.

- **입력과 KB 빌드**: AWS Lambda가 입력을 Amazon S3에 판별로 보관하고, Amazon Bedrock의 Claude Sonnet으로 입력을 읽어 항목을 뽑습니다. 결과는 Amazon DynamoDB(등록부)에 초안으로 들어가고, 등록부가 바뀌면 Amazon OpenSearch Service(검색)와 그래프 테이블이 따라 갱신됩니다.
- **대화**: Claude Managed Agents for Amazon Bedrock(프리뷰)의 세션이 대화를 이어 갑니다. 에이전트는 Amazon Bedrock AgentCore Gateway(MCP)의 도구 17개로만 지식을 읽고 쓰며, 요금이 들거나 지식을 바꾸는 도구는 사람이 확인을 눌러야 실행됩니다.
- **Windows 실행**: AWS Step Functions가 GPU가 달린 Windows 노드(Amazon EC2)를 켜고 게임을 실행합니다. 지시는 Amazon SQS(FIFO)로 한 줄씩 가고, 노드의 실행 에이전트가 화면을 찍어 모델에 보낸 뒤 모델이 정한 조작을 Windows 입력으로 넣습니다. 세션이 끝나면 노드를 중지합니다.
- **화면 보기**: 노드가 0.3초마다 화면을 S3에 올리는 실시간 화면(콘솔 안, 보기만 함)과, AWS Systems Manager 포트 포워딩으로 붙는 Amazon DCV(매끄러운 영상과 직접 조작) 두 가지가 있습니다. 노드의 보안 그룹에는 인바운드 규칙이 없습니다.

## 돌려 본 결과

2026년 12월 15일, 서울 리전에서 SuperTuxKart로 확인한 값입니다.

| 항목 | 결과 |
|---|---|
| 게임을 올려 지시할 수 있게 되기까지 | 3분 안쪽 (중지된 노드를 켜고, 해상도를 맞추고, 게임을 실행) |
| 실시간 화면 | 움직일 때 초당 약 3.2장(간격 중앙값 0.3초), 1280픽셀 폭 JPEG 한 장 평균 74KB, 한 장 올리는 데 0.115초 |
| 화면을 보고 뽑은 테스트 후보 | 메인 메뉴 화면에서 테스트가 없는 규칙 7개를 찾아 후보 5개를 냄. 화면의 버튼 이름이 기획서와 다른 점도 지적 |
| 실제로 눌러 본 단계 | 6단계 모두 통과: Singleplayer, 카트 선택, Normal Race, 트랙 선택과 경주 시작, Esc로 일시 정지, Exit Race로 메인 메뉴 복귀. 단계마다 12~25초 |
| 저장된 초안 | 확인한 6단계, 규칙 7개, 화면 6개가 이어진 시나리오 초안 1건 (승인은 사람 몫이라 초안 그대로 둠) |
| 세션 전체 | 7분 20초 (게임 올리기부터 노드 중지까지) |
| 비용(이 세션) | 대화 $0.53, 게임 조작 약 $0.3, 노드 약 $0.1 (g4dn.xlarge 시간당 $0.831 기준) |
| Amazon DCV | 노드에 2026.0 서버를 설치하고, 담당자 PC에서 Systems Manager 포트 포워딩으로 붙어 브라우저에서 게임 화면을 보고 직접 조작함. 사람이 붙어 있는 동안에도 에이전트의 화면 캡처와 조작이 그대로 동작함(이어서 보낸 지시 7번 모두 통과). 사람이 DCV로 화면을 다른 곳으로 옮겨 두자, 에이전트가 다음 지시에서 예상과 다른 흐름을 알아채고 멈춰서 물어봄 |

## 저장소 구성

```
console/     대화 콘솔. 로컬 서버(server.py)와 화면(static/)
lambda/      도구(tools.py), 콘솔 뒷단(ops.py), 입력과 KB 빌드(sources.py), 대화(cma.py),
             게임 세션(play.py), 실행 모델 목록(models.py), 검색과 그래프 갱신(index.py), 도구 정의(tool_schema.json)
node/        Windows 노드에서 도는 세션 실행기(session_runner.py)와 세션 절차(session.ps1)
executor/    화면을 보고 조작하는 실행 에이전트. Claude computer use 판(qa_agent.py)과 모델 공통 판(qa_agent_converse.py)
agent/       AgentCore Runtime에서 도는 시나리오 에이전트(main.py). 한 번에 생성하는 방식의 비교용
sfn/         QA 세션 상태 머신 정의
seed/        예시 테스트에서 초기 등록부 데이터를 만드는 스크립트
deploy/      배포 묶음을 만드는 스크립트
demo/        시연용 입력(기획서 예시, 설명 글)
docs/        아키텍처 설명, 그림, 시연 화면
```

## 설치

배포 템플릿(IaC)은 아직 없습니다. 시제품의 리소스는 API로 하나씩 만들었고, 아래가 그 목록입니다. 이름은 코드의 기본값이며 환경 변수로 바꿀 수 있는 것은 표에 적었습니다.

### 필요한 것

- Amazon Bedrock에서 Claude Opus 5.5, Claude Sonnet 5.5(및 쓰려는 실행 모델)를 쓸 수 있는 AWS 계정
- Claude Managed Agents for Amazon Bedrock(프리뷰) 사용 권한
- 콘솔을 띄울 PC: Python 3.10 이상과 `boto3`, `urllib3`. DCV를 쓰려면 AWS CLI와 Session Manager 플러그인

### 리소스

| 리소스 | 시제품의 이름 | 설정 |
|---|---|---|
| Amazon S3 버킷 | `qa-windows-gpu-test-<계정>-apne2` | 원본 입력, 스크린샷과 결과, 실시간 프레임, 배포 묶음. 퍼블릭 액세스 차단. 이름 규칙은 `node/session_runner.py`에 적혀 있음 |
| Amazon DynamoDB | `qa-registry`, `qa-graph` | 등록부(Streams 켬)와 그래프 |
| Amazon OpenSearch Service | 인덱스 `qa-knowledge` | 하이브리드 검색. Lambda 환경 변수 `OS_ENDPOINT` |
| Amazon SQS | `qa-jobs.fifo` | 노드로 가는 지시. Lambda 환경 변수 `QUEUE_URL` |
| AWS Lambda | `qa-kb-tools`(tools.handler), `qa-kb-ops`(ops.handler, 900초), `qa-kb-index`(index.handler, 등록부 Streams), `qa-kb-deploy`(deploy.handler) | 같은 코드 묶음(`lambda/`). 환경 변수는 아래 |
| Amazon Bedrock AgentCore Gateway | MCP, IAM 인증 | 대상은 Lambda `qa-kb-tools`, 도구 정의는 `lambda/tool_schema.json` |
| Claude Managed Agents | 에이전트 `qa-chat` | `qa-kb-ops`의 `chat_agent` 액션이 만들고 갱신. 세션 역할 `qa-cma-session` |
| AWS Step Functions | `qa-session` | `sfn/qa-session.asl.json`. `<QA_NODE_INSTANCE_ID>`를 노드의 인스턴스 id로 바꿈 |
| Amazon EC2 | Windows Server, g4dn.xlarge | 아래 "QA 노드" 참고 |

Lambda 환경 변수: `EVIDENCE_BUCKET`, `OS_ENDPOINT`, `QUEUE_URL`, `SFN_ARN`, `GATEWAY_ID`(필수), 그리고 필요하면 `REGISTRY_TABLE`, `GRAPH_TABLE`, `CHAT_MODEL`, `EXTRACT_MODEL`, `CMA_SESSION_ROLE`, `TOPIC_ARN`, `RUNTIME_ARN`.

### QA 노드

- NVIDIA GPU 드라이버가 깔린 Windows 인스턴스. 보안 그룹 인바운드 규칙 없음, Systems Manager로만 접근
- 로컬 사용자 `qaagent`로 자동 로그인(게임이 사람의 화면 세션에서 떠야 화면 캡처와 입력이 됩니다)
- Python 3.12와 `boto3`, `anthropic`, `pillow`, `pyautogui`, 그리고 게임 설치
- `C:\qa-test\agent\`에 `node/`와 `executor/`의 파일. 세션이 시작할 때 노드의 `sync.ps1`이 버킷의 `agent/`에서 받아 옵니다
- 인스턴스 역할: S3 버킷 읽기와 쓰기, SQS 받기와 지우기, Bedrock 모델 호출, DCV 라이선스용 `s3:GetObject`(`arn:aws:s3:::dcv-license.<리전>/*`)
- Amazon DCV 서버: `msiexec /i nice-dcv-server-x64-Release.msi AUTOMATIC_SESSION_OWNER=qaagent /quiet /norestart`. 해상도가 바뀌면 에이전트의 좌표가 어긋나므로 `enable-client-resize`를 0으로 둡니다

노드 안에만 두고 쓴 보조 파일 네 가지는 이 저장소에 없습니다([한계](#하지-않은-것과-한계) 참고).

### 배포

```bash
bash deploy/build.sh
```

`build/bundle.zip`이 만들어집니다. 이것을 버킷의 `deploy/bundle.zip`으로 올리고 Lambda `qa-kb-deploy`를 `{"action": "unpack"}`으로 부르면 Lambda 코드, 노드 코드, 상태 머신 정의가 제자리에 놓입니다. 그다음 네 Lambda의 코드를 `deploy/lambda.zip`으로 갱신합니다. (`agent/`의 AgentCore Runtime 묶음은 `build/agent`에 의존 패키지를 넣어 두었을 때만 만들어집니다. 대화 콘솔에는 필요하지 않습니다.)

## 콘솔 실행

```bash
QA_PROFILE=<AWS 프로필> QA_NODE_INSTANCE=<노드 인스턴스 id> python3 console/server.py
```

브라우저에서 `http://127.0.0.1:8787`을 엽니다. 서버는 127.0.0.1에서만 듣고, 화면의 요청을 Lambda `qa-kb-ops` 호출로 바꿔 줍니다.

| 환경 변수 | 기본값 | 뜻 |
|---|---|---|
| `QA_PROFILE` | 기본 프로필 | AWS 자격 증명 프로필 |
| `QA_REGION` | `ap-northeast-2` | 리전 |
| `QA_GAMES` | `supertuxkart` | 화면에서 고를 게임(쉼표로 구분) |
| `QA_NODE_INSTANCE` | 없음 | DCV 연결에 쓸 노드의 인스턴스 id |
| `QA_CONSOLE_PORT`, `QA_DCV_PORT` | `8787`, `8443` | 콘솔과 DCV의 로컬 포트 |
| `QA_USER` | OS 사용자 이름 | 입력을 넣거나 검토한 사람으로 기록되는 이름 |

### 시연 순서

1. 왼쪽 **입력**에 `demo/inputs/`의 파일을 올리고 **KB 다시 빌드**를 누릅니다. 오른쪽 온톨로지 지도에 기능, 규칙, 화면이 채워집니다.
2. 대화에 "일시 정지 규칙을 설명해 줘"를 보냅니다. 답의 출처를 누르면 지도에서 이어진 줄이 보입니다.
3. "게임을 올려 줘"를 보내고 확인을 누릅니다. 3분쯤 뒤 오른쪽이 게임 탭으로 바뀌고 실시간 화면이 나옵니다.
4. **이 화면으로 테스트 후보 뽑기**를 누릅니다.
5. "3번 후보를 실제로 해 보고 초안으로 저장해 줘"처럼 말합니다. 에이전트가 조작하는 것이 실시간 화면에 보입니다.
6. 테스트 탭에서 초안을 읽고 승인하거나 반려합니다.
7. **끄기**를 누릅니다. 노드가 중지됩니다.

### 직접 조작 (Amazon DCV)

1. PC에 Session Manager 플러그인을 설치합니다. macOS는 `brew install --cask session-manager-plugin`.
2. 게임이 켜진 상태에서 게임 탭의 **직접 조작 (DCV)**를 누릅니다. 콘솔 서버가 Systems Manager 포트 포워딩을 열고 `https://localhost:8443`을 새 탭으로 띄웁니다.
3. 자체 서명 인증서 경고를 넘기고 노드의 Windows 계정으로 로그인합니다.

![DCV로 본 경주 화면](docs/media/dcv-race.png)

DCV는 에이전트가 쓰는 것과 같은 화면 세션을 공유합니다. 사람이 조작하는 동안에는 에이전트에 지시를 보내지 않는 것이 좋습니다. 게임을 끄면 노드가 중지되므로 DCV 연결도 함께 끊깁니다.

## 지키게 해 둔 것

- 에이전트가 등록하는 것은 항상 초안입니다. 승인 도구는 에이전트에 주지 않았고, 승인과 반려는 사람이 콘솔에서 합니다.
- 입력 넣기와 끄기, KB 빌드, 게임 켜기와 끄기는 대화에서 사람이 확인을 눌러야 실행됩니다.
- 화면 그림만 보고 말한 것은 추정(`inferred`)으로, 실제로 눌러 확인한 것만 관찰(`observed`)로 적고 실행 id를 붙입니다.
- 입력을 끄는 것은 지우기가 아닙니다. 원본과 뽑은 결과가 남아 다시 켜면 모델을 다시 부르지 않고 돌아옵니다.
- 노드에는 인바운드 포트를 열지 않습니다. 사람의 접속은 Systems Manager 포트 포워딩으로만 합니다.
- 세션이 끝나거나 실패하면 상태 머신이 노드를 중지합니다.

## 하지 않은 것과 한계

- **배포 템플릿이 없습니다.** 리소스는 위 목록대로 직접 만들어야 합니다.
- **노드 안에만 있는 보조 파일**: `C:\qa-test\sync.ps1`(버킷의 `agent/`를 노드로 받아 오는 스크립트), `C:\qa-test\task.ps1`(로그인된 화면 세션에서 프로그램을 띄우는 예약 작업 도우미), `C:\qa-test\agent\runner.py`(출력을 로그 파일로 돌리는 실행 도우미), 해상도를 1600x900으로 맞추는 예약 작업 `qa-setres`. 상태 머신과 `node/session.ps1`이 이것들을 부르므로, 새 노드를 만들 때는 같은 역할의 파일을 만들어 두어야 합니다.
- **DCV는 한 사람이 브라우저 클라이언트로 붙는 것만 확인했습니다.** 여러 사람이 함께 붙는 것, 네이티브 클라이언트, 사람과 에이전트가 같은 순간에 입력을 넣을 때의 동작은 확인하지 않았습니다. 접속은 노드의 Windows 계정 하나를 함께 쓰는 방식이라 사람별 권한 구분이 없습니다.
- **콘솔은 로컬 서버입니다.** 여러 사람이 쓰려면 사내 로그인이 붙은 웹 앞단(예: Amazon API Gateway와 AWS Lambda)으로 바꿔야 합니다.
- **노드가 한 대입니다.** 한 번에 게임 하나, 세션 하나만 돕니다. 인스턴스 id가 상태 머신 정의에 들어 있습니다.
- **게임 하나로만 확인했습니다.** 로그인, 결제, 네트워크 대전이 있는 게임은 다루지 않았습니다. 개인 계정으로 라이브 게임을 자동 조작하면 이용 약관 위반으로 제재될 수 있으니, 테스트 빌드와 테스트 계정으로만 쓰세요.
- **Figma 가져오기는 코드 경로만 있고** 실제 Figma 파일로 돌려 보지 않았습니다.
- 실시간 화면은 초당 3장 정도라 빠른 움직임은 끊겨 보입니다. 매끄러운 영상이 필요하면 DCV를 씁니다.
- Claude Managed Agents for Amazon Bedrock은 프리뷰라 API가 바뀔 수 있습니다.

## 비용

켜 두면 드는 것은 노드(g4dn.xlarge, 서울 리전 시간당 $0.831)와 OpenSearch입니다. 노드는 세션이 끝나면 중지되지만 OpenSearch는 계속 요금이 나옵니다. 나머지(Lambda, DynamoDB, SQS, Step Functions, S3)는 쓴 만큼이고 시연 규모에서는 작습니다. 모델 요금은 위 결과 표의 세션 기준으로 한 세션에 $1 안쪽이었습니다.
