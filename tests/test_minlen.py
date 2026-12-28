"""徹底カットの最低の長さ：短すぎるときは Claude に発言を足させ、足りなければ前後に広げる（LLM は偽物）。"""
import shutil

import pytest

from meetshorts import tightcut
from meetshorts.config import load_config
from meetshorts.pipeline import build_clip, ensure_transcript, prepare_local

from test_e2e import make_fixture

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg がない")


def _setup(tmp_path, monkeypatch, answers):
    video = make_fixture(tmp_path)
    cfg = load_config(str(tmp_path / "config.yaml"))
    cfg["llm"]["provider"] = "anthropic"
    cfg["self_review"] = {"enabled": False}
    d = prepare_local(cfg, video)
    calls = []

    def fake(cfg_, words, clip_start, title, feedback="", previous=None):
        calls.append((len(words), feedback))
        return answers(len(calls), words)

    monkeypatch.setattr(tightcut, "ask_ranges", fake)
    return cfg, d, ensure_transcript(cfg, d), calls


def test_short_cut_is_extended_in_same_range(tmp_path, monkeypatch):
    def answers(n, words):
        to = 5 if n == 1 else len(words) - 1          # 1回目は短すぎ、2回目は全部
        return {"ranges": [{"from": 0, "to": to}], "hook": "", "title": "", "emphasis": [], "note": ""}

    cfg, d, tr, calls = _setup(tmp_path, monkeypatch, answers)
    clip = build_clip(cfg, d, tr, {"title": "t"}, "p01", 1.0, 20.0, mode="aggressive")
    assert len(calls) == 2 and "最低" in calls[1][1]
    assert clip["cut_seconds"] >= 10 and "延ばしました" in clip["min_seconds_note"]


def test_widen_when_range_too_short(tmp_path, monkeypatch):
    def answers(n, words):
        return {"ranges": [{"from": 0, "to": len(words) - 1}], "hook": "", "title": "", "emphasis": [], "note": ""}

    cfg, d, tr, calls = _setup(tmp_path, monkeypatch, answers)
    clip = build_clip(cfg, d, tr, {"title": "t"}, "p01", 30.0, 36.0, mode="aggressive")
    assert len(calls) == 3 and calls[2][0] > calls[0][0]   # 3回目は前後に広げた区間
    assert clip["start"] < 30.0 and clip["cut_seconds"] >= 10


def test_no_change_when_long_enough(tmp_path, monkeypatch):
    def answers(n, words):
        return {"ranges": [{"from": 0, "to": len(words) - 1}], "hook": "", "title": "", "emphasis": [], "note": ""}

    cfg, d, tr, calls = _setup(tmp_path, monkeypatch, answers)
    clip = build_clip(cfg, d, tr, {"title": "t"}, "p01", 1.0, 25.0, mode="aggressive")
    assert len(calls) == 1 and "min_seconds_note" not in clip
