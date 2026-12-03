"""从代码生成 docs/api/README.md。由 gen-api-docs.sh 调用。"""

from pathlib import Path

from app.main import app

out = [
    "# 接口清单", "",
    "由 `scripts/gen-api-docs.sh` 从代码生成，不要手改。", "",
    "- 返回格式：`{code, message, data, trace_id}`，成功时 `code` 是 `OK`。",
    "- 除登录外都要先登录。写操作要带请求头 `X-Requested-With: aap`。",
    "- 开发环境可以在 `/api/docs` 查看参数，正式环境关闭。",
    "- `/executions/{id}/stream` 是 SSE，事件有 `status`、`text_delta`、`note`、`step`、`tool_call`、`model_call`、`done`。", "",
]  # fmt: skip
groups: dict[str, list[str]] = {}
for path, ops in app.openapi()["paths"].items():
    for method, op in ops.items():
        groups.setdefault(op["tags"][0], []).append(f"| {method.upper()} | `{path}` |")
for tag, rows in groups.items():
    out += [f"## {tag}", "", "| 方法 | 路径 |", "|---|---|", *rows, ""]
(Path(__file__).parent.parent / "docs/api/README.md").write_text("\n".join(out), "utf-8")
print(sum(map(len, groups.values())), "个接口")
