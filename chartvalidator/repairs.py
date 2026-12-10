import math
import re

from .metadata import DIFFICULTY_FLAGS, FieldPath, LEVELS, SONG_FLAGS, VERSION, field_name


DEFAULT_PREVIEW_MS = 15_000
MISSING = object()
NUMBER_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
CLOCK_TIME = re.compile(r"(?P<minutes>[0-9]+):(?P<seconds>[0-5]?[0-9])(?:[.](?P<fraction>[0-9]{1,3}))?")
SIDE_NAMES = {"light": 0, "conflict": 1, "colorless": 2, "lephon": 3}
FieldChanges = dict[FieldPath, tuple[object, object]]


def change(obj: dict, key: str, value: object, changes: FieldChanges, prefix: FieldPath = ()) -> None:
    old = obj.get(key, MISSING)
    if type(old) is type(value) and old == value:
        return
    path = (*prefix, key)
    first = changes[path][0] if path in changes else old
    obj[key] = value
    changes[path] = (first, value)


def number(value: object) -> int | float | None:
    if type(value) is int:
        return value
    if type(value) is float:
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        text = value.strip()
        if NUMBER_TEXT.fullmatch(text):
            if "." not in text:
                return int(text)
            result = float(text)
            return result if math.isfinite(result) else None
    return None


def integer(value: object) -> int | None:
    result = number(value)
    if type(result) is int:
        return result
    if type(result) is float and result.is_integer():
        return int(result)
    return None


def boolean(value: object) -> bool | None:
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in ("true", "1", "false", "0"):
            return text in ("true", "1")
    if type(value) is int and value in (0, 1):
        return bool(value)
    return value if type(value) is bool else None


def version_format(value: object) -> str:
    if type(value) is int and value >= 0:
        return str(value)
    if type(value) is float and math.isfinite(value) and value >= 0:
        value = str(value)
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if VERSION.fullmatch(value):
        return value
    prefixed = re.fullmatch(r"[vV]\s*([0-9]+(?:\.[0-9]+)*)", value)
    if prefixed:
        return prefixed[1]
    # A non-version tag can be removed because the target accepts an empty version.
    return ""


def localized_title(obj: dict, prefix: FieldPath, changes: FieldChanges) -> None:
    title = obj.get("title_localized")
    if isinstance(title, str) and title.strip():
        change(obj, "title_localized", {"en": title}, changes, prefix)
    elif isinstance(title, dict) and (not isinstance(title.get("en"), str) or not title["en"].strip()):
        names = [value for key, value in title.items() if key != "en" and isinstance(value, str) and value.strip()]
        if names and all(value == names[0] for value in names):
            change(title, "en", names[0], changes, (*prefix, "title_localized"))


def coerce_fields(song: dict, changes: FieldChanges) -> None:
    def coerce(obj, prefix, flag_keys, integer_keys):
        for key in flag_keys:
            value = boolean(obj.get(key))
            if value is not None:
                change(obj, key, value, changes, prefix)
        for key in integer_keys:
            value = integer(obj.get(key))
            if value is not None:
                change(obj, key, value, changes, prefix)
        value = number(obj.get("bpm_base"))
        if value is not None and value > 0:
            change(obj, "bpm_base", value, changes, prefix)
        bpm = obj.get("bpm")
        if type(bpm) in (int, float) and number(bpm) is not None:
            change(obj, "bpm", str(bpm), changes, prefix)
        if "version" in obj:
            change(obj, "version", version_format(obj["version"]), changes, prefix)
        localized_title(obj, prefix, changes)

    coerce(song, (), SONG_FLAGS, ("date", "idx", "side"))
    side = song.get("side")
    if isinstance(side, str) and side.strip().casefold() in SIDE_NAMES:
        change(song, "side", SIDE_NAMES[side.strip().casefold()], changes)

    difficulties = song.get("difficulties")
    if not isinstance(difficulties, list):
        return
    for index, entry in enumerate(difficulties):
        if not isinstance(entry, dict):
            continue
        prefix = ("difficulties", index)
        coerce(entry, prefix, DIFFICULTY_FLAGS + ("rating_plus",), ("date", "ratingClass", "rating"))
        level = entry.get("ratingClass")
        if isinstance(level, str) and level.strip().casefold() in LEVELS:
            change(entry, "ratingClass", LEVELS[level.strip().casefold()], changes, prefix)
        rating = entry.get("rating")
        plus = re.fullmatch(r"([0-9]+)\s*\+", rating.strip()) if isinstance(rating, str) else None
        if plus and all(entry.get(key, True) is True for key in ("ratingPlus", "rating_plus")):
            change(entry, "rating", int(plus[1]), changes, prefix)
            if "ratingPlus" not in entry and "rating_plus" not in entry:
                change(entry, "ratingPlus", True, changes, prefix)


def fill_missing_fields(song: dict, changes: FieldChanges) -> None:
    for key, value in (("set", "base"), ("purchase", ""), ("version", "")):
        if song.get(key) is None or (key == "set" and song[key] == ""):
            change(song, key, value, changes)
    difficulties = song.get("difficulties")
    if isinstance(difficulties, list):
        for index, entry in enumerate(difficulties):
            if isinstance(entry, dict):
                for key in ("chartDesigner", "jacketDesigner"):
                    if entry.get(key) is None:
                        change(entry, key, "", changes, ("difficulties", index))


def preview_time(value: object) -> int | None:
    if isinstance(value, str):
        clock = CLOCK_TIME.fullmatch(value.strip())
        if clock:
            fraction = int((clock["fraction"] or "").ljust(3, "0"))
            return (int(clock["minutes"]) * 60 + int(clock["seconds"])) * 1000 + fraction
    value = number(value)
    return round(value) if value is not None else None


def repair_preview(song: dict, duration: float, changes: FieldChanges, fallback: dict) -> None:
    limit = math.floor(duration)
    start = preview_time(song.get("audioPreview"))
    end = preview_time(song.get("audioPreviewEnd"))
    preferred_start = preview_time(fallback.get("audioPreview"))
    preferred_end = preview_time(fallback.get("audioPreviewEnd"))
    if start is None and preferred_start is not None and 0 <= preferred_start < limit:
        start = preferred_start
    if end is None and preferred_end is not None and 0 < preferred_end <= limit:
        end = preferred_end
    if end is not None:
        end = min(limit, end) if end > 0 else None
    if start is None or start >= limit:
        start = max(0, end - DEFAULT_PREVIEW_MS) if end is not None else 0
    start = max(0, start)
    if end is None or end <= start:
        end = min(limit, start + DEFAULT_PREVIEW_MS)
    change(song, "audioPreview", start, changes)
    change(song, "audioPreviewEnd", end, changes)


def describe_changes(changes: FieldChanges) -> list[str]:
    messages = []
    for path, (old, new) in changes.items():
        previous = "缺失" if old is MISSING else repr(old)
        messages.append(f"已规范 {field_name(path)}：{previous} → {new!r}。")
    return messages
