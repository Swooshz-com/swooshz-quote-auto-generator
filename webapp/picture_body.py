"""Proves that a small picture file holds its picture and nothing else, before it goes to the AI as it is.

A crafted file can carry text where no program shows it: after the last block of a JPEG, in a table nothing uses,
after the packed rows of a PNG or behind the data of a WebP. Each function here says yes only when every part of the
file is needed to draw the picture. A no is never an error: the AI then gets a redrawn copy instead.

Standard library only, and no file is opened. The server calls these for files of at most 1 MiB and 1600 px whose
header it has already read (webapp/server.py, SourcePicture).
"""
from __future__ import annotations

from array import array
from collections.abc import Callable
from dataclasses import dataclass, field
import re
import sys
import zlib


JPEG_MARKER = re.compile(rb"\xff[\x01-\xcf\xd8-\xfe]")  # restart markers (D0 to D7) belong to the picture data
JPEG_RESTART = re.compile(rb"\xff([\xd0-\xd7])")
MAX_JPEG_SCANS = 20  # programs write up to 18; a file with more is redrawn instead of being followed bit by bit
NOT_A_CODE = 1 << 40  # bits: past the end of any file


@dataclass
class _Table:
    """One Huffman table: for every 16 bits that can come next, the bits to move on << 8 | the symbol read."""

    codes: bytes
    symbols: bytes
    used: bool = False
    _steps: list[int] | None = None

    def steps(self) -> list[int]:
        self.used = True
        if self._steps is None:
            steps: list[int] = []
            symbols = iter(self.symbols)
            for length, count in enumerate(self.codes, 1):
                for _ in range(count):
                    symbol = next(symbols)
                    steps += [(length + (symbol & 15)) << 8 | symbol] * (1 << (16 - length))
            if len(steps) > 65536:
                raise ValueError("More codes than fit")
            self._steps = steps + [NOT_A_CODE << 8] * (65536 - len(steps))
        return self._steps


@dataclass
class _Channel:
    across: int  # blocks in its own scan
    down: int
    blocks_per_unit: int
    quantiser: int
    started: bool = False
    bits_left: list[int] = field(default_factory=lambda: [-1] * 64)  # per coefficient, as the last scan left it
    nonzero: list[int] = field(default_factory=list)  # per block, the coefficients already drawn, as bits


