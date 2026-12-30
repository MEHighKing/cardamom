"""Show Fizzy's rich text with ordinary GTK widgets."""

import re
import struct
from collections import OrderedDict
from html import escape
from urllib.parse import urljoin

from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango

from . import tasks
from .richtext import ATTACHMENT, Node, _code_text, _gather, atoms_of, is_mention, parse

TAGS = {"strong": "b", "em": "i", "s": "s", "u": "u", "code": "tt"}


MAX_PIXELS = 40_000_000  # refuse to unpack anything larger
PICTURE_SIZE = 1000  # wider than the panel, even on a sharp screen
AVATAR_SIZE = 96
IMAGE_MEMORY = 80_000_000  # bytes of unpacked pictures to keep


def unpack(data, size):
    """Decode a picture, shrunk to fit `size`. None if it's too large or unrecognised.

    A tiny file can claim to be a huge picture, and the decoder sets memory aside
    before it can be stopped. So the size is read here first.
    """
    dimensions = picture_size(data)
    if not dimensions or not 0 < dimensions[0] * dimensions[1] <= MAX_PIXELS:
        return None
    width, height = dimensions
    loader = GdkPixbuf.PixbufLoader()
    if max(width, height) > size:
        scale = size / max(width, height)
        loader.set_size(max(1, round(width * scale)), max(1, round(height * scale)))
    try:
        loader.write(data)
        loader.close()
    except GLib.Error:
        try:
            loader.close()
        except GLib.Error:
            pass
        return None
    pixbuf = loader.get_pixbuf()
    return Gdk.Texture.new_for_pixbuf(pixbuf) if pixbuf else None


