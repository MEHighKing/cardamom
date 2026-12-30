"""Small Fizzy API client. Has no GTK code, so it can be tested on its own."""

import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass
from html.parser import HTMLParser
from ipaddress import ip_address
from urllib.parse import quote, urlencode, urljoin, urlsplit

from . import APP_NAME, VERSION

TIMEOUT = 20
SLOWEST_REPLY = 90  # seconds for a whole answer, however it trickles in
MAX_REPLY_BYTES = 25_000_000
MAX_IMAGE_BYTES = 12_000_000
REMEMBERED_REPLIES = 80


class ApiError(Exception):
    """The server answered, but not with what we asked for."""

    def __init__(self, status, message, retry_after=0):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after  # seconds the server asked us to wait


class Offline(Exception):
    """The server could not be reached."""


class SignedOut(Exception):
    """The session is missing, expired or was revoked."""


@dataclass(frozen=True)
class Page:
    items: list
    next_url: str | None = None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None


def normalise_server(text):
    """Turn what someone typed into a base address, or raise ValueError."""
    text = text.strip().rstrip("/")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise ValueError("Enter an address such as https://fizzy.example.com")
    if parts.scheme == "http" and not _is_local(parts.hostname):
        raise ValueError("Use an https:// address. Plain http would let others on the network "
                         "read your boards and use your account.")
    return f"{parts.scheme}://{parts.netloc}"


def _is_local(host):
    """This computer or the local network, where plain http is a fair choice."""
    try:
        address = ip_address(host)
        return address.is_loopback or address.is_private
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home.arpa", ".internal", ".localhost"))


def _origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.netloc


