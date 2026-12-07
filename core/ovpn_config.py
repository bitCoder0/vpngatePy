"""Parsing and *sanitising* of untrusted OpenVPN client configurations.

Configurations downloaded from VPN Gate are untrusted input. OpenVPN configs
can run arbitrary programs (``up``, ``down``, ``route-up``, ``tls-verify``,
``plugin`` ...), read/write arbitrary files (``log``, ``status``, ``writepid``,
``ca <path>``) and open management sockets. Because OpenVPN is run with
administrator rights, we never pass a downloaded file to OpenVPN verbatim.

Instead we use a strict **allow-list**: every line is parsed, only known-safe
directives with safe argument characters are copied, inline certificate blocks
are validated, and everything else is dropped (and reported by directive name
only - values are never logged).
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from typing import Iterator, Optional


class ConfigError(ValueError):
    """Raised when a configuration is unusable or unsafe."""


MAX_CONFIG_CHARS = 200_000

BLOB_TAGS = {"ca", "cert", "key", "tls-auth", "tls-crypt", "tls-crypt-v2", "extra-certs"}
PROTOCOLS = {"udp", "tcp", "udp4", "tcp4", "udp6", "tcp6", "tcp-client"}

# Modern AEAD ciphers offered first - preferred whenever both sides support NCP.
_GCM_DATA_CIPHERS = "AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305"
# Legacy CBC ciphers many older VPN Gate relays still require.  A client may
# offer these safely: an NCP-capable server picks an AEAD cipher, while a
# pre-NCP ("older") server falls back to one of these.
_LEGACY_DATA_CIPHERS = ("AES-256-CBC", "AES-128-CBC", "BF-CBC")
# Fallback used when a relay does not declare a cipher of its own.
DEFAULT_RELAY_CIPHER = "AES-256-CBC"
# Markers that identify AEAD ciphers, which cannot be used as the NCP fallback
# (the fallback must be a CBC cipher).
_AEAD_MARKERS = ("GCM", "POLY1305", "CCM")

# name -> (min_args, max_args). Arguments must also match _SAFE_TOKEN.
ALLOWED: dict[str, tuple[int, int]] = {
    "client": (0, 0),
    "tls-client": (0, 0),
    "pull": (0, 0),
    "nobind": (0, 0),
    "persist-key": (0, 0),
    "persist-tun": (0, 0),
    "float": (0, 0),
    "remote-random": (0, 0),
    "mute-replay-warnings": (0, 0),
    "auth-nocache": (0, 0),
    "cipher": (1, 1),
    "auth": (1, 1),
    "data-ciphers": (1, 1),
    "data-ciphers-fallback": (1, 1),
    "ncp-ciphers": (1, 1),
    "key-direction": (1, 1),
    "remote-cert-tls": (1, 1),
    "ns-cert-type": (1, 1),
    "tls-version-min": (1, 2),
    "tls-cipher": (1, 1),
    "comp-lzo": (0, 1),
    "compress": (0, 1),
    "allow-compression": (1, 1),
    "resolv-retry": (1, 1),
    "route-method": (1, 1),
    "route-delay": (1, 2),
    "keepalive": (2, 2),
    "ping": (1, 1),
    "ping-restart": (1, 1),
    "ping-exit": (1, 1),
    "tun-mtu": (1, 1),
    "link-mtu": (1, 1),
    "mssfix": (0, 1),
    "fragment": (1, 1),
    "reneg-sec": (1, 1),
    "sndbuf": (1, 1),
    "rcvbuf": (1, 1),
    "connect-retry": (1, 2),
    "connect-retry-max": (1, 1),
    "connect-timeout": (1, 1),
    "server-poll-timeout": (1, 1),
    "explicit-exit-notify": (0, 1),
    "tls-timeout": (1, 1),
    "hand-window": (1, 1),
    "tran-window": (1, 1),
    "replay-window": (1, 2),
    "mute": (1, 1),
}
# Directives we silently replace with our own values.
_REPLACED = {"verb", "script-security", "redirect-gateway"}

_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.:/+@=,\-]+$")
_HOST = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")
_BLOB_LINE = re.compile(r"^[A-Za-z0-9+/=:.,\- ]*$")
_OPEN_TAG = re.compile(r"^<([A-Za-z0-9_\-]+)>$")


@dataclass(frozen=True)
class Endpoint:
    proto: str
    host: str
    port: int

    @property
    def is_tcp(self) -> bool:
        return self.proto.startswith("tcp")


@dataclass(frozen=True)
class ConfigInfo:
    endpoints: tuple[Endpoint, ...] = ()
    cipher: str = ""

    @property
    def tcp_port(self) -> Optional[int]:
        for endpoint in self.endpoints:
            if endpoint.is_tcp:
                return endpoint.port
        return None

    @property
    def summary(self) -> str:
        seen: list[str] = []
        for e in self.endpoints:
            label = f"{'TCP' if e.is_tcp else 'UDP'} {e.port}"
            if label not in seen:
                seen.append(label)
        return " · ".join(seen) if seen else "no endpoint"


@dataclass
class SanitizedConfig:
    text: str
    info: ConfigInfo
    removed: list[str] = field(default_factory=list)


# --------------------------------------------------------------------- parsing
def _iter_items(text: str) -> Iterator[tuple[str, str, object]]:
    """Yield ("directive", name, args) / ("blob", tag, lines|None) / ("bad", name, None)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line or line[0] in "#;":
            continue
        tag = _OPEN_TAG.match(line)
        if tag:
            name = tag.group(1).lower()
            body: list[str] = []
            closed = False
            while i < len(lines):
                inner = lines[i].strip()
                i += 1
                if inner.lower() == f"</{name}>":
                    closed = True
                    break
                body.append(inner)
            yield ("blob", name, body if closed else None)
            continue
        try:
            tokens = shlex.split(line, comments=False, posix=True)
        except ValueError:
            yield ("bad", (line.split() or ["?"])[0][:40], None)
            continue
        if tokens:
            yield ("directive", tokens[0].lstrip("-").lower(), tokens[1:])


