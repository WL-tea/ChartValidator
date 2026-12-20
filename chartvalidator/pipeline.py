from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import shutil
import tempfile
from typing import Any
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from .catalog import Catalog
from .inputs import (
    InputError, Member, audio_duration, chart_files, default_tap_sounds, distinct, jpeg_cover, members_of,
    named, nearby, verify_image,
)
from .metadata import (
    Field, FieldPath, Project, apply_edits, check_song, difficulty_metadata, find_songlist, match_project,
    project_difficulty, project_file, project_id, project_path, project_song, valid_id,
)
from .repairs import FieldChanges, coerce_fields, describe_changes, fill_missing_fields, repair_preview

COVER_SUFFIXES = (".jpg", ".jpeg", ".png")
SMALL_COVER_STEMS = ("base_256", "1080_base_256", "base256", "1080_base256")


@dataclass
class Result:
    status: str
    title: str
    messages: list[str] = field(default_factory=list)
    fields: list[Field] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    output: Path | None = None
    sources: dict[FieldPath, str] = field(default_factory=dict)
    candidates: list[int] = field(default_factory=list)
    catalog_index: int | None = None
    converted_taps: dict[int, int] = field(default_factory=dict)


def assign_charts(charts: list[Member], project: Project | None, song: dict | None) -> tuple[dict[int, Member], dict[int, dict]]:
    grouped: dict[int, list[Member]] = {}
    missing = []
    for chart in charts:
        stem = chart.path.stem
        if stem in ("0", "1", "2", "3", "4"):
            grouped.setdefault(int(stem), []).append(chart)
            continue
        difficulty = project_difficulty(match_project(project, chart))
        if difficulty:
            grouped.setdefault(difficulty[0], []).append(chart)
        else:
            missing.append(chart)
    if missing:
        entries = song.get("difficulties") if song else None
        possibilities = {
            item["ratingClass"] for item in entries
            if isinstance(item, dict) and type(item.get("ratingClass")) is int and item["ratingClass"] in range(5)
            and type(item.get("rating")) is int and item["rating"] > 0
        } if isinstance(entries, list) else set()
        if len(charts) == 1 and len(possibilities) == 1:
            grouped[next(iter(possibilities))] = missing
        else:
            raise InputError("无法确定谱面的难度编号：" + "、".join(str(chart.path) for chart in missing))
    selected = {level: distinct(items, f"难度 {level}") for level, items in grouped.items()}
    if 3 in selected and 4 in selected:
        raise InputError(f"官壳的 Beyond 与 Eternal 互斥，同时发现 {selected[3].path} 和 {selected[4].path}。")
    rows = {level: match_project(project, chart) for level, chart in selected.items()}
    return selected, rows


def by_extension(members: list[Member], suffix: str, label: str, excluded: set[str] | None = None) -> Member | None:
    return distinct([
        member for member in members
        if member.path.suffix.casefold() == suffix and member.name.casefold() not in (excluded or ())
    ], label)


def hints(rows: dict[int, dict], key: str) -> list[str]:
    return sorted({hint for row in rows.values() if (hint := project_path(row.get(key)))})


def cover_names(*stems: str) -> list[str]:
    return [f"{stem}{suffix}" for suffix in COVER_SUFFIXES for stem in dict.fromkeys(stems)]


def cover_pair(cover: Member | None, thumb: Member | None, messages: list[str]) -> tuple[Member, Member]:
    if cover is None or thumb is None or cover.path == thumb.path:
        image = jpeg_cover(cover or thumb)
        return image, image
    failures = []
    images = []
    for member in (cover, thumb):
        try:
            images.append(jpeg_cover(member))
        except InputError as exc:
            images.append(None)
            failures.append(str(exc))
    main, small = images
    if main is None and small is None:
        raise InputError(" ".join(failures))
    if failures:
        good = main or small
        messages.append(f"{failures[0]} 已使用 {good.path} 补齐曲绘。")
        return main or good, small or good
    return main, small


def references(song: dict, rows: dict[int, dict]) -> set[str]:
    values = set(hints(rows, "backgroundPath"))
    entries = song.get("difficulties", [])
    objects = [song, *(entry for entry in entries if isinstance(entry, dict))] if isinstance(entries, list) else [song]
    for item in objects:
        for key in ("bg", "bg_inverse"):
            if isinstance(item.get(key), str):
                values.add(item[key])
        pair = item.get("bg_daynight")
        if isinstance(pair, dict):
            values.update(value for value in pair.values() if isinstance(value, str))
    return {name.casefold() for name in values}


