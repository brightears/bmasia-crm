"""Retired fixed passwords must not come back into tracked files.

This repository is public. Until December 2026 it held two fixed passwords of
the `admin` user and a Gmail app password. Only their hashes are kept here, and
a failure names the file and line, never the value.

To retire another password, add `_digest(value)` and its length below. Work the
digest out in a shell; don't write the value anywhere in the repository. Leave
out punctuation at its start or end: the letters and digits are found whatever
stands around them.
"""
import hashlib
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# digest -> length. Letters and digits only.
RETIRED_PASSWORDS = {
    "1a2f2104cea6bdf7b1a85d552e283eee8ea89dcc18dd86db0ef370ff5f1ebfa8": 9,  # admin
    "b84b62920b90e4cf1945f62d8ce1c4618d245a261a7b82a80df81fd2501550b5": 10,  # admin, reset_db.py
    "4e9706308e58b5e5ff3d1bf8765f5b838f0f85df17dc40d420461447aed270a6": 16,  # Gmail app password
}

# Google shows an app password as four groups of four letters. The lookahead
# also finds a group that starts inside another match.
APP_PASSWORD_IN_GROUPS = re.compile(
    rb"(?<![A-Za-z0-9])(?=([A-Za-z0-9]{4}(?:[^A-Za-z0-9\n]{1,3}[A-Za-z0-9]{4}){3})(?![A-Za-z0-9]))"
)


def _digest(value: bytes) -> str:
    return hashlib.sha256(b"bmasia-crm retired password:" + value).hexdigest()


def _lines_with_retired_password(content, retired, checked):
    """Line numbers holding a retired password, also inside a longer word or
    written in groups of four.

    `checked` remembers the pieces already looked at, because the same words
    turn up in many files.
    """
    found = set()
    for groups in APP_PASSWORD_IN_GROUPS.finditer(content):
        if _digest(re.sub(rb"[^A-Za-z0-9]", b"", groups.group(1))) in retired:
            found.add(content.count(b"\n", 0, groups.start()) + 1)
    for length in set(retired.values()):
        for word in re.finditer(rb"[A-Za-z0-9]{%d,}" % length, content):
            text = word.group()
            for start in range(len(text) - length + 1):
                piece = text[start:start + length]
                if piece not in checked:
                    checked[piece] = _digest(piece) in retired
                if checked[piece]:
                    found.add(content.count(b"\n", 0, word.start()) + 1)
    return sorted(found)


def test_no_retired_password_in_tracked_files():
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, check=True, capture_output=True
    ).stdout.split(b"\0")
    checked = {}
    hits = []
    scanned = 0
    for name in filter(None, tracked):
        path = REPO_ROOT / name.decode()
        if not path.is_file():  # deleted but not committed yet
            continue
        scanned += 1
        lines = _lines_with_retired_password(path.read_bytes(), RETIRED_PASSWORDS, checked)
        hits.extend(f"{path.relative_to(REPO_ROOT)}:{line}" for line in lines)

    assert scanned > 100, "git listed almost no files, so nothing was checked"
    assert not hits, "A retired password is back in: " + ", ".join(hits)


def test_the_check_finds_a_password_wherever_it_stands():
    retired = {_digest(b"Invented42x"): len("Invented42x")}
    content = b'one\nLogin: admin/Invented42x)\n{"password":"Invented42x"}\nxInvented42xx\ninvented42x\n'

    assert _lines_with_retired_password(content, retired, {}) == [2, 3, 4]


def test_the_check_finds_an_app_password_with_and_without_spaces():
    retired = {_digest(b"inventedpassword"): len("inventedpassword")}
    content = (
        b"PASSWORD=inventedpassword\n"
        b"use inve nted pass word (Gmail)\n"
        b"`inve-nted-pass-word`\n"
        b"inve\xc2\xa0nted\xc2\xa0pass\xc2\xa0word\n"
        b"inve nted pass words\n"
    )

    assert _lines_with_retired_password(content, retired, {}) == [1, 2, 3, 4]


def test_the_check_finds_a_password_with_punctuation_around_it():
    retired = {_digest(b"Invented42"): len("Invented42")}
    content = b"('admin', 'Invented42!')\nInvented42\\!\nInvented42%21\nInvented43!\n"

    assert _lines_with_retired_password(content, retired, {}) == [1, 2, 3]
