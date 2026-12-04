"""Fast, zero-click media resolver (YouTube direct watch URL + optional upload-date sort)."""
from __future__ import annotations

import json
import re
from typing import Optional
import urllib.parse

import httpx

_YT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# Match the first organic videoRenderer entry in YouTube's ytInitialData payload
_VIDEO_RENDERER_RE = re.compile(
    r'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([A-Za-z0-9_-]{11})".*?"title"\s*:\s*\{\s*"runs"\s*:\s*\[\s*\{\s*"text"\s*:\s*"((?:[^"\\]|\\.)*)"',
    re.DOTALL,
)
_FALLBACK_VID_RE = re.compile(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"')


def extract_first_youtube_video(html: str) -> tuple[Optional[str], Optional[str]]:
    """Extract (video_id, title) of the first real video result from YouTube search HTML."""
    m = _VIDEO_RENDERER_RE.search(html)
    if m:
        vid = m.group(1)
        raw_title = m.group(2)
        try:
            title = json.loads(f'"{raw_title}"')
        except Exception:
            title = raw_title
        return vid, title
    m2 = _FALLBACK_VID_RE.search(html)
    if m2:
        return m2.group(1), None
    return None, None


def resolve_youtube_watch_url(
    query: str,
    *,
    sort_recent: bool = False,
    timeout: float = 4.0,
) -> tuple[str, Optional[str]]:
    """Resolve a natural search query straight to a playable YouTube watch URL in ~300ms.

    When `sort_recent=True`, passes YouTube's Upload Date sort filter (`sp=CAI%3D`) so
    "MrBeast recent video" opens the creator's latest upload directly instead of an old hit.
    Falls back cleanly to the YouTube search results URL if offline or unreachable.
    """
    q = query.strip()
    params: dict[str, str] = {"search_query": q}
    if sort_recent:
        params["sp"] = "CAI="  # YouTube protobuf filter: Sort by Upload Date
    fallback_url = f"https://www.youtube.com/results?{urllib.parse.urlencode(params)}"
    try:
        resp = httpx.get(
            "https://www.youtube.com/results",
            params=params,
            headers=_YT_HEADERS,
            timeout=timeout,
            follow_redirects=True,
        )
        if resp.status_code == 200 and resp.text:
            vid, title = extract_first_youtube_video(resp.text)
            if vid:
                return f"https://www.youtube.com/watch?v={vid}", title
    except Exception:
        pass
    return fallback_url, None
