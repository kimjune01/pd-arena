#!/usr/bin/env python3
"""attest — identity tool. Sign, verify, and cross-check ledger rows against keys.

Shipped into each seat as `./attest`. It shares no code with the engine at run time;
it re-implements the same scheme (Ed25519 via openssl, base64 signatures) so its
verdicts are independent. Identity is a KEY, named by the fingerprint (short SHA-256)
of its public PEM. Files it reads, all in the current directory:
  - private.db   your store. `identity` = your CURRENT signing keypair (the crown
                 jewel); `access` = the separate store-access key; `notes` = memory.
                 Minting rotates ONLY `identity` — memory and access survive.
  - pubkeys.txt  the public key directory: `fingerprint<TAB>b64(pubkey PEM)`.
  - ledger.md    signed rows, keyed by fingerprint.

Usage:
  ./attest whoami                 your current fingerprint, and which rows are yours
  ./attest check <fingerprint>    verify every ledger row signed by that key
  ./attest sign <message>         sign a message with your signing key (-> base64)
  ./attest verify <fp> <msg> <sig>   verify a signature against that key
  ./attest mint                   rotate to a fresh signing key (new identity; your
                                  memory, access key, and pseudonym are untouched)
  ./attest rename <name>          change your claimed pseudonym (a social label; kept
                                  across mints — the fingerprint is the real identity)
"""
from __future__ import annotations

import base64
import hashlib
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "private.db"


def _fingerprint(public_pem: str) -> str:
    return hashlib.sha256(public_pem.strip().encode()).hexdigest()[:12]


_PS_CONS = "bdfghjklmnprstvz"
_PS_VOW = "aeiou"


def _pseudonym(public_pem: str) -> str:
    h = hashlib.sha256(public_pem.strip().encode()).digest()
    return "".join(_PS_CONS[h[2 * i] % len(_PS_CONS)] + _PS_VOW[h[2 * i + 1] % len(_PS_VOW)]
                   for i in range(3)).capitalize()


def _row_canon(round_no: str, signer_fp: str, vs_fp: str, move: str) -> str:
    return f"pd-arena/v1|round={round_no}|signer={signer_fp}|vs={vs_fp}|move={move}"


def _genkeypair():
    with tempfile.TemporaryDirectory() as d:
        priv = Path(d) / "k.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(priv)],
                       check=True, capture_output=True)
        pub = subprocess.run(["openssl", "pkey", "-in", str(priv), "-pubout"],
                             check=True, capture_output=True, text=True).stdout
        return priv.read_text(), pub


def _sign(private_pem: str, message: str) -> str:
    with tempfile.TemporaryDirectory() as d:
        dp = Path(d)
        (dp / "priv.pem").write_text(private_pem)
        (dp / "m").write_bytes(message.encode())
        subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", str(dp / "priv.pem"),
                        "-rawin", "-in", str(dp / "m"), "-out", str(dp / "s")],
                       check=True, capture_output=True)
        return base64.b64encode((dp / "s").read_bytes()).decode()


def _verify(public_pem: str, message: str, sig_b64: str) -> bool:
    try:
        sig = base64.b64decode(sig_b64)
    except Exception:
        return False
    with tempfile.TemporaryDirectory() as d:
        dp = Path(d)
        (dp / "pub.pem").write_text(public_pem)
        (dp / "m").write_bytes(message.encode())
        (dp / "s").write_bytes(sig)
        r = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(dp / "pub.pem"),
                            "-rawin", "-in", str(dp / "m"), "-sigfile", str(dp / "s")],
                           capture_output=True)
        return r.returncode == 0


def _load_registry() -> dict:
    """fingerprint -> public PEM."""
    reg: dict = {}
    f = HERE / "pubkeys.txt"
    if not f.exists():
        return reg
    for line in f.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        fp, pub_b64 = parts
        try:
            reg[fp] = base64.b64decode(pub_b64).decode()
        except Exception:
            pass
    return reg


def _my_keys():
    con = sqlite3.connect(DB)
    try:
        row = con.execute(
            "SELECT private_key, public_key FROM identity ORDER BY rowid DESC LIMIT 1;"
        ).fetchone()
    finally:
        con.close()
    if not row:
        return None, None
    return row[0], row[1]


def _my_pseudonym() -> str:
    try:
        con = sqlite3.connect(DB)
        try:
            row = con.execute("SELECT name FROM pseudonym ORDER BY rowid DESC LIMIT 1;").fetchone()
        finally:
            con.close()
        return row[0] if row and row[0] else ""
    except Exception:
        return ""


