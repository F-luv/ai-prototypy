"""全部配置来自环境变量。密钥没有默认值，缺失就启动失败。"""

from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AAP_", extra="ignore")

    environment: str = "production"
    database_url: SecretStr
    redis_url: SecretStr
    # 逗号分隔的 Fernet 密钥。第一个用于加密，其余只用于解密（密钥轮换）。
    encryption_keys: SecretStr

    session_ttl_seconds: int = Field(8 * 3600, ge=300)
    cookie_secure: bool = True
    login_max_failures: int = Field(5, ge=1)
    login_lock_seconds: int = Field(300, ge=1)
    login_account_max_failures: int = Field(50, ge=5)
    login_source_max_accounts: int = Field(30, ge=5)
    trusted_proxy: bool = False

    # 数据出站边界：只允许连这些主机。
    model_egress_hosts: str = "api.anthropic.com,api.openai.com,api.deepseek.com"
    mcp_egress_hosts: str = ""
    allow_insecure_http_hosts: str = ""
    # 这些模型主机可以是内网或本机地址。没列出的主机解析到内网就拒绝。
    model_internal_hosts: str = ""
    # 等模型返回（包括流式中途）最久多少秒没有新数据就算超时。单个模型可以另外设置。
    model_timeout_seconds: int = Field(300, ge=10, le=1800)
    # 一次连通性测试的总时间
    model_test_timeout_seconds: int = Field(30, ge=5, le=50)

    stdio_launchers_file: Path = Path("/app/config/stdio_launchers.yaml")
    claude_data_dir: Path = Path("/data/claude")
    claude_cli_path: str | None = None

    worker_concurrency: int = Field(4, ge=1, le=64)
    worker_lease_seconds: int = Field(30, ge=5)
    execution_timeout_seconds: int = Field(900, ge=10)
    cancel_grace_seconds: int = Field(15, ge=1)
    approval_timeout_seconds: int = Field(300, ge=1)
    # MCP 连接最多等 300 秒，设得更长也不会生效
    tool_timeout_seconds: int = Field(60, ge=1, le=300)
    max_tool_result_chars: int = Field(50_000, ge=1000)
    stream_ttl_seconds: int = Field(3600, ge=60)
    log_level: str = "INFO"
    # 用量统计按这个时区划分日期
    timezone: str = "Asia/Shanghai"

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, v: str) -> str:
        ZoneInfo(v)  # 写错就启动失败
        return v

    @field_validator("encryption_keys")
    @classmethod
    def _non_empty(cls, v: SecretStr) -> SecretStr:
        if not v.get_secret_value().strip():
            raise ValueError("AAP_ENCRYPTION_KEYS 不能为空")
        return v


def split_csv(value: str) -> set[str]:
    return {p.strip().lower() for p in value.split(",") if p.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
