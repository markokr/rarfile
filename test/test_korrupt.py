"""test corrupt file parsing.
"""

import glob
import io
import struct
from binascii import crc32
from collections.abc import Callable

import pytest

import rarfile


def try_read(tmpfn: io.BytesIO) -> None:
    if not rarfile.is_rarfile(tmpfn):
        return
    rarfile.RarFile(tmpfn, errors="stop")
    try:
        rf = rarfile.RarFile(tmpfn, errors="strict")
        if rf.needs_password():
            rf.setpassword("password")
    except rarfile.Error:
        return
    for fn in rf.namelist():
        try:
            rf.read(fn)
        except rarfile.Error:
            pass


def process_rar(rarfn: str, quick: bool = False) -> None:
    with open(rarfn, "rb") as f:
        data = f.read()
    for n in range(len(data)):
        bad = io.BytesIO(data[:n])
        if not rarfile.is_rarfile(bad):
            return
        try_read(bad)

    crap = b"\x00\xff\x01\x80\x7f"
    if quick:
        crap = b"\xff"
    for n in range(1, len(data)):
        for i in range(len(crap)):
            c = crap[i:i + 1]
            bad_data = data[:n - 1] + c + data[n:]
            try_read(io.BytesIO(bad_data))


def test_corrupt_quick_rar3() -> None:
    process_rar("test/files/rar3-comment-plain.rar", True)


def test_corrupt_quick_rar5() -> None:
    process_rar("test/files/rar5-times.rar", True)


def test_corrupt_all() -> None:
    test_rar_list = glob.glob("test/files/*.rar")
    test_rar_list = []
    for rar in test_rar_list:
        process_rar(rar)


if __name__ == "__main__":
    test_corrupt_quick_rar5()


def vint(val: int) -> bytes:
    out = bytearray()
    while val > 127:
        out.append(val & 127 | 128)
        val >>= 7
    out.append(val)
    return bytes(out)


def rar5_block(body: bytes) -> bytes:
    data = vint(len(body)) + body
    return struct.pack("<I", crc32(data)) + data


def rar5_file(name: bytes, add_size: int) -> bytes:
    # type=file, flags=data_area, add_size, file_flags=0, file_size=0,
    # mode=0x20, compression=0, host_os=0, name
    return rar5_block(b"\x02\x02" + vint(add_size) + b"\x00\x00\x20\x00\x00"
                      + vint(len(name)) + name)


def rar3_block(block_type: int, flags: int, body: bytes) -> bytes:
    data = struct.pack("<BHH", block_type, flags, len(body) + 7) + body
    return struct.pack("<H", crc32(data) & 0xFFFF) + data


def make_rar5(add_size: int) -> bytes:
    return (b"Rar!\x1a\x07\x01\x00" + rar5_block(b"\x01\x00\x00")
            + rar5_file(b"ok.txt", 0) + rar5_file(b"bad.txt", add_size))


def make_rar3(add_size: int) -> bytes:
    def fblock(name: bytes, size: int) -> bytes:
        # RAR_LONG_BLOCK | RAR_FILE_LARGE
        return rar3_block(0x74, 0x8100, struct.pack(
            "<LLBLLBBHLLL", size & 0xFFFFFFFF, 0, 0, 0, 0x21, 20, 0x30,
            len(name), 0x20, size >> 32, 0) + name)
    return (b"Rar!\x1a\x07\x00" + rar3_block(0x73, 0, b"\0" * 6)
            + fblock(b"ok.txt", 0) + fblock(b"bad.txt", add_size))


@pytest.mark.parametrize("make", [make_rar3, make_rar5])
@pytest.mark.parametrize("size", [2**63 - 1, 2**63, 2**64 - 1])
def test_block_size_too_large(make: Callable[[int], bytes], size: int) -> None:
    data = make(size)
    with pytest.raises(rarfile.BadRarFile):
        rarfile.RarFile(io.BytesIO(data), errors="strict")
    # entries before the broken header are kept
    with rarfile.RarFile(io.BytesIO(data), errors="stop") as rf:
        assert rf.namelist() == ["ok.txt"]
        assert rf.strerror() is not None


@pytest.mark.parametrize("make", [make_rar3, make_rar5])
def test_block_size_past_eof(make: Callable[[int], bytes]) -> None:
    # truncated archive, not a broken header
    with rarfile.RarFile(io.BytesIO(make(1000)), errors="stop") as rf:
        assert rf.namelist() == ["ok.txt", "bad.txt"]
