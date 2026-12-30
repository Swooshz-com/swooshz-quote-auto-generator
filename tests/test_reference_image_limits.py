"""Offline reference image limits (#384): 48 MiB uploads, header pixel guards and the bounded AI copy."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import random
import socket
import struct
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from unittest import mock
import zlib

from PIL import Image, ImageChops, ImageCms, ImageFile, ImageOps, ImageStat, PngImagePlugin, features

from tests import test_openai_draft_request_contract as draft_contract
from tests.test_pdf_reference_limits import padded_pdf
from webapp import error_codes, server
from webapp.api_catalogue import API_LIMITS


ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024


def jpeg_bytes(image, **options):
    stream = io.BytesIO()
    image.save(stream, format="JPEG", **options)
    return stream.getvalue()


def png_bytes(image, **options):
    stream = io.BytesIO()
    image.save(stream, format="PNG", **options)
    return stream.getvalue()


def webp_bytes(image, **options):
    stream = io.BytesIO()
    image.save(stream, format="WEBP", **options)
    return stream.getvalue()


def jpeg_segment(code, payload):
    return bytes((0xFF, code)) + struct.pack(">H", len(payload) + 2) + payload


def png_chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def swapped_profile(extra=b""):
    """A real RGB colour profile that shows red as blue and blue as red, so a lost profile is easy to see."""
    raw = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    raw = raw.replace(b"rXYZ", b"?XYZ", 1).replace(b"bXYZ", b"rXYZ", 1).replace(b"?XYZ", b"bXYZ", 1)
    return struct.pack(">I", len(raw) + len(extra)) + raw[4:] + extra


def one_colour_profile(lab, space=b"CMYK", kind=b"prtr"):
    """A colour profile that shows everything as one colour, given as 8-bit L, a and b."""
    identity, channels = bytes(range(256)), len(space.strip())
    lut = (b"mft1" + bytes(4) + bytes((channels, 3, 2, 0)) + struct.pack(">9i", 65536, 0, 0, 0, 65536, 0, 0, 0, 65536)
           + identity * channels + bytes(lab) * 2 ** channels + identity * 3)
    white = b"XYZ " + bytes(4) + struct.pack(">3i", 63190, 65536, 54061)
    tags = struct.pack(">I", 2) + b"A2B0" + struct.pack(">II", 156, len(lut)) + b"wtpt" + struct.pack(">II", 156 + len(lut), len(white))
    size = 156 + len(lut) + len(white)
    header = (struct.pack(">I", size) + bytes(4) + struct.pack(">I", 0x02400000) + kind + space + b"Lab " + bytes(12) + b"acsp"
              + bytes(28) + struct.pack(">3i", 63190, 65536, 54061) + bytes(48))
    return header + tags + lut + white


def phone_jpeg_with_two_pictures(main, second, **options):
    stream = io.BytesIO()
    main.save(stream, format="MPO", save_all=True, append_images=[second], **options)
    return stream.getvalue()


def data_url(raw, mime="image/jpeg"):
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def decode_data_url(url):
    return base64.b64decode(url.partition(",")[2], validate=True)


def png_header(width, height, bits, kind):
    return png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, bits, kind, 0, 0, 0))


def one_row_png(tones, bits, kind, *before, header=b"", after=b""):
    """A PNG of one row, each pixel of one tone in all its channels, with the given parts around the picture data."""
    channels = 3 if kind == 2 else 1
    row = "".join(f"{tone:0{bits}b}" * channels for tone in tones)
    size = -(-len(row) // 8)
    return b"".join((b"\x89PNG\r\n\x1a\n", header or png_header(len(tones), 1, bits, kind), *before,
                     png_chunk(b"IDAT", zlib.compress(b"\0" + int(row.ljust(size * 8, "0"), 2).to_bytes(size, "big"))),
                     after, png_chunk(b"IEND", b"")))


def carries(text, picture):
    """True when the picture file holds the text as it stands or in a PNG's packed rows."""
    at = picture.find(b"IDAT") if picture.startswith(b"\x89PNG") else -1
    rows = zlib.decompress(picture[at + 4:at + 4 + int.from_bytes(picture[at - 4:at], "big")]) if at > 0 else b""
    return text in picture or text in rows


def padded_jpeg(size, base=None):
    """A valid JPEG of exactly size bytes; COM segments after SOI keep the pixels tiny."""
    raw = base or jpeg_bytes(Image.new("RGB", (8, 8), "white"))
    padding = size - len(raw)
    assert padding == 0 or padding >= 4
    segments = []
    while padding:
        chunk = min(padding, 4 + 65533)
        if 0 < padding - chunk < 4:
            chunk -= 4
        segments.append(b"\xff\xfe" + struct.pack(">H", chunk - 2) + b"x" * (chunk - 4))
        padding -= chunk
    padded = raw[:2] + b"".join(segments) + raw[2:]
    assert len(padded) == size
    return padded


