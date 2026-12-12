"""接口冒烟测试：启动服务后运行 `python scripts/smoke_test.py`。

只用标准库，不引入额外测试依赖，方便边学边改。
"""

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"


def call(method: str, path: str, data: dict | None = None) -> tuple[int, dict]:
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=body,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def check(name: str, method: str, path: str, data: dict | None = None, expect: int = 200):
    status, payload = call(method, path, data)
    ok = status == expect
    print(f"{'[OK]' if ok else '[FAIL]'} {name}: {method} {path} -> {status}")
    if not ok:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return ok


def main() -> int:
    results = [
        check("服务信息", "GET", "/"),
        check("存活检查", "GET", "/health/live"),
        check("就绪检查", "GET", "/health/ready"),
        check("知识库列表", "GET", "/api/v1/knowledge-bases"),
        check("检索", "POST", "/api/v1/retrieval/search",
              {"query": "工单超时如何升级处理？", "top_k": 3}),
        check("问答", "POST", "/api/v1/chat/completions",
              {"question": "差旅报销标准是多少？", "top_k": 3}),
        check("无依据拒答", "POST", "/api/v1/chat/completions",
              {"question": "公司今年的年假天数是多少？"}),
        check("评测集列表", "GET", "/api/v1/evaluation-sets"),
        check("不存在资源", "GET", "/api/v1/knowledge-bases/not-exist", expect=404),
    ]
    print(f"\n通过 {sum(results)} / {len(results)}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
