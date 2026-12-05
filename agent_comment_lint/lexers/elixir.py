"""Elixir: `#` comments; strings, charlists, heredocs, sigils, quoted atoms and character literals are content."""
import re
import unicodedata

from .base import CODE, COMMENT, STRING, Family, LexError, Line, LineBuilder, normalized
from .hashlike import HASH_ONLY

# Code that can start nothing; a name takes its trailing `?` or `!`, so `valid?` opens no character literal.
CODE_RUN = re.compile(r"(?:\w+[?!]?|[^\w\n#\"'~?])*")
# Inside an interpolation, braces are counted as well.
INNER_RUN = re.compile(r"(?:\w+[?!]?|[^\w\n#\"'~?{}])*")
# One lowercase letter, or an uppercase letter and more uppercase letters and digits, then the opening delimiter.
SIGIL = re.compile(r"~(?:([a-z])|[A-Z][A-Z0-9]*)(\"\"\"|'''|[\"'/|(\[{<])")
HEREDOC_QUOTES = ('"""', "'''")
HEREDOC_OPENER_END = re.compile(r"[ \t]*\n")
INDENT = re.compile(r"[ \t]*")
# A combining mark continues a name, though `\w` takes no mark.
NAME_MARKS = ("Mn", "Mc")
CLOSERS = {"(": ")", "[": "]", "{": "}", "<": ">"}
INTERPOLATION = "#{"
# What credo, excoveralls and sobelow read from a comment line of its own.
DIRECTIVE = re.compile(r"#[ \t]*(?:credo:disable-for-(?:this-file|next-line|previous-line|lines:-?\d+)"
                       r"|coveralls-ignore-(?:start|stop|next-line)|sobelow_skip)(?![\w:-])")


def lex(text):
    """Lex Elixir; a first-line `#!` and a directive on a line of its own open in a string, so C1 never counts them."""
    src = normalized(text)
    if not src:
        return []
    lines = _lex(src)
    if src.startswith("#!"):
        lines[0] = Line(lines[0].segments, STRING)
    return [Line(line.segments, STRING) if _is_directive(line) else line for line in lines]


def _lex(src):
    """Walk the source once; a literal or interpolation that never closes stops the lex at its opening line."""
    out = LineBuilder()
    i = 0
    if src.startswith("#!"):
        i = _line_end(src, 0)
        out.emit(CODE, src[:i])
    while i < len(src):
        run = CODE_RUN.match(src, i).end()
        if run > i:
            out.emit(CODE, src[i:run])
            i = run
        elif src[i] == "\n":
            out.newline(CODE)
            i += 1
        elif src[i] == "#":
            end = _line_end(src, i)
            out.emit(COMMENT, src[i:end])
            i = end
        else:
            try:
                end = _literal_end(src, i)
            except RecursionError:
                raise LexError(_line_of(src, i), "interpolation nested too deeply to lex") from None
            if end is None:
                out.emit(CODE, src[i])
                i += 1
            else:
                out.emit_span(STRING, src[i:end])
                i = end
    return out.finish()


def _is_directive(line):
    """True for a line that holds a tool directive comment and nothing else but space."""
    if line.opens_in != CODE or not line.segments:
        return False
    kind, text = line.segments[-1]
    lead = "".join(part for _, part in line.segments[:-1])
    return kind == COMMENT and not lead.strip() and DIRECTIVE.match(text) is not None


def _literal_end(src, i):
    """Index just past the literal that opens at i; None when none opens there."""
    ch = src[i]
    if ch == "?":
        return None if _ends_name(src, i) else _character_end(src, i)
    if src.startswith(HEREDOC_QUOTES, i):
        return _heredoc_end(src, i, i, src[i:i + 3], interpolate=True)
    if ch in "\"'":
        return _body_end(src, i, i + 1, ch, interpolate=True, what="string" if ch == '"' else "charlist")
    sigil = SIGIL.match(src, i) if ch == "~" else None
    if sigil is None:
        return None
    interpolate = sigil.group(1) is not None
    delimiter = sigil.group(2)
    if delimiter in HEREDOC_QUOTES:
        return _heredoc_end(src, i, sigil.end() - 3, delimiter, interpolate)
    return _body_end(src, i, sigil.end(), CLOSERS.get(delimiter, delimiter), interpolate, "sigil")


def _ends_name(src, i):
    """True when the `?` at i ends a name whose last character the code runs could not take, such as a mark."""
    previous = src[i - 1] if i else ""
    return previous.isalnum() or previous == "_" or unicodedata.category(previous or " ") in NAME_MARKS


def _character_end(src, i):
    """`?` and one character, or `?\\` and the character it escapes; a line break ends it early."""
    j = i + 1
    if src.startswith("\\", j):
        j += 1
    return j + 1 if j < len(src) and src[j] != "\n" else j


def _body_end(src, i, j, closer, interpolate, what):
    """Index just past the first `closer` from j that no backslash escapes; raises LexError when none comes."""
    while j < len(src):
        if src[j] == "\\":
            j += 2
        elif interpolate and src.startswith(INTERPOLATION, j):
            j = _interpolation_end(src, j)
        elif src[j] == closer:
            return j + 1
        else:
            j += 1
    raise _unclosed(src, i, what)


def _heredoc_end(src, i, quotes_at, quotes, interpolate):
    """Index just past the heredoc whose quotes start at `quotes_at`; it closes at quotes that start a line."""
    opener = HEREDOC_OPENER_END.match(src, quotes_at + 3)
    if opener is None:
        if _line_end(src, quotes_at) == len(src):
            raise _unclosed(src, i, "heredoc")
        raise LexError(_line_of(src, i), "a heredoc opener must end its line")
    j = opener.end()
    line_start = True
    while j < len(src):
        if line_start:
            j = INDENT.match(src, j).end()
            if src.startswith(quotes, j):
                return j + 3
            line_start = False
        elif src[j] == "\\":
            line_start = src.startswith("\n", j + 1)
            j += 2
        elif interpolate and src.startswith(INTERPOLATION, j):
            j = _interpolation_end(src, j)
        else:
            line_start = src[j] == "\n"
            j += 1
    raise _unclosed(src, i, "heredoc")


def _interpolation_end(src, i):
    """Index just past the `}` that closes the `#{` at i, past any literal or comment inside it."""
    depth = 1
    j = i + len(INTERPOLATION)
    while j < len(src):
        run = INNER_RUN.match(src, j).end()
        if run > j:
            j = run
            continue
        ch = src[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if not depth:
                return j + 1
        elif ch == "#":
            j = _line_end(src, j)
            continue
        elif ch != "\n":
            end = _literal_end(src, j)
            if end is not None:
                j = end
                continue
        j += 1
    raise _unclosed(src, i, "interpolation")


def _line_end(src, i):
    end = src.find("\n", i)
    return len(src) if end < 0 else end


def _line_of(src, i):
    return src.count("\n", 0, i) + 1


def _unclosed(src, i, what):
    """The error for a literal that opens at i and never closes, on the line it opens."""
    return LexError(_line_of(src, i), "unterminated %s" % what)


FAMILY = Family("elixir", (".ex", ".exs"), HASH_ONLY, lex)
