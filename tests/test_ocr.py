import struct
import unittest
from pathlib import Path
from unittest.mock import patch

from srt_fixing import ocr
from srt_fixing.models import Block


def segment(kind: int, seconds: float, body: bytes) -> bytes:
    return b"PG" + struct.pack(">IIBH", round(seconds * 90000), 0, kind, len(body)) + body


def picture(seconds: float) -> bytes:
    """A 4x2 picture: row 1 is four pixels of colour 1, row 2 is colour 2, blank, blank, colour 1."""
    palette = segment(0x14, seconds, bytes([0, 0, 1, 200, 128, 128, 255, 2, 100, 128, 128, 255]))
    rows = bytes([0, 0x84, 1, 0, 0]) + bytes([2, 0, 0x02, 1, 0, 0])
    header = struct.pack(">HBB", 0, 0, 0xC0) + (len(rows) + 4).to_bytes(3, "big") + struct.pack(">HH", 4, 2)
    return palette + segment(0x15, seconds, header + rows) + segment(0x80, seconds, b"")


class Pictures(unittest.TestCase):
    def test_decode(self):
        data = picture(1.5) + segment(0x80, 3.0, b"") + picture(4.0)
        frames = ocr.decode_pgs(data)
        self.assertEqual([f[0] for f in frames], [1.5, 4.0])
        self.assertEqual(frames[0][1:], (4, 2, bytes([200] * 4 + [100, 0, 0, 200])))

    def test_broken_data_does_not_crash(self):
        self.assertEqual(ocr.decode_pgs(picture(1.0)[:-20] + b"garbage"), [])

    def test_without_tesseract_times_survive(self):
        times = [Block(1, 2, ""), Block(3, 4, "")]
        with patch.object(ocr, "read_pgs_times", return_value=times), patch.object(ocr, "find_tesseract", return_value=None):
            self.assertEqual(ocr.read_pgs(Path("x.mkv")), times)


if __name__ == "__main__":
    unittest.main()
