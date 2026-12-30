import random
import re
import sys
import time
import unittest
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from cardamom.richtext import (  # noqa: E402
    Embeds, TooComplex, canonical, html_to_markdown, markdown_to_html, parse, same_content)

MENTION = ('<action-text-attachment sgid="abc" content-type="application/vnd.actiontext.mention">'
           '<img title="Maya Iyer" src="/a"> Maya </action-text-attachment>')
IMAGE = ('<action-text-attachment sgid="img" content-type="image/png" filename="moon.png" '
         'presentation="gallery"><figure><img src="/x"></figure></action-text-attachment>')
TABLE = ('<figure class="lexxy-content__table-wrapper"><table><tbody><tr><td><p>One</p></td>'
         '<td><p>Two</p></td></tr></tbody></table></figure>')


def drawn(html):
    """Fill mentions back in, the way the server does when it returns a page."""
    return re.sub(r'(application/vnd.actiontext.mention">)(</)', r"\1 Maya \2", html)


def markdown(html):
    return html_to_markdown(html)[0]


class RoundTrip(unittest.TestCase):
    def assertKept(self, html):
        text, embeds = html_to_markdown(html)
        back = markdown_to_html(text, embeds)
        try:
            self.assertEqual(canonical(parse(back)), canonical(parse(html)), text)
        except Exception:
            self.assertTrue(same_content(back, html), f"{html}\n{text}\n{back}")
        self.assertEqual(html_to_markdown(drawn(back))[0], text, "changes again on a second save")
        return text

    def test_everyday_formatting(self):
        for html, expected in (
                ("<p>Hello</p><p>there</p>", "Hello\n\nthere"),
                ("<p>one<br>two</p>", "one\ntwo"),
                ("<p>a <strong>bold <em>both</em></strong> b</p>", "a **bold *both*** b"),
                ("<p><b>bold </b>x</p>", "**bold** x"),
                ("<p><s>old</s> <u>under</u> <code>a*b</code></p>", "~~old~~ <u>under</u> `a*b`"),
                ("<h2>Title</h2><hr>", "## Title\n\n---"),
                ('<p>See <a href="https://a.b/c_d">this</a></p>', "See [this](https://a.b/c_d)"),
                ('<p><a href="https://a.b/c_d" rel="noopener">https://a.b/c_d</a>.</p>', "https://a.b/c_d."),
                ("<blockquote><p>a</p><p>b</p></blockquote>", "> a\n>\n> b"),
                ('<ul><li value="1">x</li><li value="2" class="lexxy-nested-listitem"><ol><li>y</li></ol></li>'
                 '<li value="2">z</li></ul>', "- x\n   1. y\n- z"),
                ('<ol start="4"><li>x</li><li>y</li></ol>', "4. x\n5. y"),
                ('<pre data-language="js" data-highlight-language="js">a = `1`<br><br>  b</pre>',
                 "```js\na = `1`\n\n  b\n```"),
                ("<p>a</p><p><br></p><p>b</p>", "a\n\n<br>\n\nb")):
            with self.subTest(html):
                self.assertEqual(self.assertKept(html), expected)

    def test_text_that_looks_like_markdown(self):
        for text in ("2 * 3 * 4", "*not italic*", "snake_case_name", "_private", "# not a heading",
                     "- not a list", "1. not a list", "&gt; not a quote", "[x](y)", "[[Table]]", "---",
                     "a `tick", "C:\\*dir\\", "~~x~~", "**", "&lt;u&gt;", "&lt;br&gt;", "```", "[ ] todo",
                     "http://", "a\\_b", "f(x)[0](1)", "***", "* * *"):
            with self.subTest(text):
                self.assertKept(f"<p>{text}</p>")
                self.assertKept(f"<ul><li>{text}</li></ul>")
                self.assertKept(f"<p>first<br>{text}</p>")

    def test_unusual_content_is_carried_through(self):
        for html, chip in ((TABLE, "[[Table]]"), (IMAGE, "[[Image: moon.png]]"),
                           ('<p><mark style="color: red;">hot</mark> x</p>', "[[Formatted text: hot x]]"),
                           ("<details><summary>More</summary><p>x</p></details>", "[[Formatted text: Morex]]"),
                           ('<div class="attachment-gallery attachment-gallery--2">' + IMAGE + IMAGE + "</div>", "[[Images]]"),
                           ('<p style="text-align: center">mid</p>', "[[Formatted text: mid]]")):
            with self.subTest(html):
                text = self.assertKept(f"<p>before</p>{html}<p>after</p>")
                self.assertEqual(text, f"before\n\n{chip}\n\nafter")

    def test_mentions(self):
        text, embeds = html_to_markdown(f"<p>Hi {MENTION}, ok?</p>")
        self.assertEqual(text, "Hi [[@Maya]], ok?")
        back = markdown_to_html(text.replace("ok", "**done**"), embeds)
        self.assertIn('sgid="abc"', back)
        self.assertIn("<strong>done</strong>", back)
        self.assertNotIn("<img", back)
        self.assertEqual(embeds.missing_from("Hi"), ["@Maya"])

    def test_two_people_with_one_name(self):
        html = f"<p>{MENTION} {MENTION.replace('abc', 'xyz')} {MENTION}</p>"
        self.assertEqual(self.assertKept(html), "[[@Maya]] [[@Maya (2)]] [[@Maya]]")

    def test_outer_wrapper_is_removed(self):
        self.assertEqual(markdown('<div class="action-text-content">\n  <p>x</p></div>'), "x")
        self.assertEqual(markdown('<div class="action-text-content">just text</div>'), "just text")

    def test_random_documents(self):
        rng = random.Random(7)
        words = ["a", "b c", "*", "_x", "1.", "#", "[", "](", "`", "\\", "~~", "&lt;", "x_y", " ", "-", "&gt;", "https://e.x/a_b"]

        def inline(depth=0):
            out = ""
            for _ in range(rng.randint(1, 5)):
                pick = rng.random()
                if pick < .55 or depth > 2:
                    out += rng.choice(words) + rng.choice(["", " "])
                elif pick < .85:
                    tag = rng.choice(["strong", "em", "s", "u", "code"])
                    out += f"<{tag}>{inline(depth + 1) if tag != 'code' else 'k*'}</{tag}>"
                elif pick < .92:
                    out += "<br>"
                else:
                    out += MENTION
            return out

        def block():
            kind = rng.choice(["p", "p", "h3", "list", "quote", "hr", "pre", "table"])
            if kind == "list":
                nested = f"<li><ul><li>{inline()}</li></ul></li>" if rng.random() < .4 else ""
                return f"<ol><li>{inline()}</li>{nested}<li>{inline()}</li></ol>"
            return {"quote": f"<blockquote><p>{inline()}</p></blockquote>", "hr": "<hr>",
                    "pre": '<pre data-language="plain">a ``` b<br># c</pre>', "table": TABLE,
                    }.get(kind) or f"<{kind}>{inline()}</{kind}>"

        for _ in range(3000):
            html = "".join(block() for _ in range(rng.randint(1, 4)))
            text, embeds = html_to_markdown(html)
            back = markdown_to_html(text, embeds)
            again, _ = html_to_markdown(drawn(back))
            self.assertEqual(again, text, html)
            # Compare what a reader sees, and every protected piece.
            letters = lambda h: "".join("".join(n.text() for n in parse(h)).split())  # noqa: E731
            self.assertEqual(letters(back), letters(html.replace(MENTION, MENTION.replace(" Maya ", ""))), text)
            for tag in ("<table", "sgid=", "<pre", "<hr"):
                self.assertEqual(back.count(tag), html.count(tag), text)