def _normalise_proto(proto: str) -> str:
    return "tcp" if proto == "tcp-client" else proto


def _valid_remote(args: list[str]) -> Optional[tuple[str, int, Optional[str]]]:
    if not 1 <= len(args) <= 3:
        return None
    host = args[0]
    if not _HOST.match(host):
        return None
    port = 1194
    if len(args) >= 2:
        if not args[1].isdigit() or not 1 <= int(args[1]) <= 65535:
            return None
        port = int(args[1])
    proto: Optional[str] = None
    if len(args) == 3:
        if args[2].lower() not in PROTOCOLS:
            return None
        proto = _normalise_proto(args[2].lower())
    return host, port, proto


def describe_config(text: str) -> ConfigInfo:
    """Extract endpoints and cipher from a config without validating it fully."""
    default_proto = "udp"
    remotes: list[tuple[str, int, Optional[str]]] = []
    cipher = ""
    for kind, name, payload in _iter_items(text):
        if kind != "directive":
            continue
        args = payload  # type: ignore[assignment]
        if name == "proto" and len(args) == 1 and args[0].lower() in PROTOCOLS:
            default_proto = _normalise_proto(args[0].lower())
        elif name == "remote":
            parsed = _valid_remote(args)
            if parsed:
                remotes.append(parsed)
        elif name == "cipher" and len(args) == 1 and _SAFE_TOKEN.match(args[0]):
            cipher = args[0]
    endpoints = tuple(Endpoint(proto or default_proto, host, port) for host, port, proto in remotes)
    return ConfigInfo(endpoints=endpoints, cipher=cipher)


# ------------------------------------------------------------------ sanitising
def _is_aead(cipher: str) -> bool:
    """Return True if *cipher* is an AEAD cipher (cannot be an NCP fallback)."""
    return any(marker in cipher.upper() for marker in _AEAD_MARKERS)


def _build_data_ciphers(fallback: str) -> str:
    """Compose a ``data-ciphers`` list: AEAD first, then the relay cipher and
    the common legacy CBC ciphers, with duplicates removed (order preserved)."""
    parts = [c for c in _GCM_DATA_CIPHERS.split(":")]
    for c in (fallback, *_LEGACY_DATA_CIPHERS):
        if c and c not in parts:
            parts.append(c)
    return ":".join(parts)


