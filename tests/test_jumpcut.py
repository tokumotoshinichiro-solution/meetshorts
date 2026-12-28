from meetshorts.jumpcut import compute_segments, find_fillers, map_time, remap_words, total
from meetshorts.transcript import Word

J = {"max_gap": 0.35, "pad_before": 0.05, "pad_after": 0.07, "min_segment": 0.15}


def seq(items, spk="1"):
    """(text, start, end) の並びから単語を作る。"""
    return [Word(s, e, t, spk) for t, s, e in items]


def test_fillers_always_and_standalone():
    ws = seq([("えーと", 0.0, 0.4), ("今日", 0.5, 0.8), ("は", 0.8, 0.9), ("あの", 0.9, 1.1), ("会議", 1.1, 1.4),
              ("の", 1.4, 1.5), ("話", 1.5, 1.8), ("です。", 1.8, 2.0), ("まあ、", 2.6, 2.8), ("そう", 3.5, 3.7),
              ("です", 3.7, 3.8), ("ね。", 3.8, 3.9), ("うーん", 4.5, 5.0)])
    found = find_fillers(ws, ["えーと", "うーん"], ["あの", "まあ", "そうですね"])
    texts = [ws[i].text for i in sorted(found)]
    # 「あの会議」の「あの」は単独ではない（直後に間がない）ので残す
    assert texts == ["えーと", "まあ、", "そう", "です", "ね。", "うーん"]


def test_segments_cut_fillers_and_long_pauses():
    ws = seq([("えーと", 10.0, 10.5), ("結論", 10.6, 11.0), ("から", 11.0, 11.2), ("言うと", 11.2, 11.6),
              ("半分", 13.0, 13.4), ("です。", 13.4, 13.7)])
    segs, removed, inside = compute_segments(ws, 10.0, 14.0, {**J, "fillers": ["えーと"]})
    assert len(segs) == 2                      # 1.4秒の間で分かれる
    assert segs[0][0] >= 0.5                   # 冒頭の「えーと」は消える
    assert total(segs) < 4.0 - 1.4
    gap_kept = 0.05 + 0.07
    assert abs(total(segs) - ((11.6 - 10.6) + (13.7 - 13.0) + 2 * gap_kept)) < 0.1
    words = remap_words(inside, removed, 10.0, segs)
    assert [w.text for w in words] == ["結論", "から", "言うと", "半分", "です。"]
    assert words[0].start < 0.1 and words[-1].end <= total(segs) + 0.01
    assert all(b.start >= a.start for a, b in zip(words, words[1:]))


def test_short_pauses_are_kept_and_silence_detect_trims():
    ws = seq([("今日", 0.0, 0.3), ("は", 0.5, 0.6), ("晴れ", 0.8, 1.2), ("です", 1.2, 2.9)])  # 「です」が長すぎる
    segs, _, _ = compute_segments(ws, 0.0, 3.0, J, silences=[(1.4, 2.8)])
    assert segs[0][0] == 0.0
    assert total(segs) < 2.3                   # 無音検出の区間（1.4〜2.8）は、伸びすぎた「です」の後ろ側として詰まる


def test_map_time():
    segs = [[0.0, 1.0], [2.0, 3.0]]
    assert map_time(0.5, segs) == 0.5
    assert map_time(1.5, segs) is None
    assert map_time(2.5, segs) == 1.5