def media_files(
    members: list[Member], rows: dict[int, dict], song: dict, messages: list[str],
) -> tuple[dict[str, Member], float]:
    background_refs = references(song, rows)
    audio = named(members, ["base.ogg"], "曲目音频")
    if audio is None:
        audio = distinct([
            member for member in members if member.name.casefold() in {name.casefold() for name in hints(rows, "audioPath")}
        ], "工程音频")
    if audio is None:
        audio = by_extension(members, ".ogg", "曲目音频", {f"{level}.ogg" for level in range(5)})
    if audio is None:
        other_audio = [str(item.path) for item in members if item.path.suffix.casefold() in (".wav", ".mp3", ".flac", ".m4a")]
        reason = "，找到其他音频格式：" + "、".join(other_audio) if other_audio else ""
        raise InputError("缺少曲目音频 base.ogg" + reason + "。")

    cover = named(members, cover_names("base", "1080_base"), "主曲绘")
    if cover is None:
        cover = distinct([
            member for member in members if member.name.casefold() in {name.casefold() for name in hints(rows, "jacketPath")}
        ], "工程曲绘")
    if cover is None:
        excluded = {
            member.name.casefold() for member in members
            if member.name.casefold() in background_refs
            or member.path.stem.casefold() in background_refs
            or member.path.stem.casefold().endswith("_256")
            or member.path.stem.casefold() in SMALL_COVER_STEMS
            or member.path.stem.removeprefix("1080_") in ("0", "1", "2", "3", "4")
        }
        for suffix in COVER_SUFFIXES:
            cover = by_extension(members, suffix, "主曲绘", excluded)
            if cover is not None:
                break
    small_stems = (*SMALL_COVER_STEMS, f"{cover.path.stem}_256") if cover is not None else SMALL_COVER_STEMS
    thumb = named(members, cover_names(*small_stems), "小图")
    if cover is None and thumb is None:
        raise InputError("缺少曲绘，请提供 JPEG 或静态 PNG。")
    main, small = cover_pair(cover, thumb, messages)
    return {"base.ogg": audio, "base.jpg": main, "base_256.jpg": small}, audio_duration(audio)


def extend_media(
    files: dict[str, Member], members: list[Member], song: dict, rows: dict[int, dict], levels: set[int], messages: list[str],
) -> None:
    background_refs = references(song, rows)
    names = {
        item.name for item in members if item.path.suffix.casefold() in (".jpg", ".jpeg", ".png", ".webp")
        and (item.name.casefold() in background_refs or item.path.stem.casefold() in background_refs)
    }
    for name in sorted(names):
        if not valid_id(name):
            raise InputError(f"背景图文件名在 Windows 上无效：{name}")
        member = named(members, [name], "背景图")
        collision = next((key for key in files if key.casefold() == name.casefold()), None)
        if collision is not None:
            if files[collision].path != member.path:
                distinct([files[collision], member], f"输出文件 {name}")
            continue
        verify_image(member)
        files[name] = member
    for entry in song["difficulties"]:
        level = entry["ratingClass"]
        if level not in levels:
            continue
        if entry.get("audioOverride"):
            audio = named(members, [f"{level}.ogg"], f"难度 {level} 的专属音频")
            if audio is None:
                raise InputError(f"难度 {level} 启用了 audioOverride，缺少专属音频 {level}.ogg。")
            audio_duration(audio)
            files[f"{level}.ogg"] = audio
        if entry.get("jacketOverride"):
            jacket = named(members, cover_names(str(level), f"1080_{level}"), f"难度 {level} 的专属曲绘")
            thumbnail = named(members, cover_names(f"{level}_256", f"1080_{level}_256"), f"难度 {level} 的专属小图")
            if jacket is None and thumbnail is None:
                raise InputError(f"难度 {level} 启用了 jacketOverride，缺少专属曲绘 {level}.jpg。")
            files[f"{level}.jpg"], files[f"{level}_256.jpg"] = cover_pair(jacket, thumbnail, messages)


