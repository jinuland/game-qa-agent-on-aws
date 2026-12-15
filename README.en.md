# Game QA Agent on AWS (prototype)

[한국어](README.md)

A prototype that builds QA knowledge from design documents, answers questions in chat, and creates tests **while watching the game** running on Windows. It contains the code and results of a build in one AWS account (Seoul Region), run with the open-source game [SuperTuxKart](https://supertuxkart.net).

> This repository is a prototype for checking that the approach works. It is not production-ready. Read [Not done and limits](#not-done-and-limits) first.

![Console walkthrough](docs/media/console-walkthrough.gif)

*The QA chat console: ask about knowledge, start the game, pick test candidates from the screen, try them for real, and save a draft (a real run, shortened to about 35 seconds). The console UI and the demo content are in Korean.*

## What it does

| Task | Description |
|---|---|
| Build QA knowledge from inputs | Add design documents (PDF, Markdown), notes, images, or Figma links as inputs. The KB build extracts features, rules, game entities, terms, and screens and links them. Inputs are switched on and off, never deleted. Switching one off removes the items that came only from it at the next build. |
| Ask in chat | Questions such as "Explain the pause rules" or "Which rules have no test?" are answered with sources (which input, which location). |
| Create tests while watching the game | Starting the game from chat boots the Windows node and launches the game. The console shows a live screen, and each message carries the current frame. "Pick test candidates from this screen" selects rules on the screen that have no test and proposes candidates. |
| Try it for real and save | Pick a candidate and the agent operates the game step by step, then registers a scenario draft based on what it saw. A person approves it in the console. |
| Take direct control | "Direct control (DCV)" connects to the same screen through Amazon DCV for mouse and keyboard control. |

| The game screen operated by the agent | A race in the live screen |
|---|---|
| ![Game session](docs/media/game-session.gif) | ![Race](docs/media/game-race-live.gif) |
| From the main menu to starting a race, pausing, and returning to the main menu. 1.5x speed. The orange ring is the agent's cursor. | Frames as they arrive in the console's live screen (about 3 a second). |

![DCV session](docs/media/dcv-session.gif)

*The same screen in the Amazon DCV web client. Captured every 2 to 3 seconds and joined, while the agent went from the main menu to starting a race, pausing, and returning to the main menu. The real DCV view is continuous video, and a person can operate the game with mouse and keyboard in this window.*

| | |
|---|---|
| ![Knowledge question](docs/media/console-knowledge-trace.png) | ![Test candidates](docs/media/console-test-candidates.png) |
| Clicking a source in the answer highlights the linked input, feature, rules, tests, and screens on the map. | Test candidates picked from the current game screen. |
| ![Live screen](docs/media/console-live-race.png) | ![Saved draft](docs/media/console-saved-draft.png) |
| The live screen and sent instructions while the agent operates the game. | A draft registered with only the steps that were confirmed in the run. |

## Architecture

![Architecture](docs/diagrams/architecture.en.png)

Component details and design decisions are in [docs/architecture.en.md](docs/architecture.en.md). In short:

- **Inputs and KB build**: AWS Lambda keeps inputs in Amazon S3 by revision and reads them with Claude Sonnet on Amazon Bedrock to extract items. Results go to Amazon DynamoDB (the registry) as drafts. Amazon OpenSearch Service (search) and a graph table follow every registry change.
- **Chat**: A session of Claude Managed Agents for Amazon Bedrock (preview) carries the conversation. The agent reads and writes knowledge only through 17 tools on Amazon Bedrock AgentCore Gateway (MCP). Tools that cost money or change knowledge run only after a person clicks confirm.
- **Windows execution**: AWS Step Functions starts a Windows node with a GPU (Amazon EC2) and launches the game. Instructions go through Amazon SQS (FIFO) one at a time. The execution agent on the node sends screenshots to the model and applies the chosen actions as Windows input. The node is stopped when the session ends.
- **Seeing the screen**: There are two ways. The live screen (inside the console, view only) is the node uploading a frame to S3 every 0.3 seconds. Amazon DCV (smooth video and direct control) is reached through AWS Systems Manager port forwarding. The node's security group has no inbound rules.

## Results

Measured on December 15, 2026, in the Seoul Region with SuperTuxKart.

| Item | Result |
|---|---|
| Time from "start the game" to ready for instructions | Under 3 minutes (start the stopped node, set the resolution, launch the game) |
| Live screen | About 3.2 frames a second while moving (median gap 0.3 s), 74 KB average per 1280-pixel-wide JPEG, 0.115 s per upload |
| Test candidates from the screen | Found 7 rules without tests on the main menu and proposed 5 candidates. Also pointed out that button names on screen differ from the design document |
| Steps tried for real | All 6 passed: Singleplayer, kart selection, Normal Race, track selection and race start, pause with Esc, and Exit Race back to the main menu. 12 to 25 seconds per step |
| Saved draft | One scenario draft linking the 6 confirmed steps, 7 rules, and 6 screens (left as a draft, because approval belongs to a person) |
| Whole session | 7 minutes 20 seconds (from starting the game to stopping the node) |
| Cost (this session) | Chat $0.53, game operation about $0.3, node about $0.1 (g4dn.xlarge at $0.831 an hour) |
| Amazon DCV | Installed the 2026.0 server on the node, connected from an engineer's PC through Systems Manager port forwarding, and viewed and operated the game in a browser. The agent's screen capture and control kept working while a person was connected (all 7 follow-up instructions passed). When the person moved the game to a different screen through DCV, the agent noticed the unexpected flow on its next instruction, stopped, and asked |

## Repository layout

```
console/     Chat console: local server (server.py) and UI (static/)
lambda/      Tools (tools.py), console backend (ops.py), inputs and KB build (sources.py), chat (cma.py),
             game session (play.py), execution model list (models.py), search and graph updates (index.py),
             tool definitions (tool_schema.json)
node/        Session runner on the Windows node (session_runner.py), the session procedure (session.ps1),
             and helper files that live on the node (helpers/)
executor/    Execution agent that sees the screen and operates it: Claude computer use version (qa_agent.py)
             and a model-neutral version (qa_agent_converse.py)
agent/       Scenario agent on AgentCore Runtime (main.py), a one-shot generation variant kept for comparison
sfn/         State machine definition of the QA session
seed/        Script that builds initial registry data from example tests
deploy/      Deployment template (template.yaml, AWS CloudFormation) and the script that builds the bundle (build.sh)
demo/        Demo inputs (example design documents and a note)
docs/        Architecture notes, diagrams, and demo media
```

Code comments, prompts, and the console UI are written in Korean.

## Setup

`deploy/template.yaml` (AWS CloudFormation) creates the resources in the table below. The prototype's resources were created one by one through APIs, and the template is a transcription of those settings. Names match the prototype, and the code uses these names. The Claude Managed Agents agent `qa-chat` and the software inside the node are outside the template. Steps 4 and 5 of [Deploy](#deploy) cover them.

### Requirements

- An AWS account with access to Claude Opus 5.5 and Claude Sonnet 5.5 on Amazon Bedrock (and any execution model you want to use)
- Access to Claude Managed Agents for Amazon Bedrock (preview)
- A PC for the console: Python 3.10 or later with `boto3` and `urllib3`. DCV also needs the AWS CLI and the Session Manager plugin
- For deployment: the AWS CLI, `zip`, and Python 3

### Resources

| Resource | Name in the prototype | Settings |
|---|---|---|
| Amazon S3 bucket | `qa-windows-gpu-test-<account>-apne2` | Original inputs, screenshots and results, live frames, deployment bundle. Block Public Access on. The naming rule is in `node/session_runner.py` |
| Amazon DynamoDB | `qa-registry`, `qa-graph` | Registry (Streams enabled) and graph |
| Amazon OpenSearch Service | Index `qa-knowledge` | Hybrid search. Lambda environment variable `OS_ENDPOINT` |
| Amazon SQS | `qa-jobs.fifo` | Instructions to the node. Lambda environment variable `QUEUE_URL` |
| AWS Lambda | `qa-kb-tools` (tools.handler), `qa-kb-ops` (ops.handler, 900 s), `qa-kb-index` (index.handler, registry Streams), `qa-kb-deploy` (deploy.handler) | One code bundle (`lambda/`). Environment variables below |
| Amazon Bedrock AgentCore Gateway | MCP, IAM auth | Target is Lambda `qa-kb-tools`. Tool definitions are in `lambda/tool_schema.json` |
| Claude Managed Agents | Agent `qa-chat` | Created and updated by the `chat_agent` action of `qa-kb-ops`. Session role `qa-cma-session` |
| AWS Step Functions | `qa-session` | `sfn/qa-session.asl.json`. The template fills in `${NodeInstanceId}` and `${OpsFunctionName}` |
| Amazon EC2 | Windows Server, g4dn.xlarge | See "QA node" below |

Lambda environment variables (set by the template): `EVIDENCE_BUCKET`, `OS_ENDPOINT`, `QUEUE_URL`, `SFN_ARN`, `GATEWAY_ID` (required), and optionally `REGISTRY_TABLE`, `GRAPH_TABLE`, `CHAT_MODEL`, `EXTRACT_MODEL`, `CMA_SESSION_ROLE`, `TOPIC_ARN`, `RUNTIME_ARN`.

### QA node

The template creates the instance, its role, and a security group with no inbound rules. Install the software inside through Systems Manager (Run Command or Session Manager). The prototype node is set up like this.

- NVIDIA gaming driver (the one AWS distributes in the `nvidia-gaming` bucket. The instance role includes read access)
- Automatic sign-in as the local administrator `qaagent`. The game must run in an interactive desktop session for screen capture and input to work. The password is not stored in the registry in plain text (a tool such as Sysinternals Autologon stores it as an LSA secret)
- Python 3.12 installed for all users (`C:\Program Files\Python312`) with `boto3`, `anthropic`, `pillow`, `pyautogui`, and the game
- Folders `C:\qa-test\agent`, `C:\qa-test\runs`, `C:\qa-test\state`
- Amazon DCV server: `msiexec /i nice-dcv-server-x64-Release.msi AUTOMATIC_SESSION_OWNER=qaagent /quiet /norestart`. Set `enable-client-resize` to 0, because a resolution change shifts the agent's coordinates

The four helper files are in `node/helpers/`. The state machine and `node/session.ps1` call them.

| File | Location on the node | What it does |
|---|---|---|
| `sync.ps1` | `C:\qa-test\sync.ps1` | Pulls `agent/` from the bucket into `C:\qa-test\agent` at session start |
| `task.ps1` | `C:\qa-test\task.ps1` | Starts a program in the signed-in desktop session (registers a scheduled task and runs it right away) |
| `runner.py` | `C:\qa-test\agent\runner.py` | Redirects the runner's output and errors to a log file |
| `setres-task.ps1` | Run once | Registers the scheduled task `qa-setres`, which sets the resolution to 1600x900 |

`deploy/build.sh` puts the three PowerShell files under `deploy/node/` in the bucket and `runner.py` under `agent/`. Run the following once on the node to put them in place (after `qaagent` exists and is signed in automatically).

```powershell
New-Item -ItemType Directory -Force C:\qa-test\agent, C:\qa-test\runs, C:\qa-test\state | Out-Null
Read-S3Object -BucketName qa-windows-gpu-test-<account>-apne2 -KeyPrefix deploy/node -Folder C:\qa-test -Region ap-northeast-2 | Out-Null
& C:\qa-test\sync.ps1 -Mode down
& C:\qa-test\setres-task.ps1
```

### Deploy

The Region is ap-northeast-2 (some values are fixed in the code). Lambda and the Gateway can be created only after the Lambda code and the tool definitions are in the bucket, so the stack is deployed in two passes.

1. Create the base: bucket, tables, queue, search domain, roles, and the QA node. The Amazon OpenSearch Service domain makes this take about 20 minutes. The node is created running, so stop it if you are not going to install software right away.

```bash
aws ssm get-parameter --name /aws/service/ami-windows-latest/Windows_Server-2022-English-Full-Base --query Parameter.Value --output text
```

```bash
aws cloudformation deploy --stack-name qa-agent --template-file deploy/template.yaml --capabilities CAPABILITY_NAMED_IAM --parameter-overrides NodeAmiId=<AMI ID from above> NodeVpcId=<VPC ID> NodeSubnetId=<subnet ID>
```

2. Build the code and upload it to the bucket. `build/stage/` has the same layout as the bucket.

```bash
bash deploy/build.sh
```

```bash
aws s3 sync build/stage s3://qa-windows-gpu-test-<account>-apne2/
```

3. Update the same stack with `DeployApp=true`. This creates the four Lambda functions, the registry Streams mapping, the AgentCore Gateway and its target, and the state machine. Other parameters keep their previous values.

```bash
aws cloudformation deploy --stack-name qa-agent --template-file deploy/template.yaml --capabilities CAPABILITY_NAMED_IAM --parameter-overrides DeployApp=true
```

4. Create the search index and the chat agent. Invoke `qa-kb-ops` once with `{"action": "os_setup"}` and then once with `{"action": "chat_agent"}`. To load the example data, also invoke it with `{"action": "seed", "s3_key": "deploy/seed.json"}`.

```bash
aws lambda invoke --function-name qa-kb-ops --cli-binary-format raw-in-base64-out --payload '{"action": "os_setup"}' /dev/stdout
```

5. Prepare the node ([QA node](#qa-node)).
6. Start the console ([Run the console](#run-the-console)). Set `QA_NODE_INSTANCE` to the stack output `NodeInstanceId`.

After a code change you do not need to redeploy the stack. Upload `build/bundle.zip` from `bash deploy/build.sh` to `deploy/bundle.zip` in the bucket and invoke Lambda `qa-kb-deploy` with `{"action": "unpack"}`. Each file is put in place. Then update the code of the four Lambda functions from `deploy/lambda.zip` (`aws lambda update-function-code`). The node picks up its code when `sync.ps1` runs at the start of the next session. If you changed the state machine definition, apply it separately with `aws stepfunctions update-state-machine`.

The template parameter `DeployScenarioAgent=true` also creates the AgentCore Runtime agent of `agent/`. It needs `agentcore/qa_scenario_agent/agent.zip` in the bucket, which is built only when the dependency packages are in `build/agent`. The chat console does not need it.

**How far the template was checked (2026-12-16).** A test stack with `-t` appended to the names (`NameSuffix=-t`, a t3.medium node without a GPU) was created next to the prototype in the same account. Pass 1 took 19 minutes, pass 2 took 3 minutes, and `DeployScenarioAgent=true` took 5 minutes. All finished without errors. Through that stack's `qa-kb-ops`, `os_setup` (search pipeline and index), `seed` (25 items registered, 18 documents appeared in the search index through registry Streams), and a knowledge search returned results. The Gateway and its target were READY, the state machine ran from starting the node to stopping it, and the Runtime was READY. Not checked: the test node had no game or runner installed, so no game operation ran. `chat_agent` (Claude Managed Agents) and the console were not tried against the test stack. Deploying without a suffix into a fresh account was not tried. The test stack was deleted afterward.

## Run the console

```bash
QA_PROFILE=<AWS profile> QA_NODE_INSTANCE=<node instance id> python3 console/server.py
```

Open `http://127.0.0.1:8787` in a browser. The server listens on 127.0.0.1 only and turns UI requests into invocations of Lambda `qa-kb-ops`.

| Environment variable | Default | Meaning |
|---|---|---|
| `QA_PROFILE` | default profile | AWS credentials profile |
| `QA_REGION` | `ap-northeast-2` | Region |
| `QA_GAMES` | `supertuxkart` | Games to choose from in the UI (comma-separated) |
| `QA_NODE_INSTANCE` | none | Instance ID of the node, used for the DCV connection |
| `QA_CONSOLE_PORT`, `QA_DCV_PORT` | `8787`, `8443` | Local ports of the console and DCV |
| `QA_USER` | OS user name | Name recorded as the person who added an input or reviewed a test |

### Demo flow

1. Upload the files in `demo/inputs/` under **입력** (Inputs) on the left and click **KB 다시 빌드** (Rebuild KB). The ontology map on the right fills with features, rules, and screens.
2. Send "일시 정지 규칙을 설명해 줘" (Explain the pause rules). Click a source in the answer to see the linked items on the map.
3. Send "게임을 올려 줘" (Start the game) and click confirm. After about 3 minutes the right side switches to the game tab and shows the live screen.
4. Click **이 화면으로 테스트 후보 뽑기** (Pick test candidates from this screen).
5. Say something like "3번 후보를 실제로 해 보고 초안으로 저장해 줘" (Try candidate 3 for real and save it as a draft). The agent's actions appear in the live screen.
6. Read the draft in the tests tab and approve or reject it.
7. Click **끄기** (Stop). The node is stopped.

### Direct control (Amazon DCV)

1. Install the Session Manager plugin on the PC. On macOS: `brew install --cask session-manager-plugin`.
2. While the game is running, click **직접 조작 (DCV)** (Direct control) in the game tab. The console server opens Systems Manager port forwarding and opens `https://localhost:8443` in a new tab.
3. Pass the self-signed certificate warning and sign in with the node's Windows account.

![A race in the DCV view](docs/media/dcv-race.png)

DCV shares the same desktop session the agent uses. Avoid sending instructions to the agent while a person is operating the game. Stopping the game stops the node, so the DCV connection ends with it.

## Guardrails built in

- Everything the agent registers is a draft. The agent has no approval tool. People approve or reject in the console.
- Adding or switching inputs, building the KB, and starting or stopping the game run only after a person clicks confirm in chat.
- What the agent says from an image alone is recorded as inferred (`inferred`). Only what was confirmed by operating the game is recorded as observed (`observed`), with the run ID attached.
- Switching an input off is not deletion. The original and the extraction result stay, so switching it back on restores the items without calling the model again.
- No inbound port is opened on the node. People connect only through Systems Manager port forwarding.
- The state machine stops the node when the session ends or fails.

## Not done and limits

- **The deployment template was checked with a test stack only**, to the extent described at the end of [Deploy](#deploy). The software inside the node (driver, Python, game, automatic sign-in, DCV) is not in the template and is installed by hand.
- **Resource names and the Region are fixed in the code.** The bucket and queue names and the Region (ap-northeast-2) are written in `node/session_runner.py` and `node/helpers/sync.ps1`, so one account holds one copy. The template's `NameSuffix` is for trying the template only. The node-side code does not match a stack with a suffix.
- **The helper files in `node/helpers/` were each run once on the prototype node** (pull, upload, log runner, resolution task, start in the desktop session). `sync.ps1` was changed when it was added to the repository so that it reads the bucket name and Region from the instance information. A full QA session was not rerun with this version.
- **DCV was confirmed with one person on the browser client only.** Several people connecting together, the native client, and what happens when a person and the agent send input at the same moment were not checked. Everyone signs in with the node's single Windows account, so there is no per-person permission.
- **The console is a local server.** For several users, replace it with a web front end behind your sign-in (for example Amazon API Gateway and AWS Lambda).
- **One node.** One game and one session at a time. The instance ID is written into the state machine definition.
- **Checked with one game only.** Games with sign-in, payment, or online matches were not covered. Automating a live game with a personal account can violate its terms of service and lead to sanctions. Use test builds and test accounts only.
- **Figma import has a code path only.** It was not run against a real Figma file.
- The live screen is about 3 frames a second, so fast motion looks choppy. Use DCV when smooth video is needed.
- Claude Managed Agents for Amazon Bedrock is in preview, so its API may change.

## Cost

The node (g4dn.xlarge, $0.831 an hour in the Seoul Region) and OpenSearch cost money while they are on. The node is stopped at the end of each session, but OpenSearch keeps charging. The rest (Lambda, DynamoDB, SQS, Step Functions, S3) is pay-per-use and small at demo scale. Model charges were under $1 for the session in the results table.
