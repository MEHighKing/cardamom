"""A pretend Fizzy server with made-up data. Sign in with the code ABC123."""

import json
import re
import sys
import threading
from html import unescape
from datetime import datetime, timedelta, timezone
from hashlib import md5
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

TOKEN = "ab+c/d==--9f"
BOARDS = {"b1": "Editorial", "b2": "Website", "b3": "Videos"}
PEOPLE = ["Maya Iyer", "Leo Hart", "Noor Aziz", "Sam Okoro"]


def build(base):
    def user(name):
        return {"id": name, "name": name, "avatar_url": f"{base}/1/users/{name[0]}/avatar"}

    def card(number, title, hours, text="", tags=(), people=(), golden=False, files=False):
        return {
            "id": f"c{number}", "number": number, "title": title, "description": text,
            "tags": list(tags), "golden": golden, "has_attachments": files,
            "last_active_at": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(),
            "url": f"{base}/1/cards/{number}", "assignees": [user(PEOPLE[i]) for i in people]}

    columns = [("w", "Writing", "4"), ("e", "Editing", "3"), ("g", "Graphics", "8"), ("s", "Scheduled", "6")]
    cards = {
        "maybe": [
            card(48, "Compare terminal file managers", 2, "Yazi, nnn, ranger and lf. Focus on previews and plugins.", ["terminal"]),
            card(47, "Beginner guide to systemd timers", 9, "", ["tutorial"]),
            card(44, "Is Wayland screen sharing finally boring?", 30, "Test on three desktops before pitching."),
            card(41, "Reader question: dual monitors with different scaling", 80, "", ["reader"])],
        "w": [
            card(46, "Ten GNOME settings worth changing first", 1, "Keep it to things that ship with GNOME. No extensions in this one.", ["gnome", "list"], [0], golden=True, files=True),
            card(43, "Hands-on with a rolling release for a month", 5, "Notes are in the shared folder.", ["review"], [1, 2])],
        "e": [card(39, "Explain Flatpak permissions without the jargon", 20, "Second pass on the portal section, then ready.", ["flatpak", "tutorial", "security", "beginner"], [3, 0])],
        "g": [card(37, "Cover art for the shell scripting series", 26, "Same palette as last time.", ["design"], [2], files=True)],
        "s": [],
        "not_now": [card(21, "History of the penguin mascot", 900, "Nice idea for a slow week.")],
        "closed": [card(n, f"Published article number {n}", 100 + n, "", ["done"], [n % 4]) for n in range(36, 24, -1)],
    }
    people = [{**user(name), "role": "member", "active": True} for name in PEOPLE]
    data = {"columns": columns, "cards": {}, "comments": {}, "people": people, 
            "tags": ["design", "gnome", "list", "review", "tutorial"], "next": 100, "events": 0, "feed": [], "keys": {}, "fail_create": 0, "log": []}
    for place, items in cards.items():
        for item in items:
            item.update(place=place, steps=[], creator=people[1], image_url=None,
                        created_at=item["last_active_at"], has_more_assignees=False,
                        description=item["description"] and f"<p>{item['description']}</p>",
                        board={"id": "b1", "name": "Editorial"})
            data["cards"][item["number"]] = item
            data["comments"][item["number"]] = []
    main = data["cards"][46]
    main["description"] = (
        "<p>Keep it to things that <strong>ship with GNOME</strong>. No extensions in this one, and "
        '<a href="https://example.com/style">follow the style guide</a>.</p><h3>Must cover</h3>'
        "<ul><li>Night light</li><li>Workspaces on every monitor</li><li>Compose key</li></ul>"
        '<figure class="lexxy-content__table-wrapper"><table><tbody><tr><th><p>Section</p></th><th><p>Owner</p></th></tr>'
        "<tr><td><p>Appearance</p></td><td><p>Maya</p></td></tr><tr><td><p>Keyboard</p></td><td><p>Leo</p></td></tr></tbody></table></figure>")
    main["steps"] = [{"id": "s1", "content": "Pick the ten settings", "completed": True},
                     {"id": "s2", "content": "Take light and dark screenshots", "completed": False}]
    data["comments"][46] = [
        comment("m0", {"id": "sys", "name": "Fizzy", "role": "system"}, "Leo moved this to “Writing”"),
        comment("m1", people[1], f"<p>{mention('Maya Iyer')} could you check the <code>gsettings</code> commands?</p>"),
        comment("m2", people[0], "<p>Yes, today. The compose key one needs a <em>second look</em>.</p>")]
    return data


def happen(data, action, who, number, assignees=()):
    """Add an event to the feed, newest last."""
    count = len(data["feed"])
    data["feed"].append({
        "id": f"f{count}", "action": action, "creator": data["people"][who], "eventable_type": "Card",
        "created_at": f"2026-12-30T05:{count // 60:02}:{count % 60:02}.000Z",
        "eventable": data["cards"][number],
        "particulars": {"assignee_ids": [data["people"][i]["id"] for i in assignees]} if assignees else {}})


