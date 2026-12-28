# Dopamine (meetshorts)

[日本語](README.md) | [Full guide](https://lifeones-sol.com/dopamine/en/)

Turn meeting recordings (Google Meet or any MP4) into vertical short videos (1080×1920) with captions and background music. It runs on your own Mac.

**Built for Japanese meetings.** Captions, filler-word removal and the admin screen are all in Japanese.

- You use your own recordings, API keys and music. Nothing is sent to the developer's servers.
- A person picks the scenes and decides what may be shared. Videos are never posted automatically.
- Company settings live in `config.yaml` and `.env`, outside this repository.

## How it works

1. Extract the audio (ffmpeg)
2. Transcribe it with word-level timestamps (Google Chirp 3 or Whisper)
3. Claude suggests about 10 highlights
4. Highlights that mention logins, contact details, money, HR topics or your registered client names are flagged for review
5. You choose highlights in a local admin screen
6. The tool cuts pauses and filler words, adds captions and music, and renders the video
7. You complete a pre-release checklist

## Setup (Mac)

The regular Homebrew `ffmpeg` lacks libass, which draws the captions. Install `ffmpeg-full` instead.

```sh
brew install ffmpeg-full python@3.12
echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc

cd ~
git clone https://github.com/tokumotoshinichiro-solution/meetshorts.git
cd meetshorts
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e '.[google,whisper]'

mkdir -p ~/meetshorts-config
cp config.example.yaml ~/meetshorts-config/config.yaml
cp .env.example ~/meetshorts-config/.env && chmod 600 ~/meetshorts-config/.env
echo 'export MEETSHORTS_CONFIG=~/meetshorts-config/config.yaml' >> ~/.zshrc
source ~/.zshrc
```

Put your [Claude Console](https://platform.claude.com/) API key in `~/meetshorts-config/.env`.

To try it with a local file and no Google Cloud account, set `transcribe.engine` to `whisper` in `config.yaml`, then run:

```sh
meetshorts points "recording.mp4"   # suggest highlights
meetshorts ui                       # open http://127.0.0.1:8766
```

To use Google Drive and Chirp 3, follow the [setup guide](https://lifeones-sol.com/dopamine/en/setup/).

## Before you use it

- **It does not detect passwords, client names or personal data shown on screen.** Watch and listen to every video to the end.
- Review flags only look at the transcript, and they can miss things.
- Get consent from participants before recording and before publishing.
- It has been tested on Mac only.
- No music is included. Use tracks whose license you have checked.
- Do not include recordings, transcripts, API keys or `.env` contents in bug reports.

## Development

```sh
pip install -e '.[dev]'
pytest -q
```

## License

[Apache License 2.0](LICENSE)
