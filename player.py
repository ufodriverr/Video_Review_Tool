"""Showing single pictures and playing with sound. The sound is the clock: a picture is shown when its moment is heard.

Threads: the window's thread owns Player. One worker thread decodes pictures, and while playing one more
decodes sound. They wait for each other with conditions and queues; nothing guesses what another one did.
"""
import queue
import threading
import time
from collections import deque

import av
import numpy as np
import sounddevice
from PySide6.QtCore import QObject, Qt, QTimer, Signal

from video import VideoError, VideoReader

RATE = 48000
PICTURES_AHEAD = 12
TICK_MS = 4


def sound_device():
    """The first output of the oldest Windows sound system is the "Sound Mapper": it always goes to the output that
    is set in Windows at that moment, also when the user switches from speakers to headphones."""
    for number, device in enumerate(sounddevice.query_devices()):
        if device["hostapi"] == 0 and device["max_output_channels"]:
            return number
    raise sounddevice.PortAudioError("no sound output")


class SilentClock:
    """For films without sound, or a PC without a sound device."""

    def __init__(self, start):
        self._start = start
        self._began = None

    def begin(self):
        self._began = time.perf_counter()

    def now(self):
        return self._start + time.perf_counter() - self._began

    def close(self):
        pass


class SoundClock:
    """Plays the sound from one moment on; now() is the moment of the film that is heard."""

    def __init__(self, path, zero, start):
        self._path, self._zero, self._start = path, zero, start
        self._blocks = queue.Queue(maxsize=64)
        self._block = np.zeros((0, 2), np.float32)
        self._sound_over = False  # the track ended: silence follows, the clock goes on
        self._closed = threading.Event()
        self._sent = 0  # samples of the film given to the sound device
        self._mark = None  # (samples sent before a buffer, device time when that buffer is heard)
        self._stream = sounddevice.OutputStream(device=sound_device(), samplerate=RATE, channels=2,
                                                dtype="float32", latency="low", callback=self._fill)
        self._first_block = threading.Event()
        threading.Thread(target=self._decode, daemon=True).start()

    def begin(self):
        self._first_block.wait()
        self._stream.start()

    def now(self):
        mark = self._mark
        if mark is None:
            return self._start
        sent, heard_at = mark
        samples = sent + (self._stream.time - heard_at) * RATE
        return self._start + max(0.0, min(samples, self._sent)) / RATE

    def close(self):
        self._closed.set()
        self._stream.close()
        while not self._blocks.empty():  # lets a waiting decoder thread go on and see that it is closed
            self._blocks.get_nowait()

    def _fill(self, out, count, times, status):
        """Called by the sound device when it needs the next samples."""
        filled = 0
        while filled < count and not self._sound_over:
            if not len(self._block):
                try:
                    block = self._blocks.get_nowait()
                except queue.Empty:
                    break  # decoder too slow: silence now, and the clock waits with the sound
                if block is None:
                    self._sound_over = True
                    break
                self._block = block
            part = self._block[:count - filled]
            out[filled:filled + len(part)] = part
            self._block = self._block[len(part):]
            filled += len(part)
        out[filled:] = 0
        self._mark = (self._sent, times.outputBufferDacTime)
        self._sent += count if self._sound_over else filled

    def _decode(self):
        try:
            with av.open(self._path) as container:
                self._decode_from_start(container)
        except av.FFmpegError:
            pass  # damaged sound: the rest of the film plays silent
        self._put(None)

    def _decode_from_start(self, container):
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="flt", layout="stereo", rate=RATE)
        container.seek(int((self._start + self._zero - 0.1) / stream.time_base), stream=stream, backward=True)
        written = 0
        for frame in container.decode(stream):
            for piece in resampler.resample(frame):
                samples = piece.to_ndarray().reshape(-1, 2)
                if piece.pts is not None:
                    moment = float(piece.pts * piece.time_base) - self._zero - self._start
                    gap = round(moment * RATE) - written
                    while gap > RATE // 100:  # the track has a hole or starts later: fill with silence
                        hole = np.zeros((min(gap, RATE), 2), np.float32)
                        if not self._put(hole):
                            return
                        written += len(hole)
                        gap -= len(hole)
                    if gap < 0 and (written == 0 or gap < -RATE // 100):
                        samples = samples[-gap:]
                if len(samples):
                    written += len(samples)
                    if not self._put(samples):
                        return

    def _put(self, block):
        self._blocks.put(block)
        self._first_block.set()
        return not self._closed.is_set()


class Run:
    """One stretch of playing, from pressing play to pausing."""

    def __init__(self, start):
        self.start = start
        self.clock = None  # set by the worker before it says "ready"
        self.due = deque()  # (number, image), decoded and waiting for their moment
        self.changed = threading.Condition()
        self.stopped = False


class Player(QObject):
    picture = Signal(int, object)  # frame number and its QImage, always a true pair
    _loaded = Signal(int, object)  # the same, still in the worker thread
    playing_changed = Signal(bool)
    failed = Signal(str)
    _run_ready = Signal(object)

    def __init__(self, path):
        super().__init__()
        self.reader = VideoReader(path)
        self.times = self.reader.times()
        self.last = self.reader.last
        self.target = 0  # the frame asked for: where the playhead stands
        self.shown = None  # the frame whose picture is on the screen
        self.playing = False
        self._run = None
        self._order = None  # newest order for the worker; an older one that was not started is dropped
        self._order_given = threading.Condition()
        self._tick = QTimer(self, interval=TICK_MS, timerType=Qt.TimerType.PreciseTimer)
        # Watching the clock while playing: the sound device sends no event at "this moment is heard now".
        self._tick.timeout.connect(self._show_what_is_due)
        self.picture.connect(self._note_shown, Qt.ConnectionType.DirectConnection)
        self._loaded.connect(self.picture)
        self._run_ready.connect(self._begin)
        self.failed.connect(self.pause)
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()

    # ---- called by the window

    def go(self, number):
        """Pause and show this frame."""
        if self.playing:
            self._end_run()
        self.target = max(0, min(self.last, number))
        self._give_order(("show", self.target))

    def play(self):
        if self.playing:
            return
        if self.target == self.last:
            self.target = 0
        self.playing = True
        self._run = Run(self.target)
        self._give_order(("play", self._run))
        self.playing_changed.emit(True)

    def pause(self):
        if not self.playing:
            return
        began = self._tick.isActive()
        self._end_run()
        if began:
            self.target = self.shown
        else:
            self._give_order(("show", self.target))

    def close(self):
        if self.playing:
            self._end_run()
        self._give_order(("close", None))
        self._worker.join()
        self.blockSignals(True)  # a last picture may still be on its way to this thread
        self.reader.close()

    # ---- playing, window's thread

    def _begin(self, run):
        if run is self._run:
            try:
                run.clock.begin()
            except sounddevice.PortAudioError:  # the sound device went away
                run.clock = SilentClock(self.times[run.start])
                run.clock.begin()
            self._tick.start()
            self._show_what_is_due()

    def _show_what_is_due(self):
        run = self._run
        now = run.clock.now()
        newest = None
        with run.changed:
            while run.due and self.times[run.due[0][0]] <= now:
                newest = run.due.popleft()
            run.changed.notify()
        if newest:
            self.target = newest[0]
            self.picture.emit(*newest)
        elif self.shown == self.last and now >= self.reader.duration:
            self.pause()

    def _end_run(self):
        run, self._run = self._run, None
        self._tick.stop()
        self.playing = False
        with run.changed:
            run.stopped = True
            run.changed.notify()
        self.playing_changed.emit(False)

    def _note_shown(self, number, _image):
        self.shown = number

    # ---- worker thread

    def _give_order(self, order):
        with self._order_given:
            self._order = order
            self._order_given.notify()

    def _work(self):
        while True:
            with self._order_given:
                self._order_given.wait_for(lambda: self._order)
                (what, detail), self._order = self._order, None
            if what == "close":
                return
            if what == "show":
                try:
                    self._loaded.emit(*self.reader.image(detail))
                except (VideoError, av.FFmpegError) as error:
                    self.failed.emit(str(error))
            else:
                self._decode_run(detail)

    def _make_clock(self, number):
        if self.reader.has_audio:
            try:
                return SoundClock(self.reader.path, self.reader.audio_zero, self.times[number])
            except sounddevice.PortAudioError:
                pass  # no usable sound device: play the pictures anyway
        return SilentClock(self.times[number])

    def _decode_run(self, run):
        run.clock = self._make_clock(run.start)
        try:
            self._decode_pictures(run)
        except (VideoError, av.FFmpegError) as error:
            self.failed.emit(str(error))
        with run.changed:
            run.changed.wait_for(lambda: run.stopped)
        run.clock.close()

    def _decode_pictures(self, run):
        number, ready = run.start, False
        while number <= self.last:
            found, image = self.reader.image(number)
            with run.changed:
                run.changed.wait_for(lambda: run.stopped or len(run.due) < PICTURES_AHEAD)
                if run.stopped:
                    return
                run.due.append((found, image))
                full = len(run.due) == PICTURES_AHEAD
            number = found + 1
            if not ready and (full or number > self.last):
                ready = True
                self._run_ready.emit(run)
