# ドーパミン（meetshorts）

[English](README.en.md) ｜ [くわしい説明ページ](https://lifeones-sol.com/dopamine/)

> **ダウンロードする前に、[利用規約](LICENSE)をお読みください。** 自社の業務での利用と改変は無料です。転売はできず、無償でも再配布はできません。ほかの方に紹介するときは、このページか[公式の説明ページ](https://lifeones-sol.com/dopamine/)を案内してください。試験的な公開のため、利用規約は暫定版で、機能や規約は変わることがあります。ダウンロード、インストール、利用のいずれかをした時点で、利用規約に同意したものとみなします。

会議の録画（Google Meet の録画や手元の MP4）から見どころを選び、日本語テロップと BGM 付きの縦型ショート動画（1080×1920）を作るツールです。Mac の中で動きます。

- 録画、APIキー、音源はすべて利用者自身のものを使います。開発元のサーバーには何も送られません。
- どの場面を使うか、公開してよいかは、管理画面で人が決めます。動画が自動で投稿されることはありません。
- 会社ごとの設定は `config.yaml` と `.env` に書き、このリポジトリの外に置きます。

## 処理の流れ

```
録画（Google ドライブ / MP4）
 → 音声の取り出し（ffmpeg）
 → 日本語の文字起こし（Google Chirp 3 または Whisper。単語ごとの時刻つき）
 → 見どころの候補を10個ほど提案（Claude）
 → 機密の確認（ログイン情報、連絡先、金額、人事、登録した顧客名 → 「要確認」）
 → 人が管理画面で選ぶ
 → カット、テロップ、BGM を付けて書き出し（ffmpeg）
 → 公開前チェック
```

## 準備（Mac）

1. ffmpeg と Python を入れる。通常の `ffmpeg` にはテロップを描く部品（libass）が無いため、`ffmpeg-full` を使います。

   ```sh
   brew install ffmpeg-full python@3.12
   echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zshrc
   source ~/.zshrc
   ffmpeg -hide_banner -filters | grep " ass "   # 1行出れば準備完了
   ```

2. [利用規約](LICENSE)を読み、同意したうえで、ツールを入れる。

   ```sh
   cd ~
   git clone https://github.com/tokumotoshinichiro-solution/meetshorts.git
   cd meetshorts
   python3.12 -m venv .venv && source .venv/bin/activate
   pip install -e '.[google,whisper]'
   ```

3. 設定フォルダを作る。

   ```sh
   mkdir -p ~/meetshorts-config
   cp config.example.yaml ~/meetshorts-config/config.yaml
   cp .env.example ~/meetshorts-config/.env && chmod 600 ~/meetshorts-config/.env
   echo 'export MEETSHORTS_CONFIG=~/meetshorts-config/config.yaml' >> ~/.zshrc
   source ~/.zshrc
   ```

4. 利用規約への同意を記録する。内容が表示されるので、同意する場合は `yes` と入力します。同意するまで、ほかのコマンドは動きません。

   ```sh
   meetshorts terms
   ```

5. `~/meetshorts-config/.env` に [Claude Console](https://platform.claude.com/) で作った APIキーを書く。

### 手元の MP4 で試す（Google Cloud は不要）

`config.yaml` の `transcribe.engine` を `whisper` にして、次を実行します。

```sh
meetshorts points "録画.mp4"    # 見どころの候補を出す
meetshorts ui                   # http://127.0.0.1:8766 を開く
```

### Google ドライブと Chirp 3 を使う

Google Workspace の組織に属する Google Cloud プロジェクトが必要です。OAuth の対象を「内部」にすると、社内の人だけが使え、Google の審査は要りません。手順は[初期設定のページ](https://lifeones-sol.com/dopamine/setup/)にまとめています。

```sh
gcloud auth application-default login
gcloud auth application-default set-quota-project プロジェクトID
meetshorts auth
meetshorts list --days 14
```

## おもなコマンド

| コマンド | 内容 |
|---|---|
| `meetshorts ui` | 管理画面を開く（この Mac の中だけ） |
| `meetshorts list --days 14` | 見られる録画の一覧 |
| `meetshorts points <録画>` | 見どころの候補を出す。動画は作らない |
| `meetshorts process <録画>` | 文字起こしから書き出しまで一度に行う |
| `meetshorts batch --days 7` | 未処理の録画をまとめて処理 |
| `meetshorts render <作業フォルダ>` | 編集内容を直した後に書き出し直す |
| `meetshorts bgm --render` | 作成済みの動画の BGM を付け直す |
| `meetshorts terms` | 利用規約を読み、同意する |
| `meetshorts rejudge` | 「要確認」を今の設定で判定し直す |

`<録画>` はドライブのファイルIDか MP4 の場所です。

## 費用の目安（2026年12月時点）

| 項目 | 料金 |
|---|---|
| ツール | 無料 |
| 文字起こし（Chirp 3） | 1分あたり 0.016 米ドル |
| 文字起こし（Whisper） | 無料（Mac の中で処理） |
| Claude（既定は Claude Opus 5.5） | 50分前後の会議を1〜3本の動画にして、1会議あたり130〜170円ほど（開発元の実績） |

## 使う前に知っておくこと

- **画面に映ったパスワード、顧客名、個人情報は検出しません。** 書き出した動画は、必ず最後まで目と耳で確かめてください。
- 「要確認」は発言の文字起こしだけを見る補助です。見逃しがあります。
- 録画する前と公開する前に、参加者の同意を取ってください。
- 日本語の会議を前提に作っています。動作を確認しているのは Mac です。
- BGM は同梱していません。利用条件を確かめた音源をご用意ください。

## 開発

```sh
pip install -e '.[dev]'
pytest -q        # 合成した録画で書き出しまで通すテストを含む（libass 入りの ffmpeg が必要）
```

編集の考え方は [docs/edit-style.md](docs/edit-style.md)、管理画面の構成は [docs/ui-design.md](docs/ui-design.md) にあります。

不具合の報告に、録画、文字起こし、APIキー、`.env` の中身を載せないでください。

## 導入のご相談

ライフワンズソリューションズが、環境づくりや自社向けの調整を個別のお見積もりで承ります。[くわしい説明ページ](https://lifeones-sol.com/dopamine/)の窓口からご連絡ください。

## 利用規約（ライセンス）

[ドーパミン（meetshorts）利用規約](LICENSE)が適用されます。

| できること | できないこと（当社の許可が必要） |
|---|---|
| 自社の業務や個人での利用（営利目的を含む） | 本ソフトの販売や貸与 |
| 自社で使うための改変 | 第三者への再配布（無償の場合や、改変したものを含む） |
| 作った動画の営利利用、取引先への納品 | 第三者に提供する製品やサービスへの組み込み、クラウドサービスとしての有償提供 |
| 導入、設定、保守の代行（有料も可）。使う方が公式の配布元から入手し、利用規約に同意することが条件 | 利用規約や同意の確認を外すこと |

GitHubの利用規約で認められている、GitHub上での閲覧とフォークは制限しません。

表は要約です。正式な条件は利用規約の本文をご覧ください。ソースコードは公開していますが、転売と再配布を制限しているため、一般的な定義の「オープンソース」ではありません。
