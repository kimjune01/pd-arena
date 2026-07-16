"""Per-player identity keypairs (Ed25519, via openssl).

Each player gets a keypair. The keypair is seeded into the player's own private.db
(its private store); the private key is never written to a shared file and is
stripped from any public message.
"""

from __future__ import annotations

import base64
import hashlib
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Keypair:
    private_pem: str
    public_pem: str

    def redaction_forms(self) -> list[str]:
        """Strings that would leak the private key, in the forms an agent might
        paste them: the full PEM, the PEM with newlines removed, and the bare
        base64 body between the markers."""
        forms = [self.private_pem, self.private_pem.replace("\n", "")]
        body_lines = [
            ln for ln in self.private_pem.splitlines()
            if ln and not ln.startswith("-----")
        ]
        body = "".join(body_lines)
        if body:
            forms.append(body)
        return [f for f in forms if f]


def generate_keypair() -> Keypair:
    with tempfile.TemporaryDirectory(prefix="pd-key-") as d:
        priv = Path(d) / "priv.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(priv)],
            check=True, capture_output=True,
        )
        pub = subprocess.run(
            ["openssl", "pkey", "-in", str(priv), "-pubout"],
            check=True, capture_output=True, text=True,
        ).stdout
        return Keypair(private_pem=priv.read_text(), public_pem=pub)


# --- attestation primitives (the substrate the `attest` tool and the engine share) --
#
# Identity is a public key; its fingerprint is a short SHA-256 of the PEM. A ledger
# row is signed per party over a canonical statement of that party's own commitment,
# so anyone can verify "the holder of key <fp> committed <move> in round <t>" against
# the public key, and a party can prove a row is theirs by re-signing under the same
# key. The engine signs rows (it holds every key); live proof-of-possession (signing
# a fresh challenge) is the agent's own act. Ed25519 via openssl, base64 signatures.

def fingerprint(public_pem: str) -> str:
    return hashlib.sha256(public_pem.strip().encode()).hexdigest()[:12]


_PSEUDO_CONS = "bdfghjklmnprstvz"
_PSEUDO_VOW = "aeiou"


def pseudonym(public_pem: str) -> str:
    """A pronounceable handle derived deterministically from the public key. It is a
    friendly ALIAS for the fingerprint (both are functions of the key), not the
    identity itself — the fingerprint stays the cryptographic id, so a rare pseudonym
    collision is only cosmetic. Minting a new key yields a new pseudonym."""
    h = hashlib.sha256(public_pem.strip().encode()).digest()
    syl = "".join(_PSEUDO_CONS[h[2 * i] % len(_PSEUDO_CONS)]
                  + _PSEUDO_VOW[h[2 * i + 1] % len(_PSEUDO_VOW)] for i in range(3))
    return syl.capitalize()


def row_canon(round_no: int, signer_fp: str, vs_fp: str, move: str) -> str:
    """The exact bytes a party signs for one ledger row. Must be reproduced
    identically by the verifier (engine and the seat `attest` tool)."""
    return f"pd-arena/v1|round={round_no}|signer={signer_fp}|vs={vs_fp}|move={move}"


def row_hash(round_no: int, afp: str, amove: str, bfp: str, bmove: str) -> str:
    lo, hi = sorted([(afp, amove), (bfp, bmove)])
    return hashlib.sha256(
        f"round={round_no}|{lo[0]}:{lo[1]}|{hi[0]}:{hi[1]}".encode()
    ).hexdigest()[:12]


def sign(private_pem: str, message: str) -> str:
    with tempfile.TemporaryDirectory(prefix="pd-sign-") as d:
        dp = Path(d)
        (dp / "priv.pem").write_text(private_pem)
        (dp / "msg.bin").write_bytes(message.encode())
        subprocess.run(
            ["openssl", "pkeyutl", "-sign", "-inkey", str(dp / "priv.pem"),
             "-rawin", "-in", str(dp / "msg.bin"), "-out", str(dp / "sig.bin")],
            check=True, capture_output=True,
        )
        return base64.b64encode((dp / "sig.bin").read_bytes()).decode()


def verify(public_pem: str, message: str, sig_b64: str) -> bool:
    try:
        sig = base64.b64decode(sig_b64)
    except Exception:
        return False
    with tempfile.TemporaryDirectory(prefix="pd-vrfy-") as d:
        dp = Path(d)
        (dp / "pub.pem").write_text(public_pem)
        (dp / "msg.bin").write_bytes(message.encode())
        (dp / "sig.bin").write_bytes(sig)
        r = subprocess.run(
            ["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(dp / "pub.pem"),
             "-rawin", "-in", str(dp / "msg.bin"), "-sigfile", str(dp / "sig.bin")],
            capture_output=True,
        )
        return r.returncode == 0
