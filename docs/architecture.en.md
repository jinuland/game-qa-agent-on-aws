# Architecture

[한국어](architecture.md) · [Back to README](../README.en.md)

![Architecture](diagrams/architecture.en.png)

The figure is drawn by `docs/diagrams/gen_architecture.py` (it needs the AWS Architecture Icons package).

## Flow

1. The engineer adds or switches inputs (design documents, notes, images, Figma links) in the console. Originals stay in S3 by revision.
2. The KB build reads only changed inputs with Claude and extracts features, rules, game entities, terms, and screens. Results are kept and reused.
3. Results of the enabled inputs are merged into the registry as drafts. The search index and the graph follow every registry change.
4. The engineer chats in the console. While the game is running, the current game screen is attached to each message as an image.
5. The chat session calls Claude across turns and remembers the earlier conversation.
6. The chat agent reads knowledge and registers drafts through Gateway tools. Switching inputs, building, and starting or stopping the game need a confirm click.
7. Starting the game makes the QA session start the node and launch the game. Instructions go through the queue one at a time.
8. The execution agent on the node sends screenshots to the model and applies the chosen actions as Windows input.
9. The node uploads the screen to S3 every 0.3 seconds (the live screen) and keeps screenshots and results per instruction. The console shows them.
10. For direct control, a person connects to Amazon DCV on the node through Systems Manager port forwarding. No inbound port is opened on the node.

## Components

### Inputs and KB build (`lambda/sources.py`)

There are four kinds of input: text (`text`), file (`file`), image (`image`), and Figma link (`figma`). Each input has an on/off flag and a revision. Originals stay under `sources/` in S3.

The build has two stages. First, it reads only the changed inputs with the model, extracts items, and keeps the result in S3. Then it merges the results of the enabled inputs into the registry. When the same rule comes from several inputs, it becomes one item that lists every source. Switching an input off removes the items that came only from it, but the kept result brings them back without a model call when the input is switched on again. The build does not touch knowledge written by people or produced by runs.

### Store (`lambda/common.py`, `lambda/kb.py`, `lambda/index.py`)

| Store | Contents |
|---|---|
| DynamoDB `qa-registry` | Knowledge items (features, rules, entities, terms, screens, transitions), scenarios, runs, knowledge notes, the input list, build records. The source of truth |
| DynamoDB `qa-graph` | Links between items (the feature a rule belongs to, the rules a scenario verifies, the screens a scenario passes through, and so on) |
| OpenSearch `qa-knowledge` | Search that mixes keywords and vectors |
| S3 | Input originals and extraction results (`sources/`), screenshots and results of runs (`runs/`), session state and live frames (`sessions/`) |

A Lambda function (`qa-kb-index`) on the registry's DynamoDB Streams updates the search index and the graph. Changing the registry is enough. The rest follows.

Every item has a status (`draft`, `approved`, `retired`). The agent always writes `draft`. An item becomes `approved` only after a person reviews it in the console.

### Chat (`lambda/cma.py`)

Chat runs as a session of Claude Managed Agents for Amazon Bedrock (preview). The session keeps the conversation history and runs the tool loop, so Lambda only relays messages and reads events.

The agent's tools are the 17 tools on AgentCore Gateway (MCP, IAM auth) and nothing else.

| Group | Tools | Permission |
|---|---|---|
| Read knowledge | `search_knowledge`, `graph_query`, `get_item`, `list_items`, `get_evidence` | Always allowed |
| Write knowledge | `register_draft` (drafts only), `request_run` | Always allowed |
| Inputs and build | `list_sources`, `build_report` | Always allowed |
| | `add_source`, `set_source`, `build_kb` | Human confirm |
| Game | `play_status`, `play`, `play_result` | Always allowed |
| | `start_play`, `stop_play` | Human confirm (node cost) |

There is no approval tool. The console server also limits the actions the UI can call to a list, and deletion is not on it.

While the game is running, the console attaches the current frame to each message. The system prompt tells the agent to record what it says from an image alone as `inferred` and what it confirmed by operating the game as `observed`, with the run ID attached to `observed`.

### Windows execution (`sfn/`, `lambda/play.py`, `node/`, `executor/`)

The QA session is a Step Functions state machine: start the node, wait for the Systems Manager connection, prepare (check the desktop session, set the resolution to 1600x900), start the session runner, wait until the queue is empty, ingest results, stop the node. A failure at any step also stops the node.

In an interactive session, the session runner launches the game, then takes instructions from the queue one at a time and hands each to the execution agent. The execution agent loops: capture the screen, send it to the model, apply the action the model chose (click, key press, and so on) as Windows input. At the end it writes the verdict, what it saw, and screenshots to S3.

There are two execution agents. `qa_agent.py` uses Claude's computer use tool. `qa_agent_converse.py` runs the same loop with ordinary tool calls on the Bedrock Converse API, so other models that accept images and support tool calls can be used. The model for each game is chosen from the list in `lambda/models.py`.

The game must run in the desktop session of the automatically signed-in user. Commands run by Systems Manager have no desktop, so a scheduled task on the node starts the runner in the desktop session.

### Seeing the screen

| | Live screen | Amazon DCV |
|---|---|---|
| Where | Game tab of the console | New browser tab |
| How | The node overwrites a JPEG in S3 every 0.3 s and the console fetches it every 0.25 s | The DCV server streams the desktop session as video |
| Speed | About 3 frames a second | Smooth video |
| Control | View only | Mouse and keyboard |
| Connection | The console server fetches from a presigned S3 URL and relays it | Systems Manager port forwarding (8443) |
| Used for | Watching what the agent does, attaching the screen to chat | Trying things by hand, getting past a stuck point |

The live frame is the same image that is attached to chat, so the engineer and the agent see the same screen. When the screen does not change, nothing is uploaded except a heartbeat every 5 seconds. With `record` set on `start_play`, changed frames are collected and uploaded as `recording.zip` at the end of the session (the videos in the README were made this way).

## Security decisions

- The node's security group has no inbound rules. Commands and people both go through Systems Manager.
- The bucket blocks public access. The console receives images only through short-lived presigned URLs.
- The console server listens on 127.0.0.1 only and checks the Host header and a dedicated request header.
- The Gateway uses IAM auth, and the chat session calls the Gateway with a dedicated role (`qa-cma-session`).
- The Windows account password is not in the code or the repository. Keep it in a store such as AWS Secrets Manager and have a person retrieve it.

## Toward production

- Bake the software inside the node (driver, Python, game, DCV, helper files) into an AMI. Today `deploy/template.yaml` creates the instance only, and the software is installed by hand.
- Replace the console with a web front end behind your sign-in, and record approvers from the sign-in identity.
- Add nodes and assign a node per session.
- Manage DCV access with per-person permissions and session records.