def include_hitsounds(
    files: dict[str, Member], members: list[Member], assigned: dict[int, Member],
    sounds: dict[Member, set[str]], messages: list[str],
) -> None:
    references: dict[str, list[str]] = {}
    for level, chart in sorted(assigned.items()):
        for name in sorted(sounds[chart]):
            references.setdefault(name, []).append(f"{level}.aff")
    if not references:
        return

    parent = next(iter(assigned.values())).path.parent
    candidates: dict[str, list[Member]] = {}
    for member in members:
        if member.path.suffix.casefold() == ".wav":
            candidates.setdefault(member.name.casefold(), []).append(member)
    copied = set()
    for name, charts in references.items():
        label = f"{'、'.join(charts)} 引用的自定义音效 {name}"
        if not valid_id(name) or name == ".wav":
            messages.append(f"{label} 文件名无效，已跳过。")
            continue
        key = name.casefold()
        if key in copied:
            messages.append(f"{label} 与其他引用仅大小写不同，请检查文件名。")
            continue
        matches = candidates.get(key, [])
        local = [item for item in matches if item.path.parent == parent]
        try:
            sound = distinct(local or matches, label)
        except InputError as exc:
            messages.append(f"{exc}，已跳过该音效。")
            continue
        if sound is None:
            messages.append(f"缺少 {label}，请在导入前补齐，以免加载谱面时闪退。")
            continue
        files[name] = sound
        copied.add(key)


def songlist_bytes(song: dict) -> bytes:
    encoded = json.dumps(song, ensure_ascii=False, indent=4, allow_nan=False) + "\n"
    return encoded.replace("\n", "\r\n").encode("utf-8")


