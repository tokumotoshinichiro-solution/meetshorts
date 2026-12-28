from meetshorts.sensitive import is_internal_name_only, split_internal_name_notes

NAMES = ["青空", "若葉", "海野", "山川", "星野"]


def test_name_only_notes_are_ignored():
    assert is_internal_name_only("「山川さん」という個人名が出る", NAMES)
    assert is_internal_name_only("[251]で社内メンバーの個人名（青空さん）に触れているため、公開してよいか確認", NAMES)


def test_name_with_other_concern_is_kept():
    assert not is_internal_name_only("「山川さん」という個人名と、その人への評価(基準が少ない)が含まれる", NAMES)
    assert not is_internal_name_only("「山川さん」の個人名と利用制限の状況が出る", NAMES)
    assert not is_internal_name_only("顧客名『架空鉄道』と広告施策内容が含まれるため確認", NAMES)


def test_other_person_name_is_kept():
    assert not is_internal_name_only("「架空さん」という個人名が出ている", NAMES)
    assert not is_internal_name_only("社員名『星野さん』『月野さん』が含まれる", NAMES)   # 月野はリスト外


def test_disabled_when_no_names():
    keep, ign = split_internal_name_notes(["「山川さん」という個人名が出る"], [])
    assert keep == ["「山川さん」という個人名が出る"] and ign == []


def test_rejudge_is_repeatable_and_uses_terms(tmp_path):
    """外した指摘だけになった候補を判定し直しても、指摘が二重になったり要確認に戻ったりしない。登録語は要確認にする。"""
    import json

    from meetshorts.config import load_config
    from meetshorts.pipeline import rejudge_sensitive

    (tmp_path / "config.yaml").write_text(
        "transcribe: {engine: import}\nsensitive: {terms: [サンプル商事], internal_names: [青空]}\n", encoding="utf-8")
    cfg = load_config(str(tmp_path / "config.yaml"))
    d = tmp_path / "m"
    d.mkdir()
    words = [{"start": 0.0, "end": 0.5, "text": "青空"}, {"start": 0.5, "end": 1.0, "text": "さん"},
             {"start": 5.0, "end": 5.5, "text": "サンプル商事"}, {"start": 5.5, "end": 6.0, "text": "さん"}]
    (d / "transcript.json").write_text(json.dumps({"language": "ja-JP", "engine": "import", "words": words}), encoding="utf-8")
    note = "社内メンバーの個人名（青空さん）に触れている"
    plan = {"points": [{"id": "p01", "start": 0.0, "end": 1.0, "sensitive_notes": [note]},
                       {"id": "p02", "start": 5.0, "end": 6.0, "sensitive_notes": []}], "clips": []}
    (d / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    for _ in range(3):
        rejudge_sensitive(cfg, d)
    p1, p2 = json.loads((d / "plan.json").read_text(encoding="utf-8"))["points"]
    assert p1["status"] == "unchecked" and p1["sensitive"]["notes"] == [] and p1["sensitive"]["ignored_notes"] == [note]
    assert p2["status"] == "needs_review" and "登録語: サンプル商事" in p2["sensitive"]["hits"]
