from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
from io import BytesIO
import math
from pathlib import Path, PurePosixPath
import re
import stat
from typing import BinaryIO
from zipfile import BadZipFile, ZipFile

from PIL import Image, UnidentifiedImageError
from tinytag import TinyTag, TinyTagException


class InputError(ValueError):
    pass


@dataclass(frozen=True)
class Member:
    path: PurePosixPath
    open: Callable[[], BinaryIO]

    @property
    def name(self) -> str:
        return self.path.name

    def read_text(self) -> str:
        with self.open() as stream:
            return stream.read().decode("utf-8-sig")


def ignored(path: PurePosixPath) -> bool:
    return any(part.startswith(".") or part.casefold() == "__macosx" for part in path.parts)


@contextmanager
def members_of(source: Path) -> Iterator[list[Member]]:
    if source.is_dir():
        resolved = source.resolve()
        members = [
            Member(relative, lambda file=file: file.open("rb"))
            for file in source.rglob("*")
            if not ignored(relative := PurePosixPath(file.relative_to(source).as_posix()))
            and not file.is_symlink() and file.is_file()
            and file.resolve().is_relative_to(resolved)
        ]
        yield members
        return
    if not source.is_file() or source.suffix.casefold() != ".zip":
        raise InputError("请放入包含 Arcaea 谱面的 ZIP 或曲目文件夹。")
    try:
        archive = ZipFile(source)
    except (OSError, BadZipFile) as exc:
        raise InputError("无法读取这个 ZIP，请检查压缩包是否损坏。") from exc
    with archive:
        members = []
        for item in archive.infolist():
            if item.is_dir():
                continue
            path = PurePosixPath(item.filename.replace("\\", "/"))
            mode = item.external_attr >> 16
            if not path.parts or path.is_absolute() or ".." in path.parts or ":" in path.parts[0] or stat.S_ISLNK(mode):
                raise InputError(f"ZIP 含有无效的成员路径 {item.filename}")
            if not ignored(path):
                members.append(Member(path, lambda item=item: archive.open(item)))
        yield members


def distinct(candidates: list[Member], label: str) -> Member | None:
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    fingerprints = set()
    for member in candidates:
        with member.open() as stream:
            fingerprints.add(hashlib.file_digest(stream, "sha256").digest())
    if len(fingerprints) != 1:
        paths = "、".join(member.path.as_posix() for member in candidates)
        raise InputError(f"{label}有多个不同的候选文件：{paths}")
    return candidates[0]


def nearby(members: list[Member], parent: PurePosixPath) -> list[Member]:
    parents = (parent, *parent.parents)
    return [member for member in members if member.path.parent in parents]


def named(members: list[Member], filenames: list[str], label: str) -> Member | None:
    for filename in filenames:
        matches = [member for member in members if member.name.casefold() == filename.casefold()]
        if matches:
            return distinct(matches, label)
    return None


AFF_TIMING = re.compile(r"timing\(\s*-?\d+\s*,\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*,\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*\)\s*;")
AFF_STATEMENT = re.compile(r"(?:[A-Za-z_]\w*)?\([^(){};]*\)(?:\[[^\[\]{};]*\])?\s*;")
AFF_GROUP = re.compile(r"timinggroup\([^{};]*\)\s*\{")
AFF_TAP = re.compile(r"\barctap\(\s*-?\d+\s*\)")


def wav_effect(line: str) -> str | None:
    if line.startswith("arc("):
        args = line[4:].partition(")")[0].split(",")
        if len(args) == 10:
            sound = args[8].strip()
            if sound.casefold().endswith(("_wav", ".wav")):
                return sound
    return None


def aff_events(body: list[str]) -> set[str] | None:
    """Return referenced WAV names, or None for invalid AFF event structure."""
    sounds = set()
    depth = 0
    has_timing = False
    for line in body:
        if line.startswith("//"):
            continue
        if AFF_GROUP.fullmatch(line):
            depth += 1
        elif line in ("}", "};"):
            depth -= 1
            if depth < 0:
                return None
        elif AFF_STATEMENT.fullmatch(line):
            has_timing |= bool(AFF_TIMING.fullmatch(line))
            if sound := wav_effect(line):
                sounds.add(sound[:-4] + ".wav")
        else:
            return None
    return sounds if has_timing and depth == 0 else None


