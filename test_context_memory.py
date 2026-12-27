# -*- coding: utf-8 -*-
"""校园生活 Agent 上下文记忆回归测试。无需启动 GUI 或连接真实模型。"""

import json
import queue
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import app
import gui


class RecordingBackend:
    """记录每次请求的 messages，并返回确定性文本。"""

    def __init__(self):
        self.requests = []

    def __call__(self, model, messages, tools=None, options=None, stream=False):
        self.requests.append(json.loads(json.dumps(messages, ensure_ascii=False)))
        answer = f"第{len(self.requests)}轮回答"

        def chunks():
            yield {"message": {"role": "assistant", "content": answer}}

        return chunks()


class ToolCallBackend:
    """第一轮发起工具调用，第二轮根据工具结果返回最终回答。"""

    def __init__(self):
        self.requests = []

    def __call__(self, model, messages, tools=None, options=None, stream=False):
        self.requests.append(json.loads(json.dumps(messages, ensure_ascii=False)))
        if len(self.requests) == 1:
            response = {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_context_test",
                    "function": {
                        "name": "tool_that_does_not_exist_for_test",
                        "arguments": {},
                    },
                }],
            }
        else:
            response = {"role": "assistant", "content": "工具调用结果已纳入上下文。"}

        def chunks():
            yield {"message": response}

        return chunks()


class ContextMemoryTest(unittest.TestCase):
    def test_agent_keeps_user_and_assistant_turns(self):
        backend = RecordingBackend()
        agent = app.Agent(model="test-model", backend=backend)

        self.assertEqual(agent.run("我喜欢自然风光，预算500元。"), "第1轮回答")
        self.assertEqual(agent.run("我刚才的预算是多少？"), "第2轮回答")

        second_request = backend.requests[1]
        self.assertTrue(any(
            message.get("role") == "user" and "预算500元" in message.get("content", "")
            for message in second_request
        ))
        self.assertTrue(any(
            message.get("role") == "assistant" and message.get("content") == "第1轮回答"
            for message in second_request
        ))
        self.assertEqual(agent.history[-1], {"role": "assistant", "content": "第2轮回答"})

    def test_tool_call_and_tool_result_remain_in_history(self):
        backend = ToolCallBackend()
        agent = app.Agent(model="test-model", backend=backend, max_turns=3)

        answer = agent.run("请执行一次测试工具调用。")
        self.assertEqual(answer, "工具调用结果已纳入上下文。")
        self.assertTrue(any(
            message.get("role") == "assistant" and message.get("tool_calls")
            for message in agent.history
        ))
        self.assertTrue(any(message.get("role") == "tool" for message in agent.history))
        self.assertEqual(agent.history[-1]["content"], answer)

    def test_gui_worker_receives_and_returns_session_history(self):
        class StubAgent:
            received_history = None

            def __init__(self, model, backend, max_turns):
                self.history = []

            def run_stream(self, user_input, attachments=None, images=None):
                StubAgent.received_history = json.loads(
                    json.dumps(self.history, ensure_ascii=False)
                )
                self.history.append({"role": "user", "content": user_input})
                self.history.append({"role": "assistant", "content": "已保留上下文。"})
                yield ("final", "已保留上下文。")

        app = SimpleNamespace(events=queue.Queue(), max_turns=4)
        previous_history = [
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "之前说预算500元。"},
            {"role": "assistant", "content": "已记录。"},
        ]
        with patch.object(gui.agent_app, "Agent", StubAgent):
            gui.ChatApp._worker(
                app, "我刚才的预算是多少？", "test-model", True,
                None, None, None, False, previous_history, 0,
            )

        self.assertEqual(StubAgent.received_history, previous_history)
        events = []
        while not app.events.empty():
            events.append(app.events.get_nowait())
        history_event = next(event for event in events if event[0] == "history")
        self.assertEqual(history_event[1], 0)
        self.assertEqual(history_event[2][-1], {
            "role": "assistant", "content": "已保留上下文。"
        })
        self.assertEqual(events[-1], ("done", None))

    def test_session_history_round_trip(self):
        session = gui.Session("上下文测试")
        session.items = [
            {"kind": "user", "text": "我喜欢自然风光，预算500元。"},
            {"kind": "assistant", "text": "第1轮回答"},
        ]
        session.history = [
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "我喜欢自然风光，预算500元。"},
            {"role": "assistant", "content": "第1轮回答"},
        ]

        app = gui.ChatApp.__new__(gui.ChatApp)
        app.sessions = [session]
        app.current = 0
        payload = app._session_payload()

        restored = gui.ChatApp.__new__(gui.ChatApp)
        with patch.object(gui.agent_app, "load_sessions", return_value=payload):
            self.assertTrue(restored._restore_sessions())

        self.assertEqual(restored.sessions[0].history, session.history)

    def test_legacy_session_migrates_visible_text(self):
        legacy = {
            "version": 1,
            "current": 0,
            "sessions": [{
                "title": "旧对话",
                "items": [
                    {"kind": "system", "text": "欢迎"},
                    {"kind": "assistant", "text": gui.GREETING},
                    {"kind": "user", "text": "我周末想去杭州。"},
                    {"kind": "assistant", "text": "好的。"},
                ],
                "trace": [],
            }],
        }
        restored = gui.ChatApp.__new__(gui.ChatApp)
        with patch.object(gui.agent_app, "load_sessions", return_value=legacy):
            self.assertTrue(restored._restore_sessions())

        history = restored.sessions[0].history
        self.assertEqual(history[0]["role"], "system")
        self.assertIn({"role": "user", "content": "我周末想去杭州。"}, history)
        self.assertIn({"role": "assistant", "content": "好的。"}, history)
        self.assertFalse(any(message.get("content") == gui.GREETING for message in history))


if __name__ == "__main__":
    unittest.main(verbosity=2)
