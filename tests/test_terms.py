"""利用規約への同意が済むまで、ほかのコマンドが動かないこと。"""
import json
from pathlib import Path

import pytest

from meetshorts import cli, terms


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


def _tty(monkeypatch, answers):
    it = iter(answers)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda *_: next(it))


def test_blocked_without_terminal(home):
    with pytest.raises(SystemExit) as e:
        cli.main(["ui"])
    assert "利用規約への同意が必要です" in str(e.value)
    assert not terms.is_accepted()


@pytest.mark.parametrize("answers", [["no"], ["", "n"], ["t", "同意しない"]])
def test_refusing_stops(home, monkeypatch, answers):
    _tty(monkeypatch, answers)
    with pytest.raises(SystemExit):
        terms.require_acceptance()
    assert not terms.record_path().exists()


def test_yes_is_recorded_and_not_asked_again(home, monkeypatch):
    _tty(monkeypatch, ["y", "yes"])
    terms.require_acceptance()
    assert terms.is_accepted()
    terms.require_acceptance()  # input は使い切っているので、尋ねれば失敗する


def test_new_version_asks_again(home):
    cli.main(["terms", "--accept"])
    assert terms.is_accepted()
    terms.record_path().write_text(json.dumps({"version": "0.0"}), encoding="utf-8")
    assert not terms.is_accepted()


def test_license_file_matches_packaged_terms():
    lic = (Path(__file__).parents[1] / "LICENSE").read_text(encoding="utf-8")
    for lang in ("ja", "en"):
        assert terms.text(lang) in lic
        assert terms.TERMS_VERSION in terms.text(lang)
