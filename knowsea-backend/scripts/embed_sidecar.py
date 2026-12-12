"""Embedding sidecar：用 dataset_rag 的 venv 执行，避免 KnowSea 重复安装重依赖。

输入（stdin JSON）：{"texts": ["..."], "mode": "doc" | "query"}
输出（stdout JSON）：{"dense": [[...]], "sparse": [{...}]}
"""

from __future__ import annotations

import json
import sys

from pymilvus.model.hybrid import BGEM3EmbeddingFunction

_model = None


def get_model() -> BGEM3EmbeddingFunction:
    global _model
    if _model is None:
        model_name = (
            "C:/AI/model/models/BAAI--bge-m3/snapshots/master"
        )
        _model = BGEM3EmbeddingFunction(
            model_name=model_name,
            device="cpu",
            use_fp16=False,
            normalize_embeddings=True,
        )
    return _model


def sparse_to_dicts(sparse, count: int) -> list[dict[int, float]]:
    result = []
    indptr = sparse.indptr
    for i in range(count):
        indices = sparse.indices[indptr[i]:indptr[i + 1]].tolist()
        values = sparse.data[indptr[i]:indptr[i + 1]].tolist()
        result.append({int(k): float(v) for k, v in zip(indices, values)})
    return result


def main() -> None:
    payload = json.loads(sys.stdin.read())
    texts = payload.get("texts") or []
    mode = payload.get("mode") or "doc"
    if not texts:
        print(json.dumps({"dense": [], "sparse": []}))
        return

    model = get_model()
    encode = model.encode_queries if mode == "query" else model.encode_documents
    embeddings = encode(texts)

    result = {
        "dense": [[float(v) for v in item] for item in embeddings["dense"]],
        "sparse": sparse_to_dicts(embeddings["sparse"], len(texts)),
    }
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
