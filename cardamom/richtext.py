"""Convert Fizzy's rich text between HTML and Markdown without losing anything.

Fizzy stores HTML. Every top-level block is turned into Markdown, turned back,
and compared with the original. A block that doesn't survive that trip (a table,
a colour highlight, an image…) becomes a chip such as [[Table]], and its original
HTML goes back in, unchanged, on save.
"""

import re
from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser

VOID = {"br", "hr", "img", "input", "source", "embed", "col", "wbr"}
BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "pre", "blockquote", "hr",
          "table", "figure", "details", "video", "audio"}
ATTACHMENT = "action-text-attachment"
MENTION = "application/vnd.actiontext.mention"
MARKS = {"strong": "strong", "b": "strong", "em": "em", "i": "em", "s": "s", "del": "s",
         "strike": "s", "u": "u", "code": "code"}
MARK_ORDER = ("strong", "em", "s", "u", "code")
DELIMITERS = {"strong": ("**", "**"), "em": ("*", "*"), "s": ("~~", "~~"),
              "u": ("<u>", "</u>"), "code": ("`", "`")}
# Attributes that carry no meaning of their own.
QUIET = {"class", "rel", "target", "dir", "value", "data-highlight-language"}


MAX_DEPTH = 60  # far deeper than anyone writes, and safe to walk


class Unsupported(Exception):
    """This HTML has no Markdown equivalent."""


# -- HTML tree ------------------------------------------------------------


@dataclass
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)

    def text(self):
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def find(self, tag):
        for child in self.children:
            if isinstance(child, Node):
                if child.tag == tag:
                    return child
                if found := child.find(tag):
                    return found
        return None

    def html(self):
        attrs = "".join(f' {name}="{escape(value or "")}"' for name, value in self.attrs.items())
        if self.tag in VOID:
            return f"<{self.tag}{attrs}>"
        # The server draws the inside of an attachment itself, so it isn't sent back.
        inner = "" if self.tag == ATTACHMENT else "".join(
            escape(c, quote=False) if isinstance(c, str) else c.html() for c in self.children)
        return f"<{self.tag}{attrs}>{inner}</{self.tag}>"


class TooComplex(Exception):
    """Nested too deeply to edit without changing it."""


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__()
        self.too_deep = False
        self.root = Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        if len(self.stack) > MAX_DEPTH:
            self.too_deep = True  # keep the text, ignore the tag
            return
        node = Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Node(tag, dict(attrs)))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse(html, strict=False):
    """Return the top-level blocks, with loose text gathered into paragraphs."""
    builder = _TreeBuilder()
    builder.feed(html or "")
    builder.close()
    if strict and builder.too_deep:
        raise TooComplex
    root = builder.root
    solid = [c for c in root.children if isinstance(c, Node) or c.strip()]
    if len(solid) == 1 and isinstance(solid[0], Node) and solid[0].tag == "div" and (
            solid[0].attrs.get("class") in ("action-text-content", "trix-content", "lexxy-content")):
        root = solid[0]
    return _gather(root.children)


def is_mention(node):
    return node.tag == ATTACHMENT and node.attrs.get("content-type") == MENTION


def _is_block(node):
    return isinstance(node, Node) and (
        node.tag in BLOCKS or (node.tag == ATTACHMENT and not is_mention(node)))


def _gather(children):
    blocks, loose = [], []

    def flush():
        if any(isinstance(c, Node) or c.strip() for c in loose):
            blocks.append(Node("p", {}, list(loose)))
        loose.clear()

    for child in children:
        if _is_block(child):
            flush()
            blocks.append(child)
        else:
            loose.append(child)
    flush()
    return blocks


# -- inline content -------------------------------------------------------
#
# A paragraph is a list of atoms: one per character, line break or embed. Two
# paragraphs mean the same thing when their atoms match, however their tags nest.


@dataclass(frozen=True)
class Atom:
    char: str = ""  # one character, "\n" for a line break, "" for an embed
    marks: frozenset = frozenset()
    href: str | None = None
    embed: str | None = None  # HTML
    label: str = ""  # what to call the embed


def atoms_of(children, strict=True):
    atoms = []

    def walk(items, marks, href):
        for item in items:
            if isinstance(item, str):
                text = re.sub(r"[\t\r\n]+", " ", item)
                atoms.extend(Atom(char, marks, href) for char in text)
            elif item.tag == "br":
                atoms.append(Atom("\n"))
            elif item.tag == ATTACHMENT:
                atoms.append(Atom(embed=item.html(), label=_label(item)))
            elif item.tag in MARKS and not (strict and _loud(item)):
                walk(item.children, marks | {MARKS[item.tag]}, href)
            elif item.tag == "a" and not (strict and _loud(item, "href")):
                walk(item.children, marks, item.attrs.get("href"))
            elif item.tag == "span" and not (strict and _loud(item)):
                walk(item.children, marks, href)
            elif strict:
                raise Unsupported(item.tag)
            else:
                walk(item.children, marks, href)

    walk(children, frozenset(), None)
    return _settle(atoms)


