from meetshorts.captions import build_tempo_captions
from meetshorts.jumpcut import remap_words, total
from meetshorts.render import shots
from meetshorts.tightcut import clean_ranges, format_words, segments_from_ranges
from meetshorts.transcript import Word

J = {"aggressive_gap": 0.15, "aggressive_pad_before": 0.03, "aggressive_pad_after": 0.04}


def words():
    out, t = [], 100.0
    for i, txt in enumerate(["えー", "前置き", "です。", "実は", "費用は", "数十円", "でした。", "あの", "結論", "は", "安い", "です。"]):
        out.append(Word(round(t, 2), round(t + 0.3, 2), txt, "1"))
        t += 0.5 if i != 6 else 2.0
    return out


def test_clean_ranges_removes_overlap_and_bounds():
    assert clean_ranges([{"from": 8, "to": 11}, {"from": 3, "to": 9}, {"from": 20, "to": 30}], 12) == [(8, 11), (3, 7)]


def test_hook_moved_first_and_captions_follow_play_order():
    ws = words()
    ranges = [(8, 11), (3, 6)]                       # 結論を先に、その後に理由
    segs, removed = segments_from_ranges(ws, ranges, 100.0, 108.0, J)
    assert segs[0][0] > segs[-1][0]                   # 再生順は時刻順ではない
    assert {0, 1, 2, 7} <= removed
    remapped = remap_words(ws, removed, 100.0, segs)
    assert [w.text for w in remapped][:4] == ["結論", "は", "安い", "です。"]
    assert remapped[-1].end <= total(segs) + 1e-6
    caps = build_tempo_captions(remapped, [], total(segs), 8)
    assert caps[0]["text"].startswith("結論") and all(len(c["text"]) <= 9 for c in caps)
    # 間は 0.07 秒ほどに詰まる（元は 0.2 秒）
    assert total(segs) < (ws[11].end - ws[8].start) + (ws[6].end - ws[3].start) + 0.2


def test_shots_split_long_segments():
    sh = shots([[0.0, 6.0], [7.0, 8.0]], 2.5)
    assert len(sh) == 4 and all(b - a <= 2.5 for a, b in sh)
    assert abs(sum(b - a for a, b in sh) - 7.0) < 1e-6


def test_format_words_has_indexes():
    text = format_words(words(), 100.0)
    assert "0:えー" in text and "11:です。" in text


def test_tempo_captions_break_at_cuts_and_merge_scraps():
    ws = [Word(0.0, 0.3, "色遣い"), Word(0.3, 0.5, "が"), Word(0.5, 0.8, "ポイント"),
          Word(0.8, 1.1, "デザイン"), Word(1.1, 1.3, "が"), Word(1.3, 1.6, "シンプル"), Word(1.6, 1.8, "か?")]
    caps = build_tempo_captions(ws, [], 2.0, 8, breaks=[0.8])
    texts = [c["text"] for c in caps]
    assert not any("ポイントデザイン" in t for t in texts)      # つなぎ目をまたがない
    assert texts[-1].endswith("か?") and "か?" not in texts[:-1] and texts[-1] != "か?"  # 切れ端はくっつける


from meetshorts.tightcut import enforce_reactions, reaction_cfg, split_by_speaker

KR = reaction_cfg({})


def talk():
    """話し手A の発言の合間に、相手B の短い返事が入る会話。"""
    spec = [("A", "実は"), ("A", "費用は"), ("A", "数十円"), ("A", "でした。"), ("B", "へー。"),
            ("A", "しかも"), ("A", "1日で"), ("A", "終わる。"), ("B", "マジですか。"), ("A", "そう"), ("A", "なんです。")]
    out, t = [], 200.0
    for spk, txt in spec:
        out.append(Word(round(t, 2), round(t + 0.3, 2), txt, spk))
        t += 0.5
    return out


def test_reaction_kept_when_claude_selects_it():
    ws = talk()
    rs, note = enforce_reactions(ws, [(0, 3), (4, 4), (5, 7)], KR)
    assert rs == [(0, 3, "main"), (4, 4, "reaction"), (5, 7, "main")] and note == ""


def test_reaction_split_from_mixed_range():
    ws = talk()
    assert split_by_speaker(ws, [(2, 6)], "A") == [(2, 3, "main"), (4, 4, "reaction"), (5, 6, "main")]


def test_reaction_inserted_after_payoff_when_missing():
    ws = talk()
    rs, note = enforce_reactions(ws, [(0, 3), (5, 7)], KR)
    assert (4, 4, "reaction") in rs and rs.index((4, 4, "reaction")) == 1 and note == ""


def test_no_reaction_available_is_recorded():
    ws = [Word(300 + i * 0.5, 300 + i * 0.5 + 0.3, t, "A") for i, t in enumerate(["ずっと", "一人で", "話す。"])]
    ws.append(Word(310.0, 310.3, "別", "B"))  # 遠すぎる発言は差し込まない
    rs, note = enforce_reactions(ws, [(0, 2)], KR)
    assert rs == [(0, 2, "main")] and note


def test_reaction_max_count_and_length():
    ws = talk()
    rs, _ = enforce_reactions(ws, [(4, 4), (8, 8)], {**KR, "max": 1})
    assert [k for *_, k in rs].count("reaction") == 1


def test_reaction_segment_is_separate_shot_and_blue_caption():
    ws = talk()
    rs, _ = enforce_reactions(ws, [(0, 3), (4, 4), (5, 7)], KR)
    segs, removed = segments_from_ranges(ws, rs, 200.0, 206.0, J)
    assert len(segs) >= 3 and 4 not in removed
    react = [s for s in segs if s[0] <= ws[4].start - 200.0 + 0.01 and ws[4].end - 200.0 <= s[1]]
    assert react and react[0][1] - react[0][0] >= KR["min_seconds"] - 0.02
    remapped = remap_words(ws, removed, 200.0, segs)
    caps = build_tempo_captions(remapped, [], total(segs), 8, breaks=None, main_speaker="A")
    rc = [c for c in caps if c.get("reaction")]
    assert [c["text"] for c in rc] == ["へー"]
    assert all(not c.get("reaction") for c in caps if c["text"] != "へー")
