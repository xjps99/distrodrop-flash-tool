# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal OpenPGP signature verification (RFC 4880 v4 signatures), pure Python + `cryptography`.

Enough to check distro release signatures with keys bundled in the app:
  * public keys: RSA, EdDSA (legacy Ed25519, algo 22), Ed25519 (algo 27), ECDSA (P-256/384/521)
  * signatures: v4, binary (type 0x00) or canonical text (0x01); detached or cleartext-signed
  * streaming: a detached signature over a multi-GB image is checked while the file is read once

Trust model: only keys shipped in data/keys/ are used. Their fingerprints are pinned in core/signatures.py
and checked again when the key files are refreshed (tools/fetch_keys.py).
"""
from __future__ import annotations

import base64
import hashlib
import re
import struct

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa, utils

HASHES = {1: ("md5", None), 2: ("sha1", hashes.SHA1), 8: ("sha256", hashes.SHA256), 9: ("sha384", hashes.SHA384),
          10: ("sha512", hashes.SHA512), 11: ("sha224", hashes.SHA224)}
CURVES = {bytes.fromhex("2a8648ce3d030107"): ec.SECP256R1(), bytes.fromhex("2b81040022"): ec.SECP384R1(),
          bytes.fromhex("2b81040023"): ec.SECP521R1()}
ED25519_OID = bytes.fromhex("2b06010401da470f01")


class PGPError(Exception):
    pass


# --------------------------------------------------------------------------- armor + packets
def dearmor(data: bytes | str) -> bytes:
    if isinstance(data, bytes):
        if data[:1] and data[0] & 0x80:      # already binary
            return data
        data = data.decode("ascii", "replace")
    m = re.search(r"-----BEGIN PGP [A-Z ]+-----\r?\n(.*?)\r?\n-----END PGP [A-Z ]+-----", data, re.S)
    if not m:
        raise PGPError("no OpenPGP armor found")
    body = m.group(1)
    if "\n\n" in body.replace("\r", ""):     # skip armor headers ("Version: ..." etc.)
        body = body.replace("\r", "").split("\n\n", 1)[1]
    lines = [l for l in body.replace("\r", "").split("\n") if l and not l.startswith("=")]
    return base64.b64decode("".join(lines))


def dearmor_all(data: bytes | str) -> bytes:
    """All armored blocks in a file concatenated (key files often hold several keys)."""
    if isinstance(data, bytes):
        if data[:1] and data[0] & 0x80:
            return data
        data = data.decode("ascii", "replace")
    blocks = re.findall(r"-----BEGIN PGP PUBLIC KEY BLOCK-----.*?-----END PGP PUBLIC KEY BLOCK-----", data, re.S)
    return b"".join(dearmor(b) for b in blocks) if blocks else dearmor(data)


def packets(data: bytes):
    """Yield (tag, body) for each OpenPGP packet."""
    i, n = 0, len(data)
    while i < n:
        h = data[i]
        if not h & 0x80:
            raise PGPError("bad packet header")
        if h & 0x40:                           # new format
            tag = h & 0x3F
            i += 1
            body = b""
            while True:
                o = data[i]
                if o < 192:
                    ln, i = o, i + 1
                elif o < 224:
                    ln, i = ((o - 192) << 8) + data[i + 1] + 192, i + 2
                elif o == 255:
                    ln, i = struct.unpack(">I", data[i + 1:i + 5])[0], i + 5
                else:                          # partial body length
                    ln = 1 << (o & 0x1F)
                    body += data[i + 1:i + 1 + ln]
                    i += 1 + ln
                    continue
                body += data[i:i + ln]
                i += ln
                break
        else:                                  # old format
            tag, lt = (h >> 2) & 0x0F, h & 3
            if lt == 0:
                ln, i = data[i + 1], i + 2
            elif lt == 1:
                ln, i = struct.unpack(">H", data[i + 1:i + 3])[0], i + 3
            elif lt == 2:
                ln, i = struct.unpack(">I", data[i + 1:i + 5])[0], i + 5
            else:
                ln, i = n - i - 1, i + 1
            body = data[i:i + ln]
            i += ln
        yield tag, body


def _mpi(b: bytes, i: int) -> tuple[int, int]:
    bits = struct.unpack(">H", b[i:i + 2])[0]
    ln = (bits + 7) // 8
    return int.from_bytes(b[i + 2:i + 2 + ln], "big"), i + 2 + ln


def _mpi_bytes(b: bytes, i: int) -> tuple[bytes, int]:
    bits = struct.unpack(">H", b[i:i + 2])[0]
    ln = (bits + 7) // 8
    return b[i + 2:i + 2 + ln], i + 2 + ln


# --------------------------------------------------------------------------- keys
class PublicKey:
    def __init__(self, body: bytes, primary_fpr: str | None = None):
        if body[0] != 4:
            raise PGPError(f"unsupported key version {body[0]}")
        self.algo = body[5]
        self.fingerprint = hashlib.sha1(b"\x99" + struct.pack(">H", len(body)) + body).hexdigest().upper()
        self.keyid = self.fingerprint[-16:]
        self.primary = primary_fpr or self.fingerprint
        self.key = None
        i = 6
        try:
            if self.algo in (1, 2, 3):
                n, i = _mpi(body, i)
                e, i = _mpi(body, i)
                self.key = rsa.RSAPublicNumbers(e, n).public_key()
            elif self.algo == 22:              # EdDSA (legacy), Ed25519
                ol = body[i]
                oid = body[i + 1:i + 1 + ol]
                pt, i = _mpi_bytes(body, i + 1 + ol)
                if oid == ED25519_OID and pt[:1] == b"\x40":
                    self.key = ed25519.Ed25519PublicKey.from_public_bytes(pt[1:])
            elif self.algo == 27:              # Ed25519 (RFC 9580 v4 encoding)
                self.key = ed25519.Ed25519PublicKey.from_public_bytes(body[i:i + 32])
            elif self.algo == 19:              # ECDSA
                ol = body[i]
                oid = body[i + 1:i + 1 + ol]
                pt, i = _mpi_bytes(body, i + 1 + ol)
                if oid in CURVES:
                    self.key = ec.EllipticCurvePublicKey.from_encoded_point(CURVES[oid], pt)
        except Exception as e:  # noqa: BLE001
            raise PGPError(f"bad key material: {e}") from e


def load_keys(data: bytes | str) -> list[PublicKey]:
    """All primary keys and subkeys in a key file (armored or binary)."""
    out, primary = [], None
    for tag, body in packets(dearmor_all(data)):
        if tag == 6:
            try:
                k = PublicKey(body)
                primary = k.fingerprint
                out.append(k)
            except PGPError:
                primary = None
        elif tag == 14 and primary:
            try:
                out.append(PublicKey(body, primary))
            except PGPError:
                pass
    return out


# --------------------------------------------------------------------------- signatures
class Signature:
    def __init__(self, body: bytes):
        if body[0] == 3:                       # v3 (still used by some projects, e.g. openSUSE's GnuPG 1.0.7 setup)
            if body[1] != 5:
                raise PGPError("bad v3 signature")
            self.version, self.type = 3, body[2]
            self.trailer = body[2:7]           # sig type + creation time
            self.created = struct.unpack(">I", body[3:7])[0]
            self.issuers = {body[7:15].hex().upper()}
            self.algo, self.hash_algo = body[15], body[16]
            self.left16 = body[17:19]
            i = 19
            if self.algo in (1, 2, 3):
                self.sig = [_mpi_bytes(body, i)[0]]
            elif self.algo == 17:
                r, i = _mpi_bytes(body, i)
                self.sig = [r, _mpi_bytes(body, i)[0]]
            else:
                raise PGPError(f"unsupported v3 signature algorithm {self.algo}")
            if self.hash_algo not in HASHES or HASHES[self.hash_algo][1] is None:
                raise PGPError(f"unsupported/insecure hash algorithm {self.hash_algo}")
            return
        if body[0] != 4:
            raise PGPError(f"unsupported signature version {body[0]}")
        self.version = 4
        self.type, self.algo, self.hash_algo = body[1], body[2], body[3]
        hl = struct.unpack(">H", body[4:6])[0]
        hashed = body[6:6 + hl]
        self.trailer = body[:6 + hl]
        i = 6 + hl
        ul = struct.unpack(">H", body[i:i + 2])[0]
        unhashed = body[i + 2:i + 2 + ul]
        i += 2 + ul
        self.left16 = body[i:i + 2]
        i += 2
        self.issuers: set[str] = set()
        self.created = None
        for sp in (hashed, unhashed):
            j = 0
            while j < len(sp):
                o = sp[j]
                if o < 192:
                    ln, j = o, j + 1
                elif o < 255:
                    ln, j = ((o - 192) << 8) + sp[j + 1] + 192, j + 2
                else:
                    ln, j = struct.unpack(">I", sp[j + 1:j + 5])[0], j + 5
                typ, data = sp[j] & 0x7F, sp[j + 1:j + ln]
                if typ == 16:
                    self.issuers.add(data.hex().upper())
                elif typ == 33 and data[:1] == b"\x04":
                    self.issuers.add(data[1:].hex().upper())
                elif typ == 2:
                    self.created = struct.unpack(">I", data[:4])[0]
                j += ln
        if self.algo in (1, 2, 3):
            self.sig = [_mpi_bytes(body, i)[0]]
        elif self.algo in (17, 19, 22):
            r, i = _mpi_bytes(body, i)
            s, i = _mpi_bytes(body, i)
            self.sig = [r, s]
        elif self.algo == 27:
            self.sig = [body[i:i + 64]]
        else:
            raise PGPError(f"unsupported signature algorithm {self.algo}")
        if self.hash_algo not in HASHES or HASHES[self.hash_algo][1] is None:
            raise PGPError(f"unsupported/insecure hash algorithm {self.hash_algo}")

    def hasher(self):
        return hashlib.new(HASHES[self.hash_algo][0])

    def finish(self, h) -> bytes:
        """Feed the trailer into a hasher that has already seen the signed data; return the digest."""
        h.update(self.trailer)
        if self.version == 4:
            h.update(b"\x04\xff" + struct.pack(">I", len(self.trailer)))
        return h.digest()

    def check_digest(self, digest: bytes, keys: list[PublicKey]) -> PublicKey:
        """Verify against the matching key. Returns the key or raises PGPError."""
        if digest[:2] != self.left16:
            raise PGPError("signature does not match the signed data")
        cands = [k for k in keys if k.key is not None and
                 (not self.issuers or any(k.fingerprint.endswith(x) for x in self.issuers))]
        if not cands:
            raise PGPError("signed by a key DistroDrop doesn't trust (issuer " + ", ".join(sorted(self.issuers)) + ")")
        alg = HASHES[self.hash_algo][1]()
        for k in cands:
            try:
                if isinstance(k.key, rsa.RSAPublicKey):
                    # OpenPGP stores the signature as an MPI with leading zero bytes stripped; RSA needs the full width
                    k.key.verify(self.sig[0].rjust((k.key.key_size + 7) // 8, b"\0"), digest,
                                 padding.PKCS1v15(), utils.Prehashed(alg))
                elif isinstance(k.key, ed25519.Ed25519PublicKey):
                    raw = self.sig[0] if len(self.sig) == 1 else (self.sig[0].rjust(32, b"\0") + self.sig[1].rjust(32, b"\0"))
                    k.key.verify(raw, digest)
                elif isinstance(k.key, ec.EllipticCurvePublicKey):
                    der = utils.encode_dss_signature(int.from_bytes(self.sig[0], "big"), int.from_bytes(self.sig[1], "big"))
                    k.key.verify(der, digest, ec.ECDSA(utils.Prehashed(alg)))
                else:
                    continue
                return k
            except InvalidSignature:
                continue
        raise PGPError("bad signature")


def read_signatures(data: bytes | str) -> list[Signature]:
    out = []
    for tag, body in packets(dearmor(data)):
        if tag == 2:
            try:
                out.append(Signature(body))
            except PGPError:
                pass
    if not out:
        raise PGPError("no usable signature found")
    return out


def _canonical_text(data: bytes) -> bytes:
    return re.sub(rb"\r?\n", b"\r\n", data)


def verify_detached(data: bytes, sig_data: bytes | str, keys: list[PublicKey]) -> PublicKey:
    last = None
    for sig in read_signatures(sig_data):
        h = sig.hasher()
        h.update(_canonical_text(data) if sig.type == 0x01 else data)
        try:
            return sig.check_digest(sig.finish(h), keys)
        except PGPError as e:
            last = e
    raise last or PGPError("bad signature")


def verify_cleartext(text: bytes | str, keys: list[PublicKey]) -> tuple[bytes, PublicKey]:
    """Verify a cleartext-signed message (-----BEGIN PGP SIGNED MESSAGE-----). Returns (signed text, key)."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    m = re.search(r"-----BEGIN PGP SIGNED MESSAGE-----\r?\n(.*?)\r?\n\r?\n(.*?)\r?\n(-----BEGIN PGP SIGNATURE-----.*?-----END PGP SIGNATURE-----)",
                  text, re.S)
    if not m:
        raise PGPError("not a cleartext-signed message")
    lines = m.group(2).replace("\r", "").split("\n")
    lines = [l[2:] if l.startswith("- ") else l for l in lines]          # dash-unescape
    signed = "\r\n".join(l.rstrip(" \t") for l in lines).encode("utf-8")
    last = None
    for sig in read_signatures(m.group(3)):
        h = sig.hasher()
        h.update(signed)
        try:
            return "\n".join(lines).encode("utf-8"), sig.check_digest(sig.finish(h), keys)
        except PGPError as e:
            last = e
    raise last or PGPError("bad signature")


class StreamVerifier:
    """Detached binary signature over a big file: feed() chunks while reading, then result()."""

    def __init__(self, sig_data: bytes | str, keys: list[PublicKey]):
        self.sigs = [s for s in read_signatures(sig_data) if s.type == 0x00]
        if not self.sigs:
            raise PGPError("no binary signature found")
        self.keys = keys
        self.hashers = [s.hasher() for s in self.sigs]

    def feed(self, chunk: bytes):
        for h in self.hashers:
            h.update(chunk)

    def result(self) -> PublicKey:
        last = None
        for s, h in zip(self.sigs, self.hashers):
            try:
                return s.check_digest(s.finish(h), self.keys)
            except PGPError as e:
                last = e
        raise last or PGPError("bad signature")
