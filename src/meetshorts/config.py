"""設定の読み込み。

ツール本体は会社固有の値を一切持たない。値はすべて config.yaml と .env から渡す。
既定値 → config.yaml（--config または MEETSHORTS_CONFIG）の順に上書きする。
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "workdir": "./work",
    "google": {
        # Google Cloud で作った OAuth クライアント（デスクトップアプリ）の JSON
        "oauth_client_file": "client_secret.json",
        "token_file": "token.json",
        # Drive で録画を探す条件。Meet の録画は名前に "Recording" が付く
        "recording_query": "mimeType='video/mp4' and name contains 'Recording' and trashed=false",
        # 名前にこれらを含む録画は対象外（例: 社外の打ち合わせ、面談）
        "exclude_name_keywords": [],
    },
    "transcribe": {
        "engine": "chirp3",  # chirp3 | whisper | import
        "language": "ja-JP",
        "chirp3": {
            "project_id": "",
            "region": "us",
            "gcs_bucket": "",
            "chunk_minutes": 15,  # 単語タイムスタンプ付きの一括認識は20分までなので分割する
            "diarization": True,
            "delete_uploaded_audio": True,
        },
        "whisper": {"model": "large-v3", "device": "auto", "compute_type": "auto"},
    },
    # 誤変換の直し（左を右へ）と、認識しやすくする語のリスト
    "dictionary_file": "",
    # 徹底カットのあと、Claude に完成案を批評させて1回だけ直す（テンポ・カットの甘さ・フック・テロップ・意味の通り）
    "self_review": {"enabled": True},
    # 管理画面（meetshorts ui）。外部公開はしない
    "ui": {"host": "127.0.0.1", "port": 8766},
    "llm": {
        "provider": "anthropic",  # anthropic | vertex | none（none はLLMなしの簡易選定。動作確認用）
        "model": "claude-opus-5-5",
        "effort": "high",
        "vertex_project_id": "",
        "vertex_region": "global",
    },
    # count は process で自動に書き出す本数。points_count は管理画面で選ぶ「ポイント候補」の数
    "highlights": {"count": 4, "points_count": 10, "min_seconds": 30, "max_seconds": 60},
    "sensitive": {
        # 顧客名など、出てきたら必ず確認に回す語
        "terms": [],
        # 社内メンバーの名前。AI の指摘が「この名前が出る」だけなら要確認にしない（顧客の人名は入れない）
        "internal_names": [],
        "ignore_internal_names": True,   # false にすると元の判定（社内の人名も要確認）に戻る
    },
    "render": {
        "width": 1080,
        "height": 1920,
        "layout": "screen",  # screen（画面共有を中央に）| center（中央を縦に切り抜き）
        "font_name": "Hiragino Sans",
        "fonts_dir": "",
        "title_band_color": "#111111",
        "title_text_color": "#FFFFFF",
        "caption_text_color": "#FFFFFF",
        "caption_outline_color": "#000000",
        "emphasis_color": "#FFD400",
        "hook_seconds": 2.0,
        "caption_chars_per_line": 14,
        "caption_max_lines": 2,
        "logo_file": "",
        # 動画の最初から最後まで、上部に会議名と録画日時を小さく出す（例「週次定例｜2026/12/25 11:56」）
        "meeting_label": {
            "enabled": True,
            "format": "{name}｜{date}",     # {name}=会議名（日時や「Recording」を除いたもの） {date}=録画日時
            "date_format": "%Y/%m/%d %H:%M",
            "size": 42,
            "color": "#FFFFFF",
        },
        "crf": 20,
        "preset": "medium",
        # ジャンプカット：つなぎ言葉（えー・うーん等）と長い間を詰める
        # 見た目：tempo（ショート向け。寄り引き・短い大きなテロップ）| standard
        "style": "tempo",
        "tempo": {
            "zoom": 1.12,             # 寄り（パンチイン）の倍率。ショートごとに 1.0 と交互
            "max_shot": 2.5,          # これより長く同じ絵が続かないように区切る（秒）
            "caption_chars": 8,       # テロップ1枚の文字数の目安
            "caption_scale": 1.45,    # テロップの大きさ（通常比）
            "hook_seconds": 1.5,      # 冒頭のフックを出す秒数
            "pop": True,              # テロップが出るときに少し弾ませる
            "reaction_color": "#7FD8FF",  # 相手の反応のテロップの色（話者が替わったと分かるように）
        },
        "jumpcut": {
            "enabled": True,
            "mode": "aggressive",        # aggressive（徹底カット。Claude がフレーズ単位で選ぶ）| standard（つなぎ言葉と間だけ）
            "target_min": 15,            # 徹底カットの仕上がりの目安（秒）
            "target_max": 30,
            "min_seconds": 10,           # 徹底カットの最低の長さ。足りなければ前後の発言を足す（足せなければそのまま・記録）
            "min_extend": 20,            # 足すときに元の区間の前後へ広げる秒数
            "aggressive_gap": 0.15,      # 徹底カットで詰める間（これより長い間を詰める）
            "aggressive_pad_before": 0.03,
            "aggressive_pad_after": 0.04,  # 詰めた後に残る間は前後合わせて約0.07秒
            "remove_fillers": True,
            "fillers": None,             # 常に削る語。None なら既定（jumpcut.DEFAULT_FILLERS）
            "standalone_fillers": None,  # 単独で出たときだけ削る語（あの・まあ・うん・そうですね 等）
            "max_gap": 0.35,             # これより長い間は詰める（秒）
            "pad_before": 0.05,          # 詰めたあと単語の前に残す間（秒）
            "pad_after": 0.07,           # 単語の後に残す間（秒）。前後合わせて約0.12秒になる
            "silence_detect": True,      # 無音検出でも間を探す（息つぎ・物音だけの区間）
            "silence_db": -35,
            "fade_ms": 10,               # 各カットの音声フェード（プツッというノイズ防止）
            # 徹底カットでも、話し手以外の返事・反応（へー・なるほど・短い質問・笑い）を必ず少し残す
            "keep_reactions": {
                "enabled": True,
                "min": 1,                # 1本に残す回数（区間に反応が無ければ無理に作らず記録する）
                "max": 3,
                "max_seconds": 1.2,      # 反応1回の長さの上限（秒）
                "min_seconds": 0.4,      # 短い返事は後ろの余韻をこの長さまで残す
                "search_after": 3.0,     # Claude が選ばなかったとき、残した話の直後この秒数内の反応を差し込む
            },
        },
    },
    "bgm": {
        # このフォルダの下に moods のムード名のフォルダを作り、商用利用可の音源を置く（入手元は bgm/LICENSES.md に記録）
        "dir": "",
        "volume_db": -14,          # 話し声のない所での曲の大きさ。話している間は duck で自動的に下げる
        "duck": True,
        "moods": {                 # ムード名: Claude に渡す説明。見出し・要約から合うものを選ばせる
            "moving": "感動・前向き。希望や決意、成果が出た話",
            "reflective": "しっとり・気づき。学びや反省、考えさせられる話",
            "passion": "挑戦・熱い。目標や挑戦、強い言い切り",
            "warm": "やさしい・温かい。感謝、チームの雰囲気、ほっこりする話",
        },
        "from_climax": True,       # 曲の盛り上がり（サビ）付近から使う
        "climax_lead": 4.0,        # 盛り上がりの何秒前から鳴らし始めるか
        "fade_in": 1.5,
        "tail_seconds": 1.5,       # 話し終わったあと、曲だけを残す余韻の長さ（最後の画面で止める）
        "fade_out": 2.5,
    },
    "loudness_lufs": -14,
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config(dict):
    """dict にドット区切りの get を足しただけの設定オブジェクト。"""

    base_dir: Path

    def get_path(self, dotted: str) -> Any:
        cur: Any = self
        for part in dotted.split("."):
            cur = cur[part]
        return cur

    def resolve(self, p: str | os.PathLike | None) -> Path | None:
        """設定ファイルからの相対パスを絶対パスにする。"""
        if not p:
            return None
        path = Path(os.path.expanduser(str(p)))
        return path if path.is_absolute() else (self.base_dir / path)


def load_config(path: str | None = None) -> Config:
    from dotenv import load_dotenv

    path = path or os.environ.get("MEETSHORTS_CONFIG")
    data: dict = {}
    base_dir = Path.cwd()
    if path:
        p = Path(os.path.expanduser(path)).resolve()
        with open(p, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        base_dir = p.parent
        load_dotenv(base_dir / ".env")
    load_dotenv()
    cfg = Config(_merge(DEFAULTS, data))
    cfg.base_dir = base_dir
    return cfg