def parse_aff(member: Member) -> set[str] | None:
    try:
        lines = member.read_text().splitlines()
        separator = next(index for index, line in enumerate(lines) if line.strip() == "-")
    except (UnicodeError, StopIteration):
        return None
    header = [line.strip() for line in lines[:separator] if line.strip()]
    if not any(re.fullmatch(r"AudioOffset\s*:\s*[+-]?\d+", line) for line in header):
        return None
    if any(":" not in line for line in header):
        return None
    body = [line.strip() for line in lines[separator + 1:] if line.strip()]
    return aff_events(body)


def default_tap_sounds(member: Member) -> tuple[Member, set[str], int]:
    """Rewrite only the sound field of validated arcs with taps, retaining BOM and line endings."""
    with member.open() as stream:
        lines = stream.read().decode("utf-8").splitlines(keepends=True)
    remaining = set()
    converted = 0
    start = next(i for i, line in enumerate(lines) if line.strip() == "-") + 1
    for i in range(start, len(lines)):
        line = lines[i]
        sound = wav_effect(line.lstrip())
        if not sound:
            continue
        taps = AFF_TAP.findall(line.partition(")")[2])
        if not taps:
            remaining.add(sound[:-4] + ".wav")
            continue
        fields = line.split(",", 9)
        fields[8] = fields[8].replace(sound, "none")
        lines[i] = ",".join(fields)
        converted += len(taps)
    if not converted:
        return member, remaining, 0
    data = "".join(lines).encode("utf-8")
    return Member(member.path, lambda: BytesIO(data)), remaining, converted


def chart_files(members: list[Member]) -> dict[Member, set[str]]:
    candidates = [member for member in members if member.path.suffix.casefold() == ".aff"]
    charts = {member: sounds for member in candidates if (sounds := parse_aff(member)) is not None}
    if not charts:
        details = " 格式有问题的文件：" + "、".join(str(member.path) for member in candidates) if candidates else ""
        raise InputError("这里没有找到可识别的 Arcaea 谱面，请放入含有效 .aff 的 ZIP 或曲目文件夹。" + details)
    if len({member.path.parent for member in charts}) > 1:
        raise InputError("找到多个谱面目录，请按单首曲目分别拖入。")
    parent = next(iter(charts)).path.parent
    active = [member for member in candidates if member.path.parent == parent]
    beyond = next((member for member in active if member.name.casefold() == "3.aff"), None)
    eternal = next((member for member in active if member.name.casefold() == "4.aff"), None)
    if beyond and eternal:
        raise InputError(f"官壳的 Beyond 与 Eternal 互斥，同时发现 {beyond.path} 和 {eternal.path}。")
    malformed = [member for member in active if member not in charts]
    if malformed:
        raise InputError("以下 .aff 内容无法识别：" + "、".join(str(member.path) for member in malformed))
    return charts


def audio_duration(member: Member) -> float:
    invalid = f"{member.path} 不是有效的 Ogg Vorbis 音频。"
    try:
        with member.open() as stream:
            header = stream.read(27)
            if len(header) != 27 or not header.startswith(b"OggS\x00") or not header[5] & 2:
                raise InputError(invalid)
            segments = stream.read(header[26])
            if not segments or segments[0] < 30 or stream.read(7) != b"\x01vorbis":
                raise InputError(invalid)
            stream.seek(0)
            duration = TinyTag.get(file_obj=stream, tags=False).duration
    except (TinyTagException, OSError) as exc:
        raise InputError(invalid) from exc
    if duration is None or not math.isfinite(duration) or duration <= 0:
        raise InputError(invalid)
    return duration * 1000


@contextmanager
def decoded_image(member: Member) -> Iterator[Image.Image]:
    try:
        with member.open() as stream, Image.open(stream) as image:
            image.load()
            yield image
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise InputError(f"{member.path} 不是有效的图片。") from exc


def verify_image(member: Member) -> None:
    with decoded_image(member):
        pass


def jpeg_cover(member: Member) -> Member:
    with decoded_image(member) as image:
        if image.format == "JPEG":
            return member
        if image.format != "PNG" or getattr(image, "is_animated", False):
            raise InputError(f"{member.path} 的实际格式为 {image.format}，曲绘需要 JPEG 或静态 PNG。")
        with image.convert("RGBA") as rgba, Image.new("RGB", image.size, "white") as canvas, BytesIO() as buffer:
            canvas.paste(rgba, mask=rgba.getchannel("A"))
            canvas.save(buffer, format="JPEG", quality=95, subsampling=0)
            data = buffer.getvalue()
    return Member(member.path, lambda: BytesIO(data))
