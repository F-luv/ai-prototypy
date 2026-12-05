"""真用 Docker 测真实模型环境脚本。用独立的项目名、端口、镜像标签和数据卷，测完全部删除。

运行：AAP_DEPLOY_TESTS=1 backend/.venv/bin/pytest -c /dev/null deployment/tests
测试按顺序进行，后面的用前面建好的环境。代码会复制到用户目录下的两个临时目录。
"""

import base64
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AAP_DEPLOY_TESTS") != "1", reason="要真的启动 Docker，默认不跑")
REPO = Path(__file__).resolve().parents[2]
API_KEY = "fake-key-" + secrets.token_hex(12)  # 假的，不会发给任何模型服务


def docker(*a, check=True, **kw):
    r = subprocess.run(["docker", *a], capture_output=True, text=True, **kw)
    assert not check or r.returncode == 0, r.stderr
    return r.stdout


class Env:
    def __init__(self):
        self.project = f"aap-p22-t{secrets.token_hex(4)}"
        self.tag = self.project[4:]
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = str(s.getsockname()[1])
        base = Path(tempfile.mkdtemp(prefix="aap-deploy-test-", dir=Path.home())).resolve()
        self.base, self.a, self.b = base, base / "a", base / "b"
        files = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"], cwd=REPO, capture_output=True, text=True
        )
        for f in files.stdout.split():
            if not (REPO / f).exists():
                continue  # 工作区里删掉、还没提交的文件：按工作区的样子复制
            for d in (self.a, self.b):
                (d / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / f, d / f)
        self.outputs: list[str] = []

    def run(self, folder, *args, stdin=None):
        env = os.environ | {"REAL_MODEL_PROJECT": self.project, "REAL_MODEL_PORT": self.port}
        cmd = [folder / "scripts" / "real-model-env.sh", *args]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, input=stdin)
        if args[0] != "password":
            self.outputs.append(r.stdout + r.stderr)
        return r

    def ok(self, folder, *args, **kw):
        r = self.run(folder, *args, **kw)
        assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
        return r.stdout + r.stderr

    def file(self, folder=None):
        return (folder or self.a) / ".env.real-model"

    def conf(self, folder=None):
        """配置文件的指纹。比对时用它，失败时也不会把密码打印出来。"""
        f = self.file(folder)
        return hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else None

    def secrets(self):
        return dict(x.split("=", 1) for x in self.file().read_text().splitlines())

    def containers(self):
        """容器编号、启动时间和镜像。重启、重建、换镜像都会变。"""
        ids = docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={self.project}").split()
        rows = json.loads(docker("inspect", *ids)) if ids else []
        return {c["Name"]: (c["Id"], c["State"]["StartedAt"], c["Image"], c["RestartCount"]) for c in rows}

    def images(self):
        # 排序后再比：同一秒打包的两个镜像，docker 列出的先后顺序不固定
        return sorted(docker("images", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}").split("\n"))

    def volumes(self):
        return sorted(docker("volume", "ls", "-q", "--filter", f"name={self.project}").split())

    def db(self, sql):
        return docker("exec", f"{self.project}-postgres-1", "psql", "-U", "aap", "-d", "aap", "-tAc", sql).strip()

    def files_hash(self):
        """数据库停着时，直接比对数据文件。"""
        cmd = "cd /v && find . -type f | sort | xargs sha256sum | sha256sum"
        return docker("run", "--rm", "--network", "none", "-v", f"{self.project}_pgdata:/v:ro", "postgres:17-alpine",
                      "sh", "-c", cmd)  # fmt: skip

    def rows_hash(self):
        out = docker("exec", f"{self.project}-postgres-1", "pg_dump", "-U", "aap", "aap")
        return hashlib.sha256(re.sub(r"\\(un)?restrict .*", "", out).encode()).hexdigest()

    def running(self):
        return (
            docker("inspect", "-f", "{{.State.Running}}", f"{self.project}-postgres-1", check=False).strip() == "true"
        )

    def refused(self, folder, *args, says, **kw):
        """拒绝，并且容器、镜像、数据卷、数据、两边的配置文件都没变。"""

        def snapshot():
            data = self.rows_hash() if self.running() else self.files_hash()
            conf = self.conf(self.a), self.conf(self.b)
            return self.containers(), self.images(), self.volumes(), data, conf

        before = snapshot()
        r = self.run(folder, *args, **kw)
        assert r.returncode == 2 and says in r.stderr, r.stdout[-800:] + r.stderr[-800:]
        assert snapshot() == before
        return r.stderr

    def login(self):
        web = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar())
        )

        def call(method, path, body=None):
            h = {"X-Requested-With": "aap", "Content-Type": "application/json"}
            url = f"http://127.0.0.1:{self.port}/api/v1{path}"
            data = json.dumps(body).encode() if body is not None else None
            with web.open(urllib.request.Request(url, data, h, method=method)) as r:
                return json.load(r)["data"]

        call("POST", "/auth/login", {"username": "admin", "password": self.secrets()["AAP_ADMIN_PASSWORD"]})
        return call

    def decrypted(self):
        """让平台自己的代码解密，和当初填的比。只输出对不对。"""
        token = self.db("select ciphertext from model_credential")
        code = (
            "import sys; from app.core.crypto import get_cipher; print(get_cipher().decrypt(sys.stdin.read().strip()))"
        )
        r = docker("exec", "-i", f"{self.project}-backend-1", "python", "-c", code, input=token)
        return r.strip() == API_KEY


