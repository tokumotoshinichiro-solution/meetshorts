"""利用規約の表示と、同意の確認・記録。

同意は利用規約の版ごとに記録する。版が変わると、次に使うときにもう一度確認する。
記録はこの Mac の中だけに置き、どこにも送らない。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

TERMS_VERSION = "0.2"
TERMS_URL = "https://lifeones-sol.com/dopamine/terms-of-use/"

SUMMARY = f"""ドーパミン（meetshorts）利用規約 版 {TERMS_VERSION}（暫定版）

  ・自社の業務や個人の目的で、無償で使えます。改変もできます。
  ・転売はできません。無償でも、ほかの人への再配布はできません。改変したものも同じです。
  ・導入や設定の代行は、有料でもできます。使う方が公式の配布元から入手し、規約に同意してください。
  ・動画を共有する前に、出演者の同意と内容を必ず確かめてください。
  ・試験提供のため無保証です。機能や規約は変わることがあります。

これは要約です。全文: {TERMS_URL}
（この画面で読むには、t を入力して return を押してください）
In English: run "meetshorts terms --lang en"
"""


def record_path() -> Path:
    return Path.home() / ".config" / "meetshorts" / "terms.json"


def text(lang: str = "ja") -> str:
    return (Path(__file__).parent / f"{lang}.md").read_text(encoding="utf-8")


def is_accepted() -> bool:
    try:
        return json.loads(record_path().read_text(encoding="utf-8")).get("version") == TERMS_VERSION
    except (OSError, ValueError, AttributeError):
        return False


def accept() -> None:
    p = record_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": TERMS_VERSION, "accepted_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def ask() -> bool:
    """要約を見せて同意を尋ねる。はっきり「yes」か「同意する」と答えたときだけ記録する。"""
    print(SUMMARY)
    while True:
        try:
            answer = input("利用規約に同意しますか？ / Do you agree? [yes / no / t=全文] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        if answer in ("yes", "同意する"):
            accept()
            print("同意を記録しました。\n")
            return True
        if answer in ("no", "n", "同意しない"):
            return False
        if answer == "t":
            print("\n" + text())
        else:
            print("同意する場合は yes、同意しない場合は no と入力してください。")


def require_acceptance() -> None:
    """同意が済んでいなければ、ここで確認する。同意がなければ終了する。"""
    if is_accepted():
        return
    if not sys.stdin.isatty():
        sys.exit(f"利用規約への同意が必要です。{TERMS_URL} を読み、同意する場合は「meetshorts terms --accept」を実行してください。")
    if not ask():
        sys.exit("利用規約に同意いただけない場合、このツールは利用できません。")