def _loud(node, *known):
    return set(node.attrs) - QUIET - set(known)


def _settle(atoms):
    """Trim line edges, and let a space take only the marks on both sides of it."""
    settled, index = [], 0
    while index < len(atoms):
        if atoms[index].char != " ":
            settled.append(atoms[index])
            index += 1
            continue
        end = index
        while end < len(atoms) and atoms[end].char == " ":
            end += 1
        before = settled[-1] if settled else None
        after = atoms[end] if end < len(atoms) else None
        if before and after and before.char != "\n" and after.char != "\n":
            shared = (before.marks & after.marks) - {"code"}
            href = before.href if before.href == after.href else None
            settled += [space if "code" in space.marks else Atom(" ", shared, href)
                        for space in atoms[index:end]]
        index = end
    return settled


def atoms_to_html(atoms):
    out, open_marks, open_href = [], [], None

    def close_to(count):
        while len(open_marks) > count:
            out.append(f"</{open_marks.pop()}>")

    for atom in atoms:
        if atom.href != open_href:
            close_to(0)
            if open_href is not None:
                out.append("</a>")
            if atom.href is not None:
                out.append(f'<a href="{escape(atom.href)}">')
            open_href = atom.href
        keep = 0
        while keep < len(open_marks) and open_marks[keep] in atom.marks:
            keep += 1
        close_to(keep)
        for mark in MARK_ORDER:
            if mark in atom.marks and mark not in open_marks:
                out.append(f"<{mark}>")
                open_marks.append(mark)
        if atom.embed is not None:
            out.append(atom.embed)
        else:
            out.append("<br>" if atom.char == "\n" else escape(atom.char, quote=False))
    close_to(0)
    if open_href is not None:
        out.append("</a>")
    return "".join(out)


def _escape_text(text, careful):
    if careful:
        return re.sub(r"([\\`*_~\[\]<>()#+\-.!|])", r"\\\1", text)
    text = re.sub(r"\\(?=[^\w\s])", r"\\\\", text)
    text = re.sub(r"(`|\*(?!\s)|(?<=\S)\*|~~|\[\[|(?<!\w)_|_(?!\w)|(?<=\])\(|<(?=/?u>|br>))",
                  r"\\\1", text)
    return text


def _atoms_to_markdown(atoms, embeds, careful, one_line):
    out, index = [], 0
    while index < len(atoms):
        end = index
        while end < len(atoms) and atoms[end].href == atoms[index].href:
            end += 1
        run, href = atoms[index:end], atoms[index].href
        text = _run_to_markdown(run, embeds, careful, one_line, atoms, index)
        if href is None:
            out.append(text)
        elif "".join(a.char for a in run) == href and re.match(r"https?://", href) and not any(
                a.marks for a in run):
            out.append(href)
        elif re.search(r"[<>\n]", href):
            raise Unsupported("link")
        else:
            target = f"<{href}>" if re.search(r"[()\s]", href) else href
            out.append(f"[{text}]({target})")
        index = end
    return "".join(out)


def _run_to_markdown(run, embeds, careful, one_line, atoms, offset):
    out, current, text = [], [], []

    def flush():
        joined = "".join(text)
        out.append(joined if "code" in current else _escape_text(joined, careful))
        text.clear()

    def change(marks):
        flush()
        while current and not set(current) <= marks:
            out.append(DELIMITERS[current.pop()][1])
        for mark in MARK_ORDER:
            if mark in marks and mark not in current:
                current.append(mark)
                out.append(DELIMITERS[mark][0])

    for position, atom in enumerate(run):
        if atom.marks != set(current):
            change(atom.marks)
        if atom.embed is not None:
            flush()
            out.append(f"[[{embeds.add(atom.embed, atom.label)}]]")
        elif atom.char == "\n":
            flush()
            place = offset + position
            lonely = one_line or place in (0, len(atoms) - 1) or (
                "\n" in (atoms[place - 1].char, atoms[place + 1].char))
            out.append("<br>" if lonely else "\n")
        else:
            if "code" in atom.marks and atom.char == "`":
                raise Unsupported("code")
            text.append(atom.char)
    change(frozenset())
    return "".join(out)


