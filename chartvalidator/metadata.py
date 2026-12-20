from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
import json
import math
import ntpath
from pathlib import PurePosixPath
import posixpath
import re
from typing import Any

import yaml

from .inputs import InputError, Member, named
from .songlist_syntax import TOKENS, at_line, decode_text, duplicate_position, repair_difficulties, structure_error, syntax_error


PathPart = str | int
FieldPath = tuple[PathPart, ...]
MISSING = object()
SONGLIST_NAMES = {
    f"{stem}{suffix}" for stem in ("songlist", "slst") for suffix in ("", ".txt", ".json")
}
JSON_MEMBER_START = re.compile(r'"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"[ \t\r\n]*:')
JSON_STRING_OR_COMMENT = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\r\n]*|/\*.*?\*/', re.S)
DIFFICULTY = re.compile(r"(Past|Present|Future|Beyond|Eternal|PST|PRS|FTR|BYD|ETR)\s+(-?\d+)(\+)?", re.I)
LEVELS = {
    "past": 0, "present": 1, "future": 2, "beyond": 3, "eternal": 4,
    "pst": 0, "prs": 1, "ftr": 2, "byd": 3, "etr": 4,
}
REQUIRED_TEXT = ("id", "artist", "bpm", "set", "bg")
SONG_FLAGS = ("world_unlock", "remote_dl")
DIFFICULTY_FLAGS = ("ratingPlus", "audioOverride", "jacketOverride", "hidden_until_unlocked")
SONG_KEYS = set(REQUIRED_TEXT) | set(SONG_FLAGS) | {
    "idx", "title_localized", "purchase", "bpm_base", "audioPreview", "audioPreviewEnd",
    "side", "bg_inverse", "bg_daynight", "date", "version", "difficulties",
    "source_copyright", "source_localized",
}
DIFFICULTY_KEYS = set(DIFFICULTY_FLAGS) | {
    "ratingClass", "chartDesigner", "jacketDesigner", "rating", "rating_plus",
    "title_localized", "artist", "bpm", "bpm_base", "bg", "bg_inverse", "bg_daynight",
    "date", "version",
}


@dataclass(frozen=True)
class Field:
    path: FieldPath
    kind: str
    value: Any
    reason: str


@dataclass(frozen=True)
class Project:
    path: PurePosixPath
    data: dict


def field_name(path: FieldPath) -> str:
    return "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in path).lstrip(".")


class DuplicateKey(ValueError):
    pass


