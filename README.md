# SRT Fixing

[العربية](README.ar.md)

Fixes the timing of Arabic subtitles and removes credit lines, for one video or a whole library. It runs
entirely on your computer and never changes your original files.

Arabic subtitles are often made for another release of the video, so they start late, run at the wrong speed,
or jump after a cut scene. SRT Fixing compares the Arabic track with the English one in the same video, checks
the result against the speech in the audio, and writes a corrected file beside the video:

```
Show S01E03.mkv
Show S01E03.fixed.ar.srt   <- new
```

Jellyfin picks it up by its name. In other players, choose it as an external subtitle if it does not appear by itself.

## Install

You need macOS or Linux (on Windows, use WSL), Python 3.11 or newer, and ffmpeg. Tesseract is optional: it
reads English subtitles that are stored as pictures (PGS).

```bash
brew install ffmpeg tesseract pipx        # macOS
sudo apt install ffmpeg tesseract-ocr pipx   # Debian, Ubuntu
```

```bash
pipx install git+https://github.com/Rayan-sh7/srt-fixing
```

## Use

```bash
srt-fixing ~/Movies                  # check everything that is new or changed
srt-fixing ~/Movies/film.mkv         # one video
srt-fixing ~/Movies --dry-run        # show the report, write nothing
srt-fixing ~/Movies --only "Show"    # only paths that contain this name
srt-fixing ~/Movies --all            # check everything again
srt-fixing review ~/Movies           # decide the doubtful cases
srt-fixing embed ~/Movies            # put the corrected subtitles inside the videos
```

Messages and reports are in Arabic. A report looks like this:

```
📋 تقرير SRT Fixing
13 فيديو في 2 دقيقة

✅ انصلحت: 9
👌 سليمة: 3
⚠️ تحتاج قرارك: 1
⏭ متروكة: 0
❌ خطأ: 0

Show S01E03 ✅
• المشكلة: السرعة غلط (تصحيحها 0.9590) ومتقدمة 12.9 ث
• الفرق عن المرجع: 41.0 ث ← 0.1 ث
• ضمن نصف ثانية: 3% ← 96%
```

It lists fixed, healthy, undecided, skipped and failed videos, with measurements before and after. The full
details, including every removed line, are saved in `.srt-fixing/runs/` inside the folder.

Press Ctrl+C to stop. Finished videos are remembered, and the next run continues with the rest.

## How it works

1. **Find the tracks.** Arabic text tracks inside the video, or loose `.srt` files beside it with the same
   name. English text or PGS as the reference.
2. **Check the reference.** Speech detected in the audio shows whether the English track itself is in place.
3. **Correct the timing.** One equation for speed and offset, then local corrections for jumps and drift.
4. **Remove credits.** A line goes only if it reads like a credit *and* no English line answers to it.
5. **Accept or refuse.** The result must match the reference and the audio, and keep every remaining Arabic
   line exactly as it was. Otherwise nothing is written, and the video waits for `srt-fixing review`.

## Safety

- Checking only adds `.fixed.ar.srt` files and the `.srt-fixing` folder. Originals stay as they are.
- `embed` is the only command that replaces a video, and it asks first. It builds a copy, compares every old
  track with the original by checksum, and replaces the video only if everything matches. The loose
  `.fixed.ar.srt` is then removed, because it is inside. Each video needs free space for a full copy plus 2 GB.

## Limits

- Without an English track, a subtitle is accepted only if it already sits clearly on the speech. It is not repaired.
- Subtitles stored as pictures cannot be corrected when they are the Arabic ones.
- Credit removal knows common Arabic and English wordings, so an unusual one may stay.
- `embed` supports `.mkv`, `.mp4` and `.m4v`.
- Some terminals show Arabic letters in the wrong order. The saved report opens correctly in a text editor.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m unittest discover -s tests -t .
```

`tests/evaluate.py` measures the engine on your own subtitles. Please do not commit real subtitles: they are
protected by copyright.

## License

[MIT](LICENSE)
