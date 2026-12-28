"""Google Cloud Speech-to-Text V2 の Chirp 3 で文字起こしする。

単語ごとの時刻つきの一括認識（BatchRecognize）は1ファイル20分までなので、
音声を分割して Cloud Storage に上げ、まとめて認識してから時刻をつなぎ直す。
話者番号は分割ごとに振り直されるため、分割をまたいだ話者の対応は取れない（テロップには使わない）。
"""
from __future__ import annotations

import uuid
from pathlib import Path

from ..config import Config
from ..media import split_audio
from ..transcript import Transcript, Word


def _seconds(d) -> float:
    # proto-plus は Duration を datetime.timedelta で返す
    return d.total_seconds() if hasattr(d, "total_seconds") else float(d.seconds) + d.nanos / 1e9


def transcribe_chirp3(cfg: Config, audio: Path, workdir: Path, hints: list[str]) -> Transcript:
    try:
        from google.api_core.client_options import ClientOptions
        from google.cloud import storage
        from google.cloud.speech_v2 import SpeechClient
        from google.cloud.speech_v2.types import cloud_speech
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("`pip install -e '.[google]'` を実行してください。") from e

    c = cfg["transcribe"]["chirp3"]
    project, region, bucket_name = c["project_id"], c["region"], c["gcs_bucket"]
    if not project or not bucket_name:
        raise RuntimeError("transcribe.chirp3.project_id と gcs_bucket を設定してください。")

    chunks = split_audio(audio, workdir / "chunks", int(c["chunk_minutes"]) * 60)
    bucket = storage.Client(project=project).bucket(bucket_name)
    prefix = f"meetshorts/{uuid.uuid4().hex}"
    uploads: list[tuple[str, float]] = []
    for path, offset in chunks:
        blob = bucket.blob(f"{prefix}/{path.name}")
        blob.upload_from_filename(str(path))
        uploads.append((f"gs://{bucket_name}/{blob.name}", offset))

    features = cloud_speech.RecognitionFeatures(
        enable_word_time_offsets=True,
        enable_automatic_punctuation=True,
    )
    if c.get("diarization", True):
        features.diarization_config = cloud_speech.SpeakerDiarizationConfig()
    config = cloud_speech.RecognitionConfig(
        auto_decoding_config=cloud_speech.AutoDetectDecodingConfig(),
        language_codes=[cfg["transcribe"]["language"]],
        model="chirp_3",
        features=features,
    )
    # chirp_3 はインラインのフレーズヒントを渡すと内部エラー（code 13）になるため既定では使わない。
    # 用語の揺れは辞書の置き換えで直す。試すときは transcribe.chirp3.phrase_hints: true
    if hints and c.get("phrase_hints", False):
        config.adaptation = cloud_speech.SpeechAdaptation(
            phrase_sets=[
                cloud_speech.SpeechAdaptation.AdaptationPhraseSet(
                    inline_phrase_set=cloud_speech.PhraseSet(
                        phrases=[cloud_speech.PhraseSet.Phrase(value=h, boost=10) for h in hints[:500]]
                    )
                )
            ]
        )

    client = SpeechClient(client_options=ClientOptions(api_endpoint=f"{region}-speech.googleapis.com"))
    recognizer = f"projects/{project}/locations/{region}/recognizers/_"
    # インライン出力は1リクエスト1ファイルまでなので、分割ごとに投げて並行で待つ
    results = {}
    try:
        print(f"  Chirp 3 で {len(uploads)} 個に分けて文字起こし中（数分かかります）...")
        operations = []
        for uri, _ in uploads:
            request = cloud_speech.BatchRecognizeRequest(
                recognizer=recognizer,
                config=config,
                files=[cloud_speech.BatchRecognizeFileMetadata(uri=uri)],
                recognition_output_config=cloud_speech.RecognitionOutputConfig(
                    inline_response_config=cloud_speech.InlineOutputConfig(),
                ),
            )
            operations.append((uri, client.batch_recognize(request=request)))
        for uri, op in operations:
            results[uri] = op.result(timeout=3 * 3600).results[uri]
    finally:
        if c.get("delete_uploaded_audio", True):
            for blob in bucket.list_blobs(prefix=prefix):
                blob.delete()

    words: list[Word] = []
    for uri, offset in uploads:
        file_result = results[uri]
        if file_result.error and file_result.error.code:
            raise RuntimeError(f"文字起こしに失敗しました（{uri}）: {file_result.error.message}")
        part = uri.rsplit("/", 1)[-1]
        for result in file_result.transcript.results:
            if not result.alternatives:
                continue
            for w in result.alternatives[0].words:
                text = w.word.strip()
                if not text:
                    continue
                spk = f"{part}:{w.speaker_label}" if w.speaker_label else ""
                words.append(Word(offset + _seconds(w.start_offset), offset + _seconds(w.end_offset), text, spk))
    words.sort(key=lambda w: w.start)
    return Transcript(words=words, language=cfg["transcribe"]["language"], engine="chirp_3")
