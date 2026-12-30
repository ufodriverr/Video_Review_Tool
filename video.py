"""Reading a video by exact frame number. No window code here.

A frame number is the position of a picture in the order it is shown, counted from 0. The list of all
picture times is read from the file first, so every decoded picture is matched to its number by its own
time stamp. Nothing is ever computed as "seconds x fps", so variable frame rate is exact too.
"""
from bisect import bisect_right
from collections import OrderedDict

import av
from PySide6.QtGui import QImage, QTransform

CACHE_BYTES = 500_000_000


class VideoError(Exception):
    """The file cannot be reviewed; the text is shown to the user."""


class VideoReader:
    """Gives the picture of any frame number. Use one reader per thread."""

    def __init__(self, path):
        self.path = str(path)
        try:
            self._container = av.open(self.path)
        except (av.FFmpegError, OSError) as error:
            raise VideoError(f"This file cannot be opened as a video.\n\n{error}") from error
        pictures = [s for s in self._container.streams.video if not s.disposition & av.stream.Disposition.attached_pic]
        if not pictures:
            raise VideoError("There is no picture track in this file.")
        self._stream = pictures[0]
        self._stream.thread_type = "AUTO"
        self._cache = OrderedDict()  # frame number -> decoded picture, oldest use first
        self._cache_bytes = 0
        self._decoder = None
        self._decoder_at = None  # number of the last picture the running decoder gave

        self._stamps_are_true = True
        try:
            self._read_index()
            if not self._pts:
                raise VideoError("There are no pictures in this file.")
            self._check_index()
        except av.FFmpegError as error:
            raise VideoError(f"This video is damaged and cannot be read.\n\n{error}") from error

        context = self._stream.codec_context
        self.width, self.height = context.width, context.height
        aspect = self._stream.sample_aspect_ratio
        self.pixel_aspect = float(aspect) if aspect else 1.0
        self.has_audio = bool(self._container.streams.audio)

    # ---- the list of pictures

    def _read_index(self):
        """Picture times from the file's packets, without decoding (fast)."""
        pts, keys = [], []
        self._container.seek(0)
        for packet in self._container.demux(self._stream):
            if packet.size == 0 or packet.is_discard:
                continue
            if packet.pts is None:
                return self._read_index_by_decoding()
            pts.append(packet.pts)
            if packet.is_keyframe:
                keys.append(packet.pts)
        self._set_index(pts, keys)

    def _read_index_by_decoding(self):
        """Slow but always true, for files whose time stamps lie (old avi, damaged files): count the pictures by
        decoding everything once. Such a file is never jumped in either; decoding always starts at picture 0."""
        self._stamps_are_true = False
        self._container.seek(0)
        stamps = [picture.pts for picture in self._decoded()]
        if None in stamps or any(b <= a for a, b in zip(stamps, stamps[1:])):
            length = self._stream.duration or len(stamps) / (self._stream.average_rate * self._stream.time_base)
            step = length / len(stamps)
            stamps = [round(n * step) for n in range(len(stamps))]
        self._set_index(stamps, stamps[:1])

    def _set_index(self, pts, keys):
        self._pts = sorted(pts)
        self._number_of = {}  # time stamp -> number of the first picture with it
        for number, stamp in enumerate(self._pts):
            self._number_of.setdefault(stamp, number)
        self._key_numbers = sorted(self._number_of[p] for p in set(keys)) or [0]
        self._decoder = None

    def _number(self, picture):
        """The number of the picture the decoder just gave, or None if the file does not list it."""
        after_last = self._decoder_at + 1
        if not self._stamps_are_true:
            return after_last
        number = self._number_of.get(picture.pts)
        if number is not None and number < after_last <= self.last and self._pts[after_last] == picture.pts:
            return after_last  # two pictures with the same time stamp
        return number

    def _check_index(self):
        """The first and last pictures are where packets and real pictures can differ (cut or broken files)."""
        if not (self._decodes_as_listed(0) and self._decodes_as_listed(self._key_numbers[-1])):
            self._read_index_by_decoding()
            if not self._pts:
                raise VideoError("No picture in this file can be decoded.")

    def _decodes_as_listed(self, key):
        later_keys = [k for k in self._key_numbers if k > key]
        end = later_keys[0] if later_keys else len(self._pts)
        try:
            self._start_decoder(key)
            for expected in range(key, end):
                picture = next(self._decoder, None)
                if picture is None or picture.pts != self._pts[expected]:
                    return False
            return end < len(self._pts) or next(self._decoder, None) is None
        except av.FFmpegError:
            return False
        finally:
            self._decoder = None

    @property
    def frame_count(self):
        return len(self._pts)

    @property
    def last(self):
        return len(self._pts) - 1

    def time_of(self, number):
        """Seconds from the first picture to this one."""
        return float((self._pts[number] - self._pts[0]) * self._stream.time_base)

    def times(self):
        return [self.time_of(n) for n in range(self.frame_count)]

    @property
    def duration(self):
        """Up to the end of the last picture."""
        if self.frame_count == 1:
            return 0.0
        return self.time_of(self.last) + (self.time_of(self.last) - self.time_of(self.last - 1))

    @property
    def fps(self):
        """Average rate, for information only."""
        return self.last / self.time_of(self.last) if self.last else 0.0

    @property
    def variable_rate(self):
        steps = [b - a for a, b in zip(self._pts, self._pts[1:])]
        # Round time bases (webm, mkv: 1 ms) make steps of 41 and 42 ms out of a constant 24 fps.
        return bool(steps) and max(steps) - min(steps) > max(1, 0.05 * min(steps))

    @property
    def audio_zero(self):
        """The file's own time (seconds) of picture 0; sound is placed relative to it."""
        return float(self._pts[0] * self._stream.time_base)

    # ---- decoding

    def _decoded(self):
        """Pictures from where the file stands. A damaged piece is skipped, as ffmpeg does."""
        for packet in self._container.demux(self._stream):
            try:
                pictures = packet.decode()
            except av.FFmpegError:
                continue
            yield from pictures

    def _start_decoder(self, number):
        """Start decoding at the last key picture at or before this number."""
        at = bisect_right(self._key_numbers, number) - 1
        while at > 0:
            self._container.seek(self._pts[self._key_numbers[at]], stream=self._stream, backward=True)
            self._decoder = self._decoded()
            first = next(self._decoder, None)
            if first is not None and self._number_of.get(first.pts, number + 1) <= number:
                self._decoder = _chain(first, self._decoder)
                self._decoder_at = self._number_of[first.pts] - 1
                return
            at -= 1  # the file jumped too far: try the key picture before it
        self._container.seek(0)
        self._decoder = self._decoded()
        self._decoder_at = -1

    def _decoder_reaches(self, number):
        """True when going on is not slower than jumping: no key picture lies between."""
        if self._decoder is None or self._decoder_at >= number:
            return False
        key = self._key_numbers[max(0, bisect_right(self._key_numbers, number) - 1)]
        return key <= self._decoder_at + 1

    def picture(self, number):
        """(number, decoded picture). In a damaged file a picture can be missing; then the next one is given,
        with its own true number."""
        if number in self._cache:
            self._cache.move_to_end(number)
            return number, self._cache[number]
        if not self._decoder_reaches(number):
            self._start_decoder(number)
        for picture in self._decoder:
            found = self._number(picture)
            if found is None:
                continue
            self._decoder_at = found
            self._remember(found, picture)
            if found >= number:
                return found, picture
        self._decoder = None
        raise VideoError(f"Frame {number} cannot be decoded.")

    def _remember(self, number, picture):
        size = sum(plane.buffer_size for plane in picture.planes)
        if number not in self._cache:
            self._cache_bytes += size
        self._cache[number] = picture
        self._cache.move_to_end(number)
        while self._cache_bytes > CACHE_BYTES and len(self._cache) > 2:
            _, old = self._cache.popitem(last=False)
            self._cache_bytes -= sum(plane.buffer_size for plane in old.planes)

    def image(self, number):
        """(number, QImage) in the size of the file."""
        number, picture = self.picture(number)
        return number, to_image(picture)

    def close(self):
        self._decoder = None
        self._cache.clear()
        self._container.close()


def _chain(first, rest):
    yield first
    yield from rest


def to_image(picture):
    rgb = picture.reformat(format="bgra")
    plane = rgb.planes[0]
    data = bytes(plane)  # must live until the copy is made
    image = QImage(data, rgb.width, rgb.height, plane.line_size, QImage.Format.Format_RGB32).copy()
    if picture.rotation:  # phone videos are stored lying on their side
        image = image.transformed(QTransform().rotate(-picture.rotation))
    return image