def multi_scan_jpeg(width, height, sampling=((2, 2), (1, 1), (1, 1)), adobe=False):
    """A real mid-grey sequential (SOF0) JPEG that stores each colour channel in its own scan.

    Pillow cannot write this layout, so the entropy data is written directly: every 8x8 block is
    two bits (DC difference 0, end of block). libjpeg holds the whole picture for it, as it does
    for a progressive file.
    """
    def segment(code, payload):
        return bytes((0xFF, code)) + struct.pack(">H", len(payload) + 2) + payload

    widest, tallest = max(h for h, _ in sampling), max(v for _, v in sampling)
    frame = struct.pack(">BHHB", 8, height, width, len(sampling))
    one_code = bytes([1] + [0] * 15) + b"\0"
    parts = [b"\xff\xd8", segment(0xEE, b"Adobe" + struct.pack(">HHHB", 100, 0, 0, 0)) if adobe else b"",
             segment(0xDB, b"\0" + b"\1" * 64)]
    for index, (h, v) in enumerate(sampling, 1):
        frame += struct.pack(">BBB", index, h << 4 | v, 0)
    parts += [segment(0xC0, frame), segment(0xC4, b"\0" + one_code + b"\x10" + one_code)]
    for index, (h, v) in enumerate(sampling, 1):
        across, down = -(-width * h // widest), -(-height * v // tallest)
        bits = 2 * -(-across // 8) * -(-down // 8)
        parts += [segment(0xDA, struct.pack(">BBBBBB", 1, index, 0, 0, 63, 0)), bytes(bits // 8),
                  bytes((0xFF >> bits % 8,)) if bits % 8 else b""]
    return b"".join(parts) + b"\xff\xd9"


def arithmetic_jpeg(width, height, scans):
    """A tiny real progressive JPEG packed with arithmetic coding: a first scan, then more over the whole picture.

    Without any data for a block the decoder reads zeros, so a few bytes a scan make a whole grey picture.
    """
    scan = jpeg_segment(0xDA, bytes((1, 1, 0, 1, 63, 0))) + bytes(4)
    return (b"\xff\xd8" + jpeg_segment(0xDB, b"\0" + b"\1" * 64) + jpeg_segment(0xCA, struct.pack(">BHHBBBB", 8, height, width, 1, 1, 0x11, 0))
            + jpeg_segment(0xDA, bytes((1, 1, 0, 0, 0, 0))) + bytes(4) + scan * (scans - 1) + b"\xff\xd9")


def lossless_jpeg(width, height):
    """A real grey lossless (SOF3) JPEG: one bit for each pixel, the same as the one before it."""
    return (b"\xff\xd8" + jpeg_segment(0xC3, struct.pack(">BHHBBBB", 8, height, width, 1, 1, 0x11, 0))
            + jpeg_segment(0xC4, bytes((0, 1)) + bytes(15) + b"\0") + jpeg_segment(0xDA, bytes((1, 1, 0, 1, 0, 0)))
            + bytes(-(-width * height // 8)) + b"\xff\xd9")


def webp_parts(raw):
    parts, at = [], 12
    while at < len(raw):
        size = int.from_bytes(raw[at + 4:at + 8], "little")
        parts.append((raw[at:at + 4], raw[at + 8:at + 8 + size]))
        at += 8 + size + size % 2
    return parts


def webp_from_parts(parts):
    body = b"WEBP" + b"".join(kind + struct.pack("<I", len(data)) + data + bytes(len(data) % 2) for kind, data in parts)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def jpeg_with_header_size(width, height):
    """A small real JPEG whose SOF header claims width x height."""
    raw = bytearray(jpeg_bytes(Image.new("RGB", (8, 8), "white")))
    sof = raw.index(b"\xff\xc0")
    raw[sof + 5:sof + 9] = struct.pack(">HH", height, width)
    return bytes(raw)


def compressible_png(width, height, *, alpha=False):
    """Stream a flat PNG of any size without holding its pixels in memory."""
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    channels = 4 if alpha else 3
    compressor = zlib.compressobj(level=9)
    compressed = bytearray()
    scanline = b"\0" + b"\x80" * (width * channels)
    for _ in range(height):
        compressed.extend(compressor.compress(scanline))
    compressed.extend(compressor.flush())
    header = struct.pack(">IIBBBBB", width, height, 8, 6 if alpha else 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", bytes(compressed)) + chunk(b"IEND", b"")


def gradient_image(width, height, mode="RGB"):
    """A smooth multi-channel render-like picture that compresses well at any size."""
    g = Image.linear_gradient("L").resize((width, height))
    bands = (g, g.transpose(Image.Transpose.FLIP_LEFT_RIGHT), g.transpose(Image.Transpose.FLIP_TOP_BOTTOM),
             g.transpose(Image.Transpose.ROTATE_180))
    return g if mode == "L" else Image.merge(mode, bands[:len(mode)])


def png_with_broken_deflate(image):
    """A real PNG whose compressed pixel data is damaged mid-stream while every chunk CRC stays valid."""
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    raw = png_bytes(image)
    pos, before, idat, after = 8, [], bytearray(), []
    while pos < len(raw):
        (length,) = struct.unpack(">I", raw[pos:pos + 4])
        kind, payload = raw[pos + 4:pos + 8], raw[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IDAT":
            idat += payload
        else:
            (after if idat else before).append((kind, payload))
    middle = len(idat) // 2
    for index in range(middle, middle + 256):
        idat[index] ^= 0xFF
    return (raw[:8] + b"".join(chunk(kind, payload) for kind, payload in before) + chunk(b"IDAT", bytes(idat))
            + b"".join(chunk(kind, payload) for kind, payload in after))


def phone_photo(orientation=6):
    """A real-sized 12.2 MP noise photo (about 11 to 14 MiB) stored landscape with an EXIF rotation."""
    exif = Image.Exif()
    exif[0x0112] = orientation
    return jpeg_bytes(Image.effect_noise((4032, 3024), 64).convert("RGB"), quality=95, exif=exif)


class ReferenceImageLimitsTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(socket.socket, "connect", side_effect=AssertionError("Network disabled")))
        self.enterContext(mock.patch.object(socket, "create_connection", side_effect=AssertionError("Network disabled")))

    def draft_fixture(self):
        fixture = draft_contract.DraftRequestContractTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture

    def read_json(self, path, payload, held=frozenset()):
        body = json.dumps(payload).encode("utf-8")
        handler = object.__new__(server.QuoteRunnerHandler)
        handler.path = path
        handler.headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.quote_files_held = lambda _payload: held
        return handler.read_json()

    def test_limits_match_the_pdf_ceiling_and_ai_copy_matches_pdf_pages(self):
        self.assertEqual(server.MAX_IMAGE_BYTES, 48 * MIB)
        self.assertEqual(server.MAX_IMAGE_BYTES, server.MAX_PDF_BYTES)
        self.assertEqual(server.MAX_AI_IMAGE_BYTES, server.MAX_RENDERED_PDF_PAGE_BYTES)
        self.assertEqual(server.MAX_AI_IMAGE_BYTES, MIB)
        self.assertEqual(server.AI_IMAGE_LONG_EDGE_PX, server.PDF_RENDER_TARGET_LONG_EDGE_PX)
        self.assertEqual(server.AI_IMAGE_LONG_EDGE_PX, 1600)
        self.assertEqual(server.MAX_SOURCE_JPEG_PIXELS, 89_478_485)
        self.assertEqual(server.MAX_SOURCE_LOSSLESS_PIXELS, 40_000_000)
        self.assertEqual((server.MAX_REFERENCE_IMAGES, server.MAX_DRAFT_SOURCE_BYTES), (8, 128 * MIB))

    def test_real_sized_phone_photo_reaches_ai_upright_and_bounded_while_original_is_stored(self):
        raw = phone_photo()
        self.assertGreater(len(raw), 10 * MIB)
        upload = data_url(raw)
        fixture = self.draft_fixture()
        sent = fixture.capture(fixture.payload(upload))["input"][0]["content"][1]
        self.assertEqual(sent["detail"], "high")
        self.assertNotEqual(sent["image_url"], upload)
        copy = decode_data_url(sent["image_url"])
        self.assertLessEqual(len(copy), server.MAX_AI_IMAGE_BYTES)
        with Image.open(io.BytesIO(copy)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (1200, 1600))
            self.assertNotIn(0x0112, image.getexif())
        record = {"name": "phone.jpg", "data_url": upload, "session_file_key": "phone",
                  "file_role": "reference", "size": len(raw)}
        stored = server.quote_session_draft_file_record(record)
        self.assertEqual(hashlib.sha256(decode_data_url(stored["data_url"])).hexdigest(),
                         hashlib.sha256(raw).hexdigest())

    def test_exif_rotation_matches_pillow_for_every_orientation(self):
        base = Image.new("RGB", (40, 20), "white")
        base.paste((255, 0, 0), (0, 0, 10, 10))
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                exif = Image.Exif()
                exif[0x0112] = orientation
                raw = jpeg_bytes(base, quality=95, exif=exif)
                with Image.open(io.BytesIO(raw)) as original:
                    expected = ImageOps.exif_transpose(original).convert("RGB")
                with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as copy:
                    copy = copy.convert("RGB")
                    self.assertEqual(copy.size, expected.size)
                    self.assertEqual(copy.getpixel((2, 2))[0] > 200, expected.getpixel((2, 2))[0] > 200)
                    self.assertEqual(copy.getpixel((2, 2))[1] < 80, expected.getpixel((2, 2))[1] < 80)

    def test_48_mib_boundary_and_encoded_length_precheck(self):
        for size in (server.MAX_IMAGE_BYTES - 1, server.MAX_IMAGE_BYTES, server.MAX_IMAGE_BYTES + 1):
            with self.subTest(size=size):
                url = data_url(padded_jpeg(size))
                if size > server.MAX_IMAGE_BYTES:
                    with self.assertRaises(server.OpenAIAnalysisError) as caught:
                        server.validate_draft_references({"images": [{"name": "large.jpg", "data_url": url}]})
                    self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_byte_limit")
                    continue
                self.assertEqual(server.validate_draft_media(url, upload=True), "image/jpeg")
                copy = decode_data_url(server.ai_image_copy_for_upload(decode_data_url(url)))
                self.assertLessEqual(len(copy), server.MAX_AI_IMAGE_BYTES)
        over = data_url(padded_jpeg(server.MAX_IMAGE_BYTES + 4))
        with mock.patch.object(server.base64, "b64decode") as decode, self.assertRaises(server.OpenAIAnalysisError) as caught:
            server.validate_draft_media(over, upload=True)
        decode.assert_not_called()
        self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_byte_limit")

    def test_eight_large_images_fill_128_mib_through_request_and_draft(self):
        each = server.MAX_DRAFT_SOURCE_BYTES // server.MAX_REFERENCE_IMAGES
        urls = [data_url(padded_jpeg(each, jpeg_bytes(Image.new("RGB", (2000 + n, 1500), (n * 20, 90, 160)))))
                for n in range(server.MAX_REFERENCE_IMAGES)]
        fixture = self.draft_fixture()
        payload = fixture.payload(*urls) | {"_pricing_reference_snapshot": None}
        self.assertEqual(self.read_json("/api/draft", payload)["images"][7]["data_url"], urls[7])
        checkpoint = {"draft_files": [{"name": f"r{n}.jpg", "data_url": url, "session_file_key": f"r{n}",
                                       "file_role": "reference"} for n, url in enumerate(urls)]}
        self.assertEqual(len(self.read_json("/api/quote-sessions", checkpoint)["draft_files"]), 8)
        parts = fixture.capture(fixture.payload(*urls))["input"][0]["content"]
        images = [part for part in parts if part["type"] == "input_image"]
        self.assertEqual(len(images), 8)
        for part in images:
            self.assertLessEqual(len(decode_data_url(part["image_url"])), server.MAX_AI_IMAGE_BYTES)
        # One byte over the 128 MiB total: refused at the request and at validation.
        over = urls[:-1] + [data_url(padded_jpeg(each + 1, jpeg_bytes(Image.new("RGB", (8, 8)))))]
        with self.assertRaises(server.RequestBodyError) as caught:
            self.read_json("/api/draft", fixture.payload(*over) | {"_pricing_reference_snapshot": None})
        self.assertEqual(caught.exception.status, 413)
        with self.assertRaises(server.DraftBatchError) as caught:
            server.validate_draft_references({"images": [{"name": f"r{n}", "data_url": url} for n, url in enumerate(over)]})
        self.assertEqual(caught.exception.diagnostics["batch_failure_reason"], "source_byte_limit")

    def test_mixed_pdf_and_images_share_the_128_mib_allowance(self):
        images = [data_url(padded_jpeg(16 * MIB)) for _ in range(5)]
        payload = {"images": [{"name": "large.pdf", "data_url": padded_pdf(48 * MIB)}]
                   + [{"name": f"r{n}.jpg", "data_url": url} for n, url in enumerate(images)]}
        self.assertEqual(len(self.read_json("/api/draft", payload)["images"]), 6)
        payload["images"].append({"name": "one-more.jpg", "data_url": data_url(padded_jpeg(1024))})
        with self.assertRaises(server.RequestBodyError) as caught:
            self.read_json("/api/draft", payload)
        self.assertEqual(caught.exception.status, 413)

    def test_request_allowance_counts_reference_images_only(self):
        url = data_url(padded_jpeg(2 * MIB))
        encoded = len(url) - len("data:image/jpeg;base64,")
        for path, payload in (
            ("/api/draft", {"images": [{"name": "r.jpg", "data_url": url}], "notes": "n"}),
            ("/api/quote-sessions", {"draft_files": [{"name": "r.jpg", "data_url": url, "session_file_key": "r",
                                                      "file_role": "reference"}], "notes": "n"}),
        ):
            length = len(json.dumps(payload).encode("utf-8"))
            with self.subTest(path=path), mock.patch.object(server, "MAX_REQUEST_BYTES", length - encoded):
                self.assertTrue(server.reference_media_request_fits_budget(path, payload, length))
                self.assertFalse(server.reference_media_request_fits_budget(path, payload, length + 1))
        logo = {"draft_files": [{"name": "logo.jpg", "data_url": url, "session_file_key": "logo", "file_role": "logo"}]}
        self.assertFalse(server.reference_media_request_fits_budget(
            "/api/quote-sessions", logo, len(json.dumps(logo)) + server.MAX_REQUEST_BYTES))
        corrupt = {"images": [{"name": "r.png", "data_url": data_url(b"\x89PNG\r\n\x1a\ncorrupt", "image/png")}]}
        with self.assertRaises(server.RequestBodyError):
            server.reference_media_request_fits_budget("/api/draft", corrupt, 1)

    def test_pixel_guards_check_the_header_before_any_decode(self):
        allowed = server.prompt_image_dimensions_are_allowed
        self.assertTrue(allowed((89_478_485, 1), "JPEG"))
        self.assertFalse(allowed((89_478_486, 1), "JPEG"))
        for image_format in ("PNG", "WEBP"):
            self.assertTrue(allowed((40_000_000, 1), image_format))
            self.assertFalse(allowed((40_000_001, 1), image_format))
            self.assertTrue(allowed((8000, 5000), image_format))
            self.assertFalse(allowed((8000, 5001), image_format))
        over = [("JPEG", jpeg_with_header_size(14351, 6236)), ("PNG", compressible_png(8000, 5001))]
        if features.check("webp"):
            stream = io.BytesIO()
            Image.new("RGB", (8000, 5001), "white").save(stream, format="WEBP", lossless=True, method=0)
            over.append(("WEBP", stream.getvalue()))
        for image_format, raw in over:
            with self.subTest(format=image_format), mock.patch.object(
                ImageFile.ImageFile, "load", side_effect=AssertionError("over-limit image reached pixel decode")
            ):
                mime = "image/" + image_format.lower()
                with self.assertRaises(server.OpenAIAnalysisError) as caught:
                    server.validate_draft_media(data_url(raw, mime), upload=True)
                self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_dimension_limit")
                with self.assertRaises(server.OpenAIAnalysisError):
                    server.validate_draft_media(data_url(raw, mime), header_only=True)
        message = server.failed_result_payload("ERR-IMAGE-LIMIT", exception=caught.exception)["errors"][0]
        self.assertIn("89 megapixels", message)
        self.assertIn("40 megapixels for PNG, WebP and JPG that is progressive", message)
        self.assertIn("ERR-IMAGE-LIMIT", message)

    def test_pixel_guards_admit_images_exactly_at_the_cap(self):
        jpeg = jpeg_bytes(Image.linear_gradient("L").resize((14351, 6235)), quality=50)
        self.assertEqual(14351 * 6235, server.MAX_SOURCE_JPEG_PIXELS)
        cases = [("image/jpeg", jpeg), ("image/png", compressible_png(8000, 5000))]
        if features.check("webp"):
            stream = io.BytesIO()
            Image.new("RGB", (8000, 5000), "white").save(stream, format="WEBP", lossless=True, method=0)
            cases.append(("image/webp", stream.getvalue()))
        for mime, raw in cases:
            with self.subTest(mime=mime):
                self.assertEqual(server.validate_draft_media(data_url(raw, mime), upload=True), mime)
                with Image.open(io.BytesIO(decode_data_url(server.ai_image_copy_for_upload(raw)))) as copy:
                    self.assertEqual(max(copy.size), server.AI_IMAGE_LONG_EDGE_PX)

    def test_only_a_small_picture_is_copied_at_the_finer_quality(self):
        small = jpeg_bytes(Image.new("RGB", (1600, 900), (30, 60, 90)))
        # 0xFF fill bytes before a marker are legal padding that carries nothing.
        exact = small[:2] + b"\xff" * (server.MAX_AI_IMAGE_BYTES - len(small)) + small[2:]
        self.assertEqual(len(exact), server.MAX_AI_IMAGE_BYTES)
        exif = Image.Exif()
        exif[0x0112] = 6
        cases = {
            "at both limits": (exact, True),
            "rotated": (jpeg_bytes(Image.new("RGB", (160, 90), (30, 60, 90)), exif=exif), True),
            "one byte over": (padded_jpeg(server.MAX_AI_IMAGE_BYTES + 1, small), False),
            "1601 px": (jpeg_bytes(Image.new("RGB", (1601, 900), (30, 60, 90))), False),
        }
        finer, usual = (Image.open(io.BytesIO(jpeg_bytes(Image.new("RGB", (8, 8)), quality=quality))).quantization for quality in (95, 82))
        for label, (raw, is_small) in cases.items():
            with self.subTest(case=label), Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as image:
                self.assertLessEqual(max(image.size), server.AI_IMAGE_LONG_EDGE_PX)
                self.assertEqual(image.size[0] < image.size[1], label == "rotated")
                self.assertEqual(image.quantization, finer if is_small else usual)
        # A small file whose finer copy would be over the limit gets the usual one.
        noise = jpeg_bytes(Image.effect_noise((1600, 1600), 120).convert("RGB"), quality=35)
        self.assertLessEqual(len(noise), server.MAX_AI_IMAGE_BYTES)
        copy = decode_data_url(server.ai_image_data_url_from_bytes(noise))
        self.assertLessEqual(len(copy), server.MAX_AI_IMAGE_BYTES)
        self.assertNotEqual(Image.open(io.BytesIO(copy)).quantization, finer)

    def test_a_very_noisy_small_picture_is_copied_not_refused(self):
        # Asked to optimize the finer copy, Pillow guesses at most two bytes a pixel and stops when the file gets longer.
        noise = Image.frombytes("RGB", (400, 400), random.Random(3).randbytes(400 * 400 * 3))
        few = Image.frombytes("P", (1000, 1000), random.Random(4).randbytes(1000 * 1000))
        few.putpalette(random.Random(5).randbytes(768))
        fixture = self.draft_fixture()
        for label, raw, mime in (("jpeg", jpeg_bytes(noise, quality=95, subsampling=0), "image/jpeg"),
                                 ("256 colours", png_bytes(few), "image/png")):
            with self.subTest(case=label):
                self.assertLessEqual(len(raw), server.MAX_AI_IMAGE_BYTES)
                body = fixture.capture(fixture.payload(data_url(raw, mime)))
                [sent] = [part["image_url"] for part in body["input"][0]["content"] if part["type"] == "input_image"]
                self.assertLessEqual(len(decode_data_url(sent)), server.MAX_AI_IMAGE_BYTES)

    def test_a_small_png_with_one_clear_colour_is_put_on_white_too(self):
        for mode, clear in (("RGB", (0, 0, 0)), ("L", 0), ("1", 0)):
            picture = Image.new(mode, (60, 40))
            picture.paste(255 if mode != "RGB" else (200, 60, 40), (20, 10, 40, 30))
            raw = png_bytes(picture, transparency=clear)
            with self.subTest(mode=mode), Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as copy:
                self.assertEqual((copy.format, copy.getpixel((2, 2))), ("PNG", (255, 255, 255)))
        # With 2, 4 or 16 bits a tone the file names it in its own steps, not from 0 to 255. The first of the three is clear.
        for depth, kind, tones, others in ((2, 0, (1, 2, 0), (170, 0)), (4, 0, (8, 9, 0), (153, 0)),
                                           (16, 0, (0x8000, 0x12, 0x3400), (0, 0x34)), (16, 2, (0x1234, 0x3412, 0), (0x34, 0))):
            raw = one_row_png(tones, depth, kind, png_chunk(b"tRNS", tones[0].to_bytes(2, "big") * (3 if kind == 2 else 1)))
            with (self.subTest(bits=depth, colour=kind == 2),
                  Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as copy):
                self.assertEqual([copy.getpixel((x, 0)) for x in range(3)], [(tone,) * 3 for tone in (255, *others)])
        # Only the entry's lowest bits count, as many as a tone has: 5 is 1 in 2 bits.
        with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(
                one_row_png((1, 2, 0), 2, 0, png_chunk(b"tRNS", b"\0\5")))))) as copy:
            self.assertEqual([copy.getpixel((x, 0))[0] for x in range(3)], [255, 170, 0])
        # A file whose header does not stand first is odd, but it is drawn the same; of two headers the last counts.
        note, tone = png_chunk(b"tEXt", b"a\0" + b"\2" * 20), png_chunk(b"tRNS", b"\0\1")
        for label, header in {"header not first": note + png_header(3, 1, 4, 0),
                              "two headers": png_header(3, 1, 8, 0) + png_header(3, 1, 4, 0)}.items():
            with (self.subTest(label), Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(
                    one_row_png((1, 2, 0), 4, 0, tone, header=header))))) as copy):
                self.assertEqual([copy.getpixel((x, 0))[0] for x in range(3)], [255, 34, 0])

    def test_a_text_note_never_passes_for_a_pngs_clear_tone(self):
        # Pillow keeps text notes in the same place as the clear tone, and "%200000d" % 4 prints 200,000 blanks.
        name = b"transparency\0"
        notes = {"plain": lambda text: png_chunk(b"tEXt", name + text),
                 "packed": lambda text: png_chunk(b"zTXt", name + b"\0" + zlib.compress(text)),
                 "international": lambda text: png_chunk(b"iTXt", name + b"\0\0\0\0" + text)}
        palette = png_chunk(b"PLTE", bytes(range(12)))

        def copied(raw):
            """The copy's pixels, made with little memory."""
            tracemalloc.start()
            try:
                copy = decode_data_url(server.ai_image_data_url_from_bytes(raw))
            finally:
                peak = tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
                self.assertLess(peak, 8 * 1024 * 1024)
            with Image.open(io.BytesIO(copy)) as image:
                return [image.convert("RGB").getpixel((x, 0)) for x in range(3)]

        for bits, kind in ((1, 0), (2, 0), (4, 0), (8, 0), (16, 0), (8, 2), (16, 2), (2, 3)):
            parts = (palette,) if kind == 3 else ()
            clear = png_chunk(b"tRNS", b"\xff\0" if kind == 3 else b"\0\1" * (3 if kind == 2 else 1))
            for label, note in notes.items():
                for text in (b"%200000d", b"none"):
                    with self.subTest(bits=bits, kind=kind, note=label, text=text):
                        for width in (3, 1700):  # small, and large enough to be shrunk
                            copied(one_row_png((1,) * width, bits, kind, *parts, note(text)))
                        # Nor does it hide a real clear tone, wherever it stands.
                        for raw in (one_row_png((1, 1, 1), bits, kind, *parts, note(text), clear),
                                    one_row_png((1, 1, 1), bits, kind, *parts, clear, note(text)),
                                    one_row_png((1, 1, 1), bits, kind, *parts, clear, after=note(text))):
                            self.assertEqual(copied(raw), [(255, 255, 255)] * 3)
        # With two headers the entry was read as a palette's, so Pillow hands it over as bytes, which print too.
        for bits in (2, 4):
            header = png_header(3, 1, bits, 3) + png_chunk(b"tRNS", b"%200000d") + png_header(3, 1, bits, 0)
            with self.subTest(two_headers=bits):
                copied(one_row_png((1, 1, 1), bits, 0, header=header))

    def test_16_bit_grey_keeps_its_tones_in_the_ai_copy(self):
        # Pillow turns every 16-bit tone above 255 into white unless it is scaled first.
        def ramp(width, height):
            row = struct.pack(f"<{width}H", *(x * 65535 // (width - 1) for x in range(width)))
            return Image.frombytes("I;16", (width, height), row * height)

        extra = PngImagePlugin.PngInfo()
        extra.add_text("Comment", "synthetic")
        for label, raw in (("small", png_bytes(ramp(400, 300), pnginfo=extra)), ("large", png_bytes(ramp(2400, 1800)))):
            with self.subTest(case=label), Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as copy:
                self.assertEqual(copy.format, "PNG" if label == "small" else "JPEG")
                grey = copy.convert("L")
                for part in (0, 0.25, 0.5, 0.75, 1):
                    self.assertAlmostEqual(grey.getpixel((int(part * (grey.width - 1)), 5)), part * 255, delta=4)

    def test_ai_copy_never_carries_the_uploads_hidden_text(self):
        secret = b"SYNTHETIC-HIDDEN-TEXT"
        exif = Image.Exif()
        exif[0x010E] = secret.decode()
        text = PngImagePlugin.PngInfo()
        text.add_text("Comment", secret.decode())
        small, large = Image.new("RGB", (80, 60), (30, 60, 90)), Image.new("RGB", (2400, 1800), (30, 60, 90))
        plain = jpeg_bytes(small)
        grey_scans = multi_scan_jpeg(80, 60)
        second_scan = grey_scans.index(b"\xff\xda", grey_scans.index(b"\xff\xda") + 2)
        comment = b"\xff\xfe" + struct.pack(">H", len(secret) + 2) + secret
        cases = {
            "large jpeg comment": ("image/jpeg", jpeg_bytes(large, comment=secret)),
            "large png text": ("image/png", png_bytes(large, pnginfo=text)),
            "small jpeg comment": ("image/jpeg", jpeg_bytes(small, comment=secret)),
            "small jpeg exif": ("image/jpeg", jpeg_bytes(small, exif=exif)),
            "small jpeg xmp": ("image/jpeg", jpeg_bytes(small, xmp=b"<x>" + secret + b"</x>")),
            "small jpeg between scans": ("image/jpeg", grey_scans[:second_scan] + comment + grey_scans[second_scan:]),
            "small jpeg after the picture": ("image/jpeg", plain + secret),
            "small png text": ("image/png", png_bytes(small, pnginfo=text)),
            "small png exif": ("image/png", png_bytes(small, exif=exif)),
            "small png after the picture": ("image/png", png_bytes(small) + secret),
        }
        if features.check("webp"):
            for label, options in (("exif", {"exif": exif}), ("xmp", {"xmp": secret})):
                stream = io.BytesIO()
                small.save(stream, format="WEBP", **options)
                cases[f"small webp {label}"] = ("image/webp", stream.getvalue())
        start, png = plain[:2], png_bytes(small)
        jfif = plain[6:20]
        self.assertEqual(jfif[:5], b"JFIF\0")
        for label, code, payload in (("jfif", 0xE0, jfif + secret), ("second jfif", 0xE0, jfif[:5] + secret[:9]),
                                     ("icc", 0xE2, b"ICC_PROFILE\0\1\1" + secret), ("adobe", 0xEE, b"Adobe" + secret),
                                     ("adobe tail", 0xEE, b"Adobe" + struct.pack(">HHHB", 100, 0, 0, 1) + secret)):
            cases[f"small jpeg {label}"] = ("image/jpeg", start + jpeg_segment(code, payload) + plain[2:])
        cases["small jpeg second jfif"] = ("image/jpeg", plain[:20] + jpeg_segment(0xE0, jfif[:5] + secret[:9]) * 3 + plain[20:])
        cases["small jpeg stray bytes"] = ("image/jpeg", plain[:20] + secret + plain[20:])
        cases["small jpeg icc with text"] = ("image/jpeg", jpeg_bytes(small, icc_profile=swapped_profile(secret)))
        cases["large jpeg icc with text"] = ("image/jpeg", jpeg_bytes(large, icc_profile=swapped_profile(secret)))
        for label, kind, payload in (("profile name", b"iCCP", secret + b"\0\0" + zlib.compress(swapped_profile())),
                                     ("profile that does not fit", b"iCCP",
                                      b"x\0\0" + zlib.compress(one_colour_profile((50, 128, 128)) + secret, 0)),
                                     ("clear colour", b"tRNS", b"\1\2" * 3 + secret),
                                     ("size chunk", b"pHYs", struct.pack(">IIB", 2835, 2835, 1) + secret)):
            cases[f"small png {label}"] = ("image/png", png[:33] + png_chunk(kind, payload) + png[33:])
        if features.check("webp"):
            cases["small webp icc with text"] = ("image/webp", webp_bytes(small, icc_profile=swapped_profile(secret)))
        for label, (mime, raw) in cases.items():
            with self.subTest(case=label):
                hidden = secret[:9] if label == "small jpeg second jfif" else secret
                self.assertIn(hidden, raw)
                with Image.open(io.BytesIO(raw)) as original:
                    original.load()
                copy = decode_data_url(server.ai_image_data_url_from_bytes(raw))
                self.assertNotIn(hidden, copy)
                with Image.open(io.BytesIO(copy)) as image:
                    self.assertEqual((image.format, max(image.size)),
                                     ("PNG" if label.startswith("small png") else "JPEG", min(1600, max(original.size))))
                    self.assertFalse({"icc_profile", "transparency", "comment", "exif", "xmp"} & set(image.info))
        # The stored original keeps every byte.
        mime, raw = cases["small jpeg exif"]
        stored = server.quote_session_draft_file_record({"name": "r.jpg", "data_url": data_url(raw, mime),
                                                         "session_file_key": "r", "file_role": "reference"})
        self.assertEqual(decode_data_url(stored["data_url"]), raw)

    def test_ai_copy_never_carries_text_hidden_in_the_picture_data(self):
        secret = b"SAY 90%OFTHIX"  # no letter twice, so a table can hold it as real codes
        self.assertEqual(len(set(secret)), len(secret))
        small = gradient_image(80, 60)
        plain, cut = jpeg_bytes(small), jpeg_bytes(small, restart_marker_rows=1)
        steps = jpeg_bytes(small, progressive=True)
        scan, restart = plain.index(b"\xff\xda"), cut.index(b"\xff\xd0")
        second = steps.index(b"\xff\xc4", steps.index(b"\xff\xda"))
        third = steps.index(b"\xff\xda", second)
        split = multi_scan_jpeg(80, 60)
        first = split.index(b"\xff\xda")
        table = bytes(7) + bytes((len(secret),)) + bytes(8) + secret
        numbers = b"\0" + secret.ljust(64, b"-")
        # The rare codes at the end of the picture's own packing table are codes nothing in it uses.
        codes_at = plain.index(b"\xff\xc4\0\xb5\x10") + 5
        codes = bytearray(plain[codes_at + 16:codes_at + 178])
        for place, letter in enumerate(secret, len(codes) - len(secret)):
            if letter in codes:
                codes[codes.index(letter)] = codes[place]
            codes[place] = letter
        jpeg = {
            "the picture's own number table": plain[:plain.index(b"\xff\xdb") + 4] + numbers + plain[plain.index(b"\xff\xdb") + 69:],
            "the picture's own packing table": plain[:codes_at + 16] + codes + plain[codes_at + 178:],
            "before the end marker": plain[:-2] + secret + plain[-2:],
            "before a restart marker": cut[:restart] + secret + cut[restart:],
            "after a stray restart marker": plain[:-2] + b"\xff\xd3" + secret + plain[-2:],
            "between scans": steps[:second] + secret + steps[second:],
            "before a later scan's header": steps[:third] + secret + steps[third:],
            "line count segment": plain[:scan] + jpeg_segment(0xDC, secret) + plain[scan:],
            "line count segment between scans": steps[:second] + jpeg_segment(0xDC, secret) + steps[second:],
            "spare packing table": plain[:scan] + jpeg_segment(0xC4, b"\x13" + table) + plain[scan:],
            "replaced packing table": plain[:2] + jpeg_segment(0xC4, b"\x10" + table) + plain[2:],
            "spare number table": plain[:scan] + jpeg_segment(0xDB, b"\3" + numbers[1:]) + plain[scan:],
            "replaced number table": plain[:2] + jpeg_segment(0xDB, numbers) + plain[2:],
            "codes that the table gives twice": split.replace(
                b"\x10\1" + bytes(16), b"\x10\1" + bytes(6) + bytes((2 * len(secret),)) + bytes(8) + b"\0" + secret * 2).replace(
                    b"\xff\xc4\0\x26", b"\xff\xc4\0" + bytes((0x26 + 2 * len(secret),))),
            "scan that the next one draws over": split[:first + 10] + secret + split[first:],
        }
        rows = gradient_image(80, 60).tobytes()
        rows = b"".join(b"\0" + rows[at:at + 240] for at in range(0, len(rows), 240))
        head = b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 80, 60, 8, 2, 0, 0, 0))
        end, packed = png_chunk(b"IEND", b""), zlib.compress(rows)
        few = small.quantize(8)
        few.putpalette((few.getpalette() + [0] * 768)[:24] + list(secret.ljust(30)))
        png = {
            "after the packed rows": head + png_chunk(b"IDAT", packed + secret) + end,
            "in a data chunk of its own": head + png_chunk(b"IDAT", packed) + png_chunk(b"IDAT", secret) + end,
            "extra rows": head + png_chunk(b"IDAT", zlib.compress(rows + secret, 0)) + end,
            "palette of a picture without one": head + png_chunk(b"PLTE", secret) + png_chunk(b"IDAT", packed) + end,
            "long clear colour": head + png_chunk(b"tRNS", b"\1\2" * 3 + secret) + png_chunk(b"IDAT", packed) + end,
            "unused palette colours": png_bytes(few),
            "colour range": head + png_chunk(b"cHRM", secret.ljust(32)) + png_chunk(b"IDAT", packed) + end,
        }
        cases = {"image/jpeg": jpeg, "image/png": png}
        if features.check("webp"):
            clear = small.convert("RGBA")
            clear.putalpha(Image.linear_gradient("L").resize(small.size))
            lossy, exact = webp_parts(webp_bytes(small)), webp_parts(webp_bytes(small, lossless=True))
            layered = webp_parts(webp_bytes(clear))
            (_kind, data), tag = lossy[0], int.from_bytes(lossy[0][1][:3], "little")
            body = 10 + (tag >> 5)
            webp = {
                "after the picture data": [(b"VP8 ", data + secret)],
                "after the first part": [(b"VP8 ", (tag + (len(secret) << 5)).to_bytes(3, "little") + data[3:body] + secret + data[body:])],
                "after exact picture data": [(b"VP8L", exact[0][1] + secret)],
                "after the clear parts": [(kind, part + secret if kind == b"ALPH" else part) for kind, part in layered],
            }
            cases["image/webp"] = {label: webp_from_parts(parts) for label, parts in webp.items()}
            cases["image/webp"]["after the file's own end"] = (
                webp_bytes(small) + b"ALPH" + struct.pack("<I", len(secret)) + secret + bytes(len(secret) % 2))
        for mime, pictures in cases.items():
            for label, raw in pictures.items():
                with self.subTest(mime=mime, case=label):
                    self.assertIn(secret, raw)
                    with Image.open(io.BytesIO(raw)) as original:
                        original.load()  # the decoder draws it without a word
                        original = original.convert("RGB")
                    copy = decode_data_url(server.ai_image_data_url_from_bytes(raw))
                    self.assertFalse(carries(secret, copy))
                    with Image.open(io.BytesIO(copy)) as image:
                        self.assertEqual(image.size, original.size)
                        self.assertEqual(image.format, "PNG" if mime == "image/png" else "JPEG")
                        if mime == "image/png":  # only the text goes: every pixel stays
                            self.assertTrue(image.convert("RGB").tobytes() == original.tobytes())
        # The same in what a real draft posts to the AI.
        fixture = self.draft_fixture()
        uploads = [(label, data_url(raw, mime)) for mime, pictures in cases.items() for label, raw in pictures.items()]
        sent = []
        for at in range(0, len(uploads), server.MAX_REFERENCE_IMAGES):
            body = fixture.capture(fixture.payload(*(url for _label, url in uploads[at:at + server.MAX_REFERENCE_IMAGES])))
            sent += [part["image_url"] for part in body["input"][0]["content"] if part["type"] == "input_image"]
        self.assertEqual(len(sent), len(uploads))
        self.assertEqual([label for (label, _url), url in zip(uploads, sent) if carries(secret, decode_data_url(url))], [])

    def test_ordinary_small_pictures_are_written_anew_and_look_the_same(self):
        noise = Image.blend(gradient_image(333, 251), Image.effect_noise((333, 251), 60).convert("RGB"), 0.3)
        pictures = {"one pixel": Image.new("RGB", (1, 1), "red"), "flat": Image.new("RGB", (640, 400), "white"),
                    "gradient": gradient_image(201, 117), "noise": noise}
        files = []
        for label, picture in pictures.items():
            for mode in ("RGB", "L", "CMYK"):
                for options in ({}, {"progressive": True}, {"optimize": True, "quality": 95}, {"restart_marker_rows": 1},
                                {"progressive": True, "restart_marker_blocks": 5, "quality": 30}, {"subsampling": 0},
                                {"subsampling": 1, "progressive": True, "quality": 100}):
                    files.append((f"{label} {mode} {options}", "image/jpeg", jpeg_bytes(picture.convert(mode), **options)))
            for mode in ("RGB", "RGBA", "L", "LA", "1"):
                files.append((f"{label} {mode}", "image/png", png_bytes(picture.convert(mode))))
            files.append((f"{label} 16 colours", "image/png", png_bytes(picture.quantize(16), bits=4)))
            if features.check("webp"):
                for options in ({}, {"quality": 100, "method": 6}, {"lossless": True}):
                    files += [(f"{label} {mode} {options}", "image/webp", webp_bytes(picture.convert(mode), **options)) for mode in ("RGB", "RGBA")]
        for label, mime, raw in files:
            with self.subTest(file=label):
                copy = decode_data_url(server.ai_image_data_url_from_bytes(raw))
                with Image.open(io.BytesIO(raw)) as before, Image.open(io.BytesIO(copy)) as after:
                    before = before.convert("RGB")
                    self.assertEqual((after.format, after.size), ("PNG" if mime == "image/png" else "JPEG", before.size))
                    if mime == "image/png":
                        self.assertTrue(after.convert("RGB").tobytes() == before.tobytes())
                    else:
                        self.assertFalse(copy == raw)
                        self.assertLess(max(ImageStat.Stat(ImageChops.difference(before, after.convert("RGB"))).rms), 5)

    def test_checking_an_ordinary_small_photo_costs_little_more_than_reading_and_writing_it(self):
        photo = Image.blend(gradient_image(1600, 1200), Image.effect_noise((1600, 1200), 50).convert("RGB"), 0.15)
        raw = jpeg_bytes(photo, quality=75, progressive=True)
        self.assertLessEqual(len(raw), server.MAX_AI_IMAGE_BYTES)

        def seconds(work):
            started = time.process_time()
            for _ in range(3):
                work()
            return time.process_time() - started

        def read_and_write():
            with Image.open(io.BytesIO(raw)) as image:
                jpeg_bytes(image, quality=95, subsampling=0, optimize=True)

        self.assertLess(seconds(lambda: server.ai_image_data_url_from_bytes(raw)), 4 * seconds(read_and_write))

    def test_the_type_of_an_upload_is_read_from_its_start_only(self):
        read, tidy = [], server.clean_text
        entry = {"name": "synthetic.jpg", "type": "image/png", "data_url": data_url(bytes(3 * 1024 * 1024))}
        with mock.patch.object(server, "clean_text", side_effect=lambda value="": read.append(len(str(value))) or tidy(value)):
            self.assertEqual(server.reference_file_mime_type(entry), "image/jpeg")
        self.assertLess(max(read), 1024)
        for url, expected in ((" DATA:Image/JPG;base64,AA==", "image/jpeg"), ("data:application/pdf;base64,AA==", "application/pdf"),
                              ("", "image/png"), (None, "image/png")):
            with self.subTest(url=url):
                self.assertEqual(server.reference_file_mime_type({**entry, "data_url": url}), expected)

    def test_phone_jpeg_with_several_pictures_is_taken_by_its_main_picture(self):
        exif = Image.Exif()
        exif[0x0112] = 6
        second = Image.new("RGB", (320, 240), (20, 40, 200))
        for size in ((800, 600), (4032, 3024)):
            raw = phone_jpeg_with_two_pictures(Image.new("RGB", size, (200, 40, 20)), second, exif=exif)
            with self.subTest(size=size), Image.open(io.BytesIO(raw)) as original:
                self.assertEqual((original.format, original.n_frames), ("MPO", 2))
                url = data_url(raw)
                for options in ({"upload": True}, {"header_only": True}, {}):
                    self.assertEqual(server.validate_draft_media(url, **options), "image/jpeg")
                copy = decode_data_url(server.ai_image_data_url_from_bytes(raw))
                with Image.open(io.BytesIO(copy)) as image:
                    self.assertEqual((image.format, image.size), ("JPEG", (600, 800) if size[0] == 800 else (1200, 1600)))
                    red, _green, blue = image.getpixel((5, 5))
                    self.assertGreater(red, blue + 100)
                self.assertNotIn(b"Exif", copy)
                self.assertNotIn(b"MPF", copy)
                record = server.quote_session_draft_file_record({"name": "phone.jpg", "data_url": url, "session_file_key": "phone",
                                                                 "file_role": "reference"})
                self.assertEqual(decode_data_url(record["data_url"]), raw)
                # The large request takes it too, and the main picture keeps every limit.
                with mock.patch.object(server, "MAX_REQUEST_BYTES", 1024):
                    self.assertEqual(len(self.read_json("/api/draft", {"images": [{"name": "phone.jpg", "data_url": url}]})["images"]), 1)
        # A file the AI would receive whole, such as a catalogue picture, must not bring a second picture along.
        for stage in ("catalog_media", "request_envelope"):
            with self.subTest(stage=stage), self.assertRaises(server.OpenAIAnalysisError) as caught:
                server.validate_draft_media(data_url(phone_jpeg_with_two_pictures(second, second)), stage=stage)
            self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "invalid_media_format")
        over = phone_jpeg_with_two_pictures(gradient_image(8000, 5001, "L"), second, progressive=True)
        with self.assertRaises(server.OpenAIAnalysisError) as caught:
            server.validate_draft_media(data_url(over), upload=True)
        self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_dimension_limit")

    def test_a_picture_keeps_the_colours_of_its_profile_in_the_ai_copy(self):
        exif = Image.Exif()
        exif[0x010E] = "synthetic"
        red, profile = (200, 30, 30), swapped_profile()
        small, large = Image.new("RGB", (80, 60), red), Image.new("RGB", (2400, 1800), red)
        clear = Image.new("RGBA", (80, 60), (*red, 255))
        cases = {"small jpeg with exif": jpeg_bytes(small, icc_profile=profile, exif=exif, quality=95),
                 "small jpeg": jpeg_bytes(small, icc_profile=profile, quality=95),
                 "large jpeg": jpeg_bytes(large, icc_profile=profile, quality=95),
                 "small png with exif": png_bytes(small, icc_profile=profile, exif=exif),
                 "small transparent png": png_bytes(clear, icc_profile=profile)}
        if features.check("webp"):
            cases["small webp with exif"] = webp_bytes(small, icc_profile=profile, exif=exif, lossless=True)
        # Orange-red in Lab for every ink mix; without the profile this picture is cyan.
        cyan = Image.new("CMYK", (80, 60), (255, 0, 0, 0))
        cases["cmyk jpeg"] = jpeg_bytes(cyan, icc_profile=one_colour_profile((128, 200, 178)), quality=95)
        for label, raw in cases.items():
            with self.subTest(case=label), Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as copy:
                self.assertNotIn("icc_profile", copy.info)
                pixel = copy.getpixel((40, 30))
                if label == "cmyk jpeg":
                    self.assertGreater(pixel[0], pixel[2] + 100)
                else:
                    for channel, expected in zip(pixel, red[::-1], strict=True):
                        self.assertAlmostEqual(channel, expected, delta=6)
        # A profile that does not fit, is damaged or could take long leaves the stored numbers as they are.
        count = struct.unpack(">I", profile[128:132])[0]
        endless = profile[:128] + struct.pack(">I", count) + b"D2B0" + profile[136:]
        for label, other in (("damaged", profile[:200]), ("no profile", b"synthetic"), ("endless steps", endless),
                             ("other colours", one_colour_profile((128, 200, 178))),
                             ("too large", swapped_profile(bytes(server.MAX_COLOUR_PROFILE_BYTES))),
                             ("endless parts", profile[:128] + struct.pack(">I", 100_000_000) + profile[132:]),
                             ("link between devices", one_colour_profile((128, 200, 178), b"RGB ", b"link")),
                             ("effect, not a device", one_colour_profile((128, 200, 178), b"RGB ", b"abst"))):
            raw = jpeg_bytes(small, icc_profile=other, quality=95)
            started = time.monotonic()
            with self.subTest(profile=label), Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as copy:
                self.assertLess(time.monotonic() - started, 2)
                for channel, expected in zip(copy.getpixel((40, 30)), red, strict=True):
                    self.assertAlmostEqual(channel, expected, delta=6)

    def test_a_jpeg_stored_as_rgb_keeps_its_colours_in_the_ai_copy(self):
        # Only the Adobe marker says the channels are red, green and blue: the usual 1, 2, 3 stand in for their names.
        raw = bytearray(jpeg_bytes(Image.new("RGB", (80, 60), (200, 30, 30)), keep_rgb=True, comment=b"synthetic", quality=95))
        frame, scan = raw.index(b"\xff\xc0"), raw.index(b"\xff\xda")
        self.assertNotIn(b"JFIF", raw)
        for channel in range(3):
            raw[frame + 10 + 3 * channel] = raw[scan + 5 + 2 * channel] = channel + 1
        with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(bytes(raw))))) as copy:
            for channel, expected in zip(copy.getpixel((40, 30)), (200, 30, 30), strict=True):
                self.assertAlmostEqual(channel, expected, delta=6)

    def test_a_sideways_photo_is_turned_when_its_exif_runs_over_two_segments(self):
        plain = jpeg_bytes(Image.new("RGB", (800, 600), (200, 40, 20)))
        maker, far = b"Synthetic\0", 70_000

        def exif(tags_at, maker_at):
            tags = struct.pack(">HHHIIHHIHHI", 2, 0x010F, 2, len(maker), maker_at, 0x0112, 3, 1, 6, 0, 0)
            body = bytearray(far + 200)
            body[:8] = b"MM\0*" + struct.pack(">I", tags_at)
            body[tags_at:tags_at + len(tags)] = tags
            body[maker_at:maker_at + len(maker)] = maker
            return b"".join(jpeg_segment(0xE1, b"Exif\0\0" + body[at:at + 65_000]) for at in range(0, len(body), 65_000))

        xmp = b"http://ns.adobe.com/xap/1.0/\0<x tiff:Orientation=\"%d\"/>"
        for label, segments in (("maker name in the second", exif(8, far)), ("tag list in the second", exif(far, 100)),
                                ("orientation in the last XMP", jpeg_segment(0xE1, xmp % 1) + jpeg_segment(0xE1, xmp % 6))):
            raw = plain[:2] + segments + plain[2:]
            with self.subTest(case=label):
                with Image.open(io.BytesIO(raw)) as image:
                    self.assertEqual(ImageOps.exif_transpose(image).size, (600, 800))
                with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as copy:
                    self.assertEqual(copy.size, (600, 800))

    def test_a_crafted_picture_header_is_refused_within_seconds(self):
        plain, png = jpeg_bytes(Image.new("RGB", (64, 64), "red")), png_bytes(Image.new("RGB", (64, 64), "red"))
        room = server.MAX_IMAGE_BYTES - len(plain)
        scans = jpeg_bytes(Image.new("L", (8000, 5000), 128), progressive=True)
        icc = png_chunk(b"iCCP", b"a\0\0" + zlib.compress(bytes(1_048_000), 9))
        last, second = scans[scans.rindex(b"\xff\xda"):-2], scans.index(b"\xff\xc4", scans.index(b"\xff\xda"))
        note = jpeg_segment(0xFE, b"\xff\xd9")  # an end marker inside a comment ends nothing
        crafted = {
            "fill bytes": plain[:2] + b"\xff" * room + plain[2:],
            "empty comments": plain[:2] + b"\xff\xfe\0\2" * (room // 4) + plain[2:],
            "restart markers": plain[:2] + b"\xff\xd0" * (room // 2) + plain[2:],
            "stray bytes": plain[:20] + bytes(room) + plain[20:],
            "tables": plain[:2] + jpeg_segment(0xDB, (b"\0" + b"\1" * 64) * 1000) * (room // 65004) + plain[2:],
            "scans of a small file": scans[:-2] + last * 300 + scans[-2:],
            "scans after an end marker in a comment": scans[:second] + note + scans[second:-2] + last * 300 + scans[-2:],
            "scans without an end marker": scans[:second] + note + scans[second:-2] + last * 300,
            # A restart marker has no length: the bytes after it must not pass for one that jumps over the scans.
            "scans behind a restart marker": scans[:-2] + b"\xff\xd0" + struct.pack(">H", 2 + 300 * len(last)) + last * 300 + scans[-2:],
            "arithmetic coding": arithmetic_jpeg(8000, 5000, server.MAX_JPEG_SCANS),
            "fill bytes after the header": plain[:-2] + b"\xff" * room + plain[-2:],
            "fill bytes between scans": scans[:second] + b"\xff" * (server.MAX_IMAGE_BYTES - len(scans)) + scans[second:],
            "comments after the header": plain[:-2] + b"\xff\xfe\0\2" * (room // 4) + plain[-2:],
            "png chunks": png[:33] + png_chunk(b"prVt", b"") * (room // 12) + png[33:],
            "png profiles": png[:33] + icc * (room // len(icc)) + png[33:],
        }
        for label, raw in crafted.items():
            with self.subTest(case=label):
                self.assertLessEqual(len(raw), server.MAX_IMAGE_BYTES)
                url = data_url(raw, "image/png" if label.startswith("png") else "image/jpeg")
                for options in ({"upload": True}, {"header_only": True}):
                    started = time.monotonic()
                    with self.assertRaises(server.OpenAIAnalysisError) as caught:
                        server.validate_draft_media(url, **options)
                    self.assertLess(time.monotonic() - started, 5)
                    self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_decode_failed")
        # Far more parts than real files have still pass.
        idat = png.index(b"IDAT") - 4
        taken = {"image/jpeg": scans[:second] + note + b"\xff" * 1000 + scans[second:-2] + last * 20 + scans[-2:] + b"\xff" * 200_000,
                 "image/png": png[:idat] + png_chunk(b"prVt", b"") * 20_000 + png[idat:]}
        for mime, raw in taken.items():
            with self.subTest(taken=mime):
                self.assertEqual(server.validate_draft_media(data_url(raw, mime), upload=True), mime)

    def test_a_photo_made_of_exif_is_read_by_its_first_mebibyte(self):
        exif = Image.Exif()
        exif[0x0112] = 6
        photo = jpeg_bytes(Image.new("RGB", (800, 600), (200, 40, 20)), exif=exif)
        first = photo.index(b"\xff\xe1")
        after = first + 2 + int.from_bytes(photo[first + 2:first + 4], "big")
        filler = jpeg_segment(0xE1, b"Exif\0\0" + bytes(65_000))
        raw = photo[:after] + filler * ((server.MAX_IMAGE_BYTES - len(photo)) // len(filler)) + photo[after:]
        self.assertGreater(len(raw), 47 * MIB)
        # Pillow adds the parts up one by one: handed all of them it takes minutes, so the header is checked first.
        self.assertLess(len(server.JpegLayout.read(raw).header), MIB + len(photo))
        with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(raw)))) as copy:
            self.assertEqual(copy.size, (600, 800))

    def test_a_picture_the_server_cannot_read_is_named_to_staff_with_what_to_do(self):
        plain = jpeg_bytes(Image.new("RGB", (640, 480), "red"))
        broken = png_with_broken_deflate(Image.effect_noise((640, 480), 40).convert("RGB"))
        cases = (
            ("large lossless", "booth-front.jpg", data_url(lossless_jpeg(4000, 3000)), "PNG"),
            ("arithmetic coding", "booth-side.jpg", data_url(arithmetic_jpeg(640, 480, 2)), "PNG"),
            ("cut short", "Booth (final) 2.jpeg", data_url(plain[:len(plain) // 3]), "PNG"),
            ("another kind of file", "booth-phone.jpg", data_url(b"\0\0\0\x18ftypheic" + bytes(400)), "PNG"),
            ("damaged PNG", "booth-plan.png", data_url(broken, "image/png"), "JPG"),
        )
        good = data_url(plain)
        for label, name, url, other in cases:
            expected = f"We could not read {name}. Save it in another format, such as {other}, and upload it again."
            with self.subTest(case=label):
                fixture = self.draft_fixture()
                payload = fixture.payload(good, url)
                payload["images"][1]["name"] = name
                with (mock.patch.object(server, "pricing_reference_authority_error", return_value=""),
                      mock.patch.object(server, "set_job_state") as state, mock.patch.object(server, "write_local_log") as log):
                    server.finish_draft_job("synthetic-job", payload)
                fixture.send.assert_not_called()
                result = state.call_args.kwargs["result"]
                reference = result["error_reference"]
                self.assertRegex(reference, r"^ERR-[0-9A-F]{8}$")
                self.assertEqual(result["errors"], [f"{expected} Reference: {reference}."])
                self.assertEqual(result["limit_message"], expected)
                answer = error_codes.coded_answer({"type": "draft", "status": "failed", "result": result, "errors": result["errors"]})
                self.assertEqual((answer["error_code"], answer["result"]["error_code"]), ("FILE_UNREADABLE",) * 2)
                # The name is staff's own text: it goes back to them and into no log.
                self.assertIn("draft_failed", [call.args[0] for call in log.call_args_list])
                self.assertNotIn(name.partition(".")[0], str(log.call_args_list))
        # A picture that is only too large keeps its own message.
        over = {"images": [{"name": "wide.png", "data_url": data_url(compressible_png(8000, 5001), "image/png")}]}
        with self.assertRaises(server.OpenAIAnalysisError) as caught:
            server.validate_draft_references(over)
        self.assertEqual(server.failed_result_payload("ERR-WIDE", exception=caught.exception)["limit_message"],
                         server.REFERENCE_IMAGE_DIMENSION_MESSAGE)

    def test_a_pdf_that_cannot_be_read_is_named_before_the_ai_is_asked(self):
        # A PDF with a password: its contents are locked with a key made from words nobody gave (standard handler, revision 2).
        objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>",
                   b"<</Filter/Standard/V 1/R 2/P -4/O<" + b"11" * 32 + b">/U<" + b"22" * 32 + b">>>"]
        locked, places = b"%PDF-1.4\n", []
        for number, body in enumerate(objects, 1):
            places.append(len(locked))
            locked += b"%d 0 obj%s\nendobj\n" % (number, body)
        table = len(locked)
        locked += b"xref\n0 5\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % place for place in places)
        locked += b"trailer<</Size 5/Root 1 0 R/Encrypt 4 0 R/ID[<" + b"00" * 16 + b"><" + b"00" * 16 + b">]>>\nstartxref\n%d\n%%%%EOF" % table
        expected = ("We could not read plan.pdf. It is damaged or needs a password. "
                    "Save it again as a PDF without a password, or as pictures, and upload it again.")
        for how, content in (("damaged", b"%PDF-1.4\n%%EOF"), ("cut short", b"%PDF-1.4\n1 0 obj<<>>endobj"), ("locked", locked)):
            pdf = {"images": [{"name": "plan.pdf", "data_url": "data:application/pdf;base64," + base64.b64encode(content).decode()}]}
            with self.subTest(how=how), self.assertRaises(server.OpenAIAnalysisError) as caught:
                server.validate_draft_references(pdf)
            answer = server.failed_result_payload("ERR-PDF", exception=caught.exception)
            self.assertEqual((answer["limit_message"], answer["error_code"]), (expected, "FILE_UNREADABLE"))

    def test_a_large_lossless_jpeg_never_reaches_the_decoder(self):
        # The decoder cannot shrink one safely, so it must never be asked to.
        real_load, loaded = ImageFile.ImageFile.load, []

        def load(image):
            loaded.append(image.size)
            if image.size != (2000, 1500):
                return real_load(image)
            raise OSError("The decoder was asked to shrink a lossless JPEG")

        with mock.patch.object(ImageFile.ImageFile, "load", load):
            with self.assertRaises(server.ReferenceImageError) as caught:
                server.ai_image_data_url_from_bytes(lossless_jpeg(4000, 3000))
            self.assertEqual((caught.exception.reason, loaded), ("media_decode_failed", []))
            # One the decoder is not asked to shrink is read as before.
            with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(lossless_jpeg(2400, 1800))))) as copy:
                self.assertEqual(copy.size, (1600, 1200))

    def test_a_large_request_with_an_unreadable_file_says_so(self):
        # Over the standard request size the files are checked as the request is read: it said "too large" before.
        files = {
            "booth.jpg": (data_url(arithmetic_jpeg(640, 480, 2)), "Save it in another format, such as PNG, and upload it again."),
            "plan.pdf": ("data:application/pdf;base64," + base64.b64encode(b"%PDF-1.4\n" + b"%" * 900 + b"\n%%EOF").decode(),
                         "It is damaged or needs a password. Save it again as a PDF without a password, or as pictures, and upload it again."),
        }
        for name, (url, advice) in files.items():
            record = {"name": name, "data_url": url, "session_file_key": "r", "file_role": "reference"}
            with mock.patch.object(server, "MAX_REQUEST_BYTES", 1024):
                for path, payload in (("/api/draft", {"images": [record], "notes": "n" * 1024}),
                                      ("/api/quote-sessions", {"draft_files": [record], "notes": "n" * 1024})):
                    with self.subTest(path=path, name=name), self.assertRaises(server.RequestBodyError) as caught:
                        self.read_json(path, payload)
                    refusal = caught.exception
                    self.assertEqual((refusal.status, refusal.limit_message, refusal.error_code),
                                     (413, f"We could not read {name}. {advice}", "FILE_UNREADABLE"))
                # A quote that already holds such a file still saves.
                with self.subTest(held=name):
                    held = {hashlib.sha256(decode_data_url(url)).hexdigest()}
                    save = {"draft_files": [record], "notes": "n" * 800}
                    self.assertGreater(len(json.dumps(save)), 1024)
                    self.assertEqual(self.read_json("/api/quote-sessions", save, held), save)

    def test_the_name_in_the_message_is_plain_text_that_cannot_turn_the_sentence_around(self):
        def said(name):
            message = server.unreadable_file_message(
                {"name": name, "data_url": "data:image/jpeg;base64,AAAA"},
                {"request_validation_stage": "reference_media", "request_validation_reason": "media_decode_failed"})
            before, after = "We could not read ", ". Save it in another format, such as PNG, and upload it again."
            self.assertTrue(message.startswith(before) and message.endswith(after), message)
            return message[len(before):-len(after)]

        for name, shown in (
            ("booth front (2).jpg", "booth front (2).jpg"),
            ("\u5c55\u4f4d-\u00e9t\u00e9 \U0001f3aa.jpg", "\u5c55\u4f4d-\u00e9t\u00e9 \U0001f3aa.jpg"),
            ("booth\u202egpj.exe", "boothgpj.exe"),
            ("\u2066a\u2069\u200f\u200eb\u061c\u200b\ufeff\u00ad.jpg", "ab.jpg"),
            ("one\u2028two\u2029.jpg", "one two .jpg"),
            ("bo\0o\x07th\x7f\x9b.jpg", "booth.jpg"),
            ("lone\ud800.jpg", "lone.jpg"),
            ("C:\\Customers\\Acme\\booth.jpg", "booth.jpg"),
            ("/home/acme/booth.jpg", "booth.jpg"),
            ("<b>booth<b>.jpg", "<b>booth<b>.jpg"),
            ("b" * 400 + ".jpg", "b" * 180),
            *((empty, "one of the pictures") for empty in ("", None, "..", "\u202e\u200b", " \u202e ", "\u202e..")),
        ):
            with self.subTest(name=ascii(name)):
                self.assertEqual(said(name), shown)

    def test_a_png_whose_packed_data_is_damaged_past_the_picture_is_redrawn_not_refused(self):
        picture = gradient_image(200, 160)
        raw = png_bytes(picture)
        start = raw.index(b"IDAT") + 4
        length = int.from_bytes(raw[start - 8:start - 4], "big")
        packed = raw[start:start + length]
        # The pixels' own checksum is wrong and sits in a part of its own: the decoder has every pixel before it gets there.
        damaged = (raw[:start - 8] + png_chunk(b"IDAT", packed[:-4]) + png_chunk(b"IDAT", packed[-4:-1] + bytes([packed[-1] ^ 1]))
                   + raw[start + length + 4:])
        with Image.open(io.BytesIO(damaged)) as image:
            image.load()
        with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(damaged)))) as image:
            self.assertEqual(image.format, "PNG")
            self.assertTrue(image.tobytes() == picture.tobytes())

    def test_transparent_png_is_flattened_onto_white(self):
        image = Image.new("RGBA", (2400, 30), (0, 0, 0, 0))
        image.paste((200, 0, 0, 255), (0, 0, 100, 30))
        copy = decode_data_url(server.ai_image_data_url_from_bytes(png_bytes(image)))
        with Image.open(io.BytesIO(copy)) as decoded:
            self.assertEqual((decoded.format, decoded.mode, decoded.size), ("JPEG", "RGB", (1600, 20)))
            self.assertTrue(all(channel > 240 for channel in decoded.getpixel((1500, 10))))
            self.assertGreater(decoded.getpixel((10, 10))[0], 150)
        # A small PNG keeps every pixel, save that its clear parts turn white here too.
        small = image.crop((0, 0, 200, 30))
        with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(png_bytes(small))))) as decoded:
            on_white = Image.new("RGB", small.size, "white")
            on_white.paste(small, mask=small)
            self.assertEqual((decoded.format, decoded.mode), ("PNG", "RGB"))
            self.assertTrue(decoded.tobytes() == on_white.tobytes())

    def test_png_with_broken_pixel_data_is_refused_and_never_sent(self):
        # Every chunk CRC is valid, so Pillow's verify() passes; only decoding finds the damage.
        for size in ((2400, 1800), (200, 200)):  # shrunk, and small enough already
            picture = Image.blend(gradient_image(*size), Image.effect_noise(size, 40).convert("RGB"), 0.3)
            raw = png_with_broken_deflate(picture)
            with self.subTest(size=size):
                with Image.open(io.BytesIO(raw)) as image:
                    image.verify()
                with Image.open(io.BytesIO(raw)) as image, self.assertRaises(OSError):
                    image.load()
                with self.assertRaises(server.ReferenceImageError) as caught:
                    server.ai_image_data_url_from_bytes(raw)
                self.assertEqual(caught.exception.reason, "media_decode_failed")
                with self.assertRaises(server.OpenAIAnalysisError) as caught:
                    server.validate_draft_media(data_url(raw, "image/png"), upload=True)
                self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_decode_failed")
                self.assertEqual(server.compressed_prompt_image_data_url(raw), "")
                fixture = self.draft_fixture()
                fixture.assert_rejected(fixture.payload(data_url(raw, "image/png")))

    def test_progressive_jpeg_gets_the_40_mp_cap_from_its_header(self):
        allowed = server.prompt_image_dimensions_are_allowed
        self.assertTrue(allowed((8000, 5000), "JPEG", held_whole=True))
        self.assertFalse(allowed((8000, 5001), "JPEG", held_whole=True))
        self.assertTrue(allowed((8000, 5001), "JPEG"))
        over = jpeg_bytes(gradient_image(8000, 5001, "L"), quality=75, progressive=True)
        self.assertTrue(server.JpegLayout.read(over).held_whole)
        with mock.patch.object(ImageFile.ImageFile, "load",
                               side_effect=AssertionError("over-limit image reached pixel decode")):
            with self.assertRaises(server.OpenAIAnalysisError) as caught:
                server.validate_draft_media(data_url(over), upload=True)
            self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_dimension_limit")
            with self.assertRaises(server.OpenAIAnalysisError):
                server.validate_draft_media(data_url(over), header_only=True)
            self.assertEqual(server.compressed_prompt_image_data_url(over), "")
        message = server.failed_result_payload("ERR-PROGRESSIVE", exception=caught.exception)["errors"][0]
        self.assertIn("40 megapixels for PNG, WebP and JPG that is progressive", message)
        # At the cap, and a baseline JPEG one pixel over it, still reach the AI shrunk.
        at_cap = jpeg_bytes(gradient_image(8000, 5000, "L"), quality=75, progressive=True)
        baseline = jpeg_bytes(gradient_image(8000, 5001, "L"), quality=75)
        for label, raw in (("progressive at cap", at_cap), ("baseline over 40 MP", baseline)):
            with self.subTest(case=label):
                self.assertEqual(server.validate_draft_media(data_url(raw), upload=True), "image/jpeg")
                with Image.open(io.BytesIO(decode_data_url(server.ai_image_copy_for_upload(raw)))) as copy:
                    self.assertEqual(max(copy.size), server.AI_IMAGE_LONG_EDGE_PX)

    def test_jpeg_held_whole_in_memory_gets_the_40_mp_cap_whatever_its_type(self):
        over = {"three colours": multi_scan_jpeg(8000, 5001), "four colours": multi_scan_jpeg(8000, 5001, ((1, 1),) * 4, adobe=True)}
        for label, raw in over.items():
            with Image.open(io.BytesIO(raw)) as image:
                self.assertFalse(image.info.get("progressive"))
                self.assertEqual(image.size, (8000, 5001))
            with self.subTest(case=label), mock.patch.object(
                ImageFile.ImageFile, "load", side_effect=AssertionError("over-limit image reached pixel decode")
            ):
                for options in ({"upload": True}, {"header_only": True}):
                    with self.assertRaises(server.OpenAIAnalysisError) as caught:
                        server.validate_draft_media(data_url(raw), **options)
                    self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_dimension_limit")
                self.assertEqual(server.compressed_prompt_image_data_url(raw), "")
        message = server.draft_failure_message(caught.exception.diagnostics)
        self.assertIn("40 megapixels for PNG, WebP and JPG that is progressive or saved in separate colour scans", message)
        at_cap = multi_scan_jpeg(8000, 5000)
        self.assertEqual(server.validate_draft_media(data_url(at_cap), upload=True), "image/jpeg")
        with Image.open(io.BytesIO(decode_data_url(server.ai_image_data_url_from_bytes(at_cap)))) as copy:
            self.assertEqual(copy.size, (1600, 1000))

    def test_jpeg_layout_reads_the_header_as_the_decoder_does(self):
        small = Image.new("RGB", (64, 48), (30, 60, 90))
        plain = jpeg_bytes(small)
        frame, scan = plain.index(b"\xff\xc0"), plain.index(b"\xff\xda")
        split = multi_scan_jpeg(64, 48)
        # A second frame header, or a first one hidden in a comment, must not pass for the real one.
        hidden = b"\xff\xfe" + struct.pack(">H", 21) + plain[frame:frame + 19]
        one_pass = {"plain": plain, "grey": jpeg_bytes(small.convert("L")), "cmyk": jpeg_bytes(small.convert("CMYK")),
                    "fill bytes": plain[:2] + b"\xff" * 999 + plain[2:],
                    "restart marker and stray bytes": plain[:2] + b"\xff\xd0\0\1" + plain[2:]}
        held = {"progressive": jpeg_bytes(small, progressive=True), "one scan per colour": split,
                "hidden frame": split[:2] + hidden + split[2:],
                "two frames": plain[:frame] + plain[frame:frame + 19] + plain[frame:],
                "no scan": plain[:scan], "no frame": plain[:frame], "cut length": plain[:scan + 3],
                "lossless frame": plain[:frame] + b"\xff\xc3" + plain[frame + 2:],
                "endless segments": plain[:2] + b"\xff\xfe\0\2" * 100_000 + plain[2:]}
        for expected, cases in ((False, one_pass), (True, held)):
            for label, raw in cases.items():
                with self.subTest(case=label):
                    self.assertIs(server.JpegLayout.read(raw).held_whole, expected)

    def test_catalogue_pictures_keep_their_4096_px_and_9_mp_limits(self):
        self.assertEqual((server.MAX_CATALOG_IMAGE_WIDTH, server.MAX_CATALOG_IMAGE_HEIGHT,
                          server.MAX_CATALOG_IMAGE_PIXELS), (4096, 4096, 9_000_000 - 1))
        fixture = self.draft_fixture()
        cases = (
            ((4096, 1), "image/png", True), ((1, 4096), "image/png", True), ((2999, 3001), "image/png", True),
            ((4097, 1), "image/png", False), ((1, 4097), "image/png", False), ((3000, 3000), "image/png", False),
            ((5000, 5000), "image/png", False), ((4097, 8), "image/jpeg", False),
        )
        for size, mime, admitted in cases:
            picture = Image.new("RGB", size, (200, 180, 160))
            raw = png_bytes(picture) if mime == "image/png" else jpeg_bytes(picture)
            self.assertLessEqual(len(raw), server.MAX_PRICING_REFERENCE_VISUAL_BYTES)
            url = data_url(raw, mime)
            fixture.catalog.return_value = [{"data_url": url, "id": "synthetic"}]
            with self.subTest(size=size, mime=mime):
                if admitted:
                    body = fixture.capture()
                    self.assertIn({"type": "input_image", "image_url": url, "detail": "low"},
                                  body["input"][0]["content"])
                    continue
                fixture.send.reset_mock()
                with self.assertRaises(server.OpenAIAnalysisError) as caught:
                    server.request_openai_quote_basis(fixture.payload(), "synthetic-key")
                fixture.send.assert_not_called()
                self.assertEqual(caught.exception.diagnostics["request_validation_stage"], "catalog_media")
                self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_dimension_limit")
        # The outbound check holds low-detail pictures to the same limits.
        fixture.catalog.return_value = [{"data_url": data_url(png_bytes(Image.new("RGB", (8, 8))), "image/png"),
                                         "id": "synthetic"}]
        body = fixture.capture()
        low = next(part for part in body["input"][0]["content"] if part.get("detail") == "low")
        low["image_url"] = data_url(png_bytes(Image.new("RGB", (5000, 5000), (200, 180, 160))), "image/png")
        with self.assertRaises(server.OpenAIAnalysisError) as caught:
            server.validate_draft_responses_envelope(body, "standard")
        self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_dimension_limit")
        self.assertEqual(caught.exception.diagnostics["request_validation_stage"], "catalog_media")
        self.assertEqual(server.draft_failure_message(caught.exception.diagnostics), "")

    def test_catalogue_picture_is_decoded_once_per_draft(self):
        fixture = self.draft_fixture()
        url = data_url(png_bytes(Image.new("RGB", (333, 222), (200, 180, 160))), "image/png")
        fixture.catalog.return_value = [{"data_url": url, "id": "synthetic"}]
        real_load = ImageFile.ImageFile.load
        decoded = []

        def counting_load(image):
            decoded.append(image.size)
            return real_load(image)

        with mock.patch.object(ImageFile.ImageFile, "load", counting_load):
            body = fixture.capture()
        self.assertIn({"type": "input_image", "image_url": url, "detail": "low"}, body["input"][0]["content"])
        self.assertEqual(decoded.count((333, 222)), 1)

    def test_outbound_oracle_refuses_any_high_detail_image_over_the_ai_copy_limits(self):
        fixture = self.draft_fixture()
        valid = fixture.capture()
        oversized = [
            data_url(padded_jpeg(server.MAX_AI_IMAGE_BYTES + 1)),
            data_url(jpeg_bytes(Image.new("RGB", (server.AI_IMAGE_LONG_EDGE_PX + 1, 2)))),
        ]
        for url in oversized:
            body = json.loads(json.dumps(valid))
            body["input"][0]["content"][1]["image_url"] = url
            with self.subTest(size=len(url)):
                with self.assertRaises(server.OpenAIAnalysisError) as caught:
                    server.validate_draft_responses_envelope(body, "standard")
                # A fault in what the app built, so staff are not told to shrink their upload.
                self.assertEqual(caught.exception.diagnostics["request_validation_stage"], "request_envelope")
                self.assertNotIn("too large to read", json.dumps(
                    server.failed_result_payload("ERR-OUTBOUND", exception=caught.exception)))
        body = json.loads(json.dumps(valid))
        body["input"][0]["content"][1]["image_url"] = data_url(jpeg_bytes(Image.new("RGB", (1600, 2))))
        server.validate_draft_responses_envelope(body, "standard")

    def test_each_upload_is_decoded_once_per_draft(self):
        fixture = self.draft_fixture()
        urls = [data_url(jpeg_bytes(Image.new("RGB", (2400, 1800), color))) for color in ("red", "blue")]
        with mock.patch.object(server, "ai_image_data_url_from_bytes", wraps=server.ai_image_data_url_from_bytes) as normalise:
            payload = fixture.payload(*urls)
            with server.DraftImageCopies.scope():
                server.validate_draft_references(payload)
                fixture.capture(payload)
                server.validate_draft_references(payload)
            self.assertEqual(normalise.call_count, 2)

    def test_the_whole_staff_draft_decodes_each_upload_once_and_keeps_no_copy(self):
        fixture = self.draft_fixture()
        payload = fixture.payload(data_url(jpeg_bytes(Image.new("RGB", (2400, 1800), "red"))))
        with (mock.patch.object(server, "ai_image_data_url_from_bytes", wraps=server.ai_image_data_url_from_bytes) as normalise,
              mock.patch.object(server, "pricing_reference_authority_error", return_value=""),
              mock.patch.object(server, "protected_ai_draft_mode_enabled", return_value=False),
              mock.patch.object(server, "write_local_log")):
            for drafts in (1, 2):
                server.finish_draft_job(f"synthetic-job-{drafts}", payload)
                self.assertEqual(fixture.send.call_count, drafts)
                # The next draft, or another workspace's, starts without this one's pictures.
                self.assertEqual(normalise.call_count, drafts)
        self.assertIsNone(server.DraftImageCopies.current())

    def test_failed_normalise_after_validation_never_sends_the_original(self):
        fixture = self.draft_fixture()
        url = data_url(jpeg_bytes(Image.new("RGB", (2400, 1800), "red")))
        server.validate_draft_references(fixture.payload(url))
        with mock.patch.object(server, "ai_image_data_url_from_bytes", side_effect=server.ReferenceImageError("media_decode_failed")):
            with self.assertRaises(server.DraftBatchError) as caught:
                server.prepare_draft_media(fixture.payload(url)["images"])
        self.assertEqual(caught.exception.diagnostics["batch_failure_reason"], "image_normalise")
        self.assertEqual(caught.exception.diagnostics["source_number"], 1)

    def test_oversized_logo_keeps_its_own_12_mib_limit_on_the_server(self):
        self.assertEqual(server.MAX_QUOTE_LOGO_BYTES, 12 * MIB)
        for size, role, kept in ((12 * MIB, "quote_company_logo", True), (12 * MIB + 1, "quote_company_logo", False),
                                 (12 * MIB + 1, "logo", False), (12 * MIB + 1, "reference", True)):
            with self.subTest(size=size, role=role):
                files = [{"name": "synthetic.jpg", "data_url": data_url(padded_jpeg(size)),
                          "session_file_key": "synthetic", "file_role": role}]
                self.assertEqual(len(server.quote_session_draft_files({"draft_files": files})), int(kept))

    def test_large_request_names_the_known_limit_it_breaks(self):
        over = data_url(compressible_png(8000, 5001), "image/png")
        for path, payload in (
            ("/api/draft", {"images": [{"name": "r.png", "data_url": over}]}),
            ("/api/quote-sessions", {"draft_files": [{"name": "r.png", "data_url": over, "session_file_key": "r",
                                                      "file_role": "reference"}]}),
        ):
            with self.subTest(path=path), mock.patch.object(server, "MAX_REQUEST_BYTES", 1024):
                with self.assertRaises(server.RequestBodyError) as caught:
                    self.read_json(path, payload)
                self.assertEqual(caught.exception.status, 413)
                self.assertEqual(caught.exception.limit_message, server.REFERENCE_IMAGE_DIMENSION_MESSAGE)

    def test_large_save_keeps_a_file_the_quote_already_holds(self):
        # Saved before the limit that it breaks: a separate-scan JPEG over 40 MP and a PDF over 96 pages.
        for name, url in (("r.jpg", data_url(multi_scan_jpeg(8000, 5001))), ("r.pdf", draft_contract.synthetic_pdf(97))):
            held = {hashlib.sha256(decode_data_url(url)).hexdigest()}
            save = {"draft_files": [{"name": name, "data_url": url, "session_file_key": "r", "file_role": "reference"}]}
            with self.subTest(file=name), mock.patch.object(server, "MAX_REQUEST_BYTES", 1024):
                self.assertEqual(self.read_json("/api/quote-sessions", save, held), save)
                claimed = {"draft_files": [{**save["draft_files"][0], "sha256": "c1a1"}]}
                for path, payload, known in (("/api/quote-sessions", save, {"another file"}),
                                             # The file's bytes decide, never a checksum the sender claims beside them.
                                             ("/api/quote-sessions", claimed, {"c1a1"}),
                                             ("/api/draft", {"images": save["draft_files"]}, held)):
                    with self.assertRaises(server.RequestBodyError) as caught:
                        self.read_json(path, payload, known)
                    self.assertTrue(caught.exception.limit_message)

    def test_normaliser_memory_stays_bounded_at_the_caps(self):
        # VmHWM is this process's own peak; ru_maxrss would carry the test
        # runner's peak across exec on Linux. Growth is measured from the
        # memory in use just before the call, after resetting the peak where
        # the kernel allows it (otherwise the import peak can only over-read).
        probe = (
            "import sys\n"
            "from webapp import server\n"
            "def status(key):\n"
            "    for line in open('/proc/self/status'):\n"
            "        if line.startswith(key + ':'):\n"
            "            return int(line.split()[1])\n"
            "raw = open(sys.argv[1], 'rb').read()\n"
            "try:\n"
            "    with open('/proc/self/clear_refs', 'w') as refs:\n"
            "        refs.write('5')\n"
            "except OSError:\n"
            "    pass\n"
            "before = status('VmRSS')\n"
            "try:\n"
            "    server.ai_image_data_url_from_bytes(raw)\n"
            "except server.ReferenceImageError as exc:\n"
            "    assert exc.reason == 'media_dimension_limit', exc.reason\n"
            "print((status('VmHWM') - before) // 1024)\n"
        )
        if not Path("/proc/self/status").exists():
            self.skipTest("Peak memory needs Linux /proc.")
        cases = (
            ("jpeg-89mp.jpg", jpeg_bytes(Image.linear_gradient("L").resize((14351, 6235)).convert("RGB"), quality=50), 128),
            ("rgba-40mp.png", compressible_png(8000, 5000, alpha=True), 450),
            ("progressive-444-40mp.jpg", jpeg_bytes(gradient_image(8000, 5000), quality=90, subsampling=0,
                                                    progressive=True), 450),
            ("progressive-cmyk-40mp.jpg", jpeg_bytes(gradient_image(8000, 5000, "CMYK"), quality=90,
                                                     subsampling=0, progressive=True), 450),
            ("multi-scan-444-40mp.jpg", multi_scan_jpeg(8000, 5000, ((1, 1),) * 3), 450),
            ("multi-scan-cmyk-40mp.jpg", multi_scan_jpeg(8000, 5000, ((1, 1),) * 4, adobe=True), 450),
            # Refused from the header: at this size the decoder would hold about 530 MiB.
            ("multi-scan-444-89mp.jpg", multi_scan_jpeg(14351, 6235, ((1, 1),) * 3), 16),
        )
        with tempfile.TemporaryDirectory() as folder:
            for name, raw, limit_mib in cases:
                path = Path(folder) / name
                path.write_bytes(raw)
                result = subprocess.run([sys.executable, "-c", probe, str(path)], cwd=ROOT, capture_output=True,
                                        text=True, check=True, timeout=120, env={**os.environ, "PYTHONPATH": str(ROOT)})
                growth_mib = int(result.stdout.strip().splitlines()[-1])
                print(f"normaliser peak growth {name}: {growth_mib} MiB", file=sys.stderr)
                with self.subTest(case=name, growth_mib=growth_mib):
                    self.assertLess(growth_mib, limit_mib)

    def test_visible_copy_and_docs_show_48_mib_images(self):
        html = (ROOT / "webapp/static/index.html").read_text(encoding="utf-8")
        js = (ROOT / "webapp/static/app.js").read_text(encoding="utf-8")
        self.assertIn("Up to 8 references, up to 48 MiB each and 128 MiB in total.", html)
        self.assertNotIn("12 MiB", html + js)
        self.assertIn("const MAX_REFERENCE_IMAGE_MIB = 48;", js)
        self.assertIn("Choose files up to ${MAX_REFERENCE_IMAGE_MIB} MiB each.", js)
        api = (ROOT / "docs/quotation-api-v1.md").read_text(encoding="utf-8")
        self.assertIn(f"{API_LIMITS['image_bytes'] // 1024 // 1024} MiB per image", api)
        self.assertIn("1600 px", api)


if __name__ == "__main__":
    unittest.main()
