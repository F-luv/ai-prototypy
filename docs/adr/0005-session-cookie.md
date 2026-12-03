# ADR 5：登录用 Redis 会话和 Cookie

状态：已采用

## 决定

随机令牌放在 HttpOnly Cookie 里，Redis 只存它的哈希。写操作要带自定义请求头。

## 原因

登出和停用立刻生效，网页脚本偷不到令牌。

## 代价

Redis 不可用时无法登录。