def sanitize_config(
    text: str,
    *,
    route_all_traffic: bool = True,
    supports_data_ciphers: bool = True,
    force_tcp: bool = False,
    supports_tls_cert_profile: bool = False,
) -> SanitizedConfig:
    """Return a safe OpenVPN configuration built only from allow-listed directives."""
    if len(text) > MAX_CONFIG_CHARS:
        raise ConfigError("The configuration is unreasonably large and was rejected.")
    if "\x00" in text:
        raise ConfigError("The configuration contains binary data and was rejected.")

    out: list[str] = []
    removed: list[str] = []
    seen: set[str] = set()
    blobs: set[str] = set()
    has_remote = False
    has_dev = False
    has_data_ciphers = False
    has_data_ciphers_fallback = False
    cipher_value = ""
    dropped_udp = 0

    for kind, name, payload in _iter_items(text):
        if kind == "blob":
            body = payload
            if (
                name in BLOB_TAGS
                and isinstance(body, list)
                and body
                and all(_BLOB_LINE.match(line) for line in body)
            ):
                out.append(f"<{name}>")
                out.extend(body)
                out.append(f"</{name}>")
                blobs.add(name)
            else:
                removed.append(f"<{name}>")
            continue
        if kind == "bad":
            removed.append(name)
            continue

        args: list[str] = payload  # type: ignore[assignment]
        if name in _REPLACED:
            continue

        if name == "dev":
            if len(args) == 1 and args[0] in ("tun", "tap"):
                out.append(f"dev {args[0]}")
                has_dev = True
            else:
                removed.append(name)
        elif name == "proto":
            if force_tcp:
                # TCP is forced in the footer; ignore the original proto directive.
                continue
            if len(args) == 1 and args[0].lower() in PROTOCOLS:
                out.append(f"proto {args[0].lower()}")
            else:
                removed.append(name)
        elif name == "remote":
            parsed = _valid_remote(args)
            if parsed:
                _host, _port, proto = parsed
                if force_tcp and proto is not None and proto.startswith("udp"):
                    # Drop explicit UDP endpoints when a TCP-only connection is required.
                    dropped_udp += 1
                    removed.append("remote (udp excluded)")
                    continue
                out.append("remote " + " ".join(args))
                has_remote = True
            else:
                removed.append(name)
        elif name == "setenv":
            if args == ["opt", "block-outside-dns"]:
                out.append("setenv opt block-outside-dns")
            else:
                removed.append(name)
        elif name == "cipher":
            if len(args) == 1 and _SAFE_TOKEN.match(args[0]):
                cipher_value = args[0]
                if not supports_data_ciphers:
                    # OpenVPN < 2.5 has no NCP; keep the legacy directive as-is.
                    out.append(f"cipher {args[0]}")
                # With data-ciphers support the cipher is re-emitted as
                # `data-ciphers-fallback` in the footer so that both NCP-capable
                # and pre-NCP ("older") relays can agree on a cipher.
            else:
                removed.append(name)
        elif name == "data-ciphers":
            if len(args) == 1 and _SAFE_TOKEN.match(args[0]):
                out.append(f"data-ciphers {args[0]}")
                has_data_ciphers = True
            else:
                removed.append(name)
        elif name == "data-ciphers-fallback":
            if len(args) == 1 and _SAFE_TOKEN.match(args[0]):
                out.append(f"data-ciphers-fallback {args[0]}")
                has_data_ciphers_fallback = True
            else:
                removed.append(name)
        elif name in ALLOWED:
            lo, hi = ALLOWED[name]
            if lo <= len(args) <= hi and all(_SAFE_TOKEN.match(a) for a in args):
                out.append(" ".join([name, *args]))
                seen.add(name)
                if name == "data-ciphers":
                    has_data_ciphers = True
            else:
                removed.append(name)
        else:
            removed.append(name)

    if not has_remote:
        if dropped_udp:
            raise ConfigError(
                "This relay only advertises UDP endpoints, but a TCP connection was requested."
            )
        raise ConfigError("The configuration has no valid 'remote' entry.")
    if "ca" not in blobs:
        raise ConfigError(
            "The configuration does not embed a CA certificate, so the relay cannot be verified."
        )

    info = describe_config("\n".join(out))
    header = ["# Sanitised by VPN Gate Manager: unsafe directives removed."]
    footer: list[str] = []
    if "client" not in seen:
        footer.append("client")
    if not has_dev:
        footer.append("dev tun")
    if supports_data_ciphers:
        # The NCP fallback must be a CBC cipher.  Prefer the relay's own cipher
        # when it is CBC; otherwise fall back to the common VPN Gate default.
        if cipher_value and not _is_aead(cipher_value):
            fallback = cipher_value
        else:
            fallback = DEFAULT_RELAY_CIPHER
        if not has_data_ciphers:
            footer.append(f"data-ciphers {_build_data_ciphers(fallback)}")
        if not has_data_ciphers_fallback:
            footer.append(f"data-ciphers-fallback {fallback}")
        # Older VPN Gate / SoftEther relays speak only TLS 1.0 on their OpenVPN
        # control channel.  OpenVPN 2.6+ raised the default minimum to TLS 1.2,
        # which makes the TLS handshake stall right after the ServerHello: the relay
        # never completes the handshake, so the client times out (exactly the
        # "Initial packet ... then read: Connection timed out" symptom).  Lowering
        # the floor to TLS 1.0 lets these relays connect; modern relays still
        # negotiate TLS 1.2/1.3 because this is only a minimum.
        footer.append("tls-version-min 1.0")
        if supports_tls_cert_profile:
            # Older relay certificates (e.g. SHA-1 signatures) are rejected by
            # OpenVPN 2.6+'s default "preferred" cert profile; use the lenient
            # "legacy" profile so they are accepted.
            footer.append("tls-cert-profile legacy")
    if force_tcp:
        footer.append("proto tcp")
    footer += ["script-security 1", "auth-nocache", "verb 3"]
    if route_all_traffic:
        footer.append("redirect-gateway def1")

    return SanitizedConfig(
        text="\n".join(header + out + footer) + "\n",
        info=info,
        removed=removed,
    )
