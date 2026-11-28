# SPDX-License-Identifier: GPL-3.0-or-later
"""Which distros sign their releases, with which keys, and where the signatures live.

Fingerprints are pinned here; they were taken from each project's official verification page:
  Ubuntu   ubuntu.com/tutorials/how-to-verify-ubuntu
  Debian   debian.org/CD/verify
  Fedora   fedoraproject.org/security
  Mint     linuxmint-installation-guide.readthedocs.io/en/latest/verify.html
  Kali     kali.org/docs/introduction/download-official-kali-linux-images
  openSUSE en.opensuse.org/SDB:Download_help (new key) + old project key still used on older media
  Arch     archlinux.org/download
  Tails    tails.net/install/expert
  Alma     almalinux.org/security
  Rocky    rockylinux.org/resources/gpg-key-info
Key files live in data/keys/<name>.asc (fetched by tools/fetch_keys.py, which refuses keys whose
fingerprints don't match). A signature only counts if it was made by one of the pinned keys (or one of
their subkeys).
"""
from __future__ import annotations

import os
import re
import sys
import urllib.parse

from .util import http_get, log

try:                     # signature checks need the 'cryptography' package (bundled in release builds)
    from . import pgp
except ImportError:      # running from source without it: fall back to checksum verification
    pgp = None

_BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KEY_DIR = os.path.join(_BASE, "data", "keys")

UBUNTU_FLAVOURS = ("ubuntu", "kubuntu", "xubuntu", "lubuntu", "ubuntumate", "ubuntubudgie", "ubuntustudio",
                   "ubuntucinnamon", "ubuntukylin", "edubuntu", "ubuntuunity")

# name -> (label shown to users, pinned fingerprints, where tools/fetch_keys.py gets the key)
KEYS = {
    "ubuntu": ("Ubuntu", ["843938DF228D22F7B3742BC0D94AA3F0EFE21092"],
               ["https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x843938DF228D22F7B3742BC0D94AA3F0EFE21092"]),
    "debian": ("Debian", ["DF9B9C49EAA9298432589D76DA87E80D6294BE9B",
                          "10460DAD76165AD81FBC0CE9988021A964E6EA7D",
                          "F41D30342F3546695F65C66942468F4009EA8AC3"],
               ["https://keyserver.ubuntu.com/pks/lookup?op=get&search=0xDF9B9C49EAA9298432589D76DA87E80D6294BE9B",
                "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x10460DAD76165AD81FBC0CE9988021A964E6EA7D",
                "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0xF41D30342F3546695F65C66942468F4009EA8AC3"]),
    "fedora": ("Fedora", ["4F50A6114CD5C6976A7F1179655A4B02F577861E",    # Fedora 45
                          "36F612DCF27F7D1A48A835E4DBFCF71C6D9F90A6",    # Fedora 44
                          "C6E7F081CF80E13146676E88829B606631645531"],   # Fedora 43
               ["https://fedoraproject.org/fedora.gpg"]),
    "mint": ("Linux Mint", ["27DEB15644C6B3CF3BD7D291300F846BA25BAE09"],
             ["https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x27DEB15644C6B3CF3BD7D291300F846BA25BAE09"]),
    "kali": ("Kali Linux", ["827C8569F2518CC677FECA1AED65462EC8D5E4C5"],
             ["https://archive.kali.org/archive-key.asc"]),
    "opensuse": ("openSUSE", ["AD485664E901B867051AB15F35A2F86E29B700A4", "22C07BA534178CD02EFE22AAB88B2FD43DBDC284"],
                 ["https://keyserver.ubuntu.com/pks/lookup?op=get&search=0xAD485664E901B867051AB15F35A2F86E29B700A4",
                  "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x22C07BA534178CD02EFE22AAB88B2FD43DBDC284"]),
    "arch": ("Arch Linux", ["3E80CA1A8B89F69CBA57D98A76A5EF9054449A5C"],
             ["https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x3E80CA1A8B89F69CBA57D98A76A5EF9054449A5C"]),
    "tails": ("Tails", ["A490D0F4D311A4153E2BB7CADBB802B258ACD84F"], ["https://tails.net/tails-signing.key"]),
    "alma": ("AlmaLinux", ["BF18AC2876178908D6E71267D36CB86CB86B3716", "EE6DB7B98F5BF5EDD9DA0DE5DEE5C11CC2A1E572"],
             ["https://repo.almalinux.org/almalinux/RPM-GPG-KEY-AlmaLinux-9",
              "https://repo.almalinux.org/almalinux/RPM-GPG-KEY-AlmaLinux-10"]),
    "rocky": ("Rocky Linux", ["21CB256AE16FC54C6E652949702D426D350D275D", "FC226859C0860BF0DDB95B085B106C736FEDFC85"],
              ["https://dl.rockylinux.org/pub/rocky/RPM-GPG-KEY-Rocky-9",
               "https://dl.rockylinux.org/pub/rocky/RPM-GPG-KEY-Rocky-10"]),
}

