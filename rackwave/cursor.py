from threading import Lock

from .geometry import CHUNK, check_size
from .piece import Piece


class ReadPoint:
    """Cursor over a fixed-open entry list, re-checking withdrawal fences live."""

    def __init__(self, read_bytes, entries, release, visible=None):
        self._read_bytes = read_bytes
        self._release = release
        self._visible = visible
        self._entries = tuple(entries)
        self._index = 0
        self._offset = 0
        self._lock = Lock()
        self._closed = False

    def _skip_hidden(self):
        while self._index < len(self._entries):
            entry = self._entries[self._index]
            if self._visible is None or self._visible(entry):
                return
            self._index += 1
            self._offset = 0

    def read(self, limit=CHUNK):
        check_size(limit)
        if limit > CHUNK:
            raise ValueError('read limit exceeds 64 KiB')
        with self._lock:
            if self._closed:
                raise RuntimeError('read point closed')
            self._skip_hidden()
            if self._index >= len(self._entries):
                return None
            entry = self._entries[self._index]
            count = min(limit, entry.size - self._offset)
            data = self._read_bytes(entry, self._offset, count)
            start = self._offset
            self._offset += count
            last = self._offset == entry.size
            if last:
                self._index += 1
                self._offset = 0
            return Piece(entry.key, start, data, entry.peak, last)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._release()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