def others(env):
    """这台机器上其他项目的容器和镜像。"""
    ids = docker("ps", "-aq").split()
    rows = json.loads(docker("inspect", *ids)) if ids else []
    c = {
        x["Name"]: (x["Id"], x["State"]["StartedAt"], x["Image"], x["RestartCount"])
        for x in rows
        if env.project not in x["Name"]
    }
    i = [x for x in env.images() if x.startswith("ai-agent-platform/") and env.tag not in x]
    v = [x for x in docker("volume", "ls", "-q").split() if env.project not in x]
    return c, i, v


@pytest.fixture(scope="module")
def env():
    e = Env()
    e.others = others(e)
    yield e
    f = ["--filter", f"label=com.docker.compose.project={e.project}"]
    for ids, cmd in (
        (docker("ps", "-aq", *f).split(), ["rm", "-f", "-v"]),
        (docker("volume", "ls", "-q", "--filter", f"name={e.project}").split(), ["volume", "rm"]),
        (docker("network", "ls", "-q", *f).split(), ["network", "rm"]),
        ([x.split()[0] for x in e.images() if f":{e.tag} " in x], ["image", "rm"]),
    ):
        if ids:
            docker(*cmd, *ids, check=False)
    shutil.rmtree(e.base)
    (Path.home() / ".cache" / f"{e.project}.lock").unlink(missing_ok=True)


def test_01_first_start_without_project_images(env):
    assert not [x for x in env.images() if env.tag in x]
    out = env.ok(env.a, "up")
    assert "已启动" in out and "pull access denied" not in out
    assert env.db("select version_num from alembic_version") == "0009"
    assert env.db("select count(*) from agent_version") == "2"
    assert oct(env.file().stat().st_mode)[-3:] == "600"
    call = env.login()
    p = next(x for x in call("GET", "/models/providers")["items"] if x["name"] == "DeepSeek")
    call("PATCH", f"/models/providers/{p['id']}", {"api_key": API_KEY})
    assert env.decrypted()


def test_02_up_again_changes_nothing(env):
    before = env.conf(), env.containers(), env.volumes()
    tables = "model_provider", "model_deployment", "agent_version", "sys_team", "model_credential"
    count = [env.db(f"select count(*) from {t}") for t in tables]
    out = env.ok(env.a, "up")
    assert "基础数据已经有了" in out and "2 份已保存的凭据都能解开" in out  # 示例工具的口令和 DeepSeek 的 Key
    after = env.conf(), env.containers(), env.volumes()
    # 数据库升级任务每次都会再跑一遍，其他容器不能重启
    for s in (before, after):
        s[1].pop(f"/{env.project}-migrate-1")
    assert after == before
    assert [env.db(f"select count(*) from {t}") for t in tables] == count


def test_03_stop_then_up_keeps_everything(env):
    conf, rows = env.conf(), env.db("select ciphertext from model_credential")
    env.ok(env.a, "stop")
    assert not env.running()
    assert "数据库停着" in env.ok(env.a, "status")
    env.ok(env.a, "up")
    assert env.conf() == conf and env.db("select ciphertext from model_credential") == rows
    assert env.decrypted()