_TOKEN = re.compile(
    r"\\(?P<escaped>[^\w\s])|`(?P<code>[^`\n]+)`|\[\[(?P<embed>[^\[\]\n]+)\]\]"
    r"|(?P<br><br>)|(?P<u></?u>)|(?P<url>https?://[^\s<>]+)"
    r"|\[(?P<label>(?:\\.|[^\[\]\\\n]|\[\[[^\[\]\n]+\]\])+)\]"
    r"\((?:<(?P<wrapped>[^<>\n]+)>|(?P<href>[^\s()<>]+))\)"
    r"|(?P<mark>\*\*|~~|\*|_)|(?P<newline>\n)")
_SAFE_LINK = re.compile(r"(https?|mailto|tel):|[/#]", re.I)


def _parse_inline(source, embeds, href=None, base=frozenset(), literal=None):
    literal = literal or {}  # from where each unpaired delimiter is just text
    atoms, on, position = [], {}, 0

    def add(text, extra=frozenset(), link=None):
        marks = base | frozenset(on) | extra
        atoms.extend(Atom(char, marks, link or href) for char in text)

    while position < len(source):
        match = _TOKEN.match(source, position)
        if not match:
            add(source[position])
            position += 1
            continue
        start, position = position, match.end()
        kind = match.lastgroup
        if match["label"] is not None:
            target = match["wrapped"] or match["href"]
            if href or not _SAFE_LINK.match(target):
                add(match[0][0])
                position = start + 1
            else:
                atoms += _parse_inline(match["label"], embeds, target, base | frozenset(on))
        elif kind == "escaped":
            add(match["escaped"])
        elif kind == "code":
            add(match["code"], frozenset({"code"}))
        elif kind == "embed":
            if match["embed"] in embeds.html:
                atoms.append(Atom(embed=embeds.html[match["embed"]], label=match["embed"]))
            else:
                add(match[0])
        elif kind in ("br", "newline"):
            atoms.append(Atom("\n"))
        elif kind == "url":
            url = match["url"].rstrip(".?,:!;\"'")
            if url.endswith(")") and "(" not in url:
                url = url.rstrip(")")
            position = start + len(url)
            add(url, link=url)
        else:
            token = match[0]
            mark = {"**": "strong", "~~": "s", "*": "em", "_": "em",
                    "<u>": "u", "</u>": "u"}[token]
            before = source[start - 1] if start else " "
            after = source[position] if position < len(source) else " "
            opens = not after.isspace() and token != "</u>"
            closes = not before.isspace() and token != "<u>"
            if token == "_":
                opens = opens and not before.isalnum()
                closes = closes and not after.isalnum()
            if mark in on and closes and on[mark][1] == token.replace("/", ""):
                del on[mark]
            elif mark not in on and opens and start < literal.get(token, len(source)):
                on[mark] = (start, token)
            else:
                add(token)
    if on:  # an opener with no partner is just a character
        # Nothing after it closed it, so nothing later of the same kind can be closed either.
        unpaired = {token: start for start, token in on.values()}
        return _parse_inline(source, embeds, href, base, {**literal, **unpaired})
    return atoms


# -- blocks ---------------------------------------------------------------


class Embeds:
    """Pieces of HTML that stand behind [[chips]] in the Markdown."""

    def __init__(self):
        self.html = {}
        self.blocks = set()

    def add(self, html, label, block=False):
        label = re.sub(r"[\[\]\s]+", " ", label).strip() or "Item"
        name, number = label, 2
        while name in self.html and (self.html[name] != html or block or name in self.blocks):
            name, number = f"{label} ({number})", number + 1
        self.html[name] = html
        if block:
            self.blocks.add(name)
        return name

    def missing_from(self, markdown):
        return [name for name in self.html if f"[[{name}]]" not in markdown]


def _label(node):
    if is_mention(node):
        return "@" + (" ".join(node.text().split()) or "someone")
    if node.tag == ATTACHMENT:
        kind = (node.attrs.get("content-type") or "").split("/")[0]
        name = node.attrs.get("filename") or node.attrs.get("caption") or "attachment"
        return f"{ {'image': 'Image', 'video': 'Video', 'audio': 'Audio'}.get(kind, 'File')}: {name}"
    if node.find("table") or node.tag == "table":
        return "Table"
    if "attachment-gallery" in (node.attrs.get("class") or ""):
        return "Images"
    words = " ".join(node.text().split())
    return f"Formatted text: {words[:40]}{'…' if len(words) > 40 else ''}" if words else "Item"


