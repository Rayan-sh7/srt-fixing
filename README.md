# SRT Fixing

<a href="README.ar.md"><img src="docs/read-arabic.svg" alt="اقرأ بالعربية" height="36"></a>

Fixes the timing of Arabic subtitles and removes credit lines, for one video or a whole library. It works
on macOS, Windows and Linux, entirely on your computer, and leaves your original files as they are.

Arabic subtitles are often made for another release of the video, so they start late, run at the wrong speed,
or jump after a cut scene. SRT Fixing compares the Arabic track with the English one in the same video, checks
the result against the speech in the audio, and writes a corrected file beside the video:

```
Show S01E03.mkv
Show S01E03.fixed.ar.srt   <- new
```

Jellyfin picks it up by its name. In other players, choose it as an external subtitle if it does not appear by itself.

## Install

You need macOS, Linux or Windows 10/11, and Python 3.11 or newer. First get pipx:

```bash
brew install pipx && pipx ensurepath              # macOS
sudo apt install pipx ffmpeg && pipx ensurepath   # Debian, Ubuntu
```

On Windows, use PowerShell, and open a new window after each step so it finds the new programs:

```powershell
winget install --exact --id Python.Python.3.13
```

```powershell
py -m pip install --user pipx; py -m pipx ensurepath
```

Then, in a new terminal window on any system:

```bash
pipx install https://github.com/Rayan-sh7/srt-fixing/archive/refs/heads/main.zip
```

To update later, run the same command with `--force` at the end.

The program also needs ffmpeg. On macOS with Homebrew and on Windows, it offers to install it the first time
you run it.

Tesseract is optional. It reads English subtitles that are stored as pictures (PGS). Without it, only their times
are used, which is usually enough; with it, the match is a little more exact and slower. If one of your videos could
use it, the program tells you how to install it.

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

On Windows, write the folder as usual: `srt-fixing "D:\My Films"`.

The terminal shows a short summary:

```
$ srt-fixing ~/Movies
13 videos in 2 min
  Fixed 9 | Healthy 3 | Needs your decision 1 | Skipped 0 | Errors 0

Fixed
  Show S01E03
      wrong speed (x0.9590), 12.9s early
      41.0s -> <0.1s off, 96% within 0.5s
      2 credit lines removed
  ...

Full report (Arabic): file:///home/me/Movies/.srt-fixing/runs/20261231-155519.html
```

The full report is an Arabic web page. It shows each video before and after, and where in the video lines were
removed, doubtful or missing. It is one file that needs no internet connection. Add `--open` to open it
right away.

![The report, with made-up names](docs/report.jpg)

Press Ctrl+C to stop. Finished videos are remembered, and the next run continues with the rest.

### The `.srt-fixing` folder

After checking a folder you will find `.srt-fixing` inside it. macOS and Linux hide it, Windows shows it. It holds
`state.json`, which remembers what was checked, and the reports in `runs`. You may delete it: your videos and
subtitles are not affected, but everything will be checked again and the old reports are gone.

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
  A dry run, or checking a single video, puts its report in the system's temporary folder.
- `embed` is the only command that replaces a video, and it asks first. It builds a copy, compares every old
  track with the original by checksum, and replaces the video only if everything matches. The loose
  `.fixed.ar.srt` is then removed, because it is inside. Each video needs free space for a full copy plus 2 GB.

## Limits

- Without an English track, a subtitle is accepted only if it already sits clearly on the speech. It is not repaired.
- Subtitles stored as pictures cannot be corrected when they are the Arabic ones.
- Credit removal knows common Arabic and English wordings, so an unusual one may stay.
- `embed` supports `.mkv`, `.mp4` and `.m4v`. On Windows, close the video in your player first.
- The report is in Arabic only, and the terminal in English only.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m unittest discover -s tests -t .
```

`tests/evaluate.py` measures the engine on your own subtitles. Please do not commit real subtitles: they are
protected by copyright.

## License

[MIT](LICENSE)
