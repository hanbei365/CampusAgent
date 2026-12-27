#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OpenAI 兼容 Chat Completions 客户端（纯标准库）
==============================================

为什么不装 openai SDK：本项目要能在没网、没依赖的环境里跑（课程演示、离线批改），
而 Chat Completions 就是一个 JSON POST + SSE，用 urllib 足够。

支持：
    * 非流式：POST /chat/completions
    * 流式：SSE，逐块解析 delta.content 与 delta.tool_calls
    * 工具调用：发 tools，收 tool_calls，并把它转成本项目内部的 message 形状

内部 message 形状（与 Ollama 后端一致）：
    {"role": "assistant", "content": "...", "tool_calls": [{"function": {"name": ..., "arguments": {...}}}]}
    {"role": "tool", "tool_name": "...", "content": "..."}
OpenAI 需要的是 tool_call_id，所以发请求时在 `to_openai_messages()` 里配对生成。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from types import SimpleNamespace
from typing import Any, Iterator


def list_models(base_url: str, api_key: str, timeout: int = 20) -> list[str]:
    """GET {base_url}/models，取 OpenAI 兼容接口返回的模型 id 列表（去重保序）。"""
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/models",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise APIError(f"HTTP {exc.code}：{detail}") from exc
    except urllib.error.URLError as exc:
        raise APIError(f"连不上接口：{exc.reason}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise APIError(f"响应不是 JSON：{raw[:200]!r}") from exc

    items = data.get("data") if isinstance(data, dict) else None
    if items is None and isinstance(data, dict):
        items = data.get("models")
    names: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name")
        else:
            name = item
        if name:
            names.append(str(name))
    seen: set[str] = set()
    result: list[str] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            result.append(name)
    return result


class APIError(RuntimeError):
    """接口返回非 2xx，或响应结构不对。"""


class OpenAICompatibleBackend:
    def __init__(self, base_url: str, api_key: str, timeout: int = 120) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    # -- 对外：与 ollama.chat 同签名 --------------------------------------
    def list_models(self) -> list[str]:
        """GET /models，返回该接口提供的模型名列表。"""
        return list_models(self.base_url, self.api_key, self.timeout)

    def __call__(self, model: str = "", messages: list[dict[str, Any]] | None = None,
                 tools: Any = None, options: dict[str, Any] | None = None,
                 stream: bool = False, **_ignored: Any) -> Any:
        payload: dict[str, Any] = {
            "model": model,
            "messages": to_openai_messages(messages or []),
            "stream": bool(stream),
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if options and "temperature" in options:
            payload["temperature"] = options["temperature"]

        if stream:
            return self._stream(payload)
        return self._complete(payload)

    # -- 非流式 ------------------------------------------------------------
    def _complete(self, payload: dict[str, Any]) -> Any:
        data = self._post(payload)
        choices = data.get("choices") or []
        if not choices:
            raise APIError(f"接口没有返回 choices：{str(data)[:200]}")
        return SimpleNamespace(message=from_openai_message(choices[0].get("message") or {}))

    # -- 流式 --------------------------------------------------------------
    def _stream(self, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        calls: dict[int, dict[str, str]] = {}

        for event in self._post_stream(payload):
            # 非 SSE 的 JSON 兜底会直接给内部 message 形状
            if event.get("message"):
                yield {"message": event["message"]}
                continue

            choices = event.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}

            content = delta.get("content")
            if content:
                yield {"message": {"role": "assistant", "content": content}}

            for piece in delta.get("tool_calls") or []:
                index = piece.get("index", 0)
                slot = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                if piece.get("id"):
                    slot["id"] = piece["id"]
                function = piece.get("function") or {}
                if function.get("name"):
                    slot["name"] += function["name"]
                if function.get("arguments"):
                    slot["arguments"] += function["arguments"]

        if calls:
            tool_calls = []
            for index in sorted(calls):
                slot = calls[index]
                tool_calls.append({
                    "id": slot["id"] or f"call_{index}",
                    "function": {"name": slot["name"], "arguments": slot["arguments"]},
                })
            yield {"message": {"role": "assistant", "content": "", "tool_calls": tool_calls}}

    # -- HTTP --------------------------------------------------------------
    def _request(self, payload: dict[str, Any]) -> urllib.request.Request:
        body = json.dumps(payload).encode("utf-8")
        return urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "text/event-stream" if payload.get("stream") else "application/json",
            },
            method="POST",
        )

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        request = self._request(payload)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise APIError(f"HTTP {exc.code}：{detail}") from exc
        except urllib.error.URLError as exc:
            raise APIError(f"连不上接口：{exc.reason}") from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise APIError(f"响应不是 JSON：{raw[:200]!r}") from exc

    def _post_stream(self, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        request = self._request(payload)
        try:
            response = urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise APIError(f"HTTP {exc.code}：{detail}") from exc
        except urllib.error.URLError as exc:
            raise APIError(f"连不上接口：{exc.reason}") from exc

        with response:
            # 有些兼容实现会忽略 stream=true 直接回 JSON，这里兜一下
            content_type = (response.headers.get("Content-Type") or "").lower()
            if "text/event-stream" not in content_type:
                raw = response.read()
                try:
                    data = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    return
                choices = data.get("choices") or []
                if choices:
                    yield {"message": from_openai_message(choices[0].get("message") or {})}
                return

            for raw_line in response:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    yield json.loads(data)
                except json.JSONDecodeError:
                    continue


# ---------------------------------------------------------------------------
# 格式转换
# ---------------------------------------------------------------------------

def to_openai_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把内部消息转成 OpenAI 格式：给 tool_calls 补 id，tool 消息补 tool_call_id。"""
    converted: list[dict[str, Any]] = []
    pending: list[tuple[str, str]] = []   # (tool_name, call_id)

    for message in messages:
        role = message.get("role")
        if role == "assistant" and message.get("tool_calls"):
            calls = []
            pending = []
            for index, call in enumerate(message["tool_calls"]):
                function = call.get("function") or {}
                name = function.get("name") or ""
                arguments = function.get("arguments")
                if not isinstance(arguments, str):
                    arguments = json.dumps(arguments or {}, ensure_ascii=False)
                call_id = call.get("id") or f"call_{len(converted)}_{index}"
                pending.append((name, call_id))
                calls.append({
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                })
            converted.append({
                "role": "assistant",
                "content": message.get("content") or None,
                "tool_calls": calls,
            })
        elif role == "tool":
            name = message.get("tool_name") or ""
            call_id = next((cid for cname, cid in pending if cname == name), None)
            if call_id is None:
                call_id = pending[0][1] if pending else "call_0"
            pending = [(cname, cid) for cname, cid in pending if cid != call_id]
            converted.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": str(message.get("content") or ""),
            })
        else:
            converted.append({"role": role, "content": message.get("content") or ""})

    return converted


def from_openai_message(message: dict[str, Any]) -> dict[str, Any]:
    """OpenAI 的 message -> 内部 message（arguments 保持 JSON 字符串）。"""
    result: dict[str, Any] = {
        "role": message.get("role") or "assistant",
        "content": message.get("content") or "",
    }
    tool_calls = message.get("tool_calls") or []
    if tool_calls:
        result["tool_calls"] = [
            {
                "id": call.get("id", ""),
                "function": {
                    "name": (call.get("function") or {}).get("name", ""),
                    "arguments": (call.get("function") or {}).get("arguments", ""),
                },
            }
            for call in tool_calls
        ]
    return result