def mention(name):
    return (f'<action-text-attachment sgid="sgid-{name}" '
            'content-type="application/vnd.actiontext.mention"></action-text-attachment>')


def comment(key, creator, body):
    now = datetime.now(timezone.utc).isoformat()
    return {"id": key, "creator": creator, "created_at": now, "body": body}


def draw(html):
    """Fill in mentions, as the real server does when it returns rich text."""
    def fill(match):
        name = unescape(re.search('sgid="sgid-([^"]+)"', match[1])[1])
        return f'{match[1]}<img title="{name}">\n {name.split()[0]}\n</action-text-attachment>'
    html = re.sub(r"(<action-text-attachment[^>]*>)</action-text-attachment>", fill, html)
    return f'<div class="action-text-content">\n  {html}\n</div>\n'


def plain(html):
    return unescape(" ".join(re.sub("<[^>]+>", " ", draw(html)).split()))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, status, data=None, headers=()):
        body = b"" if data is None else json.dumps(data).encode()
        etag = f'"{md5(body).hexdigest()}"'
        if status == 200 and self.headers.get("If-None-Match") == etag:
            status, body = 304, b""
        self.send_response(status)
        self.send_header("ETag", etag)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def has_cookie(self, name):
        return unquote(self.headers.get("Cookie", "")) == f"{name}={TOKEN}"

    def body(self):
        size = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(size)) if size else {}

    def show_card(self, card):
        columns = {c[0]: c for c in self.server.data["columns"]}
        out = {k: v for k, v in card.items() if k != "place"}
        out.update(description=plain(card["description"]), description_html=draw(card["description"]),
                   closed=card["place"] == "closed", postponed=card["place"] == "not_now")
        if card["place"] in columns:
            key, name, color = columns[card["place"]]
            out["column"] = {"id": key, "name": name, "color": f"var(--color-card-{color})"}
        return out

    def show_comment(self, item):
        return {**item, "body": {"html": draw(item["body"]), "plain_text": plain(item["body"])}}

    def do_POST(self):
        self.change("POST")

    def do_PUT(self):
        self.change("PUT")

    def do_DELETE(self):
        self.change("DELETE")

    def change(self, method):
        body = self.body()
        if self.path == "/session" and method == "POST":
            return self.reply(201, {"pending_authentication_token": TOKEN})
        if self.path == "/session/magic_link":
            good = self.has_cookie("pending_authentication_token") and body["code"] == "ABC123"
            return self.reply(200, {"session_token": TOKEN}) if good else self.reply(401, {})
        if not self.has_cookie("session_token"):
            return self.reply(302, headers=[("Location", "/session/new")])
        if self.path == "/session":
            return self.reply(204)
        with self.server.lock:
            self.reply(*self.apply(method, self.path, body))

    def apply(self, method, path, body):
        data = self.server.data
        if created := re.fullmatch(r"/1/boards/(\w+)/cards\.json", path):
            if data["fail_create"]:
                data["fail_create"] -= 1
                return 500, {}
            data["log"].append((method, path, body))
            key = self.headers.get("Idempotency-Key")
            if key not in data["keys"]:
                number = max(data["cards"]) + 1
                data["keys"][key] = number
                data["events"] += 1
                now = datetime.now(timezone.utc).isoformat()
                data["cards"][number] = {
                    "id": f"c{number}", "number": number, "tags": [], "golden": False,
                    "has_attachments": False, "last_active_at": now, "created_at": now,
                    "url": f"/1/cards/{number}", "assignees": [], "place": "maybe", "steps": [],
                    "creator": data["people"][0], "image_url": None, "has_more_assignees": False,
                    "board": {"id": created[1], "name": BOARDS[created[1]]}, **body["card"]}
                data["comments"][number] = []
            return 201, self.show_card(data["cards"][data["keys"][key]])
        match = re.fullmatch(r"/1/cards/(\d+)(?:/(\w+)(?:/(\w+))?)?\.json", path)
        if not match or int(match[1]) not in data["cards"]:
            return 404, {}
        data["log"].append((method, path, body))
        number, part, key = int(match[1]), match[2], match[3]
        card = data["cards"][number]
        data["next"] += 1
        data["events"] += 1
        if part is None:
            card.update(body["card"])
            return 200, self.show_card(card)
        if part == "closure":
            card["place"] = "closed" if method == "POST" else "maybe"
        elif part == "not_now":
            card["place"] = "not_now"
        elif part == "triage":
            card["place"] = body["column_id"] if method == "POST" else "maybe"
        elif part == "goldness":
            card["golden"] = method == "POST"
        elif part == "taggings":
            title = body["tag_title"]
            card["tags"] = sorted(set(card["tags"]) ^ {title})
            data["tags"] = sorted({*data["tags"], title})
        elif part == "assignments":
            person = next(p for p in data["people"] if p["id"] == body["assignee_id"])
            there = [p for p in card["assignees"] if p["id"] != person["id"]]
            card["assignees"] = there if len(there) < len(card["assignees"]) else [*there, person]
        elif part in ("steps", "comments"):
            items = card["steps"] if part == "steps" else data["comments"][number]
            found = next((i for i in items if i["id"] == key), None)
            if method == "POST":
                # A key that was already used gets the first answer again, and nothing is added.
                sent = self.headers.get("Idempotency-Key")
                if made := data["keys"].get((path, sent)):
                    return (201 if any(i["id"] == made for i in items) else 404), {}
                if part == "steps":
                    items.append({"id": f"n{data['next']}", "completed": False, **body["step"]})
                else:
                    items.append(comment(f"n{data['next']}", data["people"][0], body["comment"]["body"]))
                if sent:
                    data["keys"][path, sent] = items[-1]["id"]
                return 201, {}
            if not found:
                return 404, {}
            if method == "DELETE":
                items.remove(found)
            else:
                found.update(body[part[:-1]])
                return 200, {}
        return 204, None

    def do_GET(self):
        if not self.has_cookie("session_token"):
            return self.reply(302, headers=[("Location", "/session/new")])
        data = self.server.data
        base = f"http://{self.headers['Host']}"
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        path = url.path.removesuffix(".json")
        if path == "/my/identity":
            return self.reply(200, {"accounts": [{"id": "a", "name": "Penguin Press", "slug": "/1",
                                                  "user": data["people"][0]}]})
        if path == "/1/boards":
            return self.reply(200, [{"id": i, "name": n, "url": f"{base}/1/boards/{i}"} for i, n in
                                    BOARDS.items()])
        if match := re.fullmatch(r"/1/boards/(b\d)", path):
            count = 3 if match[1] == "b1" else 2
            return self.reply(200, {"id": match[1], "all_access": False,
                                    "user_ids": [p["id"] for p in data["people"][:count]]})
        if path == "/1/activities":
            if "board_ids[]" in query:
                return self.reply(200, [{"id": f"e{data['events']}"}])
            page = int(query.get("page", ["1"])[0])
            feed = [{**e, "eventable": self.show_card(e["eventable"])} for e in data["feed"][::-1]]
            link = [("Link", f'<{base}{url.path}?page={page + 1}>; rel="next"')] if len(feed) > page * 5 else []
            return self.reply(200, feed[(page - 1) * 5:page * 5], link)
        if path == "/1/users":
            return self.reply(200, data["people"])
        if path == "/1/tags":
            return self.reply(200, [{"id": t, "title": t} for t in data["tags"]])
        if path.startswith("/1/prompts/boards/"):
            page = "".join(
                f'<lexxy-prompt-item search="{n} X" sgid="sgid-{n}"><template type="menu"><img title="{n}">\n {n}\n'
                f'</template><template type="editor">{n.split()[0]}</template></lexxy-prompt-item>' for n in PEOPLE[:3])
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page.encode())))
            self.end_headers()
            return self.wfile.write(page.encode())
        if match := re.fullmatch(r"/1/cards/(\d+)(/comments(?:/(\w+))?)?", path):
            number = int(match[1])
            if number not in data["cards"]:
                return self.reply(404, {})
            if match[3]:
                return self.reply(200, self.show_comment(
                    next(c for c in data["comments"][number] if c["id"] == match[3])))
            if match[2]:
                return self.reply(200, [self.show_comment(c) for c in data["comments"][number]])
            return self.reply(200, self.show_card(data["cards"][number]))
        if path.endswith("/columns"):
            return self.reply(200, [{"id": i, "name": n, "color": f"var(--color-card-{c})"}
                                    for i, n, c in data["columns"]])
        if path.endswith("/cards"):
            page = int(query.get("page", ["1"])[0])
            if "assignee_ids[]" in query:
                who = query["assignee_ids[]"][0]
                return self.reply(200, [self.show_card(c) for c in data["cards"].values()
                                        if c["place"] not in ("closed", "not_now")
                                        and who in [p["id"] for p in c["assignees"]]])
            board = query["board_ids[]"][0] if "board_ids[]" in query else path.split("/")[3]
            key = query["indexed_by"][0] if "indexed_by" in query else path.split("/")[-2]
            items, size = [self.show_card(c) for c in data["cards"].values() if c["place"] == key and c["board"]["id"] == board], 8
            more = len(items) > page * size
            link = [("Link", f'<{base}{url.path}?board_ids[]={board}&indexed_by={key}&page={page + 1}>; rel="next"')] if more else []
            return self.reply(200, items[(page - 1) * size:page * size], link)
        self.reply(404, {})


def serve(port=8099):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.lock = threading.Lock()
    server.data = build(f"http://127.0.0.1:{server.server_port}")
    return server


if __name__ == "__main__":
    print("Pretend Fizzy at http://127.0.0.1:8099 (code: ABC123). Ctrl+C to stop.")
    try:
        serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8099).serve_forever()
    except KeyboardInterrupt:
        pass
