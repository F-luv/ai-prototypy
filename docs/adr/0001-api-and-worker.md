# ADR 1：API 和 Worker 分成两个进程

状态：已采用

## 决定

API 只收请求，Worker 运行 Agent。任务队列放在 PostgreSQL，Redis 只用来唤醒和传实时事件。

## 原因

Agent 运行时间长，还会启动子进程，不能拖慢接口。用数据库排队，任务不会因为 Redis 重启而丢失。

## 代价

多一个进程。崩溃的任务不会自动继续。
