"""Every keyboard shortcut, grouped by where it works (plain data, no Qt).

The Ctrl+? window and the user guide both show this list; a test checks that no binding in the code is missing."""
from __future__ import annotations

GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Anywhere", [
        ("Ctrl+?", "Show all shortcuts (Shift is not needed)"),
        ("F1", "Open the user guide"),
        ("Ctrl+,", "Settings"),
        ("Ctrl+Shift+L", "Show or hide the command log"),
        ("Ctrl+Q", "Quit"),
    ]),
    ("Servers", [
        ("Ctrl+N", "Add server"),
        ("Ctrl+O", "Open (connect to) the selected server"),
        ("Ctrl+E", "Edit the selected server"),
        ("Delete", "Delete the selected server"),
        ("Ctrl+W", "Close the selected connection"),
    ]),
    ("Keys", [
        ("Ctrl+F", "Focus the key pattern box"),
        ("Enter", "Scan (in the pattern box)"),
        ("F5, Ctrl+R", "Refresh the key list (while the reconnect banner shows: retry now)"),
        ("Esc", "Clear the pattern; press again to move to the key tree"),
        ("↑, ↓", "Move through keys"),
        ("→, ←", "Open or close a folder"),
        ("Enter, Space", "Open or close the selected folder"),
        ("Ctrl+C", "Copy the selected key's name"),
    ]),
    ("Values", [
        ("Alt+1, Alt+2, Alt+3, Alt+4", "Raw, Text, Hex, JSON view"),
        ("Ctrl+Shift+I", "Show invisible characters"),
        ("Ctrl+Shift+M", "Minify JSON"),
        ("Shift+F5", "Reload the value from the server"),
        ("Alt+Left, Alt+Right", "Previous or next page"),
    ]),
    ("Streams", [
        ("Ctrl+1, Ctrl+2, Ctrl+3", "Summary, Entries, Groups tab"),
        ("Alt+Left, Alt+Right", "Newer or older entries; previous or next pending page"),
        ("Alt+Up", "Go back up from groups, consumers or pending entries"),
        ("Ctrl+Shift+N", "Add an entry"),
        ("Ctrl+Delete", "Delete the selected entry"),
        ("Ctrl+Shift+A", "Acknowledge the selected pending entries"),
    ]),
    ("Add and publish windows", [
        ("Ctrl+Return", "Add or publish"),
        ("Ctrl+Shift+N", "Add a field"),
        ("Ctrl+Delete", "Remove the field"),
    ]),
    ("Console", [
        ("Enter", "Run the command"),
        ("Shift+Enter", "New line"),
        ("↑, ↓", "Walk the command history"),
        ("Ctrl+R", "Search the command history"),
    ]),
    ("Command log", [
        ("Ctrl+Shift+F", "Focus the filter box"),
        ("Ctrl+C", "Copy the selected commands"),
        ("Esc", "Clear the filter; press again to close the log"),
    ]),
    ("Pub/Sub window", [
        ("Ctrl+L", "Focus the channel name box"),
        ("Ctrl+F", "Focus the message filter"),
        ("Alt+1, Alt+2, Alt+3, Alt+4", "Raw, Text, JSON, Hex payload"),
        ("Ctrl+P", "Pause or resume the list"),
        ("Ctrl+Shift+K", "Clear the messages"),
        ("Ctrl+M", "Publish a message"),
        ("Ctrl+End", "Jump to the latest message"),
        ("Delete", "Unsubscribe the selected channel"),
        ("Ctrl+W", "Close the window"),
    ]),
]


def keys_text(keys: str) -> str:
    return keys.replace(", ", "  ")
