from meetshorts.captions import ass_color, build_captions, wrap_lines
from meetshorts.highlights import snap
from meetshorts.sensitive import check_text
from meetshorts.transcript import Word, apply_replacements, join_words, split_sentences


def words_from(text_parts, start=0.0, step=0.4):
    out, t = [], start
    for p in text_parts:
        out.append(Word(t, t + step * 0.9, p, "1"))
        t += step
    return out


def test_join_words_spaces_only_between_ascii():
    ws = [Word(0, 1, "今日"), Word(1, 2, "は"), Word(2, 3, "Google"), Word(3, 4, "Meet"), Word(4, 5, "です")]
    assert join_words(ws) == "今日はGoogle Meetです"


def test_split_sentences_on_punctuation_and_pause():
    ws = words_from(["今日", "は", "晴れ", "です。", "明日", "は"])
    ws += [Word(10.0, 10.3, "雨", "1"), Word(10.3, 10.6, "です。", "1")]
    ss = split_sentences(ws)
    assert [s.text for s in ss] == ["今日は晴れです。", "明日は", "雨です。"]


def test_dictionary_replacement():
    assert apply_replacements("さんぷるなびの話", [("さんぷるなび", "サンプルナビ")]) == "サンプルナビの話"


def test_wrap_lines_prefers_punctuation():
    lines = wrap_lines("まず結論から言うと、売上は前年の二倍になりました", 14, 2)
    assert lines[0] == "まず結論から言うと"
    assert len(lines) == 2


def test_build_captions_limits_length():
    ws = words_from(list("あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめも"), step=0.1)
    caps = build_captions(ws, 0.0, 10.0, [], chars_per_line=14, max_lines=2)
    assert all(len(c["text"]) <= 28 for c in caps)
    assert caps[0]["start"] == 0.0
    assert all(a["end"] <= b["start"] + 1e-6 for a, b in zip(caps, caps[1:]))


def test_snap_to_duration():
    ws = words_from(["文。"] * 40, step=3.0)
    ss = split_sentences(ws)
    i, j = snap({"start_index": 0, "end_index": 39}, ss, 30, 60)
    assert 30 <= ss[j].end - ss[i].start <= 60
    i, j = snap({"start_index": 5, "end_index": 5}, ss, 30, 60)
    assert ss[j].end - ss[i].start >= 30


def test_sensitive_detects():
    hits = check_text("ログインIDはtest@example.comで、パスワードは後で送ります。予算は300万円")
    joined = " ".join(hits)
    assert "メールアドレス" in joined and "ログイン情報" in joined and "金額" in joined
    assert check_text("いいアイデアですね idea") == []
    assert check_text("A社の件", ["A社"]) == ["登録語: A社"]


def test_ass_color():
    assert ass_color("#FFD400") == "&H0000D4FF"
