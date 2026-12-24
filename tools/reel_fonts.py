"""What reel needs to know about a font file: its name for libass, its line height, and which characters it has."""
from __future__ import annotations

import struct
from pathlib import Path


class FontError(Exception):
    pass


class Font:
    def __init__(self, path: Path, any_weight: bool = False) -> None:
        self.path, self.any_weight = path, any_weight  # any_weight: the caller sets the weight of a variable font himself
        try:
            self._read(path.read_bytes())
        except (struct.error, IndexError, KeyError) as e:
            raise FontError(f"{path}: not a TrueType or OpenType font that reel can read ({type(e).__name__})") from e

    def _read(self, d: bytes) -> None:
        start = struct.unpack_from(">I", d, 12)[0] if d[:4] == b"ttcf" else 0  # a collection: use its first font
        count = struct.unpack_from(">H", d, start + 4)[0]
        tables = {}
        for i in range(count):
            tag, _, offset, length = struct.unpack_from(">4sIII", d, start + 12 + 16 * i)
            tables[tag] = (offset, length)
        if b"fvar" in tables and not self.any_weight:
            raise FontError(f"{self.path}: a variable font; use a file with one fixed weight (a \"static\" font), "
                            "or every computer may draw another weight")
        upem = struct.unpack_from(">H", d, tables[b"head"][0] + 18)[0]
        ascent, descent = struct.unpack_from(">HH", d, tables[b"OS/2"][0] + 74)
        # libass takes the font size as the height of a line, not of a character.
        self.line = (ascent + descent) / upem
        self.name = self._name(d, tables[b"name"][0])
        self.chars = self._cmap(d, tables[b"cmap"][0])

    def _name(self, d: bytes, at: int) -> str:
        count, storage = struct.unpack_from(">HH", d, at + 2)
        found = {}
        for i in range(count):
            platform, _, _, name_id, length, offset = struct.unpack_from(">6H", d, at + 6 + 12 * i)
            raw = d[at + storage + offset:at + storage + offset + length]
            if name_id in (4, 6):
                found.setdefault(name_id, raw.decode("utf-16-be" if platform in (0, 3) else "latin-1", "replace"))
        # the PostScript name belongs to one weight of one family
        name = found.get(6) or found.get(4)
        if not name:
            raise FontError(f"{self.path}: the font has no name inside")
        return name

    @staticmethod
    def _cmap(d: bytes, at: int) -> set[int]:
        chars: set[int] = set()
        for i in range(struct.unpack_from(">H", d, at + 2)[0]):
            platform, _, offset = struct.unpack_from(">HHI", d, at + 4 + 8 * i)
            if platform not in (0, 3):
                continue
            t = at + offset
            kind = struct.unpack_from(">H", d, t)[0]
            if kind == 12:
                for g in range(struct.unpack_from(">I", d, t + 12)[0]):
                    first, last, _ = struct.unpack_from(">III", d, t + 16 + 12 * g)
                    chars.update(range(first, last + 1))
            elif kind == 4:
                n = struct.unpack_from(">H", d, t + 6)[0] // 2
                ends = struct.unpack_from(f">{n}H", d, t + 14)
                starts = struct.unpack_from(f">{n}H", d, t + 16 + 2 * n)
                deltas = struct.unpack_from(f">{n}H", d, t + 16 + 4 * n)
                base = t + 16 + 6 * n
                offsets = struct.unpack_from(f">{n}H", d, base)
                for k, (a, b, delta, off) in enumerate(zip(starts, ends, deltas, offsets)):
                    for c in range(a, min(b, 0xFFFE) + 1):
                        glyph = c + delta
                        if off:
                            glyph = struct.unpack_from(">H", d, base + 2 * k + off + 2 * (c - a))[0]
                            glyph = glyph and glyph + delta
                        if glyph & 0xFFFF:
                            chars.add(c)
        return chars

    def missing(self, text: str) -> str:
        return "".join(dict.fromkeys(c for c in text if not c.isspace() and ord(c) not in self.chars))
