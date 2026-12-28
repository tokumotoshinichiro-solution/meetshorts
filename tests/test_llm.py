import json
from types import SimpleNamespace

from meetshorts import highlights
from meetshorts.config import load_config
from meetshorts.transcript import Word, split_sentences


class FakeMessages:
    def __init__(self, payload):
        self.payload, self.kwargs = payload, None

    def stream(self, **kw):
        self.kwargs = kw
        resp = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(self.payload))])

        class _S:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def get_final_message(s):
                return resp

        return _S()


def test_ask_llm_request_and_snap(monkeypatch):
    ws, t = [], 0.0
    for i in range(30):
        ws.append(Word(t, t + 2.5, f"文{i}。", "1"))
        t += 3.0
    ss = split_sentences(ws)
    payload = {"clips": [{"start_index": 2, "end_index": 25, "title": "見出し", "hook": "フック", "reason": "r",
                          "score": 8, "mood": "calm", "emphasis": ["文3"], "sensitive_notes": []}]}
    fake = FakeMessages(payload)
    client = SimpleNamespace(beta=SimpleNamespace(messages=fake))
    monkeypatch.setattr(highlights, "_client", lambda cfg: client)
    cfg = load_config(None)
    clips = highlights.pick_highlights(cfg, ss, ["upbeat", "calm"], "テスト会議", 100.0)
    assert fake.kwargs["model"] == "claude-opus-5-5"
    assert fake.kwargs["output_config"]["format"]["type"] == "json_schema"
    assert fake.kwargs["fallbacks"] == "default"
    assert len(clips) == 1 and 30 <= clips[0].duration <= 61
