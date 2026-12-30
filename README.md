# Video Review Tool

A small Windows app for giving feedback on a film: write notes at exact frames, paint over frames, attach images.
The notes are saved next to the video as plain files, made so that an AI assistant like Claude (or a person, or a script)
can read exactly which frame you mean. The video file itself is never changed.

- Notes at one frame or from-to; drag and resize them on the timeline like clips in a video editor
- Frame-exact, also with variable frame rate: the frame numbers are the same as in ffmpeg
- Pen and eraser on any frame, images by drag and drop or `Ctrl+V`
- Everything is saved by itself, on your PC only

## Get it

**[Download the newest version](https://github.com/ufodriverr/Video_Review_Tool/releases/latest)** for 64-bit Windows,
unpack the whole zip and start `VideoReview.exe`. Then drop a video on the window, or press *Open video...*. You can also
drop a video on the .exe itself. The .exe needs the `_internal` folder next to it; to have it on the desktop, make a
shortcut. It is not signed, so Windows may warn the first time: *More info*, then *Run anyway*.

### Or run it from the source code

You need Windows and [Python](https://www.python.org/downloads/) 3.11 or newer. In PowerShell, in the folder of this repo:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python app.py
```

To make your own `VideoReview.exe`, run `.venv\Scripts\python build.py`.

## Use

| Do this | How |
|---|---|
| Play / pause | `Space` |
| One frame back / forward | `Left` / `Right` |
| 10 frames back / forward | `Shift+Left` / `Shift+Right` |
| First / last frame | `Home` / `End` |
| Look further left or right on the timeline, the playhead stays | mouse wheel over it, the bar under it, or drag with the middle button |
| Zoom the timeline, down to single frames | `Ctrl`+wheel over it |
| Note at this frame | `N` |
| From-to note | `I` at the start, `O` at the end (`Esc` drops a marked start) |
| Choose a note | click it. This first click only chooses |
| Move the chosen note | drag its middle; the picture shows its first frame |
| Make the chosen note longer or shorter | drag its left or right edge; the picture shows that frame |
| Put a note back while dragging it | `Esc` |
| Leave the text field, back to the film | `Esc` |
| Pen / eraser on and off | `P` / `E` |
| Undo the last paint, moved or resized note, deleted note or removed picture | `Ctrl+Z` |
| Attach an image to the note | drop it on the window, `Ctrl+V`, or *Attach image...* |
| Delete the chosen note | `Del` |
| Open a video or a notes file | `Ctrl+O` |
| Save now / save as | `Ctrl+S` / `Ctrl+Shift+S` |

- Click a note in the list or on the timeline to jump to it. Its times can be typed (`1:42.5`) or taken from the
  frame on the screen.
- Paint goes to the chosen note if the frame lies inside it (paint of other notes on that frame is hidden then).
  Otherwise it goes to the note already painted there, or to a new note at that frame.
- Dragging the edge of a note at one moment makes it a from-to note. Paint stays on the frame it was painted on, also
  when its note is moved.
- Everything is saved by itself, and *Save* saves at once. The line next to the buttons says how it stands and in which
  file. Opening the same video again brings it all back.
- *Save as...* goes on in another notes file, with copies of the pictures; the file until then stays as it is. Opening
  the video brings back `<video>_notes.json`; for another notes file, open that file.
- *Copy path for AI* copies the path of `notes.md`; paste it into the chat with your AI.

## The notes files (for your AI)

Next to the video: `<video name>_notes.json` and the folder `<video name>_notes_files/`. (`film.mov` next to a `film.mp4`
with notes gets `film.mov_notes.json`.) *Save as* `x.json` makes `x.json` and `x_files/`.

Until 2026-12-30 it was one folder `<video name>_review/` with `review.md` and `review.json`. When such a video is opened,
its notes are copied to the new files; the old folder stays as it was and is not used any more.

`<video name>_notes.json` is the source of truth, for scripts. In the folder:

| File | What |
|---|---|
| `notes.md` | the notes in time order, for reading. Start here |
| `drawings/note03_frame002460_plain.png` | that frame as it is in the film |
| `drawings/note03_frame002460_painted.png` | the same with the user's paint on it |
| `drawings/note03_frame002460_strokes.json` | the paint as lines, only for the app |
| `images/note03_image1.png` | images the user attached |
| `previous.json` | the version before the last save, a safety copy |
| `removed/` | files of deleted notes and pictures. Not part of the notes, ignore it |

How to read them:

1. Read `notes.md`, then look at each painted picture next to its plain one: the difference is what the user marked.
2. **Frames are exact and counted from 0**, in the order they are shown, the same as `n` in ffmpeg:
   `ffmpeg -i film.mp4 -vf "select=eq(n\,2460)" -frames:v 1 out.png`
3. In a from-to note **the end frame still belongs to the note**. To cut the part out, remove `start_frame` up to and
   including `end_frame`.
4. Times are seconds from frame 0 to the start of that frame. If time and frame ever seem to disagree, use the frame.
5. `tag` is `"worked"`, `"problem"` or `null`. `null` means the user did not say.
6. Check `video.frame_count` and `video.size_bytes` against the file before using the frame numbers: the film may have
   been rendered again since.
7. Only read the files while the app may be open; the app writes over changes made from outside.

`film_notes.json` (paths of drawings and images start in `files_folder`):

```json
{
 "format": "video-review", "version": 1, "files_folder": "film_notes_files",
 "video": {"file": "film.mp4", "path": "C:\\...\\film.mp4", "width": 848, "height": 480, "fps": 24.0,
           "variable_frame_rate": false, "frame_count": 4269, "duration": 177.875, "size_bytes": 105639882},
 "saved_at": "2026-12-30 23:39:56", "next_note_id": 4,
 "notes": [
  {"id": 3, "kind": "from-to", "start_frame": 2448, "end_frame": 2496, "start_time": 102.0, "end_time": 104.0,
   "tag": "problem", "text": "...",
   "drawings": [{"frame": 2460, "time": 102.5, "plain": "drawings/...", "painted": "drawings/...",
                 "strokes": "drawings/..."}],
   "images": [{"file": "images/note03_image1.png", "original_name": "reference.png"}]}
 ]
}
```

A note at one moment has `"kind": "moment"` and `null` for `end_frame` and `end_time`. `id` never changes and is never
used twice.

## Changing the app

`video.py` exact frames, `player.py` playing with sound, `timeline.py`, `canvas.py` painting, `review.py` notes and
files, `app.py` the window. After a change, close the app and run `build.py` (see its first lines).

New release: `build.py`, then `release.py v1.1` makes the zip, `smoke_test.py` tests that it starts. Upload it on the
Releases page with the text of `release_notes.md`.

## Licence

The source code is under the [MIT licence](LICENSE). The zip on the Releases page also contains FFmpeg with x264 and x265 and
is therefore under GPL-3.0 as a whole; all parts and their sources are in [THIRD_PARTY.md](THIRD_PARTY.md).
