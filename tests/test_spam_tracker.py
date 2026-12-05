# -*- coding: utf-8 -*-
from core.app_helpers import SpamTracker


def _msgs(*texts):
    return [{"role": "other", "content": t} for t in texts]


def test_first_visible_history_only_counts_last():
    tracker = SpamTracker()
    tracker.record("c", _msgs("你好", "你好", "你好", "你好", "你好"))
    is_spam, _, count, _ = tracker.is_spamming("c")
    assert is_spam is False
    assert count == 1


def test_incremental_new_messages_trigger_spam():
    tracker = SpamTracker()
    visible = []
    for i in range(5):
        visible.append("你好")
        tracker.record("c", _msgs(*visible))
        is_spam, _, count, _ = tracker.is_spamming("c")
        if i < 4:
            assert is_spam is False
            assert count == i + 1
        else:
            assert is_spam is True
            assert count == 5


def test_changed_history_does_not_recount():
    tracker = SpamTracker()
    tracker.record("c", _msgs("a", "a", "a", "a", "a"))
    tracker.record("c", _msgs("x"))
    is_spam, _, count, _ = tracker.is_spamming("c")
    assert is_spam is False
    assert count == 1


def test_cooldown_after_spam():
    tracker = SpamTracker()
    tracker.spam = None
    visible = []
    for _ in range(5):
        visible.append("刷屏")
        tracker.record("c", _msgs(*visible))
    is_spam, _, _, in_cooldown = tracker.is_spamming("c")
    assert is_spam is True
    assert in_cooldown is False
    is_spam2, _, _, in_cooldown2 = tracker.is_spamming("c")
    assert is_spam2 is True
    assert in_cooldown2 is True


def test_reset_clears_history():
    tracker = SpamTracker()
    visible = []
    for _ in range(5):
        visible.append("你好")
        tracker.record("c", _msgs(*visible))
    tracker.reset("c")
    is_spam, _, count, _ = tracker.is_spamming("c")
    assert is_spam is False
    assert count == 0