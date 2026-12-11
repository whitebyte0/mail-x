#!/usr/bin/env python3
"""Export a mailbox over IMAP to .eml files (one file per message).

Usage:
    python imap.py --user me@example.com                       # password prompted
    python imap.py --user me@example.com --password secret
    python imap.py --user me@example.com --folder Sent --out sent_mail
    python imap.py --user me@example.com --list                # list folders only

Defaults target Yandex: imap.yandex.com, port 993. Messages are fetched with
BODY.PEEK, so they are not marked as read.

Exit code: 0 if every folder was exported, 1 if any folder failed.
"""

import argparse
import base64
import getpass
import imaplib
import os
import re
import sys

LIST_LINE = re.compile(rb'\((?P<flags>[^)]*)\) "(?P<delimiter>.)" (?P<name>.+)')


def decode_utf7(name):
    """Decode the modified UTF-7 that IMAP uses for non-ASCII folder names (RFC 3501)."""
    out = []
    i = 0
    while i < len(name):
        if name[i] != "&":
            out.append(name[i])
            i += 1
            continue
        end = name.find("-", i)
        chunk = name[i + 1:] if end == -1 else name[i + 1:end]
        if chunk:
            padded = chunk.replace(",", "/") + "=" * (-len(chunk) % 4)
            out.append(base64.b64decode(padded).decode("utf-16-be"))
        else:
            out.append("&")
        i = len(name) if end == -1 else end + 1
    return "".join(out)


def list_folders(imap):
    """Return [(raw name for SELECT, display name, safe name)] from LIST."""
    folders = []
    status, lines = imap.list()
    if status != "OK":
        return folders
    for line in lines:
        if not line:
            continue
        # e.g. b'(\\HasNoChildren) "/" "INBOX"'
        match = LIST_LINE.match(line)
        if not match:
            continue
        raw = match.group("name").strip()
        if raw.startswith(b'"') and raw.endswith(b'"'):
            raw_name = raw[1:-1].decode().replace('\\"', '"')
        else:
            raw_name = raw.decode()
        display = decode_utf7(raw_name)
        safe = re.sub(r'[\\/:*?"<>|]', "_", display)
        folders.append((raw_name, display, safe))
    return folders


def export_folder(imap, raw_name, target):
    """Fetch every message of one folder into target. Returns (exported, failed)."""
    status, _ = imap.select(f'"{raw_name}"', readonly=True)
    if status != "OK":
        print("    FAIL could not select folder")
        return 0, -1

    typ, data = imap.search(None, "ALL")
    if typ != "OK":
        print("    FAIL could not list messages")
        imap.close()
        return 0, -1
    ids = data[0].split()
    print(f"    {len(ids)} messages")

    os.makedirs(target, exist_ok=True)
    exported = failed = 0
    for n, msg_id in enumerate(ids, 1):
        typ, msg = imap.fetch(msg_id, "(BODY.PEEK[])")
        if typ != "OK" or not msg or not isinstance(msg[0], tuple):
            print(f"    message {n} failed")
            failed += 1
            continue
        with open(os.path.join(target, f"{n:06d}.eml"), "wb") as f:
            f.write(msg[0][1])
        exported += 1

    imap.close()
    return exported, failed


def main():
    parser = argparse.ArgumentParser(description="Export an IMAP mailbox to .eml files")
    parser.add_argument("--host", default="imap.yandex.com", help="IMAP server (default: imap.yandex.com)")
    parser.add_argument("--port", type=int, default=993, help="default: 993 (143 with --starttls)")
    parser.add_argument("--starttls", action="store_true",
                        help="connect in plain and upgrade with STARTTLS (default port: 143)")
    parser.add_argument("--user", required=True, help="mailbox username or address")
    parser.add_argument("--password", help="defaults to $IMAP_PASSWORD or an interactive prompt")
    parser.add_argument("--out", default="yandex_export", help="output directory (default: yandex_export)")
    parser.add_argument("--folder", action="append",
                        help="export only this folder (repeatable); default: all folders")
    parser.add_argument("--list", action="store_true", help="list folders and exit")
    parser.add_argument("--timeout", type=float, default=60, help="socket timeout in seconds")
    args = parser.parse_args()
    if args.starttls and args.port == 993 and "--port" not in sys.argv:
        args.port = 143

    if args.password is None:
        args.password = os.environ.get("IMAP_PASSWORD") or getpass.getpass("IMAP password: ")

    try:
        if args.starttls:
            imap = imaplib.IMAP4(args.host, args.port, timeout=args.timeout)
        else:
            imap = imaplib.IMAP4_SSL(args.host, args.port, timeout=args.timeout)
    except OSError as exc:
        sys.exit(f"Could not connect to {args.host}:{args.port}: {exc}")

    try:
        if args.starttls:
            try:
                imap.starttls()
            except (imaplib.IMAP4.error, OSError) as exc:
                imap.quit()
                sys.exit(f"STARTTLS failed on {args.host}:{args.port}: {exc}")
        try:
            imap.login(args.user, args.password)
        except imaplib.IMAP4.error as exc:
            sys.exit(f"Login failed: {exc}")
        print(f"Logged in to {args.host} as {args.user}")

        folders = list_folders(imap)
        if not folders:
            sys.exit("No folders returned by the server")
        if args.folder:
            wanted = set(args.folder)
            folders = [f for f in folders if f[1] in wanted or f[2] in wanted]
            if not folders:
                sys.exit("None of the requested folders exist. Run with --list to see them.")
        if args.list:
            for _, display, _ in folders:
                print(f"  {display}")
            return

        results = {}
        for raw_name, display, safe in folders:
            print(f"\n=== {display} ===")
            results[display] = export_folder(imap, raw_name, os.path.join(args.out, safe))

        print("\n=== Summary ===")
        for display, (exported, failed) in results.items():
            state = "FAIL" if failed == -1 else ("PASS" if failed == 0 else f"PARTIAL ({failed} failed)")
            print(f"  {display:<30} {state:<20} {exported} exported")
        print(f"\nOutput: {os.path.abspath(args.out)}")
        sys.exit(1 if any(failed != 0 for _, failed in results.values()) else 0)
    finally:
        try:
            imap.logout()
        except Exception:
            pass


if __name__ == "__main__":
    main()
