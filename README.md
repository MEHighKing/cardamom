# Cardamom

An unofficial desktop app for [Fizzy](https://fizzy.do) boards, built with Python, GTK 4 and libadwaita.

Cardamom is an independent project. It isn't made, endorsed or supported by 37signals.

![A Cardamom window with a board on the left and an open card on the right](docs/screenshot.webp)

Cardamom starts in **read-only mode**: you can look at everything and change nothing. Click **Read-Only** in the header bar, or use the main menu, to allow editing. Your choice is remembered.

Click a card to open it in the side panel. With editing allowed, you can edit its title and description, move it between columns, assign people, change tags, tick off steps, and write comments.

To add a card, click **+** at the top of a column or press Ctrl+N. You can choose its board, column, people and tags before adding it.

Descriptions and comments are edited as Markdown. Anything Markdown can't show, such as a table or an image, appears as a chip like `[[Table]]` and is saved back exactly as it was.

## Install

Both downloads are under [Releases](https://github.com/MEHighKing/cardamom/releases).

### Debian package

On Ubuntu 24.04, Linux Mint 22, Debian 13 or newer, download the `.deb`, then:

    sudo apt install ./cardamom_*_all.deb

Cardamom appears in your app menu. To remove it, run `sudo apt remove cardamom`.

### AppImage

The AppImage runs on most 64-bit Intel and AMD systems from 2024 or later. It is tested on Fedora, Arch and Debian. Nothing needs installing:

    chmod +x Cardamom-*-x86_64.AppImage
    ./Cardamom-*-x86_64.AppImage

If it complains about FUSE, add `--appimage-extract-and-run`. To get it in your app menu, use a tool such as Gear Lever.

### Updates

Choose **Check for Updates…** in the main menu. If there's a newer version, **Download** opens its page on GitHub. Cardamom only checks when you ask it to.

## Run it without installing

You need GTK 4.14+, libadwaita 1.5+, PyGObject and libsecret.

- Debian/Ubuntu: `sudo apt install python3-gi gir1.2-adw-1 gir1.2-secret-1`
- Fedora: `sudo dnf install python3-gobject libadwaita libsecret`
- Arch: `sudo pacman -S python-gobject libadwaita libsecret`

Then, from this folder:

    ./run

Sign in with your Fizzy email address and the code Fizzy sends you. Your session is kept in the system keyring. A self-hosted server must use `https://`, unless it's on your own computer or local network.

## Mentions

Mentioning people with `@` is turned off to begin with, because it uses a page that isn't part of Fizzy's official API and could stop working at any time. To use it, turn on **Mention people with @** in Preferences. Everything else uses the official API.

## Tray

Turn on **Keep running in the tray** in Preferences. Closing the window then hides Cardamom, and the tray icon lists the cards assigned to you. Choose **New Card…** there to add a card from a small form, without opening the whole app.

Cards in one column, "Working" unless you change it, come first.

KDE Plasma and most desktops show tray icons. GNOME needs the AppIndicator extension, which Ubuntu includes. Without a tray, closing the window quits as usual.

## Notifications

Cardamom tells you when someone else assigns you a card. Click the notification to open the card. It checks every 2 minutes while running, including in the tray. You can turn this off in Preferences.

Cardamom never starts itself. To have it start when you log in, add it to your desktop's startup applications.

## Try it with made-up data

    python3 tests/mock_server.py

Then start Cardamom, turn on "Self-hosted server", enter `http://127.0.0.1:8099`, and sign in with any email and the code `ABC123`.

## Shortcuts

| Keys | Action |
|---|---|
| Ctrl+N | New card |
| Ctrl+R or F5 | Refresh |
| F9 | Show or hide the board list |
| Ctrl+O | Open the board in your browser |
| Esc | Close the card (unsaved text is kept until you quit) |
| Ctrl+Enter | Save the description, post the comment or add the card |
| Ctrl+B, Ctrl+I, Ctrl+K | Bold, italic, link |
| Ctrl+, | Preferences |
| Ctrl+Q | Quit, even when the tray is on |

## Tests

    python3 -m unittest discover tests

## License

Copyright © 2026 MeHighKing. Released under the [GNU GPL, version 3 or later](COPYING).
