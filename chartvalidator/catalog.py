from copy import deepcopy
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
import unicodedata

from .inputs import InputError, Member
from .metadata import Project, decode_songlist, match_project, prepare_song, project_id
from .songlist_syntax import decode_text, structure_error


def normalized(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def aliases(song: dict, key: str) -> list[str]:
    groups = song.get(key)
    if not isinstance(groups, dict):
        return []
    return [text for values in groups.values() if isinstance(values, list)
            for text in values if isinstance(text, str) and text.strip()]


def labels(song: dict) -> list[str]:
    titles = song.get("title_localized")
    names = list(titles.values()) if isinstance(titles, dict) else [titles]
    names.extend(aliases(song, "search_title"))
    return [v for v in [song.get("id"), *names] if isinstance(v, str) and v.strip()]


@dataclass(frozen=True)
class Catalog:
    name: str
    songs: list[dict]
    repairs: dict[str, int]

    @classmethod
    def from_bytes(cls, name: str, data: bytes) -> "Catalog":
        raw, utf16 = decode_text(data)
        document, repairs = decode_songlist(raw)
        if utf16:
            repairs["转换 UTF-16 编码"] = 1
        songs = document.get("songs", [document]) if isinstance(document, dict) else document
        if not isinstance(songs, list) or not songs:
            raise structure_error(raw, "曲包 songlist 中没有可用的曲目列表。", "songs")
        for index, song in enumerate(songs, 1):
            if not isinstance(song, dict) or not any(k in song for k in ("id", "title_localized", "difficulties")):
                raise InputError(f"曲包 songlist 的第 {index} 项没有可识别的曲目信息。")
        return cls(name, songs, repairs)

    @classmethod
    def load(cls, path: Path) -> "Catalog":
        return cls.from_bytes(str(Path(path.parent.name) / path.name), path.read_bytes())

    def extract(self, index: int) -> tuple[dict, list[str]]:
        if not 0 <= index < len(self.songs):
            raise InputError("所选曲目不在曲包 songlist 中。")
        repairs = self.repairs.copy()
        song = prepare_song(deepcopy(self.songs[index]), repairs)
        song.update(set="base", purchase="")
        messages = []
        if repairs:
            summary = "、".join(f"{key} {count} 处" for key, count in repairs.items())
            messages.append(f"曲包 songlist 的 JSON 格式已修复（{summary}）。")
        return song, messages

    def match_source(
        self, name: str, charts: list[Member], project: Project | None,
    ) -> tuple[int | None, list[int]]:
        identifiers = {name, project_id(project)}
        for folder in reversed(charts[0].path.parent.parts):
            if folder.casefold() not in {"aff", "songs"}:
                identifiers.add(folder)
                break
        titles = set()
        for chart in charts:
            hint = match_project(project, chart).get("title")
            if isinstance(hint, str):
                titles.add(hint)
        return self.match(identifiers, titles)

    def match(self, identifiers: set[str], titles: set[str]) -> tuple[int | None, list[int]]:
        """Only a unique ID match is authoritative. Similarity orders the picker."""
        keys = {value.strip().casefold() for value in identifiers if value.strip()}
        exact = [
            i for i, song in enumerate(self.songs)
            if isinstance(song.get("id"), str) and song["id"].strip().casefold() in keys
        ]
        if len(exact) == 1:
            return exact[0], []
        hints = {normalized(value) for value in identifiers | titles} - {""}

        def score(index: int) -> float:
            if index in exact:
                return 2
            values = {normalized(value) for value in labels(self.songs[index])} - {""}
            if hints & values:
                return 1
            return max((SequenceMatcher(None, h, v).ratio() for h in hints for v in values), default=0)

        return None, sorted(range(len(self.songs)), key=score, reverse=True)
