"""Compare one render A/B scene's captures from the base tree and from HEAD.

Pure: no PNG decoding, git, subprocess or engine. tools/render_ab.py decodes
each side's PNGs into `Raster`s and loads each side's drained contact
streams, then hands them here (render-thread plan Task 8, spec section 7
stage 4).

Images: a pixel differs when any RGBA channel differs. With a tolerance N a
pixel whose largest channel delta is <= N still counts as differing (every
one is listed) but does not fail the image.

Contacts: {frame: {stream: [record, ...]}}, a stream being "minors" or
"rockfield". An absent frame or stream equals an empty one. A frame whose
two lists hold the same records in another order is an ORDERING-ONLY
difference: still a difference, but named apart, because the spec allows a
documented ordering change.

Sanity gates (NO SIGNAL, exit 2): identical captures prove nothing when
nothing was captured. A frame that is one uniform colour on both sides, a
zero-size image, or a scene flagged expect_contacts in which neither side
drained a single contact, makes the scene NO SIGNAL, not identical. Every
frame's distinct-colour count is reported.
"""
import json
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Raster:
    width: int
    height: int
    rgba: bytes  # width * height * 4 bytes, rows top to bottom


@dataclass(frozen=True)
class PixelDiff:
    x: int
    y: int
    base: tuple
    head: tuple

    @property
    def delta(self) -> int:
        return max(abs(a - b) for a, b in zip(self.base, self.head))


@dataclass
class ImageDiff:
    frame: int
    # identical | within tolerance | differs | size mismatch
    # | missing in base | missing in HEAD | missing in both
    # | uniform (one colour on both sides) | empty image (zero size)
    status: str
    first: "PixelDiff | None" = None
    first_over: "PixelDiff | None" = None
    differing: int = 0
    over_tolerance: int = 0
    max_delta: int = 0
    pixels: list = field(default_factory=list)
    base_size: "tuple | None" = None
    head_size: "tuple | None" = None
    distinct_base: int = 0  # distinct RGBA colours in the frame
    distinct_head: int = 0


@dataclass
class ContactDiff:
    status: str  # identical | ordering only | differs
    first: "dict | None" = None
    ordering: list = field(default_factory=list)
    differing: list = field(default_factory=list)
    base_total: int = 0
    head_total: int = 0


@dataclass
class SceneResult:
    scene: str
    # identical | within tolerance | ordering only | differs | no signal
    # | error | unsupported
    status: str
    images: list = field(default_factory=list)
    contacts: "ContactDiff | None" = None
    error: "str | None" = None
    side: "str | None" = None  # which side failed: base | HEAD
    reason: "str | None" = None  # why a scene is unsupported
    no_signal: list = field(default_factory=list)  # why it proves nothing


def _size(r):
    return None if r is None else (r.width, r.height)


def _distinct(r):
    if r is None or not r.rgba:
        return 0
    return len(set(memoryview(r.rgba).cast("I")))


def compare_image(frame, base, head, tolerance=0) -> ImageDiff:
    d = ImageDiff(frame, "identical", base_size=_size(base),
                  head_size=_size(head), distinct_base=_distinct(base),
                  distinct_head=_distinct(head))
    if base is None or head is None:
        d.status = ("missing in both" if base is None and head is None else
                    "missing in base" if base is None else "missing in HEAD")
        return d
    if 0 in d.base_size or 0 in d.head_size:
        d.status = "empty image"
        return d
    if d.base_size != d.head_size:
        d.status = "size mismatch"
        return d
    if d.distinct_base == 1 and d.distinct_head == 1:
        d.status = "uniform"
        return d
    if base.rgba == head.rgba:
        return d
    stride = base.width * 4
    for y in range(base.height):
        row = slice(y * stride, (y + 1) * stride)
        b_row, h_row = base.rgba[row], head.rgba[row]
        if b_row == h_row:
            continue
        for x in range(base.width):
            b_px = tuple(b_row[x * 4:x * 4 + 4])
            h_px = tuple(h_row[x * 4:x * 4 + 4])
            if b_px == h_px:
                continue
            p = PixelDiff(x, y, b_px, h_px)
            d.pixels.append(p)
            d.max_delta = max(d.max_delta, p.delta)
            if d.first is None:
                d.first = p
            if p.delta > tolerance:
                d.over_tolerance += 1
                if d.first_over is None:
                    d.first_over = p
    d.differing = len(d.pixels)
    d.status = "differs" if d.over_tolerance else "within tolerance"
    return d


def _canon(rec):
    return json.dumps(rec, sort_keys=True)


def _streams(side, frame):
    return side.get(frame) or {}


def _total(side):
    return sum(len(v) for streams in side.values() for v in streams.values())