def picture_size(data):
    """(width, height) from the header of a PNG, GIF, WebP or JPEG file."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            if data[12:16] == b"VP8X":
                return (int.from_bytes(data[24:27], "little") + 1,
                        int.from_bytes(data[27:30], "little") + 1)
            if data[12:16] == b"VP8L":
                bits = int.from_bytes(data[21:25], "little")
                return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
            if data[12:16] == b"VP8 ":
                width, height = struct.unpack("<HH", data[26:30])
                return width & 0x3FFF, height & 0x3FFF
        if data[:2] == b"\xff\xd8":
            at = 2
            while at < len(data) - 9:
                if data[at] != 0xFF:
                    return None
                marker = data[at + 1]
                if marker == 0xFF:
                    at += 1
                elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    height, width = struct.unpack(">HH", data[at + 5:at + 9])
                    return width, height
                else:
                    at += 2 + struct.unpack(">H", data[at + 2:at + 4])[0]
    except (struct.error, IndexError):
        pass
    return None


class Images:
    """Loads pictures once, shares them, and forgets the oldest."""

    def __init__(self, client):
        self._client = client
        self._textures = OrderedDict()
        self._memory = 0
        self._waiting = {}

    def load(self, url, show, size=AVATAR_SIZE):
        """Call show(texture) now or later. Never called if there is no picture."""
        if not url:
            return
        key = (url, size)
        if key in self._textures:
            self._textures.move_to_end(key)
            if self._textures[key]:
                show(self._textures[key])
        elif key in self._waiting:
            self._waiting[key].append(show)
        else:
            self._waiting[key] = [show]
            tasks.run(lambda: self._fetch(url, size), lambda texture: self._done(key, texture),
                      lambda _error: self._waiting.pop(key, None))

    def _fetch(self, url, size):
        data = self._client.image(url)
        return unpack(data, size) if data else None

    def _done(self, key, texture):
        self._textures[key] = texture
        self._memory += _bytes(texture)
        while self._memory > IMAGE_MEMORY and len(self._textures) > 1:
            _key, old = self._textures.popitem(last=False)
            self._memory -= _bytes(old)
        for show in self._waiting.pop(key, []):
            if texture:
                show(texture)

    def forget(self):
        self._textures.clear()
        self._memory = 0

    def picture(self, url, description=""):
        picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.SCALE_DOWN,
                              halign=Gtk.Align.START, css_classes=["rich-image"],
                              alternative_text=description, visible=False)

        def show(texture):
            picture.set_paintable(texture)
            picture.set_visible(True)

        self.load(url, show, PICTURE_SIZE)
        return picture


class RichView(Gtk.Box):
    def __init__(self, html, images, server, launch):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self._images = images
        self._server = server
        self._launch = launch
        for node in parse(html):
            self.append(self._block(node))

    def _block(self, node):
        tag = node.tag
        if re.fullmatch("h[1-6]", tag):
            size = {"1": "title-2", "2": "title-3", "3": "title-4"}.get(tag[1], "heading")
            return self._label(node.children, [size])
        if tag == "hr":
            return Gtk.Separator(margin_top=6, margin_bottom=6)
        if tag == "pre":
            return self._code(node)
        if tag == "blockquote":
            return self._stack(_gather(node.children), ["quote"])
        if tag in ("ul", "ol"):
            return self._list(node)
        if tag == ATTACHMENT:
            return self._attachment(node)
        if tag == "table" or (tag == "figure" and node.find("table")):
            return self._table(node if tag == "table" else node.find("table"))
        if tag == "details":
            summary = node.find("summary")
            rest = [c for c in node.children if c is not summary]
            return Gtk.Expander(label=summary.text().strip() if summary else "Details",
                                child=self._stack(_gather(rest)))
        if tag in ("div", "figure") and any(
                isinstance(c, Node) and (c.tag in ("p", "div", "ul", "ol", "table") or (
                    c.tag == ATTACHMENT and not is_mention(c))) for c in node.children):
            return self._stack(_gather(node.children))
        return self._label(node.children)

    def _stack(self, nodes, css=()):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, css_classes=list(css))
        for node in nodes:
            box.append(self._block(node))
        return box

    def _label(self, children, css=()):
        label = Gtk.Label(use_markup=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                          xalign=0, selectable=True, css_classes=list(css))
        label.set_markup(self._markup(children))
        label.connect("activate-link", self._on_link)
        return label

    def _markup(self, children):
        out = []
        for atom in atoms_of(children, strict=False):
            if atom.embed is not None:
                piece = f"<b>{escape(atom.label)}</b>"
            else:
                piece = escape(atom.char)
            for mark in atom.marks:
                piece = f"<{TAGS[mark]}>{piece}</{TAGS[mark]}>"
            out.append((piece, atom.href))
        text, index = "", 0
        while index < len(out):
            end, href = index, out[index][1]
            while end < len(out) and out[end][1] == href:
                end += 1
            inner = "".join(piece for piece, _href in out[index:end])
            text += f'<a href="{escape(href)}">{inner}</a>' if href else inner
            index = end
        return re.sub(r"</(b|i|s|u|tt)><\1>", "", text)

    def _on_link(self, _label, href):
        self._launch(urljoin(self._server, href))
        return True

    def _code(self, node):
        try:
            text = _code_text(node)
        except Exception:
            text = node.text()
        label = Gtk.Label(label=text, xalign=0, selectable=True, css_classes=["monospace"],
                          margin_top=9, margin_bottom=9, margin_start=11, margin_end=11)
        return Gtk.ScrolledWindow(child=label, vscrollbar_policy=Gtk.PolicyType.NEVER,
                                  css_classes=["code-block"])

    def _list(self, node):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        number = int(node.attrs.get("start") or 1)
        for item in node.children:
            if not isinstance(item, Node):
                continue
            nested = [c for c in item.children if isinstance(c, Node) and c.tag in ("ul", "ol")]
            rest = [c for c in item.children if c not in nested]
            line = Gtk.Box(spacing=8)
            has_text = any(isinstance(c, Node) or c.strip() for c in rest)
            line.append(Gtk.Label(
                label=(f"{number}." if node.tag == "ol" else "•") if has_text else "",
                valign=Gtk.Align.START, xalign=1, width_chars=2, css_classes=["dim-label"]))
            number += has_text
            content = self._stack(_gather(rest) + nested)
            content.set_hexpand(True)
            line.append(content)
            box.append(line)
        return box

    def _table(self, node):
        grid = Gtk.Grid(css_classes=["rich-table"])
        rows = []

        def collect(parent):
            for child in parent.children:
                if isinstance(child, Node):
                    rows.append(child) if child.tag == "tr" else collect(child)

        collect(node)
        for y, row in enumerate(rows):
            cells = [c for c in row.children if isinstance(c, Node) and c.tag in ("td", "th")]
            for x, cell in enumerate(cells):
                box = self._stack(_gather(cell.children), ["table-cell"] + (
                    ["heading"] if cell.tag == "th" else []))
                # Without a width, wrapped cells ask for one letter per line.
                for label in _labels(box):
                    longest = max(map(len, label.get_text().split("\n")))
                    label.set_width_chars(min(longest, 24))
                grid.attach(box, x, y, 1, 1)
        return Gtk.ScrolledWindow(child=grid, vscrollbar_policy=Gtk.PolicyType.NEVER)

    def _attachment(self, node):
        link = node.find("a")
        url = (link.attrs.get("href") if link else None) or node.attrs.get("url") or ""
        name = node.attrs.get("caption") or node.attrs.get("filename") or "Attachment"
        image = node.find("img")
        open_file = lambda *_args: self._launch(urljoin(self._server, url))  # noqa: E731
        if image and image.attrs.get("src"):
            picture = self._images.picture(image.attrs["src"], node.attrs.get("alt") or name)
            button = Gtk.Button(child=picture, halign=Gtk.Align.START, tooltip_text=name,
                                css_classes=["flat", "image-button"])
        else:
            button = Gtk.Button(halign=Gtk.Align.START, child=Adw.ButtonContent(
                icon_name="mail-attachment-symbolic", label=name, can_shrink=True))
        button.connect("clicked", open_file)
        return button


def _labels(widget):
    if isinstance(widget, Gtk.Label):
        yield widget
    child = widget.get_first_child()
    while child:
        yield from _labels(child)
        child = child.get_next_sibling()


def _bytes(texture):
    return texture.get_width() * texture.get_height() * 4 if texture else 0