class Client:
    def __init__(self, server, session_token=None):
        self.server = normalise_server(server)
        self.session_token = session_token
        self.mentions = False  # allow the one page that isn't in Fizzy's documented API
        self.read_only = True  # nothing can be changed until the app says so
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._etags = OrderedDict()  # url: (etag, answer), least recently used first
        self._lock = threading.Lock()

    # -- requests ---------------------------------------------------------

    def _open(self, method, url, data=None, cookie=None, headers=None,
              limit=MAX_REPLY_BYTES):
        """Return (status, headers, body). Never follows a redirect."""
        send = {
            "Accept": "application/json",
            "User-Agent": f"{APP_NAME}/{VERSION}",
            **(headers or {}),
        }
        # The session must never reach another host, whatever URL we were given.
        if cookie and _origin(url) == _origin(self.server):
            send["Cookie"] = f"{cookie[0]}={quote(cookie[1], safe='')}"
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            send["Content-Type"] = "application/json"
        request = urllib.request.Request(url, body, send, method=method)
        try:
            with self._opener.open(request, timeout=TIMEOUT) as response:
                return response.status, response.headers, _read(response, limit)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.headers, _read(error, limit)
        except (OSError, ValueError) as error:
            raise Offline(str(getattr(error, "reason", error))) from error

    def _session_cookie(self):
        if not self.session_token:
            raise SignedOut
        return "session_token", self.session_token

    def _get(self, url):
        """GET JSON, reusing the last answer when the server says it's unchanged."""
        with self._lock:
            etag, cached = self._etags.get(url, (None, None))
            if cached:
                self._etags.move_to_end(url)
        status, headers, body = self._open(
            "GET", url, cookie=self._session_cookie(),
            headers={"If-None-Match": etag} if etag else None)

        if status == 304 and cached:
            return cached
        # Fizzy sends signed-out API requests to its sign-in page.
        if status in (301, 302, 303, 307, 401):
            raise SignedOut
        if status != 200:
            raise ApiError(status, _message(status), _seconds(headers.get("Retry-After")))
        try:
            data = json.loads(body)
        except ValueError as error:
            raise ApiError(status, "The server sent something that isn’t Fizzy data.") from error

        result = Page(data, self._next_url(headers.get("Link")))
        if headers.get("ETag"):
            with self._lock:
                self._etags[url] = (headers["ETag"], result)
                self._etags.move_to_end(url)
                while len(self._etags) > REMEMBERED_REPLIES:
                    self._etags.popitem(last=False)
        return result

    def _next_url(self, link):
        match = re.search(r'<([^>]+)>;\s*rel="?next"?', link or "")
        if not match:
            return None
        url = urljoin(self.server, match[1])
        return url if _origin(url) == _origin(self.server) else None

    def _url(self, slug, path, query=()):
        url = f"{self.server}/{slug.strip('/')}/{path}.json"
        return f"{url}?{urlencode(query)}" if query else url

    # -- signing in -------------------------------------------------------

    def request_code(self, email):
        """Email a sign-in code. Returns the token that must go with it."""
        status, _headers, body = self._open(
            "POST", self.server + "/session", {"email_address": email})
        if status == 201:
            return _field(body, "pending_authentication_token")
        if status == 422:
            raise ApiError(status, "That doesn’t look like a valid email address.")
        raise ApiError(status, _message(status))

    def submit_code(self, pending_token, code):
        status, _headers, body = self._open(
            "POST", self.server + "/session/magic_link", {"code": code},
            cookie=("pending_authentication_token", pending_token))
        if status == 401:
            raise ApiError(status, "That code didn’t work. Check it and try again.")
        if status != 200:
            raise ApiError(status, _message(status))
        self.session_token = _field(body, "session_token")
        return self.session_token

    def sign_out(self):
        if self.session_token:
            self._open("DELETE", self.server + "/session", cookie=self._session_cookie())
            self.session_token = None

    # -- reading ----------------------------------------------------------

    def accounts(self):
        return self._get(self.server + "/my/identity.json").items["accounts"]

    def boards(self, slug):
        return self._all(self._url(slug, "boards"))

    def columns(self, slug, board_id):
        return self._get(self._url(slug, f"boards/{board_id}/columns")).items

    def column_cards(self, slug, board_id, column_id):
        return self._get(self._url(slug, f"boards/{board_id}/columns/{column_id}/cards"))

    def indexed_cards(self, slug, board_id, index):
        """Cards in a built-in column: "maybe", "not_now" or "closed"."""
        return self._get(self._url(
            slug, "cards", [("board_ids[]", board_id), ("indexed_by", index)]))

    def latest_activity(self, slug, board_id):
        """IDs of recent events on a board. Cheap to ask, and new when something happens."""
        page = self._get(self._url(slug, "activities", [("board_ids[]", board_id)]))
        return [event["id"] for event in page.items]

    def events_since(self, slug, since):
        """What happened on every board you can see, back to a time (or one page's worth)."""
        page = self._get(self._url(slug, "activities"))
        events = list(page.items)
        for _more in range(4):
            if not since or not page.next_url or not events or events[-1]["created_at"] <= since:
                break
            page = self._get(page.next_url)
            events += page.items
        return events

    def my_cards(self, slug, user_id):
        """Open cards assigned to someone, on every board they can see."""
        page = self._get(self._url(slug, "cards", [("assignee_ids[]", user_id)]))
        cards = list(page.items)
        for _more in range(3):
            if not page.next_url:
                break
            page = self._get(page.next_url)
            cards += page.items
        return cards

    def next_cards(self, url):
        return self._get(url)

    def _all(self, url):
        items = []
        while url:
            page = self._get(url)
            items += page.items
            url = page.next_url
        return items

    def card(self, slug, number):
        return self._get(self._url(slug, f"cards/{number}")).items

    def comments(self, slug, number):
        return self._all(self._url(slug, f"cards/{number}/comments"))

    def tags(self, slug):
        return self._all(self._url(slug, "tags"))

    def assignable(self, slug, board_id):
        """The people who can see a board, and so can be given its cards."""
        users = self._all(self._url(slug, "users"))
        board = self._get(self._url(slug, f"boards/{board_id}")).items
        if board.get("all_access", True):
            return users
        allowed = set(board.get("user_ids") or [])
        return [user for user in users if user["id"] in allowed]

    def mentionable(self, slug, board_id):
        """[(name, signed ID)] for everyone who can be mentioned on a board.

        This is the page Fizzy's own editor uses, not part of its documented API,
        so it's only asked for when the user has turned mentions on.
        """
        if not self.mentions:
            raise ApiError(0, "Mentions are turned off in Preferences.")
        url = f"{self.server}/{slug.strip('/')}/prompts/boards/{board_id}/users"
        status, _headers, body = self._open(
            "GET", url, cookie=self._session_cookie(), headers={"Accept": "text/html"})
        if status in (301, 302, 303, 307, 401):
            raise SignedOut
        people = _PeopleParser()
        if status == 200:
            people.feed(body.decode("utf-8", "replace"))
        if not people.found:
            raise ApiError(status, "Fizzy didn’t send the list of people to mention.")
        return people.found

    def image(self, url):
        """Return a picture's bytes, or None when there isn't one we can show."""
        url = urljoin(self.server, url)
        if _origin(url) != _origin(self.server):
            return None  # don't let a card make us call other websites
        for _hop in range(4):
            if urlsplit(url).scheme not in ("https", urlsplit(self.server).scheme):
                return None
            status, headers, body = self._open(
                "GET", url, cookie=self._session_cookie(), headers={"Accept": "image/*"},
                limit=MAX_IMAGE_BYTES)
            if status in (301, 302, 303, 307, 308) and headers.get("Location"):
                url = urljoin(url, headers["Location"])
                continue
            kind = (headers.get("Content-Type") or "").split(";")[0]
            if status == 200 and kind in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                return body
            return None
        return None

    # -- changing ---------------------------------------------------------

    def _send(self, method, slug, path, data=None, key=None):
        """Every change to a board goes through here, so this is where read-only is enforced."""
        if self.read_only:
            raise ApiError(0, "Read-only mode is on, so nothing was changed.")
        headers = {"Idempotency-Key": f'"{key}"'} if key else None
        status, _headers, body = self._open(
            method, self._url(slug, path), data, self._session_cookie(), headers)
        if status in (301, 302, 303, 307, 401):
            raise SignedOut
        if status not in (200, 201, 204):
            raise ApiError(status, _message(status))
        try:
            return json.loads(body) if body.strip() else None
        except ValueError:
            return None

    def create_card(self, slug, board_id, title, description, key):
        """Returns the new card. Fizzy always starts it in "Maybe?"."""
        card = self._send("POST", slug, f"boards/{board_id}/cards",
                          {"card": {"title": title, "description": description}}, key)
        if not card or "number" not in card:
            raise ApiError(0, "Fizzy didn’t confirm the new card. Check the board before trying again.")
        return card

    def update_card(self, slug, number, **fields):
        return self._send("PUT", slug, f"cards/{number}", {"card": fields})

    def move_card(self, slug, number, place):
        """`place` is a column's ID, or "maybe", "not_now" or "closed"."""
        path = f"cards/{number}"
        if self.card(slug, number).get("closed") and place != "closed":
            self._send("DELETE", slug, f"{path}/closure")
        if place == "closed":
            self._send("POST", slug, f"{path}/closure")
        elif place == "not_now":
            self._send("POST", slug, f"{path}/not_now")
        elif place == "maybe":
            self._send("DELETE", slug, f"{path}/triage")
        else:
            self._send("POST", slug, f"{path}/triage", {"column_id": place})

    def set_golden(self, slug, number, golden):
        self._send("POST" if golden else "DELETE", slug, f"cards/{number}/goldness")

    # Fizzy only offers a toggle for these two, so check first: a teammate may
    # have already made the same change.

    def set_assigned(self, slug, number, user_id, assigned):
        card = self.card(slug, number)
        if card.get("has_more_assignees"):
            raise ApiError(0, "This card has too many people to change here. Open it in your browser.")
        if (user_id in [user["id"] for user in card.get("assignees") or []]) != assigned:
            self._send("POST", slug, f"cards/{number}/assignments", {"assignee_id": user_id})

    def set_tagged(self, slug, number, title, tagged):
        title = title.strip().lstrip("#").strip()
        current = [tag.casefold() for tag in self.card(slug, number)["tags"]]
        if title and (title.casefold() in current) != tagged:
            self._send("POST", slug, f"cards/{number}/taggings", {"tag_title": title})

    def add_step(self, slug, number, content, key):
        self._send("POST", slug, f"cards/{number}/steps", {"step": {"content": content}}, key)

    def update_step(self, slug, number, step_id, **fields):
        self._send("PUT", slug, f"cards/{number}/steps/{step_id}", {"step": fields})

    def rename_step(self, slug, number, step_id, old, new):
        now = next((s for s in self.card(slug, number)["steps"] if s["id"] == step_id), None)
        if not now or now["content"] != old:
            raise ApiError(0, "Someone else changed that step, so yours wasn’t saved.")
        self.update_step(slug, number, step_id, content=new)

    def delete_step(self, slug, number, step_id):
        self._send("DELETE", slug, f"cards/{number}/steps/{step_id}")

    def add_comment(self, slug, number, body, key):
        self._send("POST", slug, f"cards/{number}/comments", {"comment": {"body": body}}, key)

    def comment(self, slug, number, comment_id):
        return self._get(self._url(slug, f"cards/{number}/comments/{comment_id}")).items

    def update_comment(self, slug, number, comment_id, body):
        self._send("PUT", slug, f"cards/{number}/comments/{comment_id}", {"comment": {"body": body}})

    def delete_comment(self, slug, number, comment_id):
        self._send("DELETE", slug, f"cards/{number}/comments/{comment_id}")