def html_to_markdown(html):
    """Return (markdown, embeds). markdown_to_html(*result) gives back the same content."""
    embeds, parts = Embeds(), []
    for node in parse(html, strict=True):
        for careful in (False, True):
            trial = Embeds()
            trial.html, trial.blocks = dict(embeds.html), set(embeds.blocks)
            try:
                text = _block_to_markdown(node, trial, careful)
                same = canonical(_markdown_blocks(text, trial)) == canonical([node])
            except (Unsupported, RecursionError):
                continue
            if same:
                embeds = trial
                parts.append(text)
                break
        else:
            parts.append(f"[[{embeds.add(node.html(), _label(node), block=True)}]]")
    return "\n\n".join(parts), embeds


def markdown_to_html(markdown, embeds=None):
    return "".join(node.html() if isinstance(node, Node) else node
                   for node in _markdown_blocks(markdown, embeds or Embeds()))


def _block_to_markdown(node, embeds, careful):
    tag = node.tag
    if tag == ATTACHMENT:
        raise Unsupported(tag)
    if _loud(node, "start", "data-language"):
        raise Unsupported(tag)
    if tag in ("p", "div"):
        if tag == "div" and ("class" in node.attrs or any(map(_is_block, node.children))):
            raise Unsupported(tag)
        atoms = atoms_of(node.children)
        if all(atom.char == "\n" for atom in atoms):
            return "<br>"
        text = _atoms_to_markdown(atoms, embeds, careful, one_line=False)
        return "\n".join(_guard_line(line) for line in text.split("\n"))
    if re.fullmatch("h[1-6]", tag):
        atoms = atoms_of(node.children)
        return "#" * int(tag[1]) + " " + _atoms_to_markdown(atoms, embeds, careful, True)
    if tag == "hr":
        return "---"
    if tag == "pre":
        code = _code_text(node)
        fence = "`" * max([3] + [len(run) + 1 for run in re.findall("`+", code)])
        language = node.attrs.get("data-language") or "plain"
        return f"{fence}{'' if language == 'plain' else language}\n{code}\n{fence}"
    if tag == "blockquote":
        inner = "\n\n".join(_block_to_markdown(child, embeds, careful)
                            for child in _gather(node.children))
        return "\n".join(f"> {line}".rstrip() for line in inner.split("\n"))
    if tag in ("ul", "ol"):
        return "\n".join(_list_lines(node, embeds, careful, 0))
    raise Unsupported(tag)


def _guard_line(line):
    if re.match(r"#{1,6}\s|>|[-+*]\s|(-\s*){3,}$|(\*\s*){3,}$|```", line):
        return "\\" + line
    return re.sub(r"^(\d+)([.)]\s)", r"\1\\\2", line)


def _code_text(node):
    out = []
    for child in node.children:
        if isinstance(child, str):
            out.append(child)
        elif child.tag == "br":
            out.append("\n")
        elif child.tag in ("code", "span"):
            out.append(_code_text(child))
        else:
            raise Unsupported(child.tag)
    return "".join(out)


def _list_items(node):
    """Yield (inline children, nested lists). Lexxy puts a nested list in its own item."""
    items = []
    for child in node.children:
        if isinstance(child, str):
            if child.strip():
                raise Unsupported("text in list")
            continue
        if child.tag != "li" or _loud(child):
            raise Unsupported(child.tag)
        nested = [c for c in child.children if isinstance(c, Node) and c.tag in ("ul", "ol")]
        rest = [c for c in child.children if c not in nested]
        solid = [c for c in rest if isinstance(c, Node) or c.strip()]
        if nested and not solid:
            if not items:
                raise Unsupported("list")
            items[-1][1].extend(nested)
            continue
        if len(solid) == 1 and isinstance(solid[0], Node) and solid[0].tag == "p":
            rest = solid[0].children
        elif any(map(_is_block, rest)):
            raise Unsupported("block in list")
        items.append((rest, nested))
    return items


def _list_lines(node, embeds, careful, depth):
    lines = []
    number = int(node.attrs.get("start") or 1)
    for inline, nested in _list_items(node):
        marker = "-" if node.tag == "ul" else f"{number}."
        number += 1
        text = _guard_line(_atoms_to_markdown(atoms_of(inline), embeds, careful, True))
        lines.append("   " * depth + f"{marker} {text}".rstrip())
        for child in nested:
            lines += _list_lines(child, embeds, careful, depth + 1)
    return lines


_ITEM = re.compile(r"(\s*)(?:([-+*])|(\d{1,9})[.)])(?:\s+(.*))?$")
_RULE = re.compile(r"\s{0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,})$")


