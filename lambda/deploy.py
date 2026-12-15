"""배포 도우미(프로토타입용). S3에 올린 묶음(deploy/bundle.zip)을 풀어 제자리에 둔다.

묶음 하나만 올리면 Lambda 코드, 에이전트 코드, 노드 코드, 상태 머신 정의가 함께 갱신되게 하려는 것이다.
운영에서는 배포 파이프라인이 맡을 일이다.
"""
import io
import os
import zipfile

import boto3

BUCKET = os.environ["EVIDENCE_BUCKET"]
ALLOWED = ("agent/", "deploy/", "agentcore/")
_s3 = boto3.client("s3")


def handler(event, context):
    action = event.get("action")
    if action == "unpack":
        data = _s3.get_object(Bucket=BUCKET, Key=event.get("key", "deploy/bundle.zip"))["Body"].read()
        done = []
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                if name.endswith("/") or not name.startswith(ALLOWED) or ".." in name:
                    continue
                _s3.put_object(Bucket=BUCKET, Key=name, Body=z.read(name))
                done.append(name)
        return {"unpacked": done}
    if action == "text":
        return {"text": _s3.get_object(Bucket=BUCKET, Key=event["key"])["Body"].read().decode("utf-8")}
    return {"error": "action은 unpack 또는 text입니다."}
