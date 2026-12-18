from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass


CHUNKER_VERSION = "section-paragraph-v1"
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_TOKENS = re.compile(r"[\w+#.-]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    index: int
    text: str
    content_hash: str
    character_count: int
    token_count: int
    section_heading: str | None
    source_locator: str


class DeterministicChunker:
    version = CHUNKER_VERSION

    def __init__(self, *, target_chars: int = 1500, overlap_chars: int = 200) -> None:
        if isinstance(target_chars, bool) or target_chars < 100:
            raise ValueError("target_chars must be at least 100")
        if isinstance(overlap_chars, bool) or not 0 <= overlap_chars < target_chars:
            raise ValueError("overlap_chars must be nonnegative and below target_chars")
        self.target_chars = target_chars
        self.overlap_chars = overlap_chars

    @property
    def config(self) -> dict[str, int]:
        return {"target_chars": self.target_chars, "overlap_chars": self.overlap_chars}

    def chunk(self, text: str) -> tuple[ChunkDraft, ...]:
        normalized = _normalize(text)
        if not normalized:
            return ()
        sections = _sections(normalized)
        pieces: list[tuple[str | None, str]] = []
        for heading, paragraphs in sections:
            for paragraph in paragraphs:
                if len(paragraph) <= self.target_chars:
                    pieces.append((heading, paragraph))
                else:
                    pieces.extend((heading, part) for part in self._split_long(paragraph))

        grouped: list[tuple[str | None, str]] = []
        current_heading: str | None = None
        current = ""
        for heading, piece in pieces:
            separator = "\n\n" if current else ""
            if current and (heading != current_heading or len(current) + len(separator) + len(piece) > self.target_chars):
                grouped.append((current_heading, current))
                overlap = _safe_overlap(current, self.overlap_chars)
                current = overlap
                current_heading = heading
                separator = "\n\n" if current else ""
            if not current:
                current_heading = heading
            current = f"{current}{separator}{piece}".strip()
        if current:
            grouped.append((current_heading, current))

        return tuple(
            ChunkDraft(
                index=index,
                text=value,
                content_hash=hashlib.sha256(value.encode("utf-8")).hexdigest(),
                character_count=len(value),
                token_count=len(_TOKENS.findall(value)),
                section_heading=heading,
                source_locator=(f'"{heading}" / chunk {index + 1}' if heading else f"chunk {index + 1}"),
            )
            for index, (heading, value) in enumerate(grouped)
        )

    def _split_long(self, paragraph: str) -> tuple[str, ...]:
        sentences = re.split(r"(?<=[.!?])\s+", paragraph)
        output: list[str] = []
        current = ""
        for sentence in sentences:
            while len(sentence) > self.target_chars:
                cut = sentence.rfind(" ", 0, self.target_chars + 1)
                cut = cut if cut > 0 else self.target_chars
                prefix, sentence = sentence[:cut].strip(), sentence[cut:].strip()
                if current:
                    output.append(current)
                    current = ""
                output.append(prefix)
            candidate = f"{current} {sentence}".strip()
            if current and len(candidate) > self.target_chars:
                output.append(current)
                current = sentence
            else:
                current = candidate
        if current:
            output.append(current)
        return tuple(output)


def _normalize(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("document text must be text")
    value = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines = [line.rstrip() for line in value.split("\n")]
    return "\n".join(lines).strip()


def _sections(text: str) -> tuple[tuple[str | None, tuple[str, ...]], ...]:
    result: list[tuple[str | None, tuple[str, ...]]] = []
    heading: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        paragraphs = tuple(" ".join(part.split()) for part in re.split(r"\n\s*\n", body) if part.strip())
        if paragraphs:
            result.append((heading, paragraphs))
        buffer = []

    for line in text.split("\n"):
        match = _HEADING.match(line)
        if match:
            flush()
            heading = " ".join(match.group(1).split())[:300]
        else:
            buffer.append(line)
    flush()
    return tuple(result)


def _safe_overlap(text: str, maximum: int) -> str:
    if maximum == 0 or not text:
        return ""
    tail = text[-maximum:]
    first_space = tail.find(" ")
    return tail[first_space + 1 :].strip() if first_space >= 0 else tail.strip()


__all__ = ["CHUNKER_VERSION", "ChunkDraft", "DeterministicChunker"]