def _markdown_blocks(markdown, embeds):
    lines = markdown.replace("\r\n", "\n").split("\n")
    blocks, paragraph, index = [], [], 0

    def flush():
        if paragraph:
            atoms = _settle(_parse_inline("\n".join(paragraph), embeds))
            blocks.append(Node("p", {}, _atom_nodes(atoms) or [Node("br")]))
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        chip = re.fullmatch(r"\s*\[\[([^\[\]]+)\]\]\s*", line)
        if chip and chip[1] in embeds.blocks:
            flush()
            blocks += parse(embeds.html[chip[1]])
        elif fence := re.match(r"(`{3,})\s*([\w+#.-]*)\s*$", line):
            flush()
            code, index = [], index + 1
            while index < len(lines) and not re.fullmatch(fence[1] + r"`*\s*", lines[index]):
                code.append(lines[index])
                index += 1
            children = []
            for text in code:
                children += [text, Node("br")]
            blocks.append(Node("pre", {"data-language": fence[2] or "plain"}, children[:-1]))
        elif not line.strip():
            flush()
        elif _RULE.fullmatch(line):
            flush()
            blocks.append(Node("hr"))
        elif heading := re.match(r"(#{1,6})\s+(.*)", line):
            flush()
            atoms = _settle(_parse_inline(heading[2], embeds))
            blocks.append(Node(f"h{len(heading[1])}", {}, _atom_nodes(atoms)))
        elif line.startswith(">"):
            flush()
            quote = []
            while index < len(lines) and lines[index].startswith(">"):
                quote.append(re.sub(r"^> ?", "", lines[index]))
                index += 1
            blocks.append(Node("blockquote", {}, _markdown_blocks("\n".join(quote), embeds)))
            continue
        elif _ITEM.match(line):
            flush()
            items = []
            while index < len(lines) and (match := _ITEM.match(lines[index])):
                items.append((min(len(match[1].expandtabs(4)), 60), match[2] is None,
                              int(match[3] or 1), match[4] or ""))
                index += 1
            blocks += _build_lists(items, embeds)
            continue
        else:
            paragraph.append(line.strip())
        index += 1
    flush()
    return blocks


def _build_lists(items, embeds):
    lists, index = [], 0
    while index < len(items):
        indent, ordered, number, _text = items[index]
        attrs = {"start": str(number)} if ordered and number != 1 else {}
        current = Node("ol" if ordered else "ul", attrs)
        while index < len(items) and items[index][1] == ordered and items[index][0] <= indent + 1:
            atoms = _settle(_parse_inline(items[index][3], embeds))
            item = Node("li", {}, _atom_nodes(atoms))
            index += 1
            nested = index
            while nested < len(items) and items[nested][0] > indent + 1:
                nested += 1
            item.children += _build_lists(items[index:nested], embeds)
            index = nested
            current.children.append(item)
        lists.append(current)
    return lists


def _atom_nodes(atoms):
    builder = _TreeBuilder()
    builder.feed(atoms_to_html(atoms))
    builder.close()
    return builder.root.children


# -- comparing ------------------------------------------------------------


def canonical(blocks):
    """A form in which two pieces of rich text are equal when they mean the same."""
    return [_canonical_block(node) for node in blocks]


def _canonical_block(node):
    extra = tuple(sorted((k, v) for k, v in node.attrs.items()
                         if k not in QUIET | {"start", "data-language"}))
    if node.tag == ATTACHMENT:
        return ("attachment", node.html())
    if node.tag == "pre":
        return ("pre", node.attrs.get("data-language") or "plain", _code_text(node))
    if node.tag == "hr":
        return ("hr", extra)
    if node.tag == "blockquote":
        return ("quote", extra, canonical(_gather(node.children)))
    if node.tag in ("ul", "ol"):
        return (node.tag, extra, str(node.attrs.get("start") or 1),
                [(_plain(atoms_of(inline)), canonical(nested))
                 for inline, nested in _list_items(node)])
    if node.tag in ("p", "div") or re.fullmatch("h[1-6]", node.tag):
        atoms = _plain(atoms_of(node.children))
        if all(atom[0] == "\n" for atom in atoms):
            atoms = []
        return ("p" if node.tag == "div" else node.tag, extra, atoms)
    raise Unsupported(node.tag)


def _plain(atoms):
    return [(a.char, a.marks, a.href, a.embed) for a in atoms]


def same_content(first, second):
    """Whether two versions of a description or comment match."""
    return "".join(n.html() for n in parse(first)) == "".join(n.html() for n in parse(second))