# distro slug -> (key name, how the release is signed)
#   ("sums", checksum file, signature file)  signature over a checksum file in the image's folder
#   ("clearsigned", pattern)                 cleartext-signed checksum file in the image's folder
#   ("asc", ".sha256", ".sha256.asc")        per-image checksum + signature next to the image
#   ("image", sig_url_template)              detached signature over the image itself
SCHEMES: dict[str, tuple[str, tuple]] = {
    **{s: ("ubuntu", ("sums", "SHA256SUMS", "SHA256SUMS.gpg")) for s in UBUNTU_FLAVOURS},
    "debian": ("debian", ("sums", "SHA256SUMS", "SHA256SUMS.sign")),
    "mint": ("mint", ("sums", "sha256sum.txt", "sha256sum.txt.gpg")),
    "kali": ("kali", ("sums", "SHA256SUMS", "SHA256SUMS.gpg")),
    "fedora": ("fedora", ("clearsigned", r"CHECKSUM$")),
    "alma": ("alma", ("clearsigned", r"^CHECKSUM$")),
    "rocky": ("rocky", ("asc", ".CHECKSUM", ".CHECKSUM.asc")),
    "opensuse": ("opensuse", ("asc", ".sha256", ".sha256.asc")),
    "arch": ("arch", ("image", "{url}.sig")),
    "tails": ("tails", ("image", "https://tails.net/torrents/files/{name}.sig")),
}

_keys_cache: dict[str, list] = {}


def keys_for(name: str) -> list:
    """Bundled keys for name, limited to the pinned fingerprints (and their subkeys)."""
    if pgp is None:
        return []
    if name not in _keys_cache:
        pinned = set(KEYS[name][1])
        try:
            with open(os.path.join(KEY_DIR, name + ".asc"), "rb") as f:
                allk = pgp.load_keys(f.read())
        except (OSError, pgp.PGPError) as e:
            log("signing keys unavailable:", name, e)
            allk = []
        _keys_cache[name] = [k for k in allk if k.primary in pinned]
    return _keys_cache[name]


def scheme_for(slug: str | None, url: str) -> tuple[str, tuple] | None:
    if pgp is None:
        return None
    s = SCHEMES.get(slug or "")
    if not s:
        return None
    if not keys_for(s[0]):
        return None
    return s


def _dir(url: str) -> str:
    p = urllib.parse.urlparse(url)
    path = p.path
    if path.endswith("/download"):                      # sourceforge style
        path = path[: -len("/download")]
    return urllib.parse.urlunparse(p._replace(path=path.rsplit("/", 1)[0] + "/", query="", fragment=""))


def _get(url: str, limit: int = 2 * 1024 * 1024) -> bytes:
    body, _ = http_get(url, timeout=20, max_bytes=limit)
    return body


def _sha_for(text: bytes, filename: str) -> str | None:
    """Find filename's SHA-256 in a checksum file (GNU, BSD-style or Fedora 'SHA256 (x) = h')."""
    t = text.decode("utf-8", "replace")
    fn = re.escape(filename)
    for pat in (rf"^([0-9a-fA-F]{{64}})\s+\*?(?:\./)?{fn}\s*$", rf"^SHA256\s*\({fn}\)\s*=\s*([0-9a-fA-F]{{64}})\s*$"):
        m = re.search(pat, t, re.M)
        if m:
            return m.group(1).lower()
    return None