def unique_object(pairs: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKey(key)
        result[key] = value
    return result


def repair_json_delimiter(raw: str, error: json.JSONDecodeError) -> tuple[str, str] | None:
    position = error.pos
    if error.msg == "Expecting ',' delimiter" and JSON_MEMBER_START.match(raw, position):
        return raw[:position] + "," + raw[position:], "补充分隔逗号"
    token = raw[position:position + 1]
    if token == "," and error.msg.startswith("Illegal trailing comma before end of "):
        following = raw[position + 1:].lstrip(" \t\r\n")[:1]
        if following in ("}", "]"):
            return raw[:position] + raw[position + 1:], "移除尾逗号"
    trailing_error = (
        (token == "}" and error.msg == "Expecting property name enclosed in double quotes")
        or (token == "]" and error.msg == "Expecting value")
    )
    if trailing_error:
        previous = raw[:position].rstrip(" \t\r\n")
        if previous.endswith(","):
            comma = len(previous) - 1
            return raw[:comma] + raw[comma + 1:], "移除尾逗号"
    return None


def json_decimals(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, list):
        return [json_decimals(item) for item in value]
    if isinstance(value, dict):
        return {key: json_decimals(item) for key, item in value.items()}
    return value


def decode_songlist(raw: str) -> tuple[dict | list, dict[str, int]]:
    def reject_constant(value: str) -> None:
        pos = next((m.start() for m in TOKENS.finditer(raw) if m[0].startswith(value)), 0)
        raise at_line(raw, pos, f"无效的 JSON 数值 {value}。")

    decoder = json.JSONDecoder(object_pairs_hook=unique_object, parse_constant=reject_constant, parse_float=Decimal)
    repairs: dict[str, int] = {}

    def remove_comment(match):
        chunk = match[0]
        if chunk.startswith('"'):
            return chunk
        repairs["移除 JSON 注释"] = repairs.get("移除 JSON 注释", 0) + 1
        return re.sub(r"[^\r\n]", " ", chunk)

    raw = JSON_STRING_OR_COMMENT.sub(remove_comment, raw)
    start = len(raw) - len(raw.lstrip())
    checked_difficulties = False
    delimiter_repairs = 0
    while True:
        try:
            song, end = decoder.raw_decode(raw, start)
            break
        except DuplicateKey as exc:
            key = exc.args[0]
            raise at_line(raw, duplicate_position(raw, key), f"重复的 JSON 键 {key}。") from exc
        except json.JSONDecodeError as exc:
            if not checked_difficulties:
                checked_difficulties = True
                fixed = repair_difficulties(raw, repairs)
                if fixed != raw:
                    raw = fixed
                    continue
            repair = repair_json_delimiter(raw, exc)
            if repair is None or delimiter_repairs >= 32:
                raise syntax_error(raw, exc) from exc
            raw, description = repair
            repairs[description] = repairs.get(description, 0) + 1
            delimiter_repairs += 1
    tail = raw[end:].strip()
    if tail not in ("", ","):
        raise at_line(raw, raw.index(tail, end), "曲目信息结束后还有多余内容。")
    if not isinstance(song, (dict, list)):
        raise at_line(raw, start, "需要曲目 JSON 对象或曲目列表。")
    if tail == ",":
        repairs["移除尾逗号"] = repairs.get("移除尾逗号", 0) + 1
    return song, repairs


def parse_songlist(raw: str) -> tuple[dict, dict[str, int]]:
    song, repairs = decode_songlist(raw)
    if not isinstance(song, dict):
        raise structure_error(raw, "需要一个单曲 JSON 对象。")
    if "songs" in song:
        songs = song["songs"]
        if not isinstance(songs, list) or len(songs) != 1 or not isinstance(songs[0], dict):
            raise structure_error(raw, "songs 必须恰好包含一个曲目对象。多首曲目请使用「选择曲包 songlist」。", "songs")
        song = songs[0]
    if not any(key in song for key in ("id", "difficulties", "title_localized")):
        raise structure_error(raw, "找不到曲目字段，请检查 id、difficulties 或 title_localized。", "songs")
    return prepare_song(song, repairs), repairs


def prepare_song(song: dict, repairs: dict[str, int]) -> dict:
    variants = song.get("difficulties")
    records = [song, *(item for item in variants if isinstance(item, dict))] if isinstance(variants, list) else [song]
    for item in records:
        if isinstance(value := item.get("version"), Decimal) and value.is_finite():
            item["version"] = str(value)
            repairs["将数字版本号转为字符串"] = repairs.get("将数字版本号转为字符串", 0) + 1
    return json_decimals(song)


def find_songlist(
    members: list[Member], expected_ids: set[str], *, report_missing: bool = True,
) -> tuple[dict | None, list[str]]:
    matches = []
    problems = []
    warnings = []
    for member in members:
        explicit = member.name.casefold() in SONGLIST_NAMES
        if not explicit and member.path.suffix.casefold() not in ("", ".json", ".txt"):
            continue
        try:
            with member.open() as stream:
                data = stream.read()
            raw, utf16 = decode_text(data)
            song, repairs = parse_songlist(raw)
            if utf16:
                repairs["转换 UTF-16 编码"] = 1
        except (UnicodeError, ValueError) as exc:
            if explicit:
                problems.append(f"已找到 songlist，但格式无法解析（{member.path}）：{exc}")
            continue
        song_id = song.get("id")
        linked = isinstance(song_id, str) and song_id.casefold() in expected_ids and "difficulties" in song
        if explicit or linked:
            matches.append((member, song))
            if repairs:
                summary = "、".join(f"{description} {count} 处" for description, count in repairs.items())
                warnings.append(f"{member.path} 的 JSON 格式已修复（{summary}）。")
    if matches:
        if any(song != matches[0][1] for _, song in matches[1:]):
            paths = "、".join(str(member.path) for member, _ in matches)
            raise InputError(f"找到多份内容不同的 songlist：{paths}")
        return matches[0][1], [*warnings, *problems]
    if report_missing and not problems:
        problems.append("未找到 songlist。请谱师随包提供曲目信息。")
    return None, problems


def project_file(members: list[Member]) -> Project | None:
    member = named(members, ["project.arcproj"], "编辑器工程")
    if member is None:
        return None
    try:
        project = yaml.safe_load(member.read_text())
    except (UnicodeError, yaml.YAMLError):
        return None
    return Project(member.path, project) if isinstance(project, dict) and isinstance(project.get("charts"), list) else None


def project_id(project: Project | None) -> str:
    settings = project.data.get("editorSettings") if project else None
    value = settings.get("lastUsedPackageName") if isinstance(settings, dict) else None
    return value.strip() if isinstance(value, str) else ""


def project_path(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return PurePosixPath(value.replace("\\", "/")).name


def match_project(project: Project | None, chart: Member) -> dict:
    if project is None:
        return {}
    expected = chart.path.as_posix().casefold()
    entries = []
    for row in project.data["charts"]:
        name = row.get("chartPath") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name.strip() or ntpath.isabs(name):
            continue
        resolved = posixpath.normpath((project.path.parent / name.replace("\\", "/")).as_posix())
        if resolved.casefold() == expected:
            entries.append(row)
    if len(entries) > 1 and any(entry != entries[0] for entry in entries[1:]):
        raise InputError(f"编辑器工程对 {chart.path} 提供了多份不同信息。")
    return entries[0] if entries else {}


def project_difficulty(row: dict) -> tuple[int, int, bool] | None:
    match = DIFFICULTY.fullmatch(str(row.get("difficulty", "")).strip())
    if match is None:
        return None
    return LEVELS[match[1].casefold()], int(match[2]), bool(match[3])


def project_song(project: Project | None, rows: dict[int, dict]) -> dict:
    song_id = project_id(project)
    song = {"set": "base", "purchase": ""}
    if song_id:
        song["id"] = song_id
    mapping = {
        "composer": "artist", "baseBpm": "bpm_base", "bpmText": "bpm",
        "previewStart": "audioPreview", "previewEnd": "audioPreviewEnd",
    }
    for source, target in mapping.items():
        values = [row[source] for row in rows.values() if source in row]
        if values and all(value == values[0] for value in values):
            song[target] = str(values[0]) if target == "bpm" else values[0]
    titles = {row["title"] for row in rows.values() if isinstance(row.get("title"), str) and row["title"].strip()}
    if len(titles) == 1:
        title = next(iter(titles))
        if title.isascii():
            song["title_localized"] = {"en": title}
    backgrounds = {name for row in rows.values() if (name := project_path(row.get("backgroundPath")))}
    if len(backgrounds) == 1:
        song["bg"] = PurePosixPath(next(iter(backgrounds))).stem
    sides = set()
    for row in rows.values():
        skin = row.get("skin")
        value = str(skin.get("side", "")).casefold() if isinstance(skin, dict) else ""
        if value in ("light", "conflict"):
            sides.add(value)
    if not sides and "bg" in song:
        sides = set(re.findall(r"(?:^|[_-])(light|conflict)(?=$|[_-])", song["bg"], re.I))
    if len(sides) == 1:
        song["side"] = int(next(iter(sides)).casefold() == "conflict")
    return song


def difficulty_metadata(song: dict, levels: set[int], rows: dict[int, dict]) -> None:
    entries = song.setdefault("difficulties", [])
    if not isinstance(entries, list):
        return
    entries[:] = [
        item for item in entries if not isinstance(item, dict)
        or type(item.get("ratingClass")) is not int
        or item["ratingClass"] not in (3, 4)
        or item["ratingClass"] in levels
    ]
    by_level = {
        item["ratingClass"]: item for item in entries
        if isinstance(item, dict) and type(item.get("ratingClass")) is int
    }
    for level in sorted({0, 1, 2} | levels):
        item = by_level.get(level)
        if item is None:
            item = {"ratingClass": level}
            entries.append(item)
        if level not in levels:
            if item.get("rating") is None:
                item["rating"] = 0
            item.setdefault("chartDesigner", "")
            item.setdefault("jacketDesigner", "")
            continue
        row = rows.get(level, {})
        for source, target in (("charter", "chartDesigner"), ("illustrator", "jacketDesigner")):
            if isinstance(row.get(source), str):
                item.setdefault(target, row[source])
        difficulty = project_difficulty(row)
        if difficulty and difficulty[0] == level:
            item.setdefault("rating", difficulty[1])
            if difficulty[2] and "rating_plus" not in item:
                item.setdefault("ratingPlus", True)


def apply_edits(song: dict, edits: dict[FieldPath, Any]) -> dict:
    result = deepcopy(song)
    for path, value in sorted(edits.items(), key=lambda item: len(item[0])):
        parent = result
        for part in path[:-1]:
            if isinstance(part, str) and part not in parent:
                parent[part] = {}
            parent = parent[part]
        parent[path[-1]] = value
    return result


def valid_id(value: object) -> bool:
    if not isinstance(value, str) or not value.strip() or value.endswith((" ", ".")):
        return False
    return not re.search(r'[\\/]', value) and not ntpath.isreserved(value)


def check_song(song: dict, levels: set[int], duration: float) -> tuple[list[Field], list[str]]:
    fields = []
    warnings = []

    def check(obj, key, predicate, kind, reason, prefix=(), *, optional=False):
        value = obj.get(key, MISSING)
        if value is MISSING and optional:
            return
        if value is MISSING or not predicate(value):
            fields.append(Field((*prefix, key), kind, None if value is MISSING else value, reason))

    def text(value):
        return isinstance(value, str)

    def nonempty(value):
        return text(value) and bool(value.strip())

    def integer(value):
        return type(value) is int

    def positive(value):
        return type(value) in (float, int) and value > 0 and (type(value) is int or math.isfinite(value))

    def timestamp(value):
        return integer(value) and value >= 0

    def boolean(value):
        return type(value) is bool

    def version(obj, prefix=(), *, optional=False):
        check(obj, "version", text, "text", "输入任意文本，也可以留空。", prefix, optional=optional)

    def localized(obj, prefix=(), *, optional=False):
        if optional and "title_localized" not in obj:
            return
        titles = obj.get("title_localized")
        if titles is None and "title_localized" not in obj:
            titles = {}
        if not isinstance(titles, dict):
            check(obj, "title_localized", lambda _: False, "json", "输入各语言标题组成的对象。", prefix)
            return
        path = (*prefix, "title_localized")
        check(titles, "en", nonempty, "text", "输入英文标题。", path)
        for lang in sorted(titles.keys() - {"en"}):
            check(titles, lang, text, "text", "输入该语言的标题。", path)

    def backgrounds(obj, prefix=()):
        check(obj, "bg_inverse", nonempty, "text", "输入背景文件名。", prefix, optional=True)
        if "bg_daynight" in obj:
            pair = obj["bg_daynight"]
            if not isinstance(pair, dict):
                check(obj, "bg_daynight", lambda _: False, "json", "输入含 day 和 night 的对象。", prefix)
                return
            for key in ("day", "night"):
                check(pair, key, nonempty, "text", "输入背景文件名。", (*prefix, "bg_daynight"))

    for key in REQUIRED_TEXT:
        predicate = valid_id if key == "id" else nonempty
        reason = "输入可作为 Windows 曲目目录名的 ID。" if key == "id" else "输入非空文本。"
        check(song, key, predicate, "text", reason)
    localized(song)
    version(song)
    backgrounds(song)
    check(song, "purchase", text, "text", "输入购买项 ID，可以留空。")
    check(song, "bpm_base", positive, "number", "输入大于零的基准 BPM。")
    check(song, "side", lambda x: integer(x) and x in range(5), "int", "输入分侧编号 0、1、2、3 或 4。")
    check(song, "date", timestamp, "int", "输入非负 Unix 时间戳，单位为秒。")
    check(song, "idx", integer, "int", "输入整数。", optional=True)
    check(song, "source_copyright", text, "text", "输入来源版权说明。", optional=True)
    if "source_localized" in song:
        source_localized = song["source_localized"]
        check(song, "source_localized", lambda x: isinstance(x, dict), "json", "输入各语言来源组成的对象。")
        if isinstance(source_localized, dict):
            for lang in source_localized:
                check(source_localized, lang, text, "text", "输入该语言的来源名称。", ("source_localized",))
    start = song.get("audioPreview")
    check(song, "audioPreview", lambda x: timestamp(x) and x < duration, "int", f"输入小于 {duration:.2f} 的毫秒值。")
    check(song, "audioPreviewEnd", lambda x: timestamp(x) and 0 < x <= duration
          and (not timestamp(start) or start >= duration or x > start),
          "int", f"输入晚于起点且不超过 {math.floor(duration)} 的毫秒值。")
    for key in SONG_FLAGS:
        check(song, key, boolean, "bool", "选择 true 或 false。", optional=True)
    for key in sorted(song.keys() - SONG_KEYS):
        warnings.append(f"保留扩展字段 {key}，其含义未纳入校验。")

    difficulties = song.get("difficulties")
    if not isinstance(difficulties, list):
        check(song, "difficulties", lambda _: False, "json", "输入难度对象数组。")
        return fields, warnings
    seen = set()
    for index, entry in enumerate(difficulties):
        path = ("difficulties", index)
        if not isinstance(entry, dict):
            fields.append(Field(path, "json", entry, "输入一个难度对象。"))
            continue
        level = entry.get("ratingClass")
        check(entry, "ratingClass", lambda x: integer(x) and x in range(5) and x not in seen,
              "int", "输入唯一的 0–4 难度编号。", path)
        active = integer(level) and level in levels
        if integer(level):
            seen.add(level)
        minimum = 0 if active else -1
        check(entry, "rating", lambda x: integer(x) and x >= minimum, "int", f"输入大于或等于 {minimum} 的整数等级。", path)
        if integer(level) and not active and integer(entry.get("rating")) and entry["rating"] > 0:
            warnings.append(f"{field_name(path)} 声明了等级，但没有对应的 {level}.aff，已改为占位等级 0。")
            entry["rating"] = 0
            for key in ("ratingPlus", "rating_plus"):
                if key in entry:
                    entry[key] = False
        for key in ("chartDesigner", "jacketDesigner"):
            check(entry, key, text, "text", "输入署名，可以留空。", path)
        for key in DIFFICULTY_FLAGS + ("rating_plus",):
            check(entry, key, boolean, "bool", "选择 true 或 false。", path, optional=True)
        if boolean(entry.get("ratingPlus")) and boolean(entry.get("rating_plus")) and entry["ratingPlus"] != entry["rating_plus"]:
            fields.append(Field((*path, "ratingPlus"), "bool", entry["ratingPlus"], "两个加号字段不一致，确认正确值。"))
        for key in ("artist", "bpm", "bg"):
            check(entry, key, nonempty, "text", "输入非空文本。", path, optional=True)
        check(entry, "bpm_base", positive, "number", "输入大于零的基准 BPM。", path, optional=True)
        check(entry, "date", timestamp, "int", "输入非负 Unix 时间戳。", path, optional=True)
        localized(entry, path, optional=True)
        version(entry, path, optional=True)
        backgrounds(entry, path)
        for key in sorted(entry.keys() - DIFFICULTY_KEYS):
            warnings.append(f"保留扩展字段 {field_name((*path, key))}，其含义未纳入校验。")
    return fields, warnings