class _JpegBody:
    """Follows a JPEG from its first marker to its last bit, as the decoder does, without drawing it."""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        self.channels: dict[int, _Channel] = {}
        self.units = 0
        self.progressive = False
        self.huffman: dict[int, _Table] = {}
        self.quantisers: dict[int, bool] = {}  # whether a channel uses it yet
        self.restart_every = 0
        self.restart_used = True
        self.scans = 0

    def holds_only_the_picture(self) -> bool:
        raw, position = self.raw, 2
        while True:
            marker = JPEG_MARKER.search(raw, position)
            if marker is None or raw[position:marker.start()].strip(b"\xff"):
                return False
            position, code = marker.end(), raw[marker.end() - 1]
            if code == 0xD9:
                return (position == len(raw) and self.scans > 0 and self.restart_used
                        and all(table.used for table in self.huffman.values()) and all(self.quantisers.values()))
            length = int.from_bytes(raw[position:position + 2], "big")
            segment = raw[position + 2:position + length]
            if length < 2 or len(segment) != length - 2:
                return False
            position += length
            if code == 0xDA:
                end = JPEG_MARKER.search(raw, position)
                if end is None or not self._scan_is_exact(segment, raw[position:end.start()].rstrip(b"\xff")):
                    return False
                position = end.start()
            elif not self._take(code, segment):
                return False

    def _take(self, code: int, segment: bytes) -> bool:
        """One segment between scans; False for any the decoder would skip or that replaces one not used yet."""
        if code == 0xC4:
            return self._take_huffman_tables(segment)
        if code == 0xDB:
            return self._take_quantisers(segment)
        if code == 0xDD:
            self.restart_every, replaces_used = int.from_bytes(segment, "big"), self.restart_used
            self.restart_used = False
            return replaces_used and len(segment) == 2
        if code in (0xC0, 0xC1, 0xC2):
            return self._take_frame(code, segment)
        # The size and colour notes: JpegLayout has checked each is there once, at its fixed length.
        return code in (0xE0, 0xEE) and not self.scans

    def _take_huffman_tables(self, segment: bytes) -> bool:
        while segment:
            name, codes = segment[0], segment[1:17]
            symbols, segment = segment[17:17 + sum(codes)], segment[17 + sum(codes):]
            earlier = self.huffman.get(name)
            if earlier and not earlier.used or len(symbols) != sum(codes) or len(set(symbols)) != len(symbols):
                return False
            self.huffman[name] = _Table(codes, symbols)
        return True

    def _take_quantisers(self, segment: bytes) -> bool:
        while segment:
            name, size = segment[0] & 15, 128 if segment[0] >> 4 else 64
            if len(segment) <= size or self.quantisers.get(name) is False:
                return False
            self.quantisers[name], segment = False, segment[1 + size:]
        return True

    def _take_frame(self, code: int, segment: bytes) -> bool:
        height, width = int.from_bytes(segment[1:3], "big"), int.from_bytes(segment[3:5], "big")
        parts = [segment[at:at + 3] for at in range(6, len(segment), 3)]
        if self.channels or segment[0] != 8 or len(parts) != segment[5] or not height or not width:
            return False
        widest, tallest = max(part[1] >> 4 for part in parts), max(part[1] & 15 for part in parts)
        self.units = -(-width // (8 * widest)) * -(-height // (8 * tallest))
        for name, shape, quantiser in parts:
            h, v = shape >> 4, shape & 15
            self.channels[name] = _Channel(-(-(-(-width * h // widest)) // 8), -(-(-(-height * v // tallest)) // 8), h * v, quantiser)
        self.progressive = code == 0xC2
        return len(self.channels) == len(parts)

    def _scan_is_exact(self, segment: bytes, data: bytes) -> bool:
        """True when the scan's data ends in the same byte as its last block, at each restart marker too."""
        self.scans += 1
        self.restart_used = True
        count = segment[0]
        names, (first, last, shifts) = segment[1:1 + 2 * count], segment[1 + 2 * count:]
        channels = [self.channels[name] for name in names[::2]]
        earlier, left = shifts >> 4, shifts & 15
        if self.scans > MAX_JPEG_SCANS or not channels or len(set(names[::2])) != count:
            return False
        if self.progressive:
            # The first coefficient of any channels together, or a run of the others for one channel.
            whole = first == last == 0 or 0 < first <= last <= 63 and count == 1
        else:
            whole = (first, last, shifts) == (0, 63, 0)
        if not whole:
            return False
        for channel in channels:
            # Each scan adds to what is there: a first one, or one bit more. One that draws a part again hides the first.
            before = set(channel.bits_left[first:last + 1])
            if (before != {earlier} or left != earlier - 1) if earlier else before != {-1}:
                return False
            channel.bits_left[first:last + 1] = [left] * (last + 1 - first)
            if not channel.started:
                channel.started = True
                self.quantisers[channel.quantiser] = True
        total = channels[0].across * channels[0].down if count == 1 else self.units
        every = self.restart_every or total
        parts = JPEG_RESTART.split(data)
        if any(marker[0] & 7 != number & 7 for number, marker in enumerate(parts[1::2])):
            return False
        read = self._reader(channels, names[1::2], first, last, earlier)
        for number, part in enumerate(parts[::2]):
            plain = part.rstrip(b"\xff").replace(b"\xff\0", b"\xff")
            start = number * every
            end = read(_words(plain + bytes(8)), start, min(every, total - start))
            if not 0 <= 8 * len(plain) - end < 8:
                return False
        return True

    def _reader(self, channels: list[_Channel], tables: bytes, first: int, last: int,
                earlier: int) -> Callable[[array[int], int, int], int]:
        """The way to read this scan: (words, first block, how many) to the number of bits they take."""
        per_unit = [1] if len(channels) == 1 else [channel.blocks_per_unit for channel in channels]
        if first == 0:
            if earlier:
                return lambda words, start, count: count * sum(per_unit)
            steps = [(self.huffman[name >> 4].steps(), None if self.progressive else self.huffman[16 | name & 15].steps())
                     for name, blocks in zip(tables, per_unit, strict=True) for _ in range(blocks)]
            return lambda words, start, count: _whole_blocks(words, steps, count)
        channel, steps = channels[0], self.huffman[16 | tables[0] & 15].steps()
        channel.nonzero = channel.nonzero or [0] * (channel.across * channel.down)
        read = _later_bits if earlier else _first_bits
        return lambda words, start, count: read(words, steps, channel.nonzero, first, last, start, count)


def _whole_blocks(words: array[int], steps: list[tuple[list[int], list[int] | None]], count: int) -> int:
    position = 0
    for _ in range(count):
        for start, rest in steps:
            position += start[words[position >> 3] >> 16 - (position & 7) & 65535] >> 8
            at = 1 if rest else 64
            while at < 64:
                step = rest[words[position >> 3] >> 16 - (position & 7) & 65535]
                position += step >> 8
                symbol = step & 255
                if symbol & 15:
                    at += (symbol >> 4) + 1
                elif symbol == 0xF0:
                    at += 16
                else:
                    break
    return position


def _first_bits(words: array[int], steps: list[int], nonzero: list[int], first: int, last: int, start: int, count: int) -> int:
    position, block, end = 0, start, start + count
    while block < end:
        at, drawn = first, 0
        while at <= last:
            step = steps[words[position >> 3] >> 16 - (position & 7) & 65535]
            position += step >> 8
            symbol = step & 255
            run = symbol >> 4
            if symbol & 15:
                at += run
                drawn |= 1 << at
                at += 1
            elif run == 15:
                at += 16
            else:  # this block and a number of further ones end here
                skipped = (1 << run) - 1 + _bits(words, position, run)
                position += run
                nonzero[block] |= drawn
                block += skipped
                drawn = 0
                break
        if drawn:
            nonzero[block] |= drawn
        block += 1
    return position if block == end else NOT_A_CODE


def _later_bits(words: array[int], steps: list[int], nonzero: list[int], first: int, last: int, start: int, count: int) -> int:
    position, ended = 0, 0
    for block in range(start, start + count):
        at, drawn = first, nonzero[block]
        while not ended and at <= last:
            step = steps[words[position >> 3] >> 16 - (position & 7) & 65535]
            position += step >> 8
            symbol = step & 255
            run = symbol >> 4
            if not symbol & 15 and run < 15:
                ended = (1 << run) + _bits(words, position, run)
                position += run
                break
            # Past `run` places still empty; each place drawn before takes one bit more.
            while at <= last:
                if drawn >> at & 1:
                    position += 1
                elif run:
                    run -= 1
                else:
                    break
                at += 1
            if symbol & 15:
                nonzero[block] |= 1 << at
            at += 1
        if ended:
            position += (drawn >> at & (1 << max(0, last + 1 - at)) - 1).bit_count()
            ended -= 1
    return position if not ended else NOT_A_CODE


def _bits(words: array[int], position: int, count: int) -> int:
    return words[position >> 3] >> 32 - (position & 7) - count & (1 << count) - 1


def _words(data: bytes) -> array[int]:
    """The 32 bits from each byte on, so any next 16 bits are one lookup; a position past the data is an IndexError."""
    words = array("I", bytes(4 * len(data)))
    for offset in range(4):
        part = array("I", (data + bytes(7))[offset:][:(len(data) - offset + 3) // 4 * 4])
        if sys.byteorder == "little":
            part.byteswap()
        words[offset::4] = part
    return words


def jpeg_holds_only_the_picture(raw: bytes) -> bool:
    try:
        return _JpegBody(raw).holds_only_the_picture()
    except (IndexError, KeyError, ValueError, StopIteration, ZeroDivisionError):
        return False  # a structure the reader does not know


PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_PASSES = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def png_with_only_the_picture(raw: bytes, used_colours: Callable[[], set[int]]) -> bytes:
    """The PNG as it is, its palette's unused colours blanked, or b"" when a part of it is not the picture's.

    used_colours() gives the palette numbers the picture uses; asked only for a picture with a palette.
    """
    chunks, position = [], 8
    while position < len(raw):
        length = int.from_bytes(raw[position:position + 4], "big")
        chunks.append((raw[position + 4:position + 8], raw[position + 8:position + 8 + length]))
        position += length + 12
    parts = dict(chunks)
    header = parts[b"IHDR"]
    width, height = int.from_bytes(header[:4], "big"), int.from_bytes(header[4:8], "big")
    depth, colour, interlaced = header[8], header[9], header[12]
    palette, clear = parts.get(b"PLTE"), parts.get(b"tRNS", b"")
    if (palette is not None) != (colour == 3) or clear and len(clear) != {0: 2, 2: 6, 3: min(len(clear), len(palette or b"") // 3)}.get(colour, 0):
        return b""
    row_bits = depth * PNG_CHANNELS[colour]
    passes = PNG_PASSES if interlaced else ((0, 0, 1, 1),)
    sizes = [(-((x - width) // across), -((y - height) // down)) for x, y, across, down in passes]
    expected = sum(rows * (1 + (columns * row_bits + 7) // 8) for columns, rows in sizes if columns > 0 and rows > 0)
    packed = b"".join(payload for kind, payload in chunks if kind == b"IDAT")
    unpacker = zlib.decompressobj()
    try:
        rows = len(unpacker.decompress(packed, expected + 1))
    except zlib.error:
        return b""  # damaged past the last pixel the decoder needed
    if rows != expected or not unpacker.eof or unpacker.unused_data:
        return b""
    if palette is None:
        return raw
    used = used_colours()
    blanked = b"".join(palette[3 * n:3 * n + 3] if n in used else bytes(3) for n in range(len(palette) // 3))
    for kind, before, after in ((b"PLTE", palette, blanked),
                                (b"tRNS", clear, bytes(value if n in used else 255 for n, value in enumerate(clear)))):
        raw = raw.replace(_png_chunk(kind, before), _png_chunk(kind, after), 1)
    return raw


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return len(payload).to_bytes(4, "big") + kind + payload + zlib.crc32(kind + payload).to_bytes(4, "big")


WEBP_SPARE_BYTES = 4  # programs end each part with up to 3 bytes the decoder can do without


def webp_holds_only_the_picture(raw: bytes, draws_the_same: Callable[[bytes], bool]) -> bool:
    """True when the decoder needs the end of every part: shortened by a few bytes, the file draws another picture or none.

    Only the decoder knows where WebP's packed data ends, so draws_the_same(file) asks it to draw the shortened file.
    """
    chunks, position = [], 12
    while position < len(raw):
        length = int.from_bytes(raw[position + 4:position + 8], "little")
        chunks.append((raw[position:position + 4], raw[position + 8:position + 8 + length]))
        position += 8 + length + length % 2
    for number, (kind, payload) in enumerate(chunks):
        if kind == b"VP8X":
            continue
        shortened = [payload[:-WEBP_SPARE_BYTES]]
        if kind == b"VP8 ":
            first = int.from_bytes(payload[:3], "little") >> 5
            if _vp8_is_split(payload[10:10 + first]):
                return False
            tag = int.from_bytes(payload[:3], "little") - (WEBP_SPARE_BYTES << 5)
            if first > WEBP_SPARE_BYTES:
                shortened.append(tag.to_bytes(3, "little") + payload[3:10 + first - WEBP_SPARE_BYTES] + payload[10 + first:])
        for shorter in shortened:
            if len(payload) > WEBP_SPARE_BYTES and draws_the_same(_webp(chunks[:number] + [(kind, shorter)] + chunks[number + 1:])):
                return False
    return True


def _webp(chunks: list[tuple[bytes, bytes]]) -> bytes:
    body = b"WEBP" + b"".join(kind + len(payload).to_bytes(4, "little") + payload + bytes(len(payload) % 2) for kind, payload in chunks)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def _vp8_is_split(first_part: bytes) -> bool:
    """Whether the picture data comes in several parts, each with an end of its own. Programs write one."""
    value, width, at = int.from_bytes(first_part[:2], "big"), 255, 16

    def bits(count: int) -> int:
        nonlocal value, width, at
        number = 0
        for _ in range(count):
            split = 1 + (width - 1 >> 1)
            bit = value >= split << 8
            value, width = (value - (split << 8), width - split) if bit else (value, split)
            while width < 128:
                byte = first_part[at >> 3] if at >> 3 < len(first_part) else 0
                value, width, at = value << 1 | byte >> 7 - (at & 7) & 1, width << 1, at + 1
            number = number << 1 | bit
        return number

    bits(2)
    if bits(1):  # segments
        map_changes, values_change = bits(1), bits(1)
        if values_change:
            bits(1)
            for size in (8, 7):
                for _ in range(4):
                    bits(size) if bits(1) else None
        for _ in range(3 if map_changes else 0):
            bits(8) if bits(1) else None
    bits(10)
    if bits(1) and bits(1):  # filter changes
        for _ in range(8):
            bits(7) if bits(1) else None
    return bits(2) > 0
