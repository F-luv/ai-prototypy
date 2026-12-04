"""演示环境在新电脑上第一次部署：本机还没有这个版本的项目镜像，按 README 的命令启动要成功。

运行：AAP_DEPLOY_TESTS=1 backend/.venv/bin/pytest -c /dev/null deployment/tests
用独立的项目名、端口、镜像标签和数据卷，不读 .env，测完全部删除，不碰已有的演示环境。
"""

import base64
import os
import secrets
import socket
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AAP_DEPLOY_TESTS") != "1", reason="要真的启动 Docker，默认不跑")
REPO = Path(__file__).resolve().parents[2]


def docker(*a):
    return subprocess.run(["docker", *a], capture_output=True, text=True).stdout


def snapshot(project):
    """这台机器上别的项目的容器（含启动时间，重启就会变）、项目镜像和数据卷。"""
    ids = docker("ps", "-aq").split()
    fmt = "{{.Name}} {{.Id}} {{.Image}} {{.State.StartedAt}}"
    c = sorted(x for x in (docker("inspect", "-f", fmt, *ids) if ids else "").splitlines() if project not in x)
    i = sorted(x for x in docker("images", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}").splitlines()
               if x.startswith("ai-agent-platform/"))  # fmt: skip
    v = sorted(x for x in docker("volume", "ls", "-q").split() if project not in x)
    return c, i, v


def test_demo_first_deploy_without_project_images():
    project, tag = f"aap-demo-t{secrets.token_hex(4)}", f"demo-t{secrets.token_hex(4)}"
    images = [f"ai-agent-platform/{x}:{tag}" for x in ("backend", "frontend")]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    bad = ("AAP_", "POSTGRES_", "REDIS_", "COMPOSE_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(bad)} | {
        "COMPOSE_DISABLE_ENV_FILE": "1",  # 不读已有演示环境的 .env
        "POSTGRES_PASSWORD": secrets.token_hex(16),
        "REDIS_PASSWORD": secrets.token_hex(16),
        "AAP_ENCRYPTION_KEYS": base64.urlsafe_b64encode(os.urandom(32)).decode(),
        "AAP_ADMIN_PASSWORD": f"Aa1-{secrets.token_hex(8)}",
        "AAP_BIND": f"127.0.0.1:{port}",
        "AAP_VERSION": tag,
        "AAP_COOKIE_SECURE": "false",
        "AAP_WORKER_MEMORY": "2g",
    }
    files = ["-f", "docker-compose.yml", "-f", "docker-compose.demo.yml"]
    assert not [x for x in images if docker("images", "-q", x).strip()], "开始前不能有这个版本的项目镜像"
    before = snapshot(project)
    try:
        # README 里写的就是这条命令
        r = subprocess.run(
            ["docker", "compose", "-p", project, *files, "up", "-d", "--build", "--wait"],
            cwd=REPO, env=env, capture_output=True, text=True, timeout=900,
        )  # fmt: skip
        out = r.stdout + r.stderr
        assert r.returncode == 0, out[-3000:]
        assert "pull access denied" not in out
        running = docker("compose", "-p", project, "ps", "--format", "{{.Service}} {{.State}}")
        for service in ("backend", "worker", "frontend", "fake-llm", "demo-mcp"):
            assert f"{service} running" in running, running
        # 和后端用的是同一个本机打包的镜像
        ids = {docker("inspect", "-f", "{{.Image}}", f"{project}-{s}-1").strip() for s in ("backend", "fake-llm")}
        assert len(ids) == 1
    finally:
        subprocess.run(["docker", "compose", "-p", project, *files, "down", "-v"], cwd=REPO, env=env,
                       capture_output=True)  # fmt: skip
        for image in images:
            subprocess.run(["docker", "image", "rm", image], capture_output=True)
    assert snapshot(project) == before, "别的环境不能受影响"