def compare_contacts(base, head) -> ContactDiff:
    d = ContactDiff("identical", base_total=_total(base),
                    head_total=_total(head))
    for frame in sorted(set(base) | set(head)):
        b_streams, h_streams = _streams(base, frame), _streams(head, frame)
        for stream in sorted(set(b_streams) | set(h_streams)):
            b = list(b_streams.get(stream) or [])
            h = list(h_streams.get(stream) or [])
            if b == h:
                continue
            same_set = sorted(map(_canon, b)) == sorted(map(_canon, h))
            kind = "ordering" if same_set else "content"
            (d.ordering if same_set else d.differing).append((frame, stream))
            if d.first is None:
                i = next((i for i, (x, y) in enumerate(zip(b, h)) if x != y),
                         min(len(b), len(h)))
                d.first = {"frame": frame, "stream": stream, "index": i,
                           "base": b[i] if i < len(b) else None,
                           "head": h[i] if i < len(h) else None,
                           "kind": kind}
    if d.differing:
        d.status = "differs"
    elif d.ordering:
        d.status = "ordering only"
    return d


_NO_SIGNAL_IMAGES = ("uniform", "empty image")


def compare_scene(scene, base_images, head_images, base_contacts,
                  head_contacts, tolerance=0, frames=None,
                  expect_contacts=False) -> SceneResult:
    wanted = set(base_images) | set(head_images) | set(frames or ())
    images = [compare_image(f, base_images.get(f), head_images.get(f),
                            tolerance) for f in sorted(wanted)]
    contacts = compare_contacts(base_contacts, head_contacts)
    no_signal = ["image frame %d: %s" % (i.frame, i.status) for i in images
                 if i.status in _NO_SIGNAL_IMAGES]
    if expect_contacts and contacts.base_total == contacts.head_total == 0:
        no_signal.append("no contacts drained on either side "
                         "(the scene expects contacts)")
    statuses = {i.status for i in images}
    if no_signal:
        status = "no signal"
    elif (statuses - {"identical", "within tolerance"}
            or contacts.status == "differs"):
        status = "differs"
    elif contacts.status == "ordering only":
        status = "ordering only"
    elif "within tolerance" in statuses:
        status = "within tolerance"
    else:
        status = "identical"
    return SceneResult(scene, status, images=images, contacts=contacts,
                       no_signal=no_signal)


TAIL_LINES = 15


def _pixel(p):
    return "(%d, %d): base %s HEAD %s" % (p.x, p.y, p.base, p.head)


def _image_lines(i, tolerance):
    head = "image frame %d: %s, distinct colours base %d HEAD %d" % (
        i.frame, i.status, i.distinct_base, i.distinct_head)
    if i.status == "size mismatch":
        return [head + ", size base %s HEAD %s" % (i.base_size, i.head_size)]
    if i.first is None:
        return [head]
    out = [head + "; %d pixels differ (max channel delta %d, %d over "
           "tolerance %d)" % (i.differing, i.max_delta, i.over_tolerance,
                              tolerance),
           "    first differing pixel " + _pixel(i.first)]
    if i.first_over is not None and i.first_over != i.first:
        out.append("    first pixel over tolerance " + _pixel(i.first_over))
    return out


def _contact_lines(c):
    if c is None or c.status == "identical":
        return []
    f = c.first
    out = ["contacts: %s; first difference (%s) at frame %d, %s[%d]"
           % (c.status, f["kind"], f["frame"], f["stream"], f["index"]),
           "    base %s" % json.dumps(f["base"], sort_keys=True),
           "    HEAD %s" % json.dumps(f["head"], sort_keys=True)]
    if c.differing:
        out.append("contacts: %d frame streams differ in content"
                   % len(c.differing))
    if c.ordering:
        out.append("contacts: ordering-only differences at "
                   + ", ".join("frame %d (%s)" % fs for fs in c.ordering))
    return out


def format_report(results, tolerance=0, notes=()) -> str:
    lines = list(notes)
    lines.append("tolerance: %d%s" % (
        tolerance, " (pixel-exact)" if tolerance == 0 else
        " (largest channel delta a pixel may have and still pass)"))
    for r in results:
        if r.status == "unsupported":
            lines.append("%s: UNSUPPORTED: %s" % (r.scene, r.reason))
            continue
        if r.status == "error":
            lines.append("%s: error%s" % (
                r.scene, " (%s)" % r.side if r.side else ""))
            for t in (r.error or "").splitlines()[-TAIL_LINES:]:
                lines.append("    " + t)
            continue
        c = r.contacts
        lines.append("%s: %s (%d frames; contacts base %d, HEAD %d)" % (
            r.scene, "NO SIGNAL" if r.status == "no signal" else r.status,
            len(r.images), c.base_total if c else 0, c.head_total if c else 0))
        for t in r.no_signal:
            lines.append("    no signal: " + t)
        for i in r.images:
            lines.extend("    " + t for t in _image_lines(i, tolerance))
        lines.extend("    " + t for t in _contact_lines(c))
    return "\n".join(lines) + "\n"


def exit_code(results) -> int:
    if any(r.status in ("error", "no signal") for r in results):
        return 2
    if any(r.status in ("differs", "ordering only") for r in results):
        return 1
    return 0
