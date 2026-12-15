#!/bin/bash
# 배포 묶음(build/bundle.zip)을 만든다. 저장소 폴더에서 실행한다: bash deploy/build.sh
# 묶음을 s3://<버킷>/deploy/bundle.zip에 올리고 Lambda qa-kb-deploy의 unpack을 부르면 각 파일이 제자리에 놓인다.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m py_compile lambda/*.py agent/main.py node/session_runner.py seed/build_seed.py executor/qa_agent.py executor/qa_agent_converse.py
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
cp node/session_runner.py executor/qa_agent.py executor/qa_agent_converse.py build/stage/agent/
# Windows PowerShell 5.1이 한글 주석을 읽도록 BOM을 붙인다.
python3 -c "import sys; d=open('node/session.ps1','rb').read(); open('build/stage/agent/session.ps1','wb').write(b'\xef\xbb\xbf'+d.replace(b'\n', b'\r\n'))"
rm -f build/bundle.zip && (cd build/stage && zip -qr ../bundle.zip .)
unzip -l build/bundle.zip | tail -n +4 | awk '{print $1, $4}'
