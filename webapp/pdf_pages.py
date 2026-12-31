"""Counts and draws the pages of uploaded PDFs in a program of its own, which is ended when it takes too long.

PDFium (pypdfium2) cannot be stopped once it has started on a page, and only one thread of a program may be inside it, so
inside the server one crafted 1 KB file could hold up every other PDF for minutes. The server therefore never opens a PDF
itself: it starts this file as a program, writes the PDF to its input and reads the answer from its output. Nothing is
written to disk, and what the program says about an error is thrown away, because it can quote the file.

Who may use what, and every way a program ends: docs/ARCHITECTURE.md, "Reading uploaded PDFs".
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import math
import os
import queue
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator


MIB = 1024 * 1024
COUNT_SECONDS = 10.0  # to open and count one PDF; an ordinary one takes well under a second
PAGE_SECONDS = 60.0  # to draw one page; a dense plan of 650,000 strokes takes about 6 s on a desktop computer
# A picture that finds no memory is left out of the page and PDFium says nothing. So a page passes only if this much of the
# program's memory was free all the time it was drawn: more than PDFium takes in one piece for any colour picture it unpacks
# whole (under 60,000,000 bytes, its kHugeImageSize; a larger one it reads line by line).
FREE_BYTES = 64 * MIB
START_SECONDS = 60.0  # for the program to be ready, half a second on a quiet server; past that the server is at fault, not the file

# What the two sides say to each other. The server asks: length of the PDF, most pages, long edge of the drawn pages
# (0: count only), then the PDF. The program says READY once, then for each PDF whether it could be read, its pages and
# whether their sizes are usable, and for a drawing each page's width, height and line length, then its dots (0, 0, 0:
# this page cannot be drawn).
READY = b"R"
QUESTION, ANSWER, PAGE = struct.Struct("<QII"), struct.Struct("<?I?"), struct.Struct("<III")

# All the program gets of the server's settings, which hold keys and the database address: what Python needs to start.
PROGRAM_SETTINGS = ("PATH", "SYSTEMROOT", "LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "APPDATA", "HOME",
                    "TEMP", "TMP", "LANG")


class PdfUnreadable(RuntimeError):
    """PDFium cannot open the PDF or draw the page."""


class PdfProgramDied(PdfUnreadable):
    """The program ended in the middle of this PDF: PDFium crashed on it, or it needed more memory than allowed."""


class PdfTooSlow(RuntimeError):
    """The PDF or one page of it took longer than allowed, or no place came free in time."""


class PdfProgramNotStarted(RuntimeError):
    """The server could not start the program or the clock that ends it. That is no fault of the file."""


@dataclass(frozen=True)
class PdfUser:
    """One kind of work that reads PDFs: how much of it runs at once and what each may take."""

    places: threading.BoundedSemaphore
    memory_bytes: int  # of one program; all places together and the server share the container's 2 GiB
    niceness: int  # how far the program steps back for the server and staff, who share one processor with it
    seconds: float  # for all PDFs of one request or analysis
    waiting_counts: bool  # whether waiting for a free place uses up those seconds

    @property
    def leaves_it_to_the_analysis(self) -> bool:
        """Whether a PDF that could not be counted in time passes, for the analysis to check: somebody waits for the answer."""
        return self.waiting_counts


# A save or an upload never waits behind an analysis: each has places of its own.
FOR_A_REQUEST = PdfUser(threading.BoundedSemaphore(2), 192 * MIB, 0, 5.0, True)
FOR_AN_ANALYSIS = PdfUser(threading.BoundedSemaphore(2), 384 * MIB, 10, 180.0, False)


@dataclass(frozen=True)
class PdfCount:
    pages: int
    sizes_are_usable: bool  # not looked at past the most pages asked for


class PdfProgram:
    """One running program and the place it takes, both given back by end()."""

    def __init__(self, user: PdfUser, place_seconds: float | None) -> None:
        if not user.places.acquire(timeout=place_seconds):
            raise PdfTooSlow()
        self._user = user
        self._ended = self._late = False
        try:
            self._process = subprocess.Popen(
                [sys.executable, "-P", str(Path(__file__).resolve()), str(user.memory_bytes), str(user.niceness)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={name: os.environ[name] for name in PROGRAM_SETTINGS if name in os.environ})
        except BaseException as exc:
            user.places.release()
            if isinstance(exc, OSError):
                raise PdfProgramNotStarted() from None
            raise

    @contextlib.contextmanager
    def within(self, seconds: float) -> Iterator[None]:
        """One step of the program: past its time the program is ended, which also ends the read that waits for it."""
        timer = threading.Timer(max(0.0, seconds), self._end_late)
        timer.daemon = True
        try:
            timer.start()
        except RuntimeError:  # the server has no thread left
            raise PdfProgramNotStarted() from None
        try:
            yield
        finally:
            timer.cancel()

    def ask(self, pdf: bytes, max_pages: int, long_edge: int) -> PdfCount:
        with contextlib.suppress(OSError):  # the program ended: reading its answer tells why
            self._process.stdin.write(QUESTION.pack(len(pdf), max_pages, long_edge))
            self._process.stdin.write(pdf)
            self._process.stdin.flush()
        readable, pages, sizes_are_usable = ANSWER.unpack(self.read(ANSWER.size))
        if not readable:
            raise PdfUnreadable()
        return PdfCount(pages, sizes_are_usable)

    def read(self, size: int) -> bytes:
        answer = self._process.stdout.read(size)
        if len(answer) == size:
            return answer
        raise PdfTooSlow() if self._late else PdfProgramDied()

    def _end_late(self) -> None:
        self._late = True
        self._process.kill()

    def end(self) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            self._process.kill()
            with contextlib.suppress(OSError):  # what was still to be written has nobody to read it
                self._process.stdin.close()
            self._process.stdout.close()
            self._process.wait()
        finally:
            self._user.places.release()


class PdfWork:
    """The PDFs of one request or one analysis: the time they may still take, their counts, and the program that counts them.

    Each PDF is counted once, and inside a `with` block all are counted by one program. One that crashes the program or
    takes too long ends it; the next PDF gets a new one.
    """

    def __init__(self, user: PdfUser) -> None:
        self.user = user
        self.seconds_left = user.seconds
        self._known: dict[str, PdfCount | type[Exception]] = {}
        self._counting: PdfProgram | None = None
        self._blocks = 0
        self._lock = threading.RLock()  # the page batches of one analysis check their request at the same time

    def __enter__(self) -> "PdfWork":
        self._lock.acquire()
        self._blocks += 1
        return self

    def __exit__(self, *_exception: Any) -> None:
        self._blocks -= 1
        try:
            if not self._blocks:
                self.end_counting()
        finally:
            self._lock.release()

    def end_counting(self) -> None:
        """Give the place back before other long work; a later count starts a new program."""
        with self._lock:
            program, self._counting = self._counting, None
            if program is not None:
                program.end()

    def count(self, pdf: bytes, max_pages: int) -> PdfCount:
        digest = hashlib.sha256(pdf).hexdigest()
        with self:
            if digest not in self._known:
                self._known[digest] = self._counted(pdf, max_pages)
            known = self._known[digest]
        if isinstance(known, PdfCount):
            return known
        raise known()

    def _counted(self, pdf: bytes, max_pages: int) -> PdfCount | type[Exception]:
        if self._counting is None:
            self._counting = self._started()
        try:
            with self._step(self._counting, COUNT_SECONDS):
                return self._counting.ask(pdf, max_pages, 0)
        except (PdfTooSlow, PdfProgramDied) as exc:
            self.end_counting()
            return type(exc)
        except PdfUnreadable as exc:
            return type(exc)
        except BaseException:
            self.end_counting()  # nobody knows how far the program got
            raise

    @contextlib.contextmanager
    def drawing(self, pdf: bytes, max_pages: int, long_edge: int) -> Iterator["PdfDrawing"]:
        """The PDF open in a program of its own, to take its pages from: a crafted PDF leaves nothing behind for the next."""
        self.end_counting()  # one analysis never holds two places
        program = self._started()
        try:
            with self._step(program, COUNT_SECONDS):
                count = program.ask(pdf, max_pages, long_edge)
            yield PdfDrawing(count.pages, long_edge, program, self._step)
        finally:
            program.end()

    def _started(self) -> PdfProgram:
        if self.seconds_left <= 0:
            raise PdfTooSlow()
        started = time.monotonic()
        try:
            program = PdfProgram(self.user, self.seconds_left if self.user.waiting_counts else None)
            try:
                left = self.seconds_left - (time.monotonic() - started) if self.user.waiting_counts else START_SECONDS
                with program.within(min(START_SECONDS, left)):
                    if program.read(len(READY)) != READY:
                        raise PdfProgramNotStarted()
            except (PdfTooSlow, PdfProgramDied) as exc:
                program.end()
                if isinstance(exc, PdfTooSlow) and left < START_SECONDS:
                    raise
                raise PdfProgramNotStarted() from None
            except BaseException:
                program.end()
                raise
            return program
        finally:
            if self.user.waiting_counts:
                self.seconds_left -= time.monotonic() - started

    @contextlib.contextmanager
    def _step(self, program: PdfProgram, seconds: float) -> Iterator[None]:
        started = time.monotonic()
        try:
            with program.within(min(seconds, self.seconds_left)):
                yield
        finally:
            self.seconds_left -= time.monotonic() - started


class PdfDrawing:
    """One PDF being drawn, page by page. One with no page or more than were asked for has only its count."""

    def __init__(self, page_count: int, long_edge: int, program: PdfProgram, step: Callable[..., Any]) -> None:
        self.page_count = page_count
        self._long_edge = long_edge
        self._program = program
        self._step = step

    def next_page(self) -> Any:
        """The next page as a Pillow image."""
        from PIL import Image

        with self._step(self._program, PAGE_SECONDS):
            width, height, line = PAGE.unpack(self._program.read(PAGE.size))
            # What a crafted PDF makes of the program must not reach further than this page.
            if not (0 < width <= self._long_edge + 1 and 0 < height <= self._long_edge + 1 and 3 * width <= line <= 4 * width + 4):
                raise PdfUnreadable()
            dots = self._program.read(line * height)
        return Image.frombuffer("RGB", (width, height), dots, "raw", "BGR", line, 1)


# The program itself, from here on.


def memory_was_short() -> bool:
    """Whether less than FREE_BYTES was free at any moment so far. Linux keeps the most a program ever held, so memory that
    was given back since does not hide it."""
    try:
        import resource
    except ImportError:
        return False  # Windows: no limit, so nothing is refused
    with open("/proc/self/status", encoding="ascii", errors="replace") as status:
        held = {name: int(size.split()[0]) * 1024 for name, size in (line.split(":", 1) for line in status) if name.startswith("Vm")}
    most_data = held["VmPeak"] - (held["VmSize"] - held["VmData"])  # the limit counts data only, not the program's code
    return most_data + FREE_BYTES > resource.getrlimit(resource.RLIMIT_DATA)[0]


def answer_pdfs(next_pdf: Callable[[], tuple[bytes, int, int]], answer: Callable[..., None]) -> None:
    """Answer one PDF after the other. This is the only place in the app that loads PDFium."""
    import pypdfium2 as pdfium

    def usable(size: Any) -> bool:
        return all(math.isfinite(side) and side > 0 for side in size)

    def answer_one(pdf: bytes, max_pages: int, long_edge: int) -> None:
        document = None
        try:
            document = pdfium.PdfDocument(io.BytesIO(pdf))
            pages = len(document)
            admitted = 1 <= pages <= max_pages
            # The size alone: opening a page to count it would already read everything drawn on it.
            sizes_are_usable = admitted and (long_edge > 0 or all(usable(document.get_page_size(index)) for index in range(pages)))
        except MemoryError:
            raise
        except Exception:
            answer(ANSWER.pack(False, 0, False))
            if document is not None:
                document.close()
            return
        answer(ANSWER.pack(True, pages, sizes_are_usable))
        for index in range(pages if admitted and long_edge else 0):
            bitmap = None
            try:
                page = document[index]
                size = page.get_size()
                if not usable(size):
                    raise ValueError("page size")
                # Without limit_image_cache PDFium keeps every unpacked picture until the page is closed; with it, 100 MiB.
                bitmap = page.render(scale=min(2.5, long_edge / max(size)), rotation=0, limit_image_cache=True)
            except MemoryError:
                raise
            except Exception:
                pass
            if memory_was_short():
                raise MemoryError()
            if bitmap is None:
                answer(PAGE.pack(0, 0, 0))
                break
            answer(PAGE.pack(bitmap.width, bitmap.height, bitmap.stride), bitmap.buffer)
            bitmap.close()
            page.close()
        document.close()

    answer(READY)
    while True:
        answer_one(*next_pdf())


def take_pdfs(source: Any, pdfs: queue.Queue) -> None:
    """Read the server's questions. The input ends when the server does, however it ended, and then so does this program,
    in the middle of a page too."""
    try:
        while True:
            head = source.read(QUESTION.size)
            if len(head) < QUESTION.size:
                break
            length, max_pages, long_edge = QUESTION.unpack(head)
            pdf = source.read(length)
            if len(pdf) < length:
                break
            pdfs.put((pdf, max_pages, long_edge))
            del pdf  # the next one is as large
    finally:
        os._exit(1)


def limit_program(memory_bytes: int, niceness: int) -> None:
    """A small crafted file can unpack to gigabytes: here the program fails, not the server beside it."""
    try:
        import resource
    except ImportError:
        return  # Windows has neither; the app runs there only for development
    os.nice(niceness)
    most = resource.getrlimit(resource.RLIMIT_DATA)[1]
    limit = memory_bytes if most == resource.RLIM_INFINITY else min(memory_bytes, most)
    resource.setrlimit(resource.RLIMIT_DATA, (limit, limit))


def main(memory_bytes: int, niceness: int) -> None:
    limit_program(memory_bytes, niceness)
    pdfs: queue.Queue = queue.Queue()

    def answer(*parts: Any) -> None:
        for part in parts:
            sys.stdout.buffer.write(part)
        sys.stdout.buffer.flush()

    threading.Thread(target=take_pdfs, args=(sys.stdin.buffer, pdfs), daemon=True).start()
    try:
        answer_pdfs(pdfs.get, answer)
    finally:
        os._exit(1)


if __name__ == "__main__":
    main(*map(int, sys.argv[1:]))
