from io import BytesIO
from pathlib import PurePosixPath
import struct
import unittest

from chartvalidator.inputs import InputError, Member, audio_duration


def ogg_page(flags: int, granule: int, sequence: int, packet: bytes) -> bytes:
    header = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, 42, sequence, 0, 1)
    return header + bytes([len(packet)]) + packet


class AudioDurationTests(unittest.TestCase):
    def test_reads_milliseconds_from_vorbis_pages(self):
        identification = struct.pack("<7sIBIiiiBB", b"\x01vorbis", 0, 2, 48_000, 0, 128_000, 0, 0xB8, 1)
        data = ogg_page(2, 0, 0, identification) + ogg_page(4, 60_000, 1, b"\0")
        member = Member(PurePosixPath("base.ogg"), lambda: BytesIO(data))
        self.assertEqual(audio_duration(member), 1250)

    def test_rejects_an_ogg_container_with_the_wrong_codec(self):
        data = ogg_page(2, 0, 0, b"OpusHead".ljust(30, b"\0"))
        member = Member(PurePosixPath("base.ogg"), lambda: BytesIO(data))
        with self.assertRaises(InputError) as error:
            audio_duration(member)
        self.assertIn("Ogg Vorbis", str(error.exception))
