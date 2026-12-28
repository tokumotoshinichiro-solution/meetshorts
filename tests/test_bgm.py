import json
import subprocess

from meetshorts.bgm import assign_bgm, bgm_offset, describe_moods, find_climax, mood_names
from meetshorts.config import load_config


def _cfg(tmp_path, moods=("moving", "warm")):
    bgm = tmp_path / "bgm"
    for m in moods:
        (bgm / m).mkdir(parents=True)
    (tmp_path / "config.yaml").write_text("bgm:\n  dir: ./bgm\nllm:\n  provider: none\n", encoding="utf-8")
    return load_config(str(tmp_path / "config.yaml")), bgm


def _tone(path, quiet=20, loud=15):
    """静かな部分のあとに大きな部分がある曲（サビの位置の推定を確かめる）"""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=f=440:d={quiet + loud}",
                    "-af", f"volume='if(lt(t,{quiet}),0.05,0.8)':eval=frame", str(path)], check=True)


def test_find_climax():
    levels = [0.1] * 40 + [1.0] * 30  # 0.5 秒刻み：20 秒から大きくなる
    t = find_climax(levels, lead=4.0)
    assert 12 <= t <= 17


def test_offset_and_moods(tmp_path):
    cfg, bgm = _cfg(tmp_path)
    _tone(bgm / "moving" / "a.mp3")
    assert mood_names(cfg) == ["moving"]  # 音源があるフォルダだけ
    assert "感動" in describe_moods(cfg, ["moving"])
    off = bgm_offset(cfg, str(bgm / "moving" / "a.mp3"), need=10)
    assert 12 <= off <= 18
    assert (bgm / "cues.json").exists()
    # 曲の残りが足りないときは前にずらす
    assert bgm_offset(cfg, str(bgm / "moving" / "a.mp3"), need=30) <= 5.5
    # 手で書いた位置を優先する
    cues = json.loads((bgm / "cues.json").read_text())
    cues["moving/a.mp3"].update({"start": 3, "manual": True})
    (bgm / "cues.json").write_text(json.dumps(cues))
    assert bgm_offset(cfg, str(bgm / "moving" / "a.mp3"), need=10) == 3


def test_assign_bgm(tmp_path):
    cfg, bgm = _cfg(tmp_path)
    _tone(bgm / "moving" / "a.mp3", 2, 2)
    _tone(bgm / "warm" / "b.mp3", 2, 2)
    d = tmp_path / "work" / "m"
    d.mkdir(parents=True)
    plan = {"clips": [{"id": "p01", "title": "t", "mood": "upbeat", "bgm_file": ""}],
            "points": [{"id": "p01", "title": "t", "mood": "upbeat"}, {"id": "p02", "title": "u", "mood": "calm"}]}
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    rows = assign_bgm(cfg, d)
    out = json.loads((d / "plan.json").read_text(encoding="utf-8"))
    assert rows and rows[0][1] in ("moving", "warm")
    assert out["clips"][0]["bgm_file"].endswith((".mp3",))
    assert all(p["mood"] in ("moving", "warm") for p in out["points"])
