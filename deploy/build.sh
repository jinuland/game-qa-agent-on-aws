#!/bin/bash
# 배포 묶음(build/bundle.zip)을 만든다. 저장소 폴더에서 실행한다: bash deploy/build.sh
# build/stage/는 버킷에 놓일 모양 그대로다. 처음에는 aws s3 sync build/stage s3://<버킷>/ 으로 올린다.
# 그 뒤로는 묶음을 s3://<버킷>/deploy/bundle.zip에 올리고 Lambda qa-kb-deploy의 unpack을 불러도 각 파일이 제자리에 놓인다.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m py_compile lambda/*.py agent/main.py node/session_runner.py node/helpers/runner.py seed/build_seed.py executor/qa_agent.py executor/qa_agent_converse.py
python3 -c "import json; json.load(open('lambda/tool_schema.json')); json.load(open('sfn/qa-session.asl.json'))"
find . -name __pycache__ -type d -prune -exec rm -rf {} +
rm -rf build/stage && mkdir -p build/stage/deploy build/stage/agent build/stage/agentcore/qa_scenario_agent
python3 seed/build_seed.py executor/tests build/stage/deploy/seed.json > build/seed-counts.txt
(cd lambda && zip -q ../build/stage/deploy/lambda.zip *.py)
cp lambda/tool_schema.json sfn/qa-session.asl.json build/stage/deploy/
# AgentCore Runtime의 에이전트 묶음(선택). build/agent에 boto3와 의존 패키지를 미리 넣어 두었을 때만 만든다.
if [ -d build/agent ]; then
  cp agent/main.py build/agent/main.py
  (cd build/agent && zip -qr ../stage/agentcore/qa_scenario_agent/agent.zip . -x '*__pycache__*')
else
  echo "build/agent가 없어 AgentCore Runtime 묶음은 건너뜁니다." >&2
fi
cp node/session_runner.py node/helpers/runner.py executor/qa_agent.py executor/qa_agent_converse.py build/stage/agent/
# Windows PowerShell 5.1이 한글 주석을 읽도록 BOM을 붙인다.
# 노드 보조 파일(sync.ps1, task.ps1, setres-task.ps1)은 deploy/node/에 둔다. 노드를 처음 준비할 때 한 번 받는다.
mkdir -p build/stage/deploy/node
python3 - <<'PY'
import pathlib
for src, dst in [("node/session.ps1", "build/stage/agent/session.ps1"),
                 ("node/helpers/sync.ps1", "build/stage/deploy/node/sync.ps1"),
                 ("node/helpers/task.ps1", "build/stage/deploy/node/task.ps1"),
                 ("node/helpers/setres-task.ps1", "build/stage/deploy/node/setres-task.ps1")]:
    data = pathlib.Path(src).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    pathlib.Path(dst).write_bytes(b"\xef\xbb\xbf" + data)
PY
rm -f build/bundle.zip && (cd build/stage && zip -qr ../bundle.zip .)
unzip -l build/bundle.zip | tail -n +4 | awk '{print $1, $4}'