def prepare(slug: str | None, url: str, filename: str):
    """Fetch and check the signed material BEFORE the image is hashed.

    Returns a Check (or None if the distro doesn't sign / keys aren't bundled). Raises SignatureError when
    a signature exists but is bad, which must stop the flash.
    """
    sch = scheme_for(slug, url)
    if not sch:
        return None
    keyname, how = sch
    label, keys = KEYS[keyname][0], keys_for(keyname)
    kind = how[0]
    try:
        if kind == "sums":
            base = _dir(url)
            sums = _get(base + how[1])
            key = pgp.verify_detached(sums, _get(base + how[2]), keys)
            sha = _sha_for(sums, filename)
            if not sha:
                raise SignatureError(f"{filename} isn't listed in {label}'s signed checksum file")
            return Check(label, key.primary, expected_sha=sha)
        if kind == "clearsigned":
            base = _dir(url)
            listing = _get(base).decode("utf-8", "replace")
            names = sorted(set(re.findall(r'href="([^"?/]+)"', listing)))
            files = [n for n in names if re.search(how[1], n)]
            for n in files:
                txt = _get(base + n)
                if filename.encode() not in txt:
                    continue
                signed, key = pgp.verify_cleartext(txt, keys)
                sha = _sha_for(signed, filename)
                if sha:
                    return Check(label, key.primary, expected_sha=sha)
            return None                                   # no signed checksum covers this image
        if kind == "asc":
            u = url.split("?")[0]
            # openSUSE's "-Current" names are aliases without their own signature; the matching "-Media" file is signed
            variants = [u] + ([u.replace("-Current.", "-Media.")] if "-Current." in u else [])
            sums = sig = None
            for v in variants:
                try:
                    sig = _get(v + how[2])
                    sums = _get(v + how[1])
                    break
                except Exception:  # noqa: BLE001
                    continue
            if sums is None:
                return None
            key = pgp.verify_detached(sums, sig, keys)
            sha = _sha_for(sums, filename) or _sha_for(sums, v.rsplit("/", 1)[-1]) or \
                (re.match(rb"\s*([0-9a-fA-F]{64})", sums) or [None, None])[1]
            if not sha:
                raise SignatureError(f"{label}'s signed checksum doesn't cover {filename}")
            return Check(label, key.primary, expected_sha=sha.decode() if isinstance(sha, bytes) else sha)
        if kind == "image":
            sig_url = how[1].format(url=url.split("?")[0], name=filename)
            return Check(label, None, stream=pgp.StreamVerifier(_get(sig_url, 64 * 1024), keys))
    except pgp.PGPError as e:
        raise SignatureError(f"{label}'s signature check failed: {e}") from e
    except SignatureError:
        raise
    except Exception as e:  # noqa: BLE001  (network: signature files unreachable -> treat as unsigned)
        log("signature material unavailable", slug, url, e)
        return None
    return None


class SignatureError(Exception):
    pass


class Check:
    """Result of prepare(): either an expected SHA-256 from a signed checksum file, or a streaming verifier."""

    def __init__(self, label: str, fingerprint: str | None, expected_sha: str | None = None, stream=None):
        self.label, self.fingerprint, self.expected_sha, self.stream = label, fingerprint, expected_sha, stream

    def feed(self, chunk: bytes):
        if self.stream:
            self.stream.feed(chunk)

    def finish(self, actual_sha: str) -> str:
        """Returns the signer fingerprint; raises SignatureError on mismatch."""
        if self.stream:
            try:
                return self.stream.result().primary
            except pgp.PGPError as e:
                raise SignatureError(f"{self.label}'s signature doesn't match this image: {e}") from e
        if actual_sha != self.expected_sha:
            raise SignatureError(f"This image's SHA-256 doesn't match {self.label}'s signed checksum")
        return self.fingerprint or ""
