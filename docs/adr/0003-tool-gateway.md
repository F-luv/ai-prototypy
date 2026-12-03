# ADR 3：所有工具都走平台网关

状态：已采用

## 决定

MCP 由平台连接。Claude 只看到进程内的代理工具，不直接连 MCP。

## 原因

授权、确认和记录只写一份，两个 Runtime 规则相同。Claude 子进程拿不到 MCP 密钥。

## 代价

Claude SDK 自带的 MCP 功能用不上。
