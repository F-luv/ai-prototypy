"""登录限流。计数放在 Redis，用一段脚本一次做完，多个后端实例共用，并发也绕不过。

三道限制：
  1. 同一来源猜同一账号
  2. 很多来源一起猜同一账号
  3. 同一来源试很多账号（密码喷洒）
账号在某个来源成功登录过，就不受 2、3 限制，这样别人捣乱也锁不住正常用户。
"""

import hashlib

from app.core.config import get_settings
from app.db.redis import get_redis

KNOWN_SECONDS = 30 * 86400
_SCRIPT = """
local ttl = tonumber(ARGV[1])
local function bump(k)
  local n = redis.call('INCR', k)
  if n == 1 then redis.call('EXPIRE', k, ttl) end
  return n
end
if bump(KEYS[1]) > tonumber(ARGV[2]) then return 'pair' end
if redis.call('EXISTS', KEYS[4]) == 1 then return '' end
if bump(KEYS[2]) > tonumber(ARGV[3]) then return 'account' end
if redis.call('SISMEMBER', KEYS[3], ARGV[5]) == 0 then
  if redis.call('SCARD', KEYS[3]) >= tonumber(ARGV[4]) then return 'source' end
  redis.call('SADD', KEYS[3], ARGV[5])
  if redis.call('SCARD', KEYS[3]) == 1 then redis.call('EXPIRE', KEYS[3], ttl) end
end
return ''
"""


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def _keys(username: str, ip: str | None) -> tuple[list[str], str]:
    a, s = _hash(username.lower()), _hash(str(ip))
    return [f"login:pair:{a}:{s}", f"login:account:{a}", f"login:source:{s}", f"login:known:{a}:{s}"], a


async def check(username: str, ip: str | None) -> str:
    """登记一次尝试。返回空字符串表示放行，否则是被哪道限制拦下。"""
    s = get_settings()
    keys, account = _keys(username, ip)
    return await get_redis().eval(
        _SCRIPT,
        len(keys),
        *keys,
        s.login_lock_seconds,
        s.login_max_failures,
        s.login_account_max_failures,
        s.login_source_max_accounts,
        account,
    )


async def succeeded(username: str, ip: str | None) -> None:
    (pair, account_key, source, known), account = _keys(username, ip)
    async with get_redis().pipeline() as p:
        p.delete(pair)
        p.srem(source, account)
        p.set(known, "1", ex=KNOWN_SECONDS)
        # 成功的这次不算失败。键不存在时不能减，否则会留下没有期限的负数
        p.eval("if redis.call('EXISTS',KEYS[1])==1 then redis.call('DECR',KEYS[1]) end", 1, account_key)
        await p.execute()


async def first_block(reason: str, username: str, ip: str | None) -> bool:
    """同一种拦截在一个周期内只记一次审计，防止审计被刷爆。"""
    target = _hash(str(ip)) if reason == "source" else _hash(username.lower())
    return bool(
        await get_redis().set(f"login:audited:{reason}:{target}", "1", ex=get_settings().login_lock_seconds, nx=True)
    )