class _PeopleParser(HTMLParser):
    """Reads <lexxy-prompt-item sgid="…"> and the name in its menu template."""

    def __init__(self):
        super().__init__()
        self.found = []
        self._sgid = None
        self._name = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "lexxy-prompt-item":
            self._sgid = attrs.get("sgid")
        elif tag == "template" and attrs.get("type") == "menu":
            self._name = ""

    def handle_data(self, data):
        if self._name is not None:
            self._name += data

    def handle_endtag(self, tag):
        if tag == "template" and self._name is not None:
            name = " ".join(self._name.split())
            if name and self._sgid:
                self.found.append((name, self._sgid))
            self._name = None


def _read(response, limit):
    """Read an answer, but give up on one that is endless or absurdly large."""
    chunks, size, deadline = [], 0, time.monotonic() + SLOWEST_REPLY
    while chunk := response.read1(65536):
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            raise ApiError(0, "Fizzy sent more than Cardamom can handle.")
        if time.monotonic() > deadline:
            raise OSError("the answer took too long")
    return b"".join(chunks)


def _seconds(text):
    return min(int(text), 3600) if (text or "").isdigit() else 0


def _field(body, name):
    try:
        return json.loads(body)[name]
    except (ValueError, KeyError, TypeError) as error:
        raise ApiError(200, "That address doesn’t seem to be a Fizzy server.") from error


def _message(status):
    return {
        403: "You don’t have access to that.",
        404: "That couldn’t be found. It may have been deleted.",
        422: "Fizzy didn’t accept that change.",
        429: "Too many attempts. Wait a few minutes and try again.",
    }.get(status, f"Fizzy couldn’t complete that (error {status}).")
