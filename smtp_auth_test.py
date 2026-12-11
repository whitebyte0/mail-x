#!/usr/bin/env python3
"""SMTP authentication test.

Connects to an SMTP server, optionally upgrades to TLS (STARTTLS or implicit
TLS), logs in, and reports which authentication mechanisms succeed.

Usage:
    python smtp_auth_test.py --host smtp.example.com --user me@example.com
    python smtp_auth_test.py --host smtp.example.com --port 465 --ssl --user me --password secret
    python smtp_auth_test.py --host smtp.example.com --user me --mechanism LOGIN
    python smtp_auth_test.py --host smtp.example.com --no-auth   # connectivity only

Password is prompted for if not supplied via --password or SMTP_PASSWORD.

Exit code: 0 if at least one tested mechanism succeeded, 1 otherwise.
"""

import argparse
import base64
import getpass
import hashlib
import hmac
import os
import smtplib
import ssl
import sys

MECHANISMS = ("PLAIN", "LOGIN", "CRAM-MD5")
ERRORS = (smtplib.SMTPException, OSError, ssl.SSLError)


def connect(host, port, use_ssl, starttls, timeout, context):
    """Open a connection to the server and return the smtplib client."""
    print(f"[1] Connecting to {host}:{port} ...")
    if use_ssl:
        smtp = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
    else:
        smtp = smtplib.SMTP(host, port, timeout=timeout)
    print(f"    OK  banner: {smtp.docmd('NOOP')[1].decode(errors='replace')}")

    if starttls:
        print("[2] STARTTLS ...")
        smtp.ehlo()
        smtp.starttls(context=context)
        smtp.ehlo()
        print("    OK  TLS established")
    else:
        print("[2] Skipping STARTTLS")

    smtp.ehlo()
    advertised = smtp.esmtp_features.get("auth", "")
    print(f"[3] Server advertises AUTH mechanisms: {advertised or '(none)'}")
    return smtp


def auth(smtp, mechanism, user, password):
    """Run one AUTH exchange and return (code, message)."""
    if mechanism == "PLAIN":
        blob = base64.b64encode(f"\0{user}\0{password}".encode()).decode()
        return smtp.docmd(f"AUTH PLAIN {blob}")
    if mechanism == "LOGIN":
        code, msg = smtp.docmd("AUTH LOGIN " + base64.b64encode(user.encode()).decode())
        if code != 334:
            return code, msg
        return smtp.docmd(base64.b64encode(password.encode()).decode())
    if mechanism == "CRAM-MD5":
        code, msg = smtp.docmd("AUTH", "CRAM-MD5")
        if code != 334:
            return code, msg
        challenge = base64.b64decode(msg)
        digest = hmac.new(password.encode(), challenge, hashlib.md5).hexdigest()
        return smtp.docmd(base64.b64encode(f"{user} {digest}".encode()).decode())
    raise ValueError(f"unsupported mechanism: {mechanism}")


def test(host, port, use_ssl, starttls, timeout, context, mechanism, user, password):
    """Test one mechanism on a fresh connection. Returns True on success."""
    try:
        smtp = connect(host, port, use_ssl, starttls, timeout, context)
    except ERRORS as exc:
        print(f"    FAIL {type(exc).__name__}: {exc}")
        return False

    try:
        if mechanism is None:
            print("[4] No authentication requested (--no-auth)")
            print("    OK  connection and banner verified")
            return True
        print(f"[4] AUTH {mechanism} ...")
        code, msg = auth(smtp, mechanism, user, password)
        if code == 235:
            print("    OK  authentication succeeded")
            return True
        print(f"    FAIL server returned {code}: {msg.decode(errors='replace')}")
        return False
    except ERRORS as exc:
        print(f"    FAIL {type(exc).__name__}: {exc}")
        return False
    finally:
        try:
            smtp.quit()
        except ERRORS:
            pass


def main():
    parser = argparse.ArgumentParser(description="SMTP authentication test")
    parser.add_argument("--host", required=True, help="SMTP server hostname or IP")
    parser.add_argument("--port", type=int, help="default: 465 with --ssl, else 587")
    parser.add_argument("--ssl", action="store_true", help="implicit TLS (typically port 465)")
    parser.add_argument("--no-starttls", action="store_true",
                        help="do not upgrade with STARTTLS (plain connection)")
    parser.add_argument("--no-auth", action="store_true",
                        help="only test connectivity, do not authenticate")
    parser.add_argument("--insecure", action="store_true",
                        help="skip TLS certificate verification")
    parser.add_argument("--mechanism", choices=MECHANISMS,
                        help="test only this mechanism (default: all three)")
    parser.add_argument("--user", help="username (required unless --no-auth)")
    parser.add_argument("--password", help="defaults to $SMTP_PASSWORD or an interactive prompt")
    parser.add_argument("--timeout", type=float, default=15, help="socket timeout in seconds")
    args = parser.parse_args()

    use_ssl = args.ssl
    port = args.port or (465 if use_ssl else 587)
    starttls = not use_ssl and not args.no_starttls

    if args.mechanism and args.no_auth:
        parser.error("--mechanism and --no-auth cannot be combined")
    if not args.no_auth:
        if not args.user:
            parser.error("--user is required unless --no-auth is given")
        if args.password is None:
            args.password = os.environ.get("SMTP_PASSWORD") or getpass.getpass("SMTP password: ")

    context = ssl.create_default_context()
    if args.insecure:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE

    mechanisms = [args.mechanism] if args.mechanism else list(MECHANISMS)
    if args.no_auth:
        mechanisms = [None]

    # A fresh connection is used per mechanism: many servers drop the session
    # after a failed AUTH or count failures toward a lockout.
    results = {}
    for mechanism in mechanisms:
        print(f"\n=== {mechanism or 'Connectivity only'} ===")
        results[mechanism] = test(args.host, port, use_ssl, starttls, args.timeout, context,
                                  mechanism, args.user, args.password)

    print("\n=== Summary ===")
    for mechanism, ok in results.items():
        print(f"  {mechanism or 'connectivity':<10} {'PASS' if ok else 'FAIL'}")
    sys.exit(0 if any(results.values()) else 1)


if __name__ == "__main__":
    main()
