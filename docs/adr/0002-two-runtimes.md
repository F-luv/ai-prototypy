# ADR 2：两个独立的 Runtime

状态：已采用

## 决定

Claude 用官方 Claude Agent SDK，其他模型用 OpenAI 官方 SDK。两者只共用输入、输出和事件接口。没有用 LiteLLM。

## 原因

Claude Agent SDK 只适合 Claude。其余模型都兼容 OpenAI 接口，官方 SDK 依赖更少。

## 代价

不兼容 OpenAI 接口的模型需要另写 Runtime。