def write_output(directory: Path, format: str, song: dict, files: dict[str, Member]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    song_id = song["id"]
    name = f"{song_id}.zip" if format == "zip" else song_id
    target = directory / name
    if target.exists():
        raise InputError(f"输出已存在：{target}")
    with tempfile.TemporaryDirectory(prefix=".chartvalidator-", dir=directory) as staging:
        temporary = Path(staging) / name
        data = songlist_bytes(song)
        if format == "zip":
            with ZipFile(temporary, "x", compression=ZIP_DEFLATED) as archive:
                archive.writestr(f"{song_id}/songlist.txt", data)
                for filename, member in files.items():
                    with archive.open(f"{song_id}/{filename}", "w") as output, member.open() as source:
                        shutil.copyfileobj(source, output)
        else:
            temporary.mkdir()
            (temporary / "songlist.txt").write_bytes(data)
            for filename, member in files.items():
                with (temporary / filename).open("xb") as output, member.open() as source:
                    shutil.copyfileobj(source, output)
        if target.exists():
            raise InputError(f"输出已存在：{target}")
        temporary.rename(target)
    return target


def title_for(song: dict, default: str) -> str:
    titles = song.get("title_localized")
    if isinstance(titles, dict):
        for locale in ("zh-Hans", "zh-Hant", "en", "ja"):
            if isinstance(value := titles.get(locale), str) and value.strip():
                return value
    return default


def leaf_paths(value, path: FieldPath = ()):
    if isinstance(value, dict) and value:
        for key, child in value.items():
            yield from leaf_paths(child, (*path, key))
    elif isinstance(value, list) and value:
        for index, child in enumerate(value):
            yield from leaf_paths(child, (*path, index))
    else:
        yield path


def process_song(
    source: Path, output_dir: Path, format: str, edits: dict[FieldPath, Any] | None = None,
    *, catalog: Catalog | None = None, catalog_index: int | None = None, default_taps: bool = False,
) -> Result:
    source, output_dir = Path(source), Path(output_dir)
    messages = []
    title = source.stem if source.suffix.casefold() == ".zip" else source.name
    if format not in ("folder", "zip"):
        return Result("failed", title, ["请选择文件夹或 ZIP 输出。"])
    try:
        with members_of(source) as members:
            sounds = chart_files(members)
            charts = list(sounds)
            group = nearby(members, charts[0].path.parent)
            project = project_file(group)
            parent = charts[0].path.parent
            names = {title.casefold(), project_id(project).casefold(), *(part.casefold() for part in parent.parts)}
            song, messages = find_songlist(group, names - {"", ".", "aff", "songs"}, report_missing=False)
            if song is not None:
                catalog_index = None
            elif catalog is not None:
                if catalog_index is None:
                    catalog_index, candidates = catalog.match_source(title, charts, project)
                    if catalog_index is None:
                        messages.append("没有唯一匹配的曲目 ID。请核对曲名、作曲和 ID 后选择曲目，确认前不会写入文件。")
                        return Result("choose", title, messages, candidates=candidates)
                song, repairs = catalog.extract(catalog_index)
                messages.extend(repairs)
            if song is None and not project:
                if not messages:
                    messages.append("缺少曲目信息，未找到 songlist 或可用的 project.arcproj。")
                return Result("failed", title, messages)
            if song is None and not messages:
                messages.append("未找到 songlist。请谱师随包提供曲目信息。")
            changes: FieldChanges = {}
            if song is not None:
                coerce_fields(song, changes)
            assigned, rows = assign_charts(charts, project, song)
            inferred = project_song(project, rows)
            if song is None:
                if not any(rows.values()):
                    raise InputError("project.arcproj 中没有匹配实际谱面的条目。")
                song = inferred
                sources = {path: "规范化" if path[0] in ("set", "purchase") else "工程" for path in leaf_paths(song)}
                messages.append("已从 project.arcproj 预填能确定的曲目信息。")
            else:
                sources = {}
                for key, value in inferred.items():
                    if key in ("audioPreview", "audioPreviewEnd") and key in song and value != song[key]:
                        messages.append(f"{key} 与编辑器工程存在差异，使用 songlist 的原值。")
                    if key not in song and any(rows.values()):
                        song[key] = value
                        for path in leaf_paths(value, (key,)):
                            sources[path] = "规范化" if key in ("set", "purchase") else "工程"
            levels = set(assigned)
            original_difficulty_paths = set(leaf_paths(song.get("difficulties", []), ("difficulties",)))
            difficulty_metadata(song, levels, rows)
            for path in set(leaf_paths(song["difficulties"], ("difficulties",))) - original_difficulty_paths:
                if len(path) == 3:
                    level = song["difficulties"][path[1]]["ratingClass"]
                    sources[path] = "工程" if path[2] != "ratingClass" and level in levels else "规范化"
            if edits:
                song = apply_edits(song, edits)
                coerce_fields(song, changes)
                difficulty_metadata(song, levels, rows)
                for path in edits:
                    sources[path] = "手动"
                    if path[-1] == "ratingPlus" and len(path) == 3:
                        song["difficulties"][path[1]].pop("rating_plus", None)
            title = title_for(song, title)
            coerce_fields(song, changes)
            fill_missing_fields(song, changes)
            files, duration = media_files(group, rows, song, messages)
            if not math.isfinite(duration) or duration < 1:
                raise InputError("音频时长不足，无法生成有效的预览区间。")
            repair_preview(song, duration, changes, inferred)
            messages.extend(describe_changes(changes))
            for path in changes:
                if not edits or path not in edits:
                    sources[path] = "规范化"
            fields, warnings = check_song(song, levels, duration)
            messages.extend(warnings)
            if fields:
                return Result("pending", title, messages, fields, song, sources=sources, catalog_index=catalog_index)
            for entry in song["difficulties"]:
                if "rating_plus" in entry:
                    entry.setdefault("ratingPlus", entry.pop("rating_plus"))
            converted_taps = {}
            for level, member in assigned.items():
                chart = member
                if default_taps and sounds[member]:
                    chart, sounds[member], count = default_tap_sounds(member)
                    if count:
                        converted_taps[level] = count
                files[f"{level}.aff"] = chart
            extend_media(files, group, song, rows, levels, messages)
            include_hitsounds(files, members, assigned, sounds, messages)
            try:
                output = write_output(output_dir, format, song, files)
            except OSError as exc:
                raise InputError(f"无法写入输出：{exc}") from exc
            return Result("warning" if messages else "success", title, messages, metadata=song, output=output,
                          sources=sources, catalog_index=catalog_index, converted_taps=converted_taps)
    except BadZipFile as exc:
        messages.append(f"无法读取这个 ZIP：{exc}")
    except (InputError, UnicodeError, OSError, RuntimeError, ValueError) as exc:
        messages.append(str(exc))
    return Result("failed", title, messages)
