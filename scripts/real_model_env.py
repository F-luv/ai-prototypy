# ruff: noqa: S603, S607  只运行写死的 docker 命令，不经过 shell
"""真实模型验收环境。独立的项目名、镜像标签、数据库和端口，不碰演示环境，也不读 .env。

  up        启动。第一次会生成密码和密钥，建好团队、模型和 Agent（不含 API Key）
  stop      停止，数据和密码都保留
  restart   重启，不重新打包，不重新生成密码
  status    看状态，什么都不改
  password  显示登录地址、账号和密码
  leak      检查日志和数据库里有没有 API Key 原文
  down      删除整套环境和数据，要加 --yes

启动前先确认“这份配置就是这套数据的配置”，对不上就拒绝，并且什么都不改：
  1. 配置文件只有自己能读，所在的磁盘真的支持这种限制
  2. 已有的容器是从这个目录启动的
  3. 配置里的密码能登录已有的数据库，加密密钥能解开已保存的凭据
不会重置数据库密码，不会更换加密密钥，不会自动删除数据。

数据库停着时，检查在一份只读复制出来的副本上做（见 data_copy）。副本要占和数据库一样大的磁盘，
数据越多越慢。这是给验收环境用的办法，正式部署不用这个脚本。
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env.real-model"
# 自动测试用别的项目名，免得碰到真正的验收环境。名字限制在 aap-p22- 开头，不可能是演示环境
PROJECT = os.environ.get("REAL_MODEL_PROJECT", "aap-p22-real")
TAG = PROJECT[len("aap-") :]
PORT = os.environ.get("REAL_MODEL_PORT", "18090")
SERVICES = ["backend", "worker", "frontend", "demo-mcp"]
IMAGES = [f"ai-agent-platform/{x}:{TAG}" for x in ("backend", "frontend")]
PG_IMAGE = "postgres:17-alpine"
PGDATA = f"{PROJECT}_pgdata"
# 检查用的副本：名字和标记都对得上才会删，原数据卷两样都没有
CHECK = f"{PROJECT}-check-"
CHECK_LABEL = f"aap.check-of={PROJECT}"
REQUIRED = ["POSTGRES_PASSWORD", "REDIS_PASSWORD", "AAP_ENCRYPTION_KEYS", "AAP_ADMIN_PASSWORD", "AAP_BIND",
            "AAP_VERSION"]  # fmt: skip
# 这些磁盘上的 Linux 权限不可靠：chmod 可能什么都没做，或者 Windows 那边照样能读
BAD_FS = {"9p", "v9fs", "drvfs", "virtiofs", "vfat", "msdos", "exfat", "ntfs", "ntfs3", "fuseblk", "cifs", "smb3",
          "smbfs", "vboxsf", "fuse.vmhgfs-fuse"}  # fmt: skip
MOVE_HELP = "把代码放到 Linux 自己的磁盘，例如 ~/ai-prototypy，再重新运行。不要放在 /mnt/c、/mnt/d 下面"
DOC = "处理方法见 docs/deployment/README.md 的“真实模型环境排障”"


class Refuse(Exception):
    """拒绝继续。消息会直接显示，不能含密码和密钥。"""


# ---- 配置文件 ----


def fs_type(path: Path) -> str:
    """路径所在的磁盘类型。只有 Linux 能查到，其他系统返回空。"""
    best, kind = "", ""
    with contextlib.suppress(OSError), open("/proc/mounts") as f:
        for line in f:
            where, name = (line.split(" ") + ["", "", ""])[1:3]
            where = where.encode().decode("unicode_escape")
            inside = str(path) == where or str(path).startswith(where.rstrip("/") + "/")
            if inside and len(where) >= len(best):
                best, kind = where, name
    return kind


def modes_work(folder: Path) -> bool:
    """真的建一个文件试：改了权限，读回来要跟着变。不能只看 chmod 有没有报错。"""
    probe = folder / f".env.probe-{secrets.token_hex(6)}"
    fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        for want in (0o600, 0o640, 0o600):
            os.fchmod(fd, want)
            if stat.S_IMODE(os.stat(probe).st_mode) != want:
                return False
        return True
    finally:
        os.close(fd)
        os.unlink(probe)


def check_folder() -> None:
    kind = fs_type(ROOT)
    if kind in BAD_FS:
        raise Refuse(f"这个目录在 {kind} 磁盘上，没法保证密码文件只有你能读。{MOVE_HELP}")
    if not modes_work(ROOT):
        raise Refuse(f"这个目录不支持文件权限，没法保证密码文件只有你能读。{MOVE_HELP}")
    if os.stat(ROOT).st_mode & stat.S_IWOTH:
        raise Refuse(f"所有人都能往这个目录写文件，密码文件可能被换掉。请运行：chmod o-w {ROOT}")


def check_env_file() -> None:
    check_folder()
    s = os.lstat(ENV_FILE)
    if not stat.S_ISREG(s.st_mode):
        raise Refuse(f"{ENV_FILE.name} 必须是普通文件，不能是链接")
    if s.st_uid != os.geteuid():
        raise Refuse(f"{ENV_FILE.name} 属于别的用户，拒绝使用")
    if s.st_mode & 0o077:
        raise Refuse(
            f"{ENV_FILE.name} 的权限是 {stat.S_IMODE(s.st_mode):04o}，别人也能读。请运行：chmod 600 {ENV_FILE}"
        )


def read_env() -> dict[str, str]:
    """读配置前先检查权限。缺内容就报名字，不报内容。"""
    if not os.path.lexists(ENV_FILE):
        raise Refuse("还没有启动过，请先运行：scripts/real-model-env.sh up")
    check_env_file()
    env = dict(x.split("=", 1) for x in ENV_FILE.read_text().splitlines() if "=" in x and not x.startswith("#"))
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        raise Refuse(f"{ENV_FILE.name} 里缺少 {'、'.join(missing)}。请找回原来的文件，不要自己编一个。{DOC}")
    if env["AAP_VERSION"] != TAG:
        raise Refuse(f"{ENV_FILE.name} 里的 AAP_VERSION 必须是 {TAG}，否则会盖掉别的环境的镜像")
    fernet_keys(env)
    return env


def create_env() -> None:
    check_folder()
    body = "\n".join([
        f"POSTGRES_PASSWORD={secrets.token_hex(24)}",
        f"REDIS_PASSWORD={secrets.token_hex(24)}",
        f"AAP_ENCRYPTION_KEYS={base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}",
        f"AAP_ADMIN_PASSWORD=Aa1-{secrets.token_hex(8)}",
        "AAP_ADMIN_FORCE_CHANGE=false", "AAP_COOKIE_SECURE=false", f"AAP_BIND=127.0.0.1:{PORT}",
        f"AAP_VERSION={TAG}", "AAP_WORKER_MEMORY=2g", "AAP_WORKER_CONCURRENCY=2", "",
    ])  # fmt: skip
    fd = os.open(ENV_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(body)


def fernet_keys(env: dict[str, str]) -> list[bytes]:
    out = []
    for k in filter(None, (x.strip() for x in env["AAP_ENCRYPTION_KEYS"].split(","))):
        try:
            raw = base64.urlsafe_b64decode(k)
        except ValueError:
            raw = b""
        # 平台要求写法完全规范，多一位不同的写法也不认。这里不拦，服务就会在启动后才失败
        if len(raw) != 32 or base64.urlsafe_b64encode(raw).decode() != k:
            raise Refuse(f"{ENV_FILE.name} 里的 AAP_ENCRYPTION_KEYS 格式不对。{DOC}")
        out.append(raw)
    return out


def can_decrypt(token: str, keys: list[bytes]) -> bool:
    """Fernet 密文末尾有校验码，用密钥的前 16 字节算一遍就知道能不能解开，不用真的解。"""
    try:
        data = base64.urlsafe_b64decode(token)
    except ValueError:
        return False
    return any(hmac.compare_digest(hmac.new(k[:16], data[:-32], hashlib.sha256).digest(), data[-32:]) for k in keys)


# ---- Docker ----


def clean_environ() -> dict[str, str]:
    """去掉外面的同名变量，只用配置文件里的。"""
    bad = ("AAP_", "POSTGRES_", "REDIS_", "COMPOSE_", "PGPASS")
    return {k: v for k, v in os.environ.items() if not k.startswith(bad)}


def docker(*args: str, check: bool = True, env: dict[str, str] | None = None, stdin: str | None = None):
    r = subprocess.run(
        ["docker", *args], env=clean_environ() | (env or {}), input=stdin, capture_output=True, text=True
    )
    if check and r.returncode:
        raise Refuse(f"docker {args[0]} 失败：{r.stderr.strip()[-300:]}")
    return r


def compose(*args: str, capture: bool = False):
    cmd = ["docker", "compose", "--env-file", str(ENV_FILE), "-p", PROJECT,
           "-f", str(ROOT / "docker-compose.yml"), "-f", str(ROOT / "docker-compose.realmodel.yml"), *args]  # fmt: skip
    # 保险措施：镜像不带打包记录，避免没改代码也重建容器。测过的 Docker 上不加也正常
    env = clean_environ() | {"BUILDX_NO_DEFAULT_ATTESTATIONS": "1"}
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=capture, text=True)
    if r.returncode:
        detail = f"：{r.stderr.strip()[-300:]}" if capture else "。请看上面最早的一条报错"
        raise Refuse(f"docker compose {args[0]} 失败{detail}")
    return r


def containers() -> list[dict]:
    ids = docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}").stdout.split()
    return json.loads(docker("inspect", *ids).stdout) if ids else []


def volumes() -> list[str]:
    return docker("volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}").stdout.split()


def has_pgdata() -> bool:
    return PGDATA in volumes()


def label(c: dict, name: str) -> str:
    return c["Config"]["Labels"].get(f"com.docker.compose.{name}", "")


# ---- 确认配置和数据是一套 ----


def check_owner(found: list[dict]) -> None:
    for c in found:
        folder = label(c, "project.working_dir")
        if os.path.realpath(folder) != str(ROOT):
            raise Refuse(
                f"已经有一套同名环境，是从别的目录启动的：{folder}\n"
                f"现在的目录：{ROOT}\n两边的密码可能不一样，从这里启动会弄坏那一套。请回到原来的目录操作。{DOC}"
            )


SQL = """select ciphertext from model_credential
         union all select auth_ciphertext from mcp_server where auth_ciphertext is not null"""


def query(where: str, host: str, env: dict[str, str], sql: str) -> str:
    """密码走环境变量，不出现在命令行里。"""
    cmd = f'exec psql -h "{host}" -U aap -d aap -v ON_ERROR_STOP=1 -tA -c "$SQL"'
    r = docker(
        "exec", "-e", "PGPASSWORD", "-e", "SQL", where, "sh", "-c", cmd,
        check=False, env={"PGPASSWORD": env["POSTGRES_PASSWORD"], "SQL": sql},
    )  # fmt: skip
    if r.returncode == 0:
        return r.stdout
    if "password authentication failed" in r.stderr:
        raise Refuse(
            f"{ENV_FILE.name} 里的数据库密码登录不了已有的数据库。这份配置和已有的数据不是一套。\n"
            f"请找回原来的 {ENV_FILE.name}。不会自动重置密码，也不会删除数据。{DOC}"
        )
    raise Refuse(f"没法确认已有的数据库能不能用：{r.stderr.strip().splitlines()[-1:] or '没有说明'}。{DOC}")


def check_data(where: str, host: str, env: dict[str, str]) -> int:
    """返回核对过的凭据份数。0 份时只核对了数据库密码，加密密钥没东西可试。"""
    ready = query(
        where, host, env, "select count(*) from pg_tables where tablename in ('model_credential','mcp_server')"
    )
    if ready.strip() != "2":
        return 0  # 上次还没建好表就中断了，没有凭据
    keys = fernet_keys(env)
    saved = query(where, host, env, SQL).split()
    bad = [t for t in saved if not can_decrypt(t, keys)]
    if bad:
        raise Refuse(
            f"{ENV_FILE.name} 里的加密密钥解不开已保存的 {len(bad)} 份凭据。这份配置和已有的数据不是一套。\n"
            f"请找回原来的 {ENV_FILE.name}。不会自动更换密钥，也不会删除数据。{DOC}"
        )
    return len(saved)


def checked(n: int | None) -> str:
    if n is None:
        return "还没有数据，不用核对"
    if n == 0:
        return "数据库密码对得上。还没有保存过凭据，加密密钥要等保存凭据以后才能核对"
    return f"配置和数据是一套：数据库密码对得上，{n} 份已保存的凭据都能解开"


# 副本里的登录规则：只有输对密码才能连
HBA = "local all all trust\nhost all all 127.0.0.1/32 scram-sha-256\n"


# 先看磁盘够不够（要留出两倍数据库大小再多 256MB），够了再复制。原数据以只读方式挂进来，复制失败也碰不到它
COPY = """[ -f /from/PG_VERSION ] || exit 9
need=$(du -sk /from | cut -f1); free=$(df -Pk /to | awk 'NR==2{print $4}')
[ "$free" -gt $((need * 2 + 262144)) ] || exit 8
cp -a /from/. /to/ && rm -f /to/postmaster.pid && cat > /to/pg_hba.conf"""


def remove_check(name: str) -> None:
    if not name.startswith(CHECK) or name == PGDATA:  # 多一道保险：绝不删原数据卷
        raise AssertionError(name)
    # 被打断时，复制用的容器可能还在跑、还占着副本，要先删它。rm -v 只删匿名卷，不会删到原数据卷
    users = docker("ps", "-aq", "--filter", f"volume={name}", check=False).stdout.split()
    docker("rm", "-f", "-v", name, *users, check=False)
    docker("volume", "rm", name, check=False)


def clean_checks() -> None:
    """上次检查被强行打断（断电、kill -9）留下的副本，在这里清掉。持锁时才调用，不会删到正在用的。"""
    label = ["--filter", f"label={CHECK_LABEL}"]
    names = docker("ps", "-a", "--format", "{{.Names}}", *label).stdout.split()
    names += docker("volume", "ls", "-q", *label).stdout.split()
    for name in sorted(set(names)):
        if name.startswith(CHECK):
            remove_check(name)


def data_in_use() -> list[str]:
    """正在用这个数据卷的运行中容器。"""
    return docker("ps", "--format", "{{.Names}}", "--filter", f"volume={PGDATA}").stdout.split()


@contextlib.contextmanager
def data_copy():
    """数据库停着时，把数据只读复制一份，在不联网、不开端口的副本上检查。原数据一个字节都不动。
    结束、出错、Ctrl-C、被 kill（TERM、HUP）都会删掉副本；kill -9 留下的，下次 clean_checks 清掉。"""
    name = f"{CHECK}{secrets.token_hex(4)}"
    try:
        if data_in_use():
            raise Refuse("数据库刚刚被别的操作启动了，没法在副本上检查。请重新运行")
        docker("volume", "create", "--label", CHECK_LABEL, name)
        r = docker(
            "run", "-i", "--rm", "--network", "none", "--label", CHECK_LABEL,
            "-v", f"{PGDATA}:/from:ro", "-v", f"{name}:/to", PG_IMAGE, "sh", "-c", COPY, check=False, stdin=HBA,
        )  # fmt: skip
        if r.returncode == 9:
            yield None  # 数据库还没初始化
            return
        if r.returncode == 8:
            raise Refuse(f"磁盘空间不够放检查用的副本（要留出数据库两倍大小）。原数据没有动。请清理磁盘后再运行。{DOC}")
        if r.returncode:
            raise Refuse(f"没法读取已有的数据库：{r.stderr.strip()[-300:]}。原数据没有动。{DOC}")
        if data_in_use():  # 复制期间有人启动了数据库，副本可能是半截的
            raise Refuse("检查期间数据库被启动了，副本可能不完整，已放弃。请重新运行")
        data = f"{name}:/var/lib/postgresql/data"
        docker("run", "-d", "--name", name, "--network", "none", "--label", CHECK_LABEL, "-v", data, PG_IMAGE)
        for _ in range(60):
            if docker("exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "aap", check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            raise Refuse(f"已有的数据库启动不了，没法检查。{DOC}")
        yield name
    finally:
        remove_check(name)


def guard() -> int | None:
    """任何会改动环境的操作之前都要过，并且要在锁里调用。返回核对过的凭据份数，没有数据时返回 None。"""
    clean_checks()
    found, data = containers(), has_pgdata()
    check_owner(found)
    if not os.path.lexists(ENV_FILE):
        if found or volumes():
            raise Refuse(
                f"已经有一套环境和数据，但这个目录里没有 {ENV_FILE.name}。\n"
                f"重新生成会和已有的数据对不上。请找回原来的文件。{DOC}"
            )
        return None
    env = read_env()
    if not data:
        return None
    others = [
        c["Name"].lstrip("/")
        for c in json.loads(docker("inspect", *ids).stdout)
        if label(c, "project") != PROJECT
    ] if (ids := docker("ps", "-aq", "--filter", f"volume={PGDATA}").stdout.split()) else []  # fmt: skip
    if others:
        raise Refuse(f"数据卷正被别的容器使用：{'、'.join(others)}。请先处理它们")
    pg = next((c for c in found if label(c, "service") == "postgres"), None)
    state = pg["State"]["Status"] if pg else "没有"
    if state == "running":
        # 容器里走本机地址不用密码，所以要走它的网络地址
        return check_data(pg["Id"], "$(hostname -i | cut -d' ' -f1)", env)
    if state in ("没有", "exited", "created"):
        with data_copy() as copy:
            return check_data(copy, "127.0.0.1", env) if copy else None
    raise Refuse(f"数据库容器的状态是 {state}，没法检查。请先运行：scripts/real-model-env.sh stop")


def interrupted(signum, frame):
    """被 kill（TERM）或关掉终端（HUP）时，和 Ctrl-C 一样先清理副本再退出。"""
    raise KeyboardInterrupt


@contextlib.contextmanager
def lock():
    """同一个项目名的操作一次只做一个，不管从哪个目录运行。锁住整个操作，从检查到做完。进程结束会自动放开。
    只管住同一个用户；别的用户或直接用 docker 命令改环境，管不住。"""
    folder = Path.home() / ".cache"
    folder.mkdir(exist_ok=True)
    fd = os.open(folder / f"{PROJECT}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    except BlockingIOError:
        raise Refuse("另一个操作正在进行，请等它结束") from None
    finally:
        os.close(fd)


# ---- 命令 ----


def up() -> None:
    print(checked(guard()))
    if not os.path.lexists(ENV_FILE):
        create_env()
    env = read_env()
    # 先打包再启动。migrate、worker、demo-mcp 和 backend 共用一个镜像，没打包好就启动会去网上拉，然后失败
    compose("build", "backend", "frontend")
    compose("up", "-d", "--no-build", "--wait", *SERVICES)
    url = f"http://{env['AAP_BIND']}"
    made = query(f"{PROJECT}-postgres-1", "$(hostname -i | cut -d' ' -f1)", env, "select count(*) from model_provider")
    if made.strip() == "0":
        seed = [sys.executable, str(ROOT / "devtools" / "seed_real_model.py"), url]
        if subprocess.run(seed, env=clean_environ() | {"AAP_ADMIN_PASSWORD": env["AAP_ADMIN_PASSWORD"]}).returncode:
            raise Refuse("服务已启动，但建基础数据失败，请看上面的报错")
    else:
        print("基础数据已经有了")
    print(f"已启动：{url}")


def stop() -> None:
    check_owner(containers())  # 停止不会动数据，配置对不上时也要能停
    read_env()
    compose("stop")
    print("已停止，数据和密码都保留。再启动：scripts/real-model-env.sh up")


def restart() -> None:
    print(checked(guard()))
    env = read_env()
    if not containers():
        raise Refuse("没有可以重启的容器，请运行：scripts/real-model-env.sh up")
    compose("restart", "postgres", "redis", *SERVICES)
    compose("up", "-d", "--no-build", "--no-recreate", "--wait", *SERVICES)
    print(f"已重启：http://{env['AAP_BIND']}")


def status() -> None:
    found = containers()
    print(f"项目 {PROJECT}\n目录 {ROOT}")
    for c in found:
        health = (c["State"].get("Health") or {}).get("Status", "")
        print(f"  {label(c, 'service'):10} {c['State']['Status']} {health}".rstrip())
    if not found:
        print("  没有容器")
    print(f"  数据卷 {'有' if has_pgdata() else '没有'}")
    if not found and not volumes() and not os.path.lexists(ENV_FILE):
        print("还没有启动过")
        return
    check_owner(found)
    if not os.path.lexists(ENV_FILE):
        raise Refuse(f"这个目录里没有 {ENV_FILE.name}。{DOC}")
    env = read_env()
    print(f"地址 http://{env['AAP_BIND']}")
    print("配置文件正常，只有你能读")
    pg = next((c for c in found if label(c, "service") == "postgres"), None)
    if pg and pg["State"]["Status"] == "running":
        print(checked(check_data(pg["Id"], "$(hostname -i | cut -d' ' -f1)", env)))
    else:
        print("数据库停着，启动时会检查配置和数据是不是一套")


def password() -> None:
    env = read_env()
    print(f"地址 http://{env['AAP_BIND']}\n账号 admin\n密码 {env['AAP_ADMIN_PASSWORD']}")


def leak() -> None:
    guard()
    read_env()
    ask = "输入 API Key 的后 8 位（不会显示）："
    part = getpass.getpass(ask) if sys.stdin.isatty() else sys.stdin.readline().strip()
    if len(part) != 8:
        raise Refuse("要正好 8 位")
    # 取不出内容就报错，不会误报 0
    logs = compose("logs", "--no-color", capture=True)
    data = compose("exec", "-T", "postgres", "pg_dump", "-U", "aap", "--inserts", "aap", capture=True)
    if not logs.stdout or not data.stdout:
        raise Refuse("没有取到内容")
    n = [sum(part in line for line in x.splitlines()) for x in (logs.stdout + logs.stderr, data.stdout)]
    print(f"日志里找到 {n[0]} 处，数据库里找到 {n[1]} 处。都是 0 才对")
    if any(n):
        sys.exit(1)


def down() -> None:
    guard()
    read_env()
    if sys.argv[2:] != ["--yes"]:
        raise Refuse("这会删除整套环境、全部数据和密码，不能恢复。确认后运行：scripts/real-model-env.sh down --yes")
    compose("down", "-v")
    for image in IMAGES:  # 启动失败时镜像可能还没打包出来，有才删
        if docker("image", "inspect", image, check=False).returncode == 0:
            docker("image", "rm", image)
    ENV_FILE.unlink()
    print("已删除。请到 Claude 和 DeepSeek 后台把测试用的 API Key 也停用")


def main() -> None:
    commands = {f.__name__: f for f in (up, stop, restart, status, password, leak, down)}
    run = commands.get(sys.argv[1]) if len(sys.argv) > 1 else None
    if not run:
        print(__doc__.strip())
        sys.exit(1)
    try:
        if not re.fullmatch(r"aap-p22-[a-z0-9]{1,20}", PROJECT) or not PORT.isdigit():
            raise Refuse("项目名或端口不正确")
        try:
            ok = docker("info", check=False).returncode == 0
        except FileNotFoundError:
            raise Refuse("缺少 docker，请先安装") from None
        if not ok:
            raise Refuse("Docker 没有启动，或者没有权限使用")
        for s in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, interrupted)
        # status 和 password 只读不改，不用排队
        with lock() if run in (up, stop, restart, leak, down) else contextlib.nullcontext():
            run()
    except Refuse as e:
        print(f"已拒绝：{e}" if run is not status else f"有问题：{e}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print("已中断。再运行一次同样的命令即可，上次没做完的会重新检查", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
