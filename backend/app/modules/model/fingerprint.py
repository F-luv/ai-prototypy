"""模型行为指纹：判断“发布时锁定的模型配置”现在有没有变。

只放会改变模型回答的配置。下面这些不进指纹，原因：
  密钥          换密钥不应该让版本失效
  请求等待超时  只影响等多久，不影响回答
  启停、授权    每次运行前实时检查
  声明和验证过的能力  每次运行前实时检查
  显示名        只影响界面

思考模式没有单独的字段，由模型类型决定（DeepSeek 的 chat 关闭思考，reasoning 打开），所以模型类型在指纹里。

算法第 1 版：取下面的字段，写成 JSON（键排序、不留空格、不转义中文），UTF-8 编码后算 SHA-256。
以后改算法就把 FP_VERSION 加 1，旧版本仍按自己的算法版本比对。
迁移 0008 里有一份同样算法的副本，两边由测试保证一致。
"""

import hashlib
import json
from typing import Any

FP_VERSION = 1


def behavior_config(p: Any, d: Any) -> dict[str, Any]:
    """进指纹的字段。p 是供应商，d 是模型（ORM 对象或同名属性的对象都行）。"""
    return {
        "fp_version": FP_VERSION,
        "deployment_id": str(d.id),
        "provider_id": str(p.id),
        "provider_type": p.provider_type,
        "api_protocol": p.api_protocol,
        "base_url": p.base_url,
        "model_name": d.model_name,
        "model_type": d.model_type,
        "max_output_tokens": d.max_output_tokens,
        "temperature": d.temperature,
    }


def fingerprint(config: dict[str, Any]) -> str:
    text = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def of(p: Any, d: Any) -> str:
    return fingerprint(behavior_config(p, d))
