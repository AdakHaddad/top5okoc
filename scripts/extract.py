# YouTube playlist -> review/<video_id>.json. Runs in GitHub Actions; skips finished videos.
import base64, json, os, pathlib, re, time, urllib.error, urllib.parse, urllib.request

YT, KEY, MODEL = os.environ["YOUTUBE_API_KEY"], os.environ["GEMINI_API_KEY"], os.environ["GEMINI_MODEL"]
CHANNELS = ["@KemalPaleviTV", "@PodcastKeselAje"]
FILTER = re.compile((os.environ.get("TITLE_FILTER") or "").strip() or "okoc", re.I)
LIST_ONLY = os.environ.get("LIST_ONLY") == "true"
SCAN_THUMBNAILS = os.environ.get("SCAN_THUMBNAILS") == "true"
YOUTUBE_COOKIES_B64 = os.environ.get("YOUTUBE_COOKIES_B64", "")
MAX_THUMB_SCANS = int(os.environ.get("MAX_THUMB_SCANS") or "60")
MAX_NEW_VIDEOS = int(os.environ.get("MAX_NEW_VIDEOS") or "10")
RETRY_FAILED = os.environ.get("RETRY_FAILED") == "true"
OUT = pathlib.Path("review"); OUT.mkdir(exist_ok=True)
SCANNED_PATH = OUT / ".scanned_thumbnails.json"
FAILED_PATH = OUT / ".failed_videos.json"

PROMPT = """Extract every "top 5" list from this podcast video. timestamp_s is seconds from the start.
Return JSON: {"lists":[{"topic":str,"speaker":str|null,"items":[{"rank":int|null,"name":str,"timestamp_s":int}]}]}
For speaker, identify the person who proposes or gives that particular list. Use the speaker's full name when it is stated or can be identified from the conversation and episode context; use the same name consistently across lists. A guest's name in the title alone does not prove they gave every list. Use null only when the actual speaker cannot be identified confidently. Use only what is said. Use null when unsure of rank. No list: {"lists":[]}."""

THUMBNAIL_URLS = [
    "https://i.ytimg.com/vi/{vid}/maxresdefault.jpg",
    "https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
]
THUMBNAIL_PROMPT = (
    "Does this YouTube thumbnail display the episode tag \"(OKOC)\" — in parentheses, "
    "brackets, or as a stylized OKOC badge/logo? Answer exactly one word: YES or NO."
)

thumb_scans_this_run = 0

def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default

def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))

def get_json(url, body=None, headers={}):
    req = urllib.request.Request(url, body and json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"HTTP {e.code}: {detail}") from e

def get_text(url, headers={}):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read().decode("utf-8", errors="replace")

def api(path, **q):
    return get_json(f"https://www.googleapis.com/youtube/v3/{path}?" + urllib.parse.urlencode({**q, "key": YT}))

def thumbnail_mentions_okoc(vid):
    global thumb_scans_this_run
    if not SCAN_THUMBNAILS:
        return False
    scanned = load_json(SCANNED_PATH, {})
    if vid in scanned:
        return scanned[vid]
    if thumb_scans_this_run >= MAX_THUMB_SCANS:
        return False
    result = False
    for url in (t.format(vid=vid) for t in THUMBNAIL_URLS):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status != 200:
                    continue
                data = r.read()
            if len(data) < 1000:
                continue
            b64 = base64.b64encode(data).decode()
            d = get_json(
                f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
                {"contents": [{"parts": [
                    {"inline_data": {"mimeType": "image/jpeg", "data": b64}},
                    {"text": THUMBNAIL_PROMPT},
                ]}], "generationConfig": {"temperature": 0}},
                {"Content-Type": "application/json", "x-goog-api-key": KEY},
            )
            text = d["candidates"][0]["content"]["parts"][0]["text"].strip().upper()
            result = text.startswith("YES")
            thumb_scans_this_run += 1
            break  # first valid thumbnail evaluated; stop here
        except Exception:
            pass
        time.sleep(1.5)  # rate-limit between scan attempts
    scanned[vid] = result
    save_json(SCANNED_PATH, scanned)
    return result

