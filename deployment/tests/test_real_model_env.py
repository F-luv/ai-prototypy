"""真实模型环境脚本的快速测试，不用 Docker。

运行：backend/.venv/bin/pytest -c /dev/null deployment/tests
真用 Docker 的测试在 test_real_model_env_docker.py。
"""

import fcntl
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "real_model_env.py"
SECRET = "S3CRET-value-000001"


@pytest.fixture
def mod(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("real_model_env", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "ROOT", tmp_path)
    monkeypatch.setattr(m, "ENV_FILE", tmp_path / ".env.real-model")
    tmp_path.chmod(0o755)
    return m


def test_created_file_is_private_and_unique(mod):
    mod.create_env()
    first = mod.ENV_FILE.read_text()
    assert oct(mod.ENV_FILE.stat().st_mode)[-3:] == "600"
    env = mod.read_env()
    assert env["AAP_VERSION"] == "p22-real"
    Fernet(env["AAP_ENCRYPTION_KEYS"])  # 格式平台能用
    with pytest.raises(FileExistsError):  # 绝不覆盖
        mod.create_env()
    assert mod.ENV_FILE.read_text() == first
    mod.ENV_FILE.unlink()
    mod.create_env()
    assert not set(re.findall("=(.{20,})", first)) & set(re.findall("=(.{20,})", mod.ENV_FILE.read_text()))


@pytest.mark.parametrize("mode", [0o777, 0o666, 0o644, 0o640, 0o604])
def test_wide_permissions_refused(mod, mode):
    mod.create_env()
    mod.ENV_FILE.chmod(mode)
    with pytest.raises(mod.Refuse, match="别人也能读") as e:
        mod.read_env()
    assert not any(v in str(e.value) for v in re.findall("=(.{20,})", mod.ENV_FILE.read_text()))


def test_link_and_other_owner_refused(mod, monkeypatch):
    mod.create_env()
    real = mod.ENV_FILE.rename(mod.ROOT / "other")
    mod.ENV_FILE.symlink_to(real)
    with pytest.raises(mod.Refuse, match="链接"):
        mod.read_env()
    mod.ENV_FILE.unlink()
    real.rename(mod.ENV_FILE)
    monkeypatch.setattr(os, "geteuid", lambda: 12345)
    with pytest.raises(mod.Refuse, match="别的用户"):
        mod.read_env()


@pytest.mark.parametrize("kind", ["9p", "drvfs", "virtiofs", "vfat", "ntfs3", "cifs"])
def test_windows_mounts_refused(mod, monkeypatch, kind):
    """WSL 里的 /mnt/c、/mnt/d。文件权限看着对也不行，因为 Windows 那边照样能读。"""
    monkeypatch.setattr(mod, "fs_type", lambda p: kind)
    with pytest.raises(mod.Refuse, match="/mnt/d"):
        mod.create_env()
    assert not list(mod.ROOT.iterdir()), "拒绝时不能留下文件"


def test_chmod_that_does_nothing_is_detected(mod, monkeypatch):
    """chmod 没报错，但权限没变：不能当成安全。"""
    monkeypatch.setattr(os, "fchmod", lambda *a: None)
    with pytest.raises(mod.Refuse, match="不支持文件权限"):
        mod.create_env()
    assert not list(mod.ROOT.iterdir())


@pytest.mark.skipif(sys.platform != "darwin", reason="用 macOS 的磁盘映像做一块真的 FAT 盘")
def test_real_fat_disk_refused(mod, monkeypatch, tmp_path):
    image, where = tmp_path / "fat.dmg", tmp_path / "fat"
    where.mkdir()
    subprocess.run(["hdiutil", "create", "-quiet", "-size", "5m", "-fs", "MS-DOS", "-volname", "T", image], check=True)
    subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", where, image], check=True)
    try:
        monkeypatch.setattr(mod, "ROOT", where)
        monkeypatch.setattr(mod, "ENV_FILE", where / ".env.real-model")
        with pytest.raises(mod.Refuse, match="不支持文件权限"):
            mod.create_env()
        assert not list(where.glob(".env*"))
    finally:
        subprocess.run(["hdiutil", "detach", "-quiet", "-force", where], check=True)


def test_world_writable_folder_refused(mod):
    mod.ROOT.chmod(0o777)
    with pytest.raises(mod.Refuse, match="所有人"):
        mod.create_env()


@pytest.mark.parametrize("key", ["POSTGRES_PASSWORD", "AAP_ENCRYPTION_KEYS"])
def test_incomplete_file_refused(mod, key):
    mod.create_env()
    mod.ENV_FILE.write_text(re.sub(f"{key}=.*", f"{key}=", mod.ENV_FILE.read_text()))
    with pytest.raises(mod.Refuse, match=key):
        mod.read_env()


def test_bad_key_format_and_wrong_tag_refused(mod):
    mod.create_env()
    good = mod.ENV_FILE.read_text()
    mod.ENV_FILE.write_text(re.sub("AAP_ENCRYPTION_KEYS=.*", f"AAP_ENCRYPTION_KEYS={SECRET}", good))
    with pytest.raises(mod.Refuse, match="格式不对") as e:
        mod.read_env()
    assert SECRET not in str(e.value)
    # 长度对但写法不规范，平台不认，也要在启动前拦下
    mod.ENV_FILE.write_text(re.sub("AAP_ENCRYPTION_KEYS=.*", "AAP_ENCRYPTION_KEYS=" + "B" * 43 + "=", good))
    with pytest.raises(mod.Refuse, match="格式不对"):
        mod.read_env()
    mod.ENV_FILE.write_text(good.replace("AAP_VERSION=p22-real", "AAP_VERSION=0.1.0"))  # 演示环境的标签
    with pytest.raises(mod.Refuse, match="镜像"):
        mod.read_env()


def test_can_decrypt_agrees_with_fernet(mod):
    a, b = Fernet.generate_key(), Fernet.generate_key()
    token = Fernet(a).encrypt(b"sk-x").decode()
    ka, kb = (mod.fernet_keys({"AAP_ENCRYPTION_KEYS": k.decode()}) for k in (a, b))
    assert mod.can_decrypt(token, ka) and not mod.can_decrypt(token, kb)
    assert mod.can_decrypt(token, kb + ka), "换密钥后，旧的留在后面也能解"
    assert not mod.can_decrypt(token[:-8] + "AAAAAAA=", ka) and not mod.can_decrypt("###", ka)


def test_second_operation_waits_its_turn(mod, monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    with mod.lock(), pytest.raises(mod.Refuse, match="正在进行"), mod.lock():
        pass
    with mod.lock():  # 结束后能再用
        pass
    assert fcntl


@pytest.mark.parametrize("name", ["up", "stop", "restart", "leak", "down"])
def test_lock_covers_the_whole_operation(mod, monkeypatch, tmp_path, name):
    """锁要从检查一直管到做完，不是只管检查。在命令执行到最后一步时，别人还拿不到锁。"""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(mod, "docker", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    seen = []

    def last_step():
        fd = os.open(tmp_path / ".cache" / f"{mod.PROJECT}.lock", os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            seen.append("没锁住")
        except BlockingIOError:
            seen.append("锁着")
        finally:
            os.close(fd)

    last_step.__name__ = name  # 脚本按函数名找命令
    monkeypatch.setattr(mod, name, last_step)
    monkeypatch.setattr(sys, "argv", ["x", name])
    mod.main()
    assert seen == ["锁着"]


class FakeDocker:
    """记下所有 docker 命令，按需要返回结果。"""

    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    def __call__(self, *args, check=True, **kw):
        self.calls.append(args)
        out = self.answers.get(args[:2], "")
        out = out.pop(0) if isinstance(out, list) else out
        return subprocess.CompletedProcess(args, 0, out, "")

    def removed(self):
        return [a[-1] for a in self.calls if a[:2] in (("rm", "-f"), ("volume", "rm"))]


def test_cleanup_never_touches_the_real_data(mod, monkeypatch):
    fake = FakeDocker({
        ("ps", "-a"): f"{mod.CHECK}aa\n{mod.PGDATA}\nsomething-else\n",
        ("volume", "ls"): f"{mod.CHECK}aa\n{mod.PGDATA}\n{mod.PROJECT}_redisdata\n",
    })  # fmt: skip
    monkeypatch.setattr(mod, "docker", fake)
    mod.clean_checks()
    assert fake.removed() == [f"{mod.CHECK}aa", f"{mod.CHECK}aa"]
    for bad in (mod.PGDATA, "aap-p22-real_pgdata", "other"):
        with pytest.raises(AssertionError):
            mod.remove_check(bad)


@pytest.mark.parametrize(("code", "says"), [(8, "磁盘空间不够"), (1, "没法读取")])
def test_failed_copy_is_removed_and_explained(mod, monkeypatch, code, says):
    fake = FakeDocker()
    monkeypatch.setattr(
        mod, "docker", lambda *a, **k: subprocess.CompletedProcess(a, code, "", "x") if a[0] == "run" else fake(*a)
    )
    with pytest.raises(mod.Refuse, match=says), mod.data_copy():
        pass
    made = next(a[-1] for a in fake.calls if a[:2] == ("volume", "create"))
    assert made.startswith(mod.CHECK) and fake.removed() == [made, made]


def test_database_started_during_copy_is_refused(mod, monkeypatch):
    fake = FakeDocker({("ps", "--format"): ["", "aap-p22-real-postgres-1\n"]})
    monkeypatch.setattr(mod, "docker", fake)
    with pytest.raises(mod.Refuse, match="副本可能不完整"), mod.data_copy():
        pass
    assert len(fake.removed()) == 2


def test_interrupt_still_removes_the_copy(mod, monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(mod, "docker", fake)
    with pytest.raises(KeyboardInterrupt), mod.data_copy():
        mod.interrupted(15, None)  # 收到 kill 时的处理
    assert len(fake.removed()) == 2


@pytest.mark.parametrize(("free", "code"), [(10_000, 8), (10_000_000, 0)])
def test_copy_checks_disk_space_first(tmp_path, mod, free, code):
    """磁盘不够时什么都不复制。用假的 du、df 控制数字，真的跑一遍复制脚本。"""
    (tmp_path / "bin").mkdir()
    for name, out in (("du", "2000\t/from"), ("df", f"h\nx 1 1 {free} 1% /to")):
        f = tmp_path / "bin" / name
        f.write_text(f"#!/bin/sh\nprintf '{out}\\n'\n")
        f.chmod(0o755)
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir(), dst.mkdir(), (src / "PG_VERSION").write_text("17")
    script = mod.COPY.replace("/from", str(src)).replace("/to", str(dst))
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin"}
    r = subprocess.run(["sh", "-c", script], input="hba", env=env, capture_output=True, text=True)
    assert r.returncode == code
    assert sorted(os.listdir(dst)) == ([] if code else ["PG_VERSION", "pg_hba.conf"])
    assert os.listdir(src) == ["PG_VERSION"]


def test_report_says_what_was_checked(mod):
    assert "还没有保存过凭据" in mod.checked(0) and "加密密钥" in mod.checked(0)
    assert "3 份已保存的凭据都能解开" in mod.checked(3)


def test_other_environment_variables_do_not_leak_in(mod, monkeypatch):
    for k in ("AAP_ADMIN_PASSWORD", "POSTGRES_PASSWORD", "REDIS_PASSWORD", "COMPOSE_PROJECT_NAME", "PGPASSWORD"):
        monkeypatch.setenv(k, SECRET)
    assert SECRET not in mod.clean_environ().values()


@pytest.mark.parametrize("name", ["ai-agent-platform", "aap-dev", "aap-e2e", "aap-p22-", "aap-p22-x;y", "aap-p22-X"])
def test_cannot_target_other_projects(name):
    """项目名不能指到演示、开发环境。"""
    env = os.environ | {"REAL_MODEL_PROJECT": name}
    r = subprocess.run([sys.executable, SCRIPT, "status"], env=env, capture_output=True, text=True)
    assert r.returncode == 2 and "项目名" in r.stderr


def test_generated_secret_files_are_ignored_by_git_and_docker():
    names = [".env", ".env.real-model", ".env.probe-abc", "backups/x.dump", "backups/x.dump.tmp"]
    for n in names:
        assert subprocess.run(["git", "check-ignore", "-q", n], cwd=REPO).returncode == 0, n
    ignored = (REPO / ".dockerignore").read_text().split()
    assert {".env", ".env.*", "backups"} <= set(ignored)
    tracked = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True).stdout.split()
    assert [x for x in tracked if x.startswith(".env")] == [".env.example"]
