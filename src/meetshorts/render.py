"""編集計画（plan.json）から縦型動画を ffmpeg で書き出す。"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
from pathlib import Path

from .captions import write_ass
from .meeting import meeting_label
from .jumpcut import clip_duration
from .config import Config
from .media import MediaError, has_audio, probe

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}


def list_moods(bgm_dir: Path | None) -> list[str]:
    if not bgm_dir or not bgm_dir.is_dir():
        return []
    return sorted(p.name for p in bgm_dir.iterdir() if p.is_dir() and any(f.suffix.lower() in AUDIO_EXT for f in p.iterdir()))


def choose_bgm(bgm_dir: Path | None, mood: str, key: str) -> str:
    if not bgm_dir or not (bgm_dir / mood).is_dir():
        return ""
    files = sorted(f for f in (bgm_dir / mood).iterdir() if f.suffix.lower() in AUDIO_EXT)
    if not files:
        return ""
    idx = int(hashlib.sha1(key.encode()).hexdigest(), 16) % len(files)
    return str(files[idx])


def _ff_escape(p: str) -> str:
    return p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")


def compute_layout(r: dict, src_w: int, src_h: int) -> dict:
    W, H = r["width"], r["height"]
    s = W / 1080
    if r["layout"] == "screen":
        fg_h = int(round(W * src_h / src_w / 2)) * 2
        band_y, band_h = int(150 * s), int(320 * s)
        video_y = band_y + band_h + int(60 * s)
        return {
            "kind": "screen", "band_y": band_y, "band_h": band_h, "video_y": video_y, "fg_h": fg_h,
            "title_y": band_y + band_h // 2, "title_size": int(84 * s),
            "hook_y": video_y + fg_h // 2, "hook_size": int(100 * s),
            "caption_y": video_y + fg_h + int(90 * s), "caption_size": int(74 * s),
            "tempo_caption_y": video_y + fg_h + int(170 * s),
        }
    return {
        "kind": "center", "band_y": int(150 * s), "band_h": int(300 * s),
        "title_y": int(300 * s), "title_size": int(84 * s),
        "hook_y": H // 2, "hook_size": int(100 * s),
        "caption_y": int(H * 0.68), "caption_size": int(74 * s),
        "tempo_caption_y": int(H * 0.62),
    }


def shots(segments: list[list[float]], max_shot: float = 0) -> list[tuple[float, float]]:
    """映像のカット（ショット）。max_shot より長い区間は、絵を変えるために等分する（音は切らない）。"""
    out = []
    for s, e in segments:
        n = max(1, math.ceil((e - s) / max_shot - 1e-6)) if max_shot > 0 else 1
        step = (e - s) / n
        for k in range(n):
            a = s + step * k
            b = e if k == n - 1 else round(round((s + step * (k + 1)) * 30) / 30, 3)
            if b - a > 1e-3:
                out.append((round(a, 3), b))
    return out


def cut_filters(segments: list[list[float]], with_audio: bool, fade_ms: float = 10,
                zoom: float = 1.0, max_shot: float = 0, size: tuple[int, int] = (0, 0)) -> list[str]:
    """残す区間だけを切り出してつなぐフィルタ。各カットの音に短いフェードを入れてノイズを防ぐ。

    zoom > 1 なら、ショットごとに寄り（パンチイン）と引きを交互にして、絵が変わるテンポを作る。
    """
    sh = shots(segments, max_shot)
    n, m = len(sh), len(segments)
    f = max(0.0, fade_ms / 1000)
    out = [f"[0:v]fps=30,split={n}" + "".join(f"[vs{i}]" for i in range(n))]
    vpairs = ""
    for i, (s, e) in enumerate(sh):
        z = ""
        if zoom > 1 and i % 2 == 1 and size[0]:
            cw, ch = int(size[0] / zoom) // 2 * 2, int(size[1] / zoom) // 2 * 2
            z = f",crop={cw}:{ch},scale={size[0]}:{size[1]}"
        out.append(f"[vs{i}]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS{z},setsar=1[vc{i}]")
        vpairs += f"[vc{i}]"
    out.append(f"{vpairs}concat=n={n}:v=1:a=0[vcut]")
    if with_audio:
        out.append(f"[0:a]asplit={m}" + "".join(f"[as{i}]" for i in range(m)))
        apairs = ""
        for i, (s, e) in enumerate(segments):
            ln = e - s
            fd = min(f, ln / 4)
            fade = f",afade=t=in:d={fd:.3f},afade=t=out:st={max(0.0, ln - fd):.3f}:d={fd:.3f}" if fd > 0 else ""
            out.append(f"[as{i}]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS{fade}[ac{i}]")
            apairs += f"[ac{i}]"
        out.append(f"{apairs}concat=n={m}:v=0:a=1[acut]")
    return out


def render_clip(cfg: Config, source: Path, clip: dict, out_dir: Path) -> Path:
    r = cfg["render"]
    W, H = r["width"], r["height"]
    info = probe(source)
    v = next(s for s in info["streams"] if s.get("codec_type") == "video")
    layout = compute_layout(r, int(v["width"]), int(v["height"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    ass_name = f"{clip['id']}.ass"
    ml = r.get("meeting_label") or {}
    if ml.get("enabled", True) and not clip.get("meeting_label"):
        meta_p = source.parent / "meta.json"
        if meta_p.exists():
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            clip = {**clip, "meeting_label": meeting_label(meta, ml.get("format", "{name}｜{date}"),
                                                           ml.get("date_format", "%Y/%m/%d %H:%M"))}
    elif not ml.get("enabled", True):
        clip = {k: v for k, v in clip.items() if k != "meeting_label"}
    write_ass(out_dir / ass_name, clip, r, layout)

    span = clip["end"] - clip["start"]
    segments = clip.get("segments") or []
    dur = clip_duration(clip)
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{clip['start']:.3f}", "-t", f"{span:.3f}", "-i", str(source)]
    bgm = clip.get("bgm_file") or ""
    b = cfg["bgm"]
    tail = 0.0
    if bgm and Path(bgm).exists():
        from .bgm import bgm_offset

        tail = float(b.get("tail_seconds", 0) or 0)
        off = clip["bgm_start"] if "bgm_start" in clip else bgm_offset(cfg, bgm, dur + tail)
        cmd += ["-stream_loop", "-1", "-ss", f"{off:.2f}", "-i", bgm]
    else:
        bgm = ""
    logo = cfg.resolve(r.get("logo_file"))
    if logo and logo.exists():
        cmd += ["-i", str(logo)]
    else:
        logo = None

    band_color = r["title_band_color"].lstrip("#")
    ass_opt = f"ass={_ff_escape(ass_name)}"
    fonts_dir = cfg.resolve(r.get("fonts_dir"))
    if fonts_dir:
        ass_opt += f":fontsdir={_ff_escape(str(fonts_dir))}"

    fc: list[str] = []
    src_audio = has_audio(source)
    vin, ain = "[0:v]", "[0:a]"
    if segments:
        tempo = r.get("tempo", {}) if clip.get("style") == "tempo" else {}
        fc += cut_filters(segments, src_audio, r.get("jumpcut", {}).get("fade_ms", 10),
                          zoom=float(tempo.get("zoom", 1.0)), max_shot=float(tempo.get("max_shot", 0)),
                          size=(int(v["width"]), int(v["height"])))
        vin, ain = "[vcut]", "[acut]"
    if layout["kind"] == "screen":
        fc += [
            f"{vin}split=2[bgsrc][fgsrc]",
            f"[bgsrc]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:2,eq=brightness=-0.28[bg]",
            f"[fgsrc]scale={W}:{layout['fg_h']}[fg]",
            f"[bg][fg]overlay=0:{layout['video_y']}[v1]",
        ]
    else:
        fc += [f"{vin}crop=ih*9/16:ih,scale={W}:{H}[v1]"]
    fc.append(f"[v1]drawbox=x=0:y={layout['band_y']}:w=iw:h={layout['band_h']}:color=0x{band_color}@0.9:t=fill[v2]")
    fc.append(f"[v2]{ass_opt}[v3]")
    vlast = "v3"
    if logo:
        li = 2 if bgm else 1
        fc.append(f"[{li}:v]scale={int(220 * W / 1080)}:-1[logo]")
        fc.append(f"[v3][logo]overlay=W-w-40:H-h-60[v4]")
        vlast = "v4"
    pad_v = f",tpad=stop_mode=clone:stop_duration={tail:.2f}" if tail else ""
    fc.append(f"[{vlast}]format=yuv420p,setsar=1{pad_v}[vout]")

    lufs = cfg["loudness_lufs"]
    total_d = dur + tail
    fo = float(b.get("fade_out", 1.0))
    fade_out = max(0.0, total_d - fo)
    if src_audio and bgm:
        pad_a = f",apad=pad_dur={tail:.2f}" if tail else ""
        fc.append(f"{ain}aresample=48000,aformat=channel_layouts=stereo{pad_a},asplit=2[speech][sc]")
        fc.append(
            f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume={b['volume_db']}dB,"
            f"afade=t=in:d={float(b.get('fade_in', 0.6)):.2f},afade=t=out:st={fade_out:.2f}:d={fo:.2f}[music]"
        )
        if b.get("duck", True):
            fc.append("[music][sc]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=500[ducked]")
            mus = "ducked"
        else:
            fc.append("[sc]anullsink")
            mus = "music"
        fc.append(f"[speech][{mus}]amix=inputs=2:duration=first:normalize=0,loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000[aout]")
    elif src_audio:
        fc.append(f"{ain}aresample=48000,loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000[aout]")
    else:
        fc.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{dur:.3f}[aout]")

    out = out_dir / f"{clip['id']}.mp4"
    cmd += [
        "-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "[aout]",
        "-t", f"{dur + tail:.3f}", "-r", "30",
        "-c:v", "libx264", "-preset", r["preset"], "-crf", str(r["crf"]),
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", f"{clip['id']}.mp4",
    ]
    proc = subprocess.run(cmd, cwd=out_dir, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        raise MediaError(f"{clip['id']} の書き出しに失敗しました:\n" + "\n".join(proc.stderr.splitlines()[-15:]))
    return out