def vtt_timestamp_to_seconds(ts):
    # HH:MM:SS.mmm or MM:SS.mmm
    parts = ts.strip().split(":")
    if len(parts) == 3:
        h, m, s = parts
        return int(h) * 3600 + int(m) * 60 + float(s)
    elif len(parts) == 2:
        m, s = parts
        return int(m) * 60 + float(s)
    return 0.0

def transcript_text(vid):
    """Fetch YouTube captions via timedtext API, fall back to yt-dlp auto-subs."""
    # 1) timedtext API first
    langs = ["en", "id", "auto", ""]
    for lang in langs:
        params = {"v": vid, "fmt": "vtt"}
        if lang:
            params["lang"] = lang
        url = "https://www.youtube.com/api/timedtext?" + urllib.parse.urlencode(params)
        try:
            vtt = get_text(url, headers={"User-Agent": "Mozilla/5.0"})
        except Exception:
            continue
        if not vtt or ("WEBVTT" not in vtt and "-->" not in vtt):
            continue
        parsed = parse_vtt_text(vtt)
        if parsed:
            return parsed

    # 2) yt-dlp auto-subs fallback
    try:
        parsed = yt_dlp_transcript(vid)
        if parsed:
            return parsed
    except Exception:
        pass

    return ""

def yt_dlp_transcript(vid):
    """Download auto captions with yt-dlp into a temp dir and return parsed text."""
    import subprocess, tempfile, time as _time
    with tempfile.TemporaryDirectory() as td:
        out = pathlib.Path(td) / vid
        cookies = None
        if YOUTUBE_COOKIES_B64:
            cookies = pathlib.Path(td) / "youtube-cookies.txt"
            cookies.write_bytes(base64.b64decode(YOUTUBE_COOKIES_B64, validate=True))
        # Try a few times with backoff; YouTube rate-limits subtitle fetches (429).
        for attempt in range(3):
            cmd = [
                "yt-dlp", "--write-auto-subs", "--sub-lang", "en,id",
                "--skip-download", "--output", str(out),
            ]
            if cookies:
                cmd.extend(["--cookies", str(cookies)])
            cmd.append("https://www.youtube.com/watch?v=" + vid)
            r = subprocess.run(cmd, cwd=td, capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                print(f"yt-dlp {vid} attempt {attempt+1}: {r.stderr.strip()}")
            # find any subtitle file yt-dlp wrote
            sub = None
            for ext in (".en.vtt", ".id.vtt", ".en.srt", ".id.srt", ".vtt", ".srt"):
                cand = pathlib.Path(str(out) + ext)
                if cand.exists():
                    sub = cand
                    break
            if not sub:
                for p in pathlib.Path(td).iterdir():
                    if p.suffix in (".vtt", ".srt") and vid in p.name:
                        sub = p
                        break
            if sub:
                vtt = sub.read_text(encoding="utf-8", errors="replace")
                return parse_vtt_text(vtt)
            _time.sleep(5 * (attempt + 1))  # backoff before retry
        return ""

def parse_vtt_text(vtt):
    """Parse WebVTT/SRT text into '[seconds] text' lines."""
    if "WEBVTT" not in vtt and "-->" not in vtt:
        return ""
    lines = vtt.splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if "-->" in line:
            start = line.split("-->")[0].strip()
            seconds = int(vtt_timestamp_to_seconds(start))
            i += 1
            while i < len(lines) and lines[i].strip() == "":
                i += 1
            if i < len(lines):
                text = re.sub(r"<[^>]+>", "", lines[i].strip())
                if text:
                    out.append(f"[{seconds}s] {text}")
        i += 1
    return "\n".join(out) if out else ""

def videos():
    candidates = []
    for handle in CHANNELS:
        ch = api("channels", part="contentDetails", forHandle=handle)
        playlist, page = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"], ""
        while True:
            d = api("playlistItems", part="snippet,contentDetails", playlistId=playlist,
                    maxResults=50, pageToken=page)
            for i in d["items"]:
                candidates.append(dict(
                    id=i["contentDetails"]["videoId"],
                    title=i["snippet"]["title"],
                    published_at=i["contentDetails"].get("videoPublishedAt"),
                ))
            page = d.get("nextPageToken")
            if not page: break

    # Backfill old uploads first, and spend thumbnail-scan quota in the same order.
    candidates.sort(key=lambda video: video["published_at"] or "")
    seen = set()
    for video in candidates:
        if video["id"] in seen:
            continue
        seen.add(video["id"])
        if FILTER.search(video["title"]) or thumbnail_mentions_okoc(video["id"]):
            yield video

failed = set(load_json(FAILED_PATH, []))

def save_failed():
    save_json(FAILED_PATH, sorted(failed))

def gemini_extract_youtube(vid):
    d = get_json(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        {"contents": [{"parts": [
            {"file_data": {
                "mime_type": "video/mp4",
                "file_uri": f"https://www.youtube.com/watch?v={vid}",
            }},
            {"text": PROMPT},
        ]}], "generationConfig": {
            "responseMimeType": "application/json",
            "mediaResolution": "MEDIA_RESOLUTION_LOW",
        }},
        {"Content-Type": "application/json", "x-goog-api-key": KEY},
    )
    return json.loads(d["candidates"][0]["content"]["parts"][0]["text"])

def gemini_extract_youtube_with_retry(vid):
    """Retry temporary Gemini capacity and rate-limit errors before falling back."""
    retryable = ("HTTP 429:", "HTTP 500:", "HTTP 502:", "HTTP 503:", "HTTP 504:")
    for attempt in range(4):
        try:
            return gemini_extract_youtube(vid)
        except RuntimeError as e:
            if attempt == 3 or not any(code in str(e) for code in retryable):
                raise
            delay = 15 * (2 ** attempt)
            print(f"gemini-video {vid}: temporary API error; retrying in {delay}s")
            time.sleep(delay)

def gemini_extract_transcript(text):
    d = get_json(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        {"contents": [{"parts": [
            {"text": text},
            {"text": PROMPT},
        ]}], "generationConfig": {
            "responseMimeType": "application/json",
        }},
        {"Content-Type": "application/json", "x-goog-api-key": KEY},
    )
    return json.loads(d["candidates"][0]["content"]["parts"][0]["text"])

matched = list(videos())
existing = {v["id"] for v in matched if (OUT / f"{v['id']}.json").exists()}
pending = [v for v in matched if v["id"] not in existing and (RETRY_FAILED or v["id"] not in failed)]
print(f"matched {len(matched)} videos; extracted {len(existing)}; pending {len(pending)}; previously failed {len(failed)}")

if LIST_ONLY:
    for v in matched:
        if v["id"] in existing:
            state = "done"
        elif v["id"] in failed and not RETRY_FAILED:
            state = "failed"
        else:
            state = "pending"
        print(state, v["published_at"], v["title"])
    raise SystemExit(0)

done = 0
for v in pending:
    path = OUT / f"{v['id']}.json"
    if done >= MAX_NEW_VIDEOS: break  # oldest unfinished videos drain first
    done += 1
    try:
        out = None
        # 1) Primary: pass YouTube URL directly to Gemini (no datacenter IP block)
        try:
            out = gemini_extract_youtube_with_retry(v["id"])
        except Exception as ve:
            print(f"gemini-video {v['id']} failed: {type(ve).__name__} {ve}")
        # 2) Fallback: fetch transcript (timedtext / yt-dlp) and send text to Gemini
        if out is None:
            text = transcript_text(v["id"])
            if not text:
                raise RuntimeError("no transcript (and direct video URL failed)")
            out = gemini_extract_transcript(text)
        path.write_text(json.dumps({**v, **out, "approved": True}, ensure_ascii=False, indent=2))
        failed.discard(v["id"])
        save_failed()
        print("ok", v["title"])
    except Exception as e:
        failed.add(v["id"])
        save_failed()
        print("skip", v["id"], type(e).__name__, e)
    time.sleep(60)
