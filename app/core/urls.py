from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit


_DNS_NAME = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
    re.IGNORECASE,
)


def is_safe_public_url(url: str) -> bool:
    """Accept display/network URLs with a public HTTP(S) destination."""
    try:
        candidate = url.strip()
        if any(
            ord(character) < 32 or ord(character) == 127
            for character in candidate
        ):
            return False
        parsed = urlsplit(candidate)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        # Accessing port validates malformed values such as ':not-a-port'.
        _ = parsed.port
        hostname = parsed.hostname.lower().rstrip(".")
        if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(
            ".local"
        ):
            return False
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            try:
                ascii_hostname = hostname.encode("idna").decode("ascii")
            except UnicodeError:
                return False
            if "." not in ascii_hostname or not _DNS_NAME.fullmatch(ascii_hostname):
                return False
        else:
            if not address.is_global:
                return False
        return True
    except ValueError:
        return False
