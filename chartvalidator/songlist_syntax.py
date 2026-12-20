"""Context-aware fixes and line diagnostics for songlist JSON."""
import json
import re


# Consume complete strings, including escaped quotes. Only structural tokens
# outside strings can start a difficulty object or a field value.
TOKENS = re.compile(r'"(?:[^"\\]|\\.)*"|[][{},:]|[^\s"{}\[\],:]+')
BARE_PLUS = re.compile(r'([0-9]+)[ \t]*\+(?=\s*[,}"])')
KEY_END = re.compile(r"\s*:")


def repair_difficulties(raw: str, repairs: dict[str, int]) -> str:
    """Only edit direct entries in difficulties arrays. Keep line breaks intact."""
    stack = []
    pieces = []
    cursor = 0
    previous = before = ""

    def insert(start: int, end: int, replacement: str, reason: str):
        nonlocal cursor
        pieces.extend((raw[cursor:start], replacement))
        cursor = end
        repairs[reason] = repairs.get(reason, 0) + 1

    for match in TOKENS.finditer(raw):
        token = match[0]
        context = stack[-1] if stack else ""
        if context == "difficulty" and (before, previous) == ('"rating"', ":"):
            if token in (",", "}"):
                insert(match.start(), match.start(), "null", "补全空白 rating")
            elif plus := BARE_PLUS.match(raw, match.start()):
                # Reuse normal rating and ratingPlus validation, including conflicts.
                insert(plus.start(), plus.end(), f'"{plus[1]}+"', "修复未加引号的加号等级")
        if token == "[":
            stack.append("difficulties" if (before, previous) == ('"difficulties"', ":") else "array")
        elif token == "{":
            stack.append("difficulty" if context == "difficulties" else "object")
        elif token in ("}", "]") and stack:
            stack.pop()
        elif context == "difficulties" and previous in ("[", ",") and token == '"ratingClass"':
            if KEY_END.match(raw, match.end()):
                insert(match.start(), match.start(), "{", "补全难度对象左花括号")
                stack.append("difficulty")
        before, previous = previous, token
    pieces.append(raw[cursor:])
    return "".join(pieces)


def at_line(raw: str, pos: int, reason: str) -> ValueError:
    line = raw.count("\n", 0, pos) + 1
    return ValueError(f"第 {line} 行，{reason}")


def decode_text(data: bytes) -> tuple[str, bool]:
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    encoding = "utf-16" if utf16 else "utf-8-sig"
    try:
        return data.decode(encoding), utf16
    except UnicodeDecodeError as exc:
        prefix = exc.object[:exc.start].decode(exc.encoding, errors="ignore")
        raise at_line(prefix, len(prefix), "无法解码文本，请将文件另存为 UTF-8。") from exc


def structure_error(raw: str, reason: str, key: str | None = None) -> ValueError:
    first = None
    for match in TOKENS.finditer(raw):
        if first is None:
            first = match.start()
        if key is None:
            break
        if match[0] == f'"{key}"' and KEY_END.match(raw, match.end()):
            return at_line(raw, match.start(), reason)
    return at_line(raw, first or 0, reason)


def syntax_error(raw: str, exc: json.JSONDecodeError) -> ValueError:
    pos = exc.pos
    reasons = {
        "Expecting ':' delimiter": "字段名后缺少冒号（:）。",
        "Expecting ',' delimiter": "缺少分隔逗号（,），或前一个值的格式有误。",
        "Expecting property name enclosed in double quotes": "需要用双引号括起字段名，或检查对象是否缺少右花括号。",
        "Expecting value": "缺少有效的 JSON 值，请检查空值或括号是否配对。",
        "Unterminated string starting at": "字符串缺少结束双引号。",
        "Invalid control character at": "字符串里含有未转义的换行或控制字符。",
        "Invalid \\escape": "字符串中的反斜杠转义无效。",
        "Invalid \\uXXXX escape": "Unicode 转义需要四位十六进制数字。",
    }
    reason = reasons.get(exc.msg.rstrip(": "), exc.msg)
    token = raw[pos:pos + 1]
    if exc.msg == "Expecting value" and raw[:pos].rstrip().endswith(":") and token in ("", ",", "}", "]"):
        pos = len(raw[:pos].rstrip()) - 1
        reason = "冒号后缺少字段值。"
    elif pos == len(raw):
        reason = "文件在此处结束，请检查是否缺少字段值、右花括号或右方括号。"
    else:
        reason = f"在 {token!r} 附近，{reason}"
    return at_line(raw, pos, reason)


def duplicate_position(raw: str, key: str) -> int:
    """The JSON object_pairs_hook reports the key but omits its location."""
    seen = []
    for match in TOKENS.finditer(raw):
        token = match[0]
        if token == "{":
            seen.append(False)
        elif token == "}" and seen:
            seen.pop()
        elif seen and token.startswith('"') and json.loads(token) == key and KEY_END.match(raw, match.end()):
            if seen[-1]:
                return match.start()
            seen[-1] = True
    return 0
