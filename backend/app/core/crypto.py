"""凭证加密服务。业务表只存密文和掩码，明文只在真正调用模型前解密。"""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import get_settings
from app.core.errors import AppError


class CredentialCipher:
    def __init__(self, keys: list[str]):
        self._fernet = MultiFernet([Fernet(k.encode()) for k in keys])

    def encrypt(self, plain: str) -> str:
        return self._fernet.encrypt(plain.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as e:
            raise AppError("凭证无法解密，请检查加密密钥", code="CREDENTIAL_DECRYPT_FAILED") from e

    def rotate(self, token: str) -> str:
        return self._fernet.rotate(token.encode()).decode()


def mask_secret(plain: str) -> str:
    return f"****{plain[-4:]}" if len(plain) >= 12 else "****"


@lru_cache
def get_cipher() -> CredentialCipher:
    raw = get_settings().encryption_keys.get_secret_value()
    return CredentialCipher([k.strip() for k in raw.split(",") if k.strip()])
