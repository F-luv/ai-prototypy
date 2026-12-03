"""示例 MCP 服务，只用于测试和演示。

python demo_mcp.py                 STDIO 方式
python demo_mcp.py --http 9100     Streamable HTTP 方式；设置 DEMO_MCP_TOKEN 后要求 Bearer 认证
"""

import argparse
import asyncio
import os

from mcp.server.mcpserver import MCPServer

server = MCPServer("demo")


@server.tool(description="两个整数相加")
def add(a: int, b: int) -> int:
    return a + b


@server.tool(description="原样返回文本")
def echo(text: str) -> str:
    return text


@server.tool(description="总是失败，用于测试错误记录")
def fail() -> str:
    raise ValueError("工具内部出错了")


@server.tool(description="等待若干秒，用于测试超时和取消")
async def wait(seconds: float) -> str:
    await asyncio.sleep(seconds)
    return "done"


@server.tool(description="返回本进程能看到的环境变量名，用于验证环境隔离")
def env_names() -> str:
    return ",".join(sorted(os.environ))


def http_app():
    from mcp.server.transport_security import TransportSecuritySettings

    inner = server.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False)
    )
    token = os.environ.get("DEMO_MCP_TOKEN")

    async def app(scope, receive, send):
        if scope["type"] == "http" and token:
            headers = dict(scope["headers"])
            if headers.get(b"authorization") != f"Bearer {token}".encode():
                await send({"type": "http.response.start", "status": 401, "headers": []})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await inner(scope, receive, send)

    return app


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--http", type=int)
    p.add_argument("--host", default="127.0.0.1")
    a = p.parse_args()
    if a.http:
        import uvicorn

        uvicorn.run(http_app(), host=a.host, port=a.http, log_level="warning")
    else:
        server.run("stdio")
