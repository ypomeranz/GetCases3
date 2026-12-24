"""The web session used for every host but CourtListener and Google Scholar."""

from __future__ import annotations

import requests


# Only the content codings this install can actually decode.  Advertising one
# ``requests`` has no decoder for (Brotli, unless "brotli" is installed) makes
# hosts that honor it -- scotusblog.com among them -- answer with bytes the
# response object then hands back as mojibake, so every parser downstream sees
# an empty page instead of a fetch error.
ACCEPT_ENCODING = getattr(
    requests.utils, "DEFAULT_ACCEPT_ENCODING", "gzip, deflate",
)

# Persistent session for third-party hosts (LOC, GovInfo, static.case.law).
# Uses a full browser-like header set; government CDNs reset connections when
# they see Python's default User-Agent or missing Accept/Sec-Fetch headers.
anon_session = requests.Session()
anon_session.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
              "application/pdf,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": ACCEPT_ENCODING,
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
})