class Hostile(unittest.TestCase):
    """Nothing a teammate types may freeze or crash the app."""

    def test_speed(self):
        for text in ("**a " * 4000, "**a _b ~~c <u>d *e " * 800, "[" * 4000, "[a](" * 4000, "[[" * 4000,
                     "\\" * 4000, "*" * 4000, "`" * 4001, ">" * 200 + " a", "[**a" * 1000,
                     "\n".join("   " * i + "- x" for i in range(300))):
            with self.subTest(text[:12]):
                start = time.monotonic()
                markdown_to_html(text)
                html_to_markdown(f"<p>{escape(text)}</p>")
                self.assertLess(time.monotonic() - start, 3)

    def test_deep_nesting(self):
        for tag in ("div", "strong", "blockquote", "ul"):
            html = f"<{tag}>" * 3000 + "text"
            self.assertIn("text", "".join(node.text() for node in parse(html)))
            with self.assertRaises(TooComplex):
                html_to_markdown(html)


class FromMarkdown(unittest.TestCase):
    def test_typing(self):
        for text, html in (
                ("a _b_ *c* snake_case", "<p>a <em>b c</em> snake_case</p>"),
                ("* one\n* two\n  * three", "<ul><li>one</li><li>two<ul><li>three</li></ul></li></ul>"),
                ("**open", "<p>**open</p>"),
                ("<script>x</script>", "<p>&lt;script&gt;x&lt;/script&gt;</p>"),
                ("[x](javascript:alert)", "<p>[x](javascript:alert)</p>"),
                ("[[@Nobody]]", "<p>[[@Nobody]]</p>"),
                ("text\n- item", "<p>text</p><ul><li>item</li></ul>"),
                ("", "")):
            with self.subTest(text):
                self.assertEqual(markdown_to_html(text), html)

    def test_new_mention(self):
        embeds = Embeds()
        name = embeds.add('<action-text-attachment sgid="n"></action-text-attachment>', "@Leo Hart")
        self.assertEqual(markdown_to_html(f"[[{name}]] hi", embeds),
                         '<p><action-text-attachment sgid="n"></action-text-attachment> hi</p>')


if __name__ == "__main__":
    unittest.main()
