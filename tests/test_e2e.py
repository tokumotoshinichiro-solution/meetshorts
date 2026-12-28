"""合成した録画で、編集計画から縦型動画の書き出しまでを通す（LLM・Google なし）。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from meetshorts.cli import main
from meetshorts.jumpcut import clip_duration
from meetshorts.media import probe

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg がない")

SENTS = [
    "まず結論から言うと、朝会の時間を半分にしました。",
    "理由は、報告だけの時間が長すぎたからです。",
    "代わりに、事前にチャットで共有してもらうようにしました。",
    "その結果、議論に使える時間が二倍になりました。",
    "さんぷるなびの改善も、この時間で決まりました。",
    "ログインIDの件は後で個別に送ります。",
    "次に、来月の採用計画について話します。",
    "候補者は三人で、来週面談をする予定です。",
] * 3


def make_fixture(tmp: Path) -> Path:
    video = tmp / "週次定例 - test Recording.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=150",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=150", "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a", "aac", "-shortest", str(video)], check=True)
    bgm = tmp / "bgm" / "calm"
    bgm.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=20",
                    str(bgm / "calm1.mp3")], check=True)
    (tmp / "dictionary.tsv").write_text("さんぷるなび\tサンプルナビ\nサンプル社\n", encoding="utf-8")
    cfg = {
        "workdir": "work",
        "dictionary_file": "dictionary.tsv",
        "transcribe": {"engine": "import"},
        "llm": {"provider": "none"},
        "highlights": {"count": 2, "min_seconds": 30, "max_seconds": 45},
        "sensitive": {"terms": ["A社"]},
        "render": {"font_name": "IPAGothic", "preset": "ultrafast"},
        "bgm": {"dir": "bgm"},
    }
    (tmp / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    # 文字起こしを置いておく（engine: import）
    words, t = [], 1.0
    for i, s in enumerate(SENTS):
        for ch in [s[k:k + 2] for k in range(0, len(s), 2)]:
            words.append({"start": round(t, 2), "end": round(t + 0.25, 2), "text": ch, "speaker": str(i % 2)})
            t += 0.28
        t += 0.6
    d = tmp / "work" / "週次定例_-_test_Recording"
    d.mkdir(parents=True)
    (d / "transcript.json").write_text(json.dumps({"language": "ja-JP", "engine": "test", "words": words}, ensure_ascii=False), encoding="utf-8")
    return video


def test_process_and_render(tmp_path, monkeypatch):
    monkeypatch.setattr("meetshorts.terms.record_path", lambda: tmp_path / "terms.json")
    main(["terms", "--accept"])
    video = make_fixture(tmp_path)
    cfg = str(tmp_path / "config.yaml")
    main(["--config", cfg, "process", str(video)])
    d = tmp_path / "work" / "週次定例_-_test_Recording"
    plan = json.loads((d / "plan.json").read_text(encoding="utf-8"))
    assert len(plan["clips"]) == 2
    for c in plan["clips"]:
        assert 30 <= c["end"] - c["start"] <= 46
        assert c["bgm_file"].endswith("calm1.mp3")
        out = d / "clips" / f"{c['id']}.mp4"
        info = probe(out)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        assert (v["width"], v["height"]) == (1080, 1920)
        assert any(s["codec_type"] == "audio" for s in info["streams"])
        # ジャンプカット後の長さで書き出されている（文の間 0.6 秒が詰まるので元より短い）
        assert c["segments"] and clip_duration(c) < c["end"] - c["start"] - 2
        # BGM があるときは、話し終わったあと曲だけの余韻（既定 1.5 秒）が付く
        assert abs(float(info["format"]["duration"]) - (clip_duration(c) + 1.5)) < 0.3
        assert all(cap["end"] <= clip_duration(c) + 0.01 for cap in c["captions"])
    all_caps = " ".join(cap["text"] for c in plan["clips"] for cap in c["captions"])
    assert "さんぷるなび" not in all_caps
    assert any(c["status"] == "needs_review" for c in plan["clips"])
    assert (d / "review.html").exists()

    # plan.json を直して再書き出し → 承認
    plan["clips"][0]["title"] = "朝会を半分にした結果"
    (d / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    main(["--config", cfg, "render", str(d), "--clip", plan["clips"][0]["id"]])
    main(["--config", cfg, "approve", str(d), plan["clips"][0]["id"]])
    assert list((tmp_path / "exports").glob("*.mp4"))
