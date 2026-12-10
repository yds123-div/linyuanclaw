# -*- coding: utf-8 -*-
"""防止三路合并把同一段提示词注入两次。

背景：merge3 合并时把 split 路径的新条件块和旧静态块同时保留，
导致 generate_reply 的 user prompt 里【话题节奏】/【聊天节奏】各出现两遍。
"""
import json
from pathlib import Path

from ai import reply_generator as rg


class _FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(
            {"choices": [{"message": {"content": "好"}}]}).encode("utf-8")


def test_split_prompt_injects_each_rhythm_block_once(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None, context=None):
        captured["payload"] = json.loads(req.data.decode("utf-8"))
        return _FakeResponse()

    monkeypatch.setattr(rg.request, "urlopen", fake_urlopen)
    rg.generate_reply(
        messages=[{"role": "other", "content": "在吗"}],
        api_key="demo",
        model="demo",
        base_url="http://demo/chat",
        system_prompt="你是本人",
        contact_name="",
        enable_memory=False,
        reference_hint=None,
    )

    user_text = captured["payload"]["messages"][-1]["content"]
    assert user_text.count("【话题节奏】") == 1
    assert user_text.count("【聊天节奏】") == 1


def test_source_has_one_static_rhythm_block_per_path():
    text = Path(rg.__file__).read_text(encoding="utf-8")
    assert text.count("【话题节奏】先看上面的聊天记录") == 1
    assert text.count("【话题节奏】先看截图里的聊天记录") == 1