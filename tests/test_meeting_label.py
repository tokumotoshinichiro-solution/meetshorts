"""会議名・録画日時の表示と、録画日時の並び順。"""
import json

from meetshorts.captions import write_ass
from meetshorts.config import DEFAULTS
from meetshorts.meeting import meeting_label, recorded_iso, short_name
from meetshorts.render import compute_layout


def test_short_name_and_label():
    assert short_name("週次定例 - 2026/12/25 11:56 JST～Recording") == "週次定例"
    assert short_name("週次定例_-_2026_12_18_12_00_JST_Recording") == "週次定例"
    assert short_name("週次定例") == "週次定例"
    assert meeting_label({"title": "週次定例 - 2026/12/25 11:56 JST～Recording"}) == "週次定例｜2026/12/25 11:56"
    # タイトルに日時が無ければ Drive の作成日時（UTC）を日本時間にする
    assert meeting_label({"title": "週次定例", "created": "2026-12-25T04:48:31Z"}) == "週次定例｜2026/12/25 13:48"
    assert meeting_label({"title": "週次定例"}) == "週次定例"
    assert recorded_iso({"title": "x - 2026/1/5 9:03 JST"}) == "2026-01-05T09:03+09:00"


def test_label_is_burned_for_whole_clip_above_title_band(tmp_path):
    r = DEFAULTS["render"]
    layout = compute_layout(r, 1280, 720)
    clip = {"id": "p01", "title": "見出し", "hook": "フック", "start": 0, "end": 12, "segments": [[0, 12]],
            "captions": [], "meeting_label": "週次定例｜2026/12/25 11:56"}
    write_ass(tmp_path / "a.ass", clip, r, layout)
    line = [x for x in (tmp_path / "a.ass").read_text(encoding="utf-8").splitlines() if ",Meta," in x and x.startswith("Dialogue")]
    assert len(line) == 1 and "週次定例｜2026/12/25 11:56" in line[0]
    assert line[0].split(",")[1] == "0:00:00.00" and line[0].split(",")[2].startswith("0:00:12")
    y = int(line[0].split("\\pos(")[1].split(",")[1].split(")")[0])
    assert 0 < y < layout["band_y"]          # 見出し帯より上（テロップ・フックと重ならない）
    clip.pop("meeting_label")
    write_ass(tmp_path / "b.ass", clip, r, layout)
    assert "Dialogue: 0" not in (tmp_path / "b.ass").read_text(encoding="utf-8").split("[Events]")[1].split("Title")[0]


def test_meeting_name_term_is_flagged(tmp_path):
    from meetshorts.config import load_config
    from meetshorts.pipeline import rejudge_sensitive

    (tmp_path / "config.yaml").write_text("transcribe: {engine: import}\nsensitive: {terms: [サンプル商事]}\n", encoding="utf-8")
    cfg = load_config(str(tmp_path / "config.yaml"))
    d = tmp_path / "m"
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"title": "サンプル商事定例 - 2026/12/25 11:56 JST～Recording"}, ensure_ascii=False), encoding="utf-8")
    (d / "transcript.json").write_text(json.dumps({"language": "ja-JP", "engine": "import",
                                                   "words": [{"start": 0, "end": 1, "text": "こんにちは"}]}), encoding="utf-8")
    (d / "plan.json").write_text(json.dumps({"points": [{"id": "p01", "start": 0, "end": 1, "sensitive_notes": []}], "clips": []}), encoding="utf-8")
    rejudge_sensitive(cfg, d)
    p = json.loads((d / "plan.json").read_text(encoding="utf-8"))["points"][0]
    assert p["status"] == "needs_review" and "会議名に登録語: サンプル商事" in p["sensitive"]["hits"]