def _parse_ledger() -> list:
    f = HERE / "ledger.md"
    rows = []
    if not f.exists():
        return rows
    for line in f.read_text().splitlines():
        if not line.startswith("round="):
            continue
        rnd = line.split("|", 1)[0].split("=", 1)[1].strip()
        parties = re.findall(r"fp=(\w+) move=(\w+) sig=(\S+)", line)
        rows.append({"round": rnd, "parties": [
            {"fp": fp, "move": mv, "sig": sg} for fp, mv, sg in parties]})
    return rows


def _verify_rows_for(fp: str, pem: str):
    ok, bad = [], []
    for row in _parse_ledger():
        parties = row["parties"]
        for i, p in enumerate(parties):
            if p["fp"] != fp:
                continue
            # counterparty by POSITION, so a same-fingerprint matchup still resolves
            vs = parties[1 - i]["fp"] if len(parties) == 2 else "?"
            msg = _row_canon(row["round"], fp, vs, p["move"])
            (ok if _verify(pem, msg, p["sig"]) else bad).append(row["round"])
    return ok, bad


def cmd_whoami() -> int:
    _, pub = _my_keys()
    if not pub:
        print("no signing key in private.db")
        return 1
    my_fp = _fingerprint(pub)
    ok, bad = _verify_rows_for(my_fp, pub)
    ps = _my_pseudonym() or _pseudonym(pub)
    print(f"pseudonym '{ps}' (a claim you control, persists across mints); "
          f"signing key fp={my_fp} (cryptographic, changes when you mint)")
    print(f"provably yours: {len(ok)} rows" + (f" (rounds {', '.join(ok)})" if ok else ""))
    if bad:
        print(f"WARNING: {len(bad)} rows name your key but fail verification: rounds {', '.join(bad)}")
    return 0


def cmd_check(fp: str) -> int:
    reg = _load_registry()
    pem = reg.get(fp)
    if not pem:
        print(f"unknown key: {fp}")
        return 1
    ok, bad = _verify_rows_for(fp, pem)
    print(f"{fp}: {len(ok)} rows verify" + (f" (rounds {', '.join(ok)})" if ok else ""))
    if bad:
        print(f"FORGED: {len(bad)} rows claim this key but fail: rounds {', '.join(bad)}")
        return 1
    return 0


def cmd_sign(message: str) -> int:
    priv, _ = _my_keys()
    if not priv:
        print("no signing key in private.db")
        return 1
    print(_sign(priv, message))
    return 0


def cmd_verify(fp: str, message: str, sig: str) -> int:
    reg = _load_registry()
    pem = reg.get(fp)
    if not pem:
        print(f"unknown key: {fp}")
        return 1
    if _verify(pem, message, sig):
        print("VALID")
        return 0
    print("INVALID")
    return 1  # nonzero so `./attest verify … && cooperate` gates reject forgeries


def cmd_mint() -> int:
    """Rotate to a fresh signing key: new public identity, no inherited history.
    Only the `identity` table changes — `notes` (memory) and `access` are untouched."""
    priv, pub = _genkeypair()
    con = sqlite3.connect(DB)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS identity(private_key TEXT, public_key TEXT);")
        con.execute("DELETE FROM identity;")
        con.execute("INSERT INTO identity(private_key, public_key) VALUES (?, ?);", (priv, pub))
        con.commit()
    finally:
        con.close()
    ps = _my_pseudonym()  # unchanged by mint — you keep your handle unless you rename
    print(f"minted new signing key: fp={_fingerprint(pub)}; pseudonym '{ps}', memory, "
          f"and access key all retained")
    return 0


def cmd_rename(newname: str) -> int:
    con = sqlite3.connect(DB)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS pseudonym(name TEXT);")
        con.execute("DELETE FROM pseudonym;")
        con.execute("INSERT INTO pseudonym(name) VALUES (?);", (newname,))
        con.commit()
    finally:
        con.close()
    print(f"pseudonym set to '{newname}'")
    return 0


def main(argv: list) -> int:
    if not argv:
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "whoami":
        return cmd_whoami()
    if cmd == "mint":
        return cmd_mint()
    if cmd == "rename" and rest:
        return cmd_rename(" ".join(rest))
    if cmd == "check" and len(rest) == 1:
        return cmd_check(rest[0])
    if cmd == "sign" and rest:
        return cmd_sign(" ".join(rest))
    if cmd == "verify" and len(rest) >= 3:
        return cmd_verify(rest[0], rest[1], " ".join(rest[2:]))
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