def test_04_restart_keeps_credentials(env):
    conf, before = env.conf(), env.containers()
    env.ok(env.a, "restart")
    after = env.containers()
    name = f"/{env.project}-backend-1"
    assert after[name][0] == before[name][0] and after[name][1] != before[name][1], "只重启，不重建"
    assert env.conf() == conf and env.decrypted()
    out = env.ok(env.a, "status")
    assert "配置和数据是一套" in out and "只有你能读" in out


@pytest.mark.parametrize("args", [["up"], ["restart"], ["stop"], ["leak"], ["down", "--yes"]])
def test_04b_busy_lock_refuses_and_changes_nothing(env, args):
    """另一个操作正在进行（这里由测试自己拿着锁）时，会改环境的命令一律拒绝，什么都不动。"""
    fd = os.open(Path.home() / ".cache" / f"{env.project}.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        env.refused(env.a, *args, says="另一个操作正在进行", stdin="12345678\n")
    finally:
        os.close(fd)


@pytest.mark.parametrize("args", [["up"], ["restart"], ["stop"], ["leak"], ["down", "--yes"]])
@pytest.mark.parametrize("copied", [False, True])
def test_05_other_folder_refused(env, args, copied):
    """另一个目录，不管有没有配置文件，都不能动这套环境。"""
    if copied:
        shutil.copy2(env.file(), env.file(env.b))
    try:
        msg = env.refused(env.b, *args, says="从别的目录启动的")
        assert str(env.a) in msg
        assert env.run(env.b, "status").returncode == 2
        assert env.file(env.b).exists() == copied, "不能生成新的配置"
    finally:
        env.file(env.b).unlink(missing_ok=True)


def test_06_lost_config_refused(env):
    keep = env.file().rename(env.base / "keep")
    try:
        env.refused(env.a, "up", says="没有 .env.real-model")
        env.refused(env.a, "down", "--yes", says="没有 .env.real-model")
    finally:
        keep.rename(env.file())


def changed(env, key, value):
    f = env.file()
    f.write_text(re.sub(f"(?m)^{key}=.*$", f"{key}={value}", f.read_text()))


def mismatch(env, args):
    """密码或密钥换成别的，然后要被拒绝。"""
    good = env.file().read_text()
    other = {"POSTGRES_PASSWORD": "0" * 48, "AAP_ENCRYPTION_KEYS": "A" * 43 + "="}
    try:
        for key, says in (("POSTGRES_PASSWORD", "数据库密码登录不了"), ("AAP_ENCRYPTION_KEYS", "加密密钥解不开")):
            changed(env, key, other[key])
            msg = env.refused(env.a, *args, says=says)
            assert other[key] not in msg
            env.file().write_text(good)
    finally:
        env.file().write_text(good)


@pytest.mark.parametrize("args", [["up"], ["restart"], ["down", "--yes"]])
def test_07_08_wrong_password_or_key_refused_while_running(env, args):
    mismatch(env, args)


def test_09_wrong_password_or_key_refused_while_stopped(env):
    env.ok(env.a, "stop")
    mismatch(env, ["up"])
    assert not env.running() and not [v for v in env.volumes() if "check" in v], "检查用的副本要删掉"


def checks_left(env):
    label = ["--filter", f"label=aap.check-of={env.project}"]
    return docker("ps", "-aq", *label).split() + docker("volume", "ls", "-q", *label).split()


def kill_during_check(env, sig):
    """数据库停着时启动，等检查用的副本出现，再杀掉进程。"""
    cmd = [env.a / "scripts" / "real-model-env.sh", "up"]
    run_env = os.environ | {"REAL_MODEL_PROJECT": env.project, "REAL_MODEL_PORT": env.port}
    p = subprocess.Popen(cmd, env=run_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 60
    while not checks_left(env) and p.poll() is None and time.time() < deadline:
        time.sleep(0.05)
    assert p.poll() is None, "没等到副本出现"
    p.send_signal(sig)
    out = p.communicate(timeout=60)[0]
    env.outputs.append(out)
    return p.returncode


def test_09b_killed_check_leaves_nothing_behind(env):
    assert not env.running()
    data = env.files_hash()
    assert kill_during_check(env, signal.SIGTERM) == 130
    assert not checks_left(env), "kill 之后副本要删掉"
    assert kill_during_check(env, signal.SIGKILL) == -9
    assert not env.running() and env.files_hash() == data, "原数据没动"
    env.ok(env.a, "up")
    assert not checks_left(env), "kill -9 留下的副本，下次运行时清掉"
    assert env.decrypted()


def test_09c_leftover_copy_still_in_use_is_cleaned(env):
    """kill 发生在复制那一步时，复制用的容器还占着副本。下次运行要连它一起清掉，原数据不受影响。"""
    name = f"{env.project}-check-left1234"
    label = f"aap.check-of={env.project}"
    docker("volume", "create", "--label", label, name)
    docker("run", "-d", "--network", "none", "--label", label, "-v", f"{env.project}_pgdata:/from:ro",
           "-v", f"{name}:/to", "postgres:17-alpine", "sleep", "600")  # fmt: skip
    rows = env.rows_hash()
    env.ok(env.a, "restart")
    assert not checks_left(env) and env.rows_hash() == rows and env.decrypted()


def test_10_wrong_config_refused_when_only_volumes_remain(env):
    """容器删了，只剩数据卷，这时看不出是哪个目录的，要靠数据本身判断。"""
    docker("compose", "-p", env.project, "down")
    assert not env.containers() and env.volumes()
    env.refused(env.b, "up", says="没有 .env.real-model")
    mismatch(env, ["up"])


def test_11_moving_to_another_folder_with_the_right_config_works(env):
    """正常搬家：删容器、留数据、带上原来的配置。"""
    shutil.copy2(env.file(), env.file(env.b))
    env.ok(env.b, "up")
    assert env.decrypted()
    env.refused(env.a, "up", says="从别的目录启动的")
    docker("compose", "-p", env.project, "down")
    env.file(env.b).unlink()
    env.ok(env.a, "up")
    assert env.decrypted()


@pytest.mark.parametrize("mode", [0o777, 0o644])
def test_12_wide_permissions_refused(env, mode):
    env.file().chmod(mode)
    try:
        env.refused(env.a, "up", says="别人也能读")
        assert env.run(env.a, "password").returncode == 2
    finally:
        env.file().chmod(0o600)


def test_13_key_rotation_still_allowed(env):
    """按文档换密钥（新的在前，旧的留在后面）不能被误拦。"""
    good, new = env.file().read_text(), base64.urlsafe_b64encode(os.urandom(32)).decode()
    changed(env, "AAP_ENCRYPTION_KEYS", f"{new},{env.secrets()['AAP_ENCRYPTION_KEYS']}")
    env.ok(env.a, "up")
    assert env.decrypted()
    env.file().write_text(good)
    env.ok(env.a, "up")


def test_14_changed_admin_password_does_not_break_up(env):
    env.db("update sys_user set password_hash='x' where username='admin'")
    assert "基础数据已经有了" in env.ok(env.a, "up")


def test_15_down_needs_confirmation(env):
    env.refused(env.a, "down", says="--yes")


def test_16_no_secret_in_output_or_logs(env):
    values = [v for k, v in env.secrets().items() if re.search("PASSWORD|KEYS", k)] + [API_KEY]
    logs = "".join(docker("logs", n.lstrip("/"), check=False) for n in env.containers())
    stderr = subprocess.run(
        ["docker", "compose", "-p", env.project, "logs", "--no-color"], capture_output=True, text=True
    )
    meta = docker("volume", "inspect", *env.volumes())
    everything = "".join(env.outputs) + logs + stderr.stdout + stderr.stderr + meta
    assert len(everything) > 5000
    assert not [k for k, v in enumerate(values) if v in everything]
    out = env.ok(env.a, "leak", stdin=API_KEY[-8:] + "\n")
    assert "日志里找到 0 处，数据库里找到 0 处" in out
    assert env.run(env.a, "leak", stdin="deepseek\n").returncode == 1, "肯定存在的文字要能搜到"


def test_17_down_removes_everything(env):
    env.ok(env.a, "down", "--yes")
    assert not env.containers() and not env.volumes() and not env.file().exists()
    assert not [x for x in env.images() if env.tag in x]


def test_18_other_environments_untouched(env):
    assert others(env) == env.others
