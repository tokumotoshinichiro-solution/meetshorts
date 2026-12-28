"""機密チェック。迷ったら除外せず「要確認」にし、最終判断は人が行う。

現時点では文字起こしのみを対象にする。画面の映り込み（OCR）は未対応なので、
書き出した動画は必ず目で確認すること。
"""
from __future__ import annotations

import re

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("メールアドレス", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("電話番号", re.compile(r"0\d{1,4}[-ー−]?\d{1,4}[-ー−]?\d{3,4}")),
    ("URL", re.compile(r"https?://\S+|www\.\S+|\.(?:com|jp|net|io)\b")),
    ("ログイン情報", re.compile(r"パスワード|パスコード|暗証番号|ログイン|アカウント|(?<![A-Za-z])ID(?![A-Za-z])|アイディー|[Cc]ookie|クッキー|トークン|API ?キー|認証コード")),
    ("金額", re.compile(r"\d[\d,，.]*\s*(?:万|億|千)?円|[一二三四五六七八九十百千万億]+円")),
    ("個人の評価・人事", re.compile(r"評価|給与|給料|年収|退職|採用|面接|面談")),
    ("社外秘", re.compile(r"社外秘|内緒|オフレコ|ここだけの話|NDA|機密")),
]


def check_text(text: str, extra_terms: list[str] | None = None) -> list[str]:
    hits: list[str] = []
    for label, pat in PATTERNS:
        found = sorted(set(m.group(0) for m in pat.finditer(text)))
        if found:
            hits.append(f"{label}: {'、'.join(found[:5])}")
    for term in extra_terms or []:
        if term and term in text:
            hits.append(f"登録語: {term}")
    return hits


# ---------------------------------------------------------------- 社内の人名だけの指摘
# AI（Claude）の指摘のうち「社内メンバーの名前が出る」だけのものは要確認にしない。
# 名前に加えて評価・指摘・金額・顧客など別の懸念が書かれていれば、従来どおり要確認に残す。
OTHER_CONCERNS = re.compile(
    r"評価|指摘|成長|成績|実績|制限|意見|対立|否定|不満|叱|注意|ミス|失敗|理解不足|"
    r"金額|円|万|単価|原価|価格|料金|見積|顧客|クライアント|取引|案件|"
    r"労務|勤務|給|人事|退職|採用|面談|プライベート|個人情報|被害|不正|"
    r"画面|映|資料|社外秘|機密|ID|パスワード|メール|電話|住所")
# 「〇〇さん」「『〇〇』」の形で出てくる名前らしき語
NAME_LIKE = re.compile(r"([一-龥ァ-ヶー]{1,6})さん")


def is_internal_name_only(note: str, internal_names: list[str]) -> bool:
    names = [n for n in internal_names or [] if n]
    if not names or not any(n in note for n in names):
        return False
    rest = note
    for n in sorted(names, key=len, reverse=True):
        rest = rest.replace(n, "")
    if NAME_LIKE.search(rest):
        return False          # 社内リストにない名前（顧客の担当者など）も出ている
    return not OTHER_CONCERNS.search(rest)


def split_internal_name_notes(notes: list[str], internal_names: list[str]) -> tuple[list[str], list[str]]:
    """(要確認に残す指摘, 社内の人名だけなので外した指摘)"""
    keep, ignored = [], []
    for n in notes or []:
        (ignored if is_internal_name_only(n, internal_names) else keep).append(n)
    return keep, ignored
