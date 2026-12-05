"""给真实模型验收环境建基础数据，不含 API Key。重复运行不会重复建。由 scripts/real-model-env.sh 调用。"""

import json
import os
import sys
import urllib.request
from http.cookiejar import CookieJar

BASE = sys.argv[1] + "/api/v1"
web = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar()))


def call(method: str, path: str, body: dict | None = None):
    headers = {"X-Requested-With": "aap", "Content-Type": "application/json"}
    data = None if body is None else json.dumps(body).encode()
    with web.open(urllib.request.Request(BASE + path, data, headers, method=method)) as r:  # noqa: S310  地址由脚本写死
        return json.load(r)["data"]


call("POST", "/auth/login", {"username": "admin", "password": os.environ["AAP_ADMIN_PASSWORD"]})
if call("GET", "/models/providers")["total"]:
    print("基础数据已经有了")
    sys.exit()

team = call("POST", "/teams", {"name": "验收组", "code": "real-test"})["id"]
call("PUT", f"/teams/{team}/members", {"user_id": call("GET", "/auth/me")["id"], "member_role": "member"})

server = call("POST", "/mcp-servers", {
    "code": "demo", "name": "示例工具", "transport": "streamable_http", "url": "http://demo-mcp:9100/mcp",
    "auth_type": "bearer", "auth_secret": "demo-token-for-local-only",
})  # fmt: skip
call("POST", f"/mcp-servers/{server['id']}/sync")
# 只开放加法，没有副作用
add = next(t["id"] for t in call("GET", "/tools")["items"] if t["tool_name"] == "add")
call("PATCH", f"/tools/{add}", {"enabled": True, "team_ids": [team]})

for code, name, ptype, url, model, runtime in (
    ("claude", "Claude", "anthropic", "https://api.anthropic.com", "claude-haiku-5-5", "claude"),
    ("deepseek", "DeepSeek", "deepseek", "https://api.deepseek.com", "deepseek-flash", "generic"),
):
    p = call("POST", "/models/providers", {"name": name, "provider_type": ptype, "base_url": url})
    d = call("POST", "/models/deployments", {
        "provider_id": p["id"], "name": f"{name} 验收", "model_name": model, "capabilities": ["streaming", "tools"],
        "max_output_tokens": 2000, "scope": "team", "team_ids": [team],
    })  # fmt: skip
    r = call("POST", "/models/routes", {"code": code, "name": f"{name} 验收", "deployment_id": d["id"]})
    a = call("POST", "/agents", {
        "code": f"{code}-test", "name": f"{name} 验收助手", "team_id": team, "runtime_type": runtime,
        "model_route_id": r["id"], "system_prompt": "你是测试助手，回答尽量简短。做加法时必须用工具。",
        "tool_ids": [add],
    })  # fmt: skip
    call("POST", f"/agents/{a['id']}/publish", {"expected_revision": a["revision"]})
print("已建好：团队、示例工具、两个模型、两条路由、两个 Agent。还没有 API Key")
print("两个 Agent 发布后是停用的。填好 API Key 后，到“Agent 管理”里点“启用”")
