"""등록부(DynamoDB Streams)가 바뀌면 OpenSearch 인덱스와 그래프 테이블을 갱신한다."""
from boto3.dynamodb.types import TypeDeserializer

import common

_de = TypeDeserializer()


def _image(record: dict, name: str) -> dict | None:
    img = record["dynamodb"].get(name)
    return common.plain({k: _de.deserialize(v) for k, v in img.items()}) if img else None


def handler(event, context):
    done = {"indexed": 0, "unindexed": 0, "edges_put": 0, "edges_deleted": 0, "errors": []}
    for record in event.get("Records", []):
        old, new = _image(record, "OldImage"), _image(record, "NewImage")
        item = new or old
        if not item or "type" not in item or "game" not in item:
            continue
        # 그래프: 예전 연결에서 없어진 것은 지우고 새 연결은 덮어쓴다.
        old_edges, new_edges = common.edges_of(old), common.edges_of(new)
        for k in old_edges.keys() - new_edges.keys():
            e = old_edges[k]
            common.graph.delete_item(Key={"pk": e["pk"], "sk": e["sk"]})
            done["edges_deleted"] += 1
        for e in new_edges.values():
            common.graph.put_item(Item=common.for_ddb(e))
            done["edges_put"] += 1
        # 검색 인덱스
        if item["type"] not in common.EMBEDDED_TYPES:
            continue
        try:
            if new:
                common.index_item(new)
                done["indexed"] += 1
            else:
                common.unindex_item(old)
                done["unindexed"] += 1
        except Exception as e:  # 색인 실패가 스트림 전체를 막지 않게 한다. ops의 reindex로 다시 만든다.
            done["errors"].append(f"{item['type']}:{item['id']}: {e}")
    print(done)
    return done
