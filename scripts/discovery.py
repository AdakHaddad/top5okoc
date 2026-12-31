"""Discover dated OKOC uploads from the curated playlist and recent channel uploads."""
from datetime import datetime, timedelta, timezone
import re

PLAYLIST_ID = "PLk3sZ1oPY0YYoX1LWFWCH5Zk_CEX-0JCm"
START_DATE = "2025-01-01"
CHANNELS = ("@KemalPaleviTV", "@PodcastKeselAje")
OKOC_TITLE = re.compile(r"\b(?:podcast[\s_-]*)?okoc\b", re.I)
DISCOVERY_VERSION = 2


def valid_video(video):
    published = video.get("published_at")
    return (isinstance(video.get("id"), str)
            and bool(re.fullmatch(r"[A-Za-z0-9_-]{11}", video["id"]))
            and isinstance(published, str) and len(published) >= 10
            and published[:10] >= START_DATE
            and bool(video.get("title"))
            and video["title"] not in {"Private video", "Deleted video"})


def playlist_videos(api, playlist_id):
    page = None
    while True:
        data = api("playlistItems", part="snippet,contentDetails", playlistId=playlist_id,
                   maxResults=50, **({"pageToken": page} if page else {}))
        for item in data.get("items", []):
            details = item.get("contentDetails", {})
            video = {"id": details.get("videoId"), "title": item.get("snippet", {}).get("title"),
                     "published_at": details.get("videoPublishedAt")}
            if valid_video(video):
                yield video
        page = data.get("nextPageToken")
        if not page:
            break


def discover(api, thumbnail_matches, previous=None, playlist_id=PLAYLIST_ID, now=None, lookback_days=60):
    now = now or datetime.now(timezone.utc)
    recent_since = max(START_DATE, (now - timedelta(days=lookback_days)).date().isoformat())
    found = {}

    def add(video, source):
        current = found.setdefault(video["id"], {**video, "sources": []})
        current.update({k: video[k] for k in ("title", "published_at")})
        if source not in current["sources"]:
            current["sources"].append(source)

    # Keep earlier discoveries even after they leave the rolling channel window.
    if isinstance(previous, dict) and previous.get("discovery_version") == DISCOVERY_VERSION:
        for video in previous.get("videos", []):
            if valid_video(video):
                for source in video.get("sources", []):
                    if source == "playlist" or source in CHANNELS:
                        add({k: video[k] for k in ("id", "title", "published_at")}, source)

    historical = list(playlist_videos(api, playlist_id))
    if not historical:
        raise RuntimeError("Playlist returned no dated videos from 2025 onward; keeping existing inventory.")
    for video in historical:
        add(video, "playlist")

    candidates = []
    for handle in CHANNELS:
        channel = api("channels", part="contentDetails", forHandle=handle)
        uploads = channel["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        for video in playlist_videos(api, uploads):
            if video["published_at"][:10] >= recent_since:
                candidates.append((video, handle))
    # Spend thumbnail quota on newest uploads first.
    candidates.sort(key=lambda pair: pair[0]["published_at"], reverse=True)
    for video, handle in candidates:
        if video["id"] in found or OKOC_TITLE.search(video["title"]) or thumbnail_matches(video["id"]):
            add(video, handle)
    return sorted(found.values(), key=lambda video: (video["published_at"], video["id"]))
