# -*- coding: utf-8 -*-
"""恋爱军师提示词加载、模式开关与候选过滤测试。"""
import json
from pathlib import Path

from ai import chat_modes as cm
from ai import reply_generator as rg
from ai import script_lookup, skill_loader


def _enable_mentor_mode(monkeypatch):
    monkeypatch.setattr(cm, "_MODES", {
        "恋爱军师": {"name": "恋爱军师", "skill_enabled": True},
    })
    monkeypatch.setattr(cm, "_ACTIVE_MODE", "恋爱军师")
    monkeypatch.setattr(cm, "_MODE_ENABLED", True)


def test_core_prompt_is_bundled():
    core_path = skill_loader._core_path()
    assert core_path.is_file()
    assert core_path.name == "mentor_skill_core.md"


def test_core_prompt_contains_key_rules():
    core = skill_loader.load_core()
    assert "硬聊" in core
    assert "候选素材" in core
    assert "答非所问" in core
    assert "只输出" in core
    assert "【表达要求】" in core
    assert "她回得短/冷淡时" in core
    assert "新话题" in core
    assert "20 字" in core
    assert "撒娇式轻黏" in core
    assert "冷笑话" in core
    assert "问她一件具体的小事" in core
    assert "不要每轮都逗" in core
    assert "她→我→我们→其他" not in core
    assert "先看上面的聊天记录" in core
    assert "3 条" in core
    assert "连续问了 3 条" in core
    assert "她→我→我们" in core
    assert "5. 低投入：" not in core


def test_build_skill_prompt_for_private_chat(monkeypatch):
    _enable_mentor_mode(monkeypatch)

    result = skill_loader.build_skill_prompt(
        [{"role": "other", "content": "她最近回我越来越慢了"}],
        is_group=False,
    )
    assert result["core"]
    assert "硬聊" in result["core"]
    assert result["reference"] == ""


def test_build_skill_prompt_skips_group_and_disabled(monkeypatch):
    _enable_mentor_mode(monkeypatch)
    assert skill_loader.build_skill_prompt([], is_group=True) == {
        "core": "", "reference": "",
    }

    monkeypatch.setattr(cm, "_MODE_ENABLED", False)
    assert skill_loader.build_skill_prompt([], is_group=False) == {
        "core": "", "reference": "",
    }


def test_old_skill_bundle_removed():
    root = Path(__file__).resolve().parent.parent
    assert not (root / "skills" / "goutoujunshi").exists()


def test_filter_candidates_drops_repetition():
    messages = [
        {"role": "self", "content": "晚安"},
        {"role": "other", "content": "睡了吗"},
    ]
    candidates = [
        {"query": "睡了吗", "lines": ["晚安"]},
        {"query": "睡了吗", "lines": ["还没"]},
    ]
    kept = script_lookup.filter_candidates(candidates, messages)
    assert kept == [{"query": "睡了吗", "lines": ["还没"], "source_index": 1}]


def test_filter_candidates_drops_out_of_context_words():
    messages = [{"role": "other", "content": "在干嘛"}]
    candidates = [{"query": "在干嘛", "lines": ["想和你结婚"]}]
    assert script_lookup.filter_candidates(candidates, messages) == []


def test_filter_candidates_drops_manipulation_red_lines():
    messages = [{"role": "other", "content": "在干嘛"}]
    candidates = [{"query": "在干嘛", "lines": ["快点转账给我"]}]
    assert script_lookup.filter_candidates(candidates, messages) == []


def test_filter_candidates_keeps_normal_material():
    messages = [{"role": "other", "content": "在干嘛"}]
    candidates = [{"query": "在干嘛", "lines": ["刚忙完，你呢"]}]
    kept = script_lookup.filter_candidates(candidates, messages)
    assert len(kept) == 1
    assert kept[0]["lines"] == candidates[0]["lines"]
    assert kept[0]["source_index"] == 0


def test_default_candidate_count_is_three():
    assert script_lookup.DEFAULT_MAX_RESULTS == 3


def test_skill_enabled_mode_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(cm, "_MODES_FILE", tmp_path / "chat_modes.json")
    monkeypatch.setattr(cm, "_MODES", {})
    monkeypatch.setattr(cm, "_ACTIVE_MODE", "")

    result = cm.save_mode("", {
        "name": "恋爱军师",
        "skill_enabled": True,
    })
    assert result["skill_enabled"] is True

    cm.set_active_mode("恋爱军师")
    assert cm.is_skill_enabled() is True

    cm.set_active_mode("")
    assert cm.is_skill_enabled() is False


def test_load_modes_adds_builtin_mentor_mode(tmp_path, monkeypatch):
    mode_file = tmp_path / "chat_modes.json"
    mode_file.write_text(json.dumps({
        "modes": {"日常聊天": {"name": "日常聊天"}},
        "active_mode": "",
        "mode_enabled": True,
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(cm, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(cm, "_MODES_FILE", mode_file)
    monkeypatch.setattr(cm, "_MODES", {})

    cm._load_modes()

    assert "恋爱军师" in cm._MODES
    saved = json.loads(mode_file.read_text(encoding="utf-8"))
    assert saved["modes"]["恋爱军师"]["skill_enabled"] is True


def test_generate_reply_injects_skill_and_candidate_prompt(monkeypatch):
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({
                "choices": [{"message": {"content": "好"}}],
            }).encode("utf-8")

    def fake_urlopen(req, timeout=None, context=None):
        captured["payload"] = json.loads(req.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setattr(rg.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(cm, "_MODES", {})
    monkeypatch.setattr(cm, "_ACTIVE_MODE", "")
    monkeypatch.setattr(cm, "_MODE_ENABLED", True)

    reply = rg.generate_reply(
        messages=[{"role": "other", "content": "在干嘛"}],
        api_key="demo",
        model="demo",
        base_url="http://demo/chat",
        system_prompt="你是本人",
        reference_hint={"candidates": [{"query": "在干嘛", "lines": ["刚忙完"]}]},
        skill_core="【恋爱军师提示词】测试",
        skill_reference="",
    )

    assert reply == "好"
    messages = captured["payload"]["messages"]
    assert any(
        item["role"] == "system" and "【恋爱军师提示词】测试" in item["content"]
        for item in messages
    )
    user_text = messages[-1]["content"]
    assert "【话术候选素材（优先参考，不是必须）】" in user_text
    assert "优先参考" in user_text
    assert "可以不采用" in user_text
    assert "可以问一个具体的小问题" in user_text
    assert "不要连续追问或查户口" in user_text
    assert "不要每条都反问" not in user_text
    assert "除非对方明确在问，否则不要反问" not in user_text
    assert "【话题节奏】" in user_text
    assert "连续说了 3 条" in user_text
    assert "【聊天节奏】" in user_text
    assert "连续问了 3 条" in user_text
    assert "她→我→我们" in user_text
    assert user_text.index("【话题节奏】") < user_text.index("【聊天节奏】")
    assert user_text.index("【聊天节奏】") < user_text.index("【话术候选素材（优先参考，不是必须）】")
    assert user_text.index("【话术候选素材（优先参考，不是必须）】") < user_text.index("【表达要求】")