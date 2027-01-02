# YouTube playlist -> review/<video_id>.json. Runs in GitHub Actions; skips finished videos.
import base64, json, os, pathlib, re, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from verify_extraction import reconcile
from discovery import discover, DISCOVERY_VERSION, PLAYLIST_ID

YT, KEY, MODEL = os.environ["YOUTUBE_API_KEY"], os.environ["GEMINI_API_KEY"], os.environ["GEMINI_MODEL"]
VERIFY_MODEL = os.environ.get("GEMINI_VERIFY_MODEL") or "gemini-3.6-flash"
OKOC_PLAYLIST_ID = os.environ.get("OKOC_PLAYLIST_ID") or PLAYLIST_ID
FILTER = re.compile((os.environ.get("TITLE_FILTER") or "").strip() or ".*", re.I)
LIST_ONLY = os.environ.get("LIST_ONLY") == "true"
SCAN_THUMBNAILS = (os.environ.get("SCAN_THUMBNAILS") or "true") == "true"
YOUTUBE_COOKIES_B64 = os.environ.get("YOUTUBE_COOKIES_B64", "")
MAX_THUMB_SCANS = int(os.environ.get("MAX_THUMB_SCANS") or "60")
MAX_NEW_VIDEOS = int(os.environ.get("MAX_NEW_VIDEOS") or "10")
RETRY_FAILED = os.environ.get("RETRY_FAILED") == "true"
OUT = pathlib.Path("review"); OUT.mkdir(exist_ok=True)
SCANNED_PATH = OUT / ".scanned_thumbnails.json"
FAILED_PATH = OUT / ".failed_videos.json"

PROMPT = """Extract only explicit ranked-list compilations from this podcast video. Keep a compilation only when the speaker clearly frames it as a Top 3, Top 5, or Honorable Mention list. Exclude ordinary conversation, loose recommendations, incomplete lists, and topics that are not explicitly presented as one of those formats.

Return JSON as {"episode_type":"podcast"|"other"|"uncertain","speakers":[{"id":str,"name":str,"basis":"introduced"|"addressed","timestamp_s":int}],"lists":[{"compilation_type":"top_3"|"top_5"|"honorable_mention","topic":str,"speaker_id":str,"items":[{"rank":int|null,"name":str,"timestamp_s":int}]}]}.

Classify whether this is an OKOC podcast episode, other content, or uncertain. Independently of the lists, identify ALL participating speakers, including guests and hosts who give no list. Use names explicitly introduced or addressed in the episode and record the timestamp of that evidence. Exclude people merely discussed. Use one ID per person. Known hosts are Oza Rangkuti, Oslo Ibrahim, and Kemal Palevi. Never invent a name or turn a similar sounding name into a new person. A title alone cannot identify who gave a list. For each list use the ID of the person actually giving that list, based on the conversation. Omit the list if the speaker or turn is unclear. Do not guess from the topic.

For top_3 include exactly 3 distinct items ranked 1, 2, 3. For top_5 include exactly 5 distinct items ranked 1 through 5. For honorable_mention include only items explicitly called honorable mentions, with rank null. Keep honorable mentions separate from ranked lists. Timestamps are seconds from the start. If there are no qualifying compilations, return an empty lists array and still report the episode type and all identified participants."""

ROSTER_CONFIG = json.loads(pathlib.Path("speaker-rosters.json").read_text())
SPEAKER_ALIASES = ROSTER_CONFIG["aliases"]

COMPILATION_TYPES = {"top_3", "top_5", "honorable_mention"}
UNKNOWN_SPEAKER_LABELS = {
    "unknown", "unknown speaker", "speaker unknown", "not identified",
    "unidentified", "anonymous", "n/a", "na", "none", "null",
    "tidak diketahui", "tidak dikenal", "riza rangkuti",
}
CURATION_VERSION = 6
MAX_VERIFICATION_ATTEMPTS = 3
PLAYLIST_IDS = set()

def normalize_speaker(value):
    if not isinstance(value, str) or not value.strip():
        return None
    name = " ".join(value.split())
    if name.casefold() in UNKNOWN_SPEAKER_LABELS:
        return None
    return SPEAKER_ALIASES.get(name.casefold(), name)

def video_prompt(vid):
    prompt = PROMPT
    if vid in PLAYLIST_IDS:
        prompt += "\nThis video appears in the supplied OKOC playlist. Use that context when identifying the episode, while checking the actual conversation for every speaker and list."
    known = ROSTER_CONFIG["videos"].get(vid)
    if not known:
        return prompt
    return prompt + "\nReviewed participant IDs for this episode: " + json.dumps(known) + (
        ". Use these exact IDs and names. Only attribute a list when the conversation identifies the speaker."
    )

def speaker_roster(vid, raw):
    reviewed = ROSTER_CONFIG["videos"].get(vid)
    if reviewed:
        return [{"id": key, "name": name, "basis": "reviewed"} for key, name in reviewed.items()]
    if not isinstance(raw, list):
        return []
    roster, ids, names = [], set(), set()
    for person in raw:
        if not isinstance(person, dict):
            continue
        key, name = person.get("id"), normalize_speaker(person.get("name"))
        basis, timestamp = person.get("basis"), person.get("timestamp_s")
        if (not isinstance(key, str) or not re.fullmatch(r"[a-z0-9_]+", key)
                or not name or basis not in {"introduced", "addressed"}
                or type(timestamp) is not int or timestamp < 0
                or key in ids or name.casefold() in names):
            continue
        ids.add(key)
        names.add(name.casefold())
        roster.append({"id": key, "name": name, "basis": basis, "timestamp_s": timestamp})
    return roster

def curate_lists(raw_lists, roster):
    """Keep only complete, explicitly typed lists with an attributed speaker."""
    curated = []
    rejected = 0
    if not isinstance(raw_lists, list):
        return curated, 1
    speakers = {person["id"]: person["name"] for person in roster}
    for raw in raw_lists:
        if not isinstance(raw, dict):
            rejected += 1
            continue
        kind = raw.get("compilation_type")
        speaker_id = raw.get("speaker_id")
        speaker = speakers.get(speaker_id) if isinstance(speaker_id, str) else None
        topic = raw.get("topic")
        items = raw.get("items")
        if kind not in COMPILATION_TYPES or not speaker or not isinstance(topic, str) or not topic.strip() or not isinstance(items, list):
            rejected += 1
            continue
        required_count = {"top_3": 3, "top_5": 5}.get(kind)
        if (required_count is not None and len(items) != required_count) or (kind == "honorable_mention" and not 1 <= len(items) <= 5):
            rejected += 1
            continue
        normalized_items = []
        names = set()
        valid = True
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                valid = False
                break
            name = item.get("name")
            timestamp = item.get("timestamp_s")
            rank = item.get("rank")
            if not isinstance(name, str) or not name.strip() or not isinstance(timestamp, int) or timestamp < 0:
                valid = False
                break
            name = " ".join(name.split())
            key = name.casefold()
            if key in names:
                valid = False
                break
            names.add(key)
            expected_rank = index + 1 if required_count is not None else None
            if rank != expected_rank:
                valid = False
                break
            normalized_items.append({"rank": expected_rank, "name": name, "timestamp_s": timestamp})
        if not valid:
            rejected += 1
            continue
        curated.append({
            "compilation_type": kind,
            "topic": " ".join(topic.split()),
            "speaker": speaker,
            "speaker_id": speaker_id,
            "items": normalized_items,
        })
    return curated, rejected

def is_curated_record(path):
    if not path.exists():
        return False
    try:
        record = json.loads(path.read_text())
        roster = speaker_roster(record.get("id"), record.get("speakers"))
        curated, rejected = curate_lists(record.get("lists"), roster)
        verification = record.get("verification", {})
        cooling_down = False
        if verification.get("status") == "partial" and verification.get("attempts", 0) >= MAX_VERIFICATION_ATTEMPTS:
            try:
                last_attempt = datetime.fromisoformat(verification["last_attempt_at"])
                cooling_down = datetime.now(timezone.utc) < last_attempt + timedelta(days=7)
            except (KeyError, TypeError, ValueError):
                pass
        return (
            record.get("approved") is True
            and record.get("curation_version") == CURATION_VERSION
            and (record.get("id") not in PLAYLIST_IDS or "playlist" in record.get("sources", []))
            and (verification.get("status") == "confirmed" or cooling_down)
            and record.get("episode_type") in {"podcast", "other", "uncertain"}
            and rejected == 0
            and len(curated) == len(record.get("lists", []))
        )
    except Exception:
        return False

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
    evaluated = False
    thumb_scans_this_run += 1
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
            evaluated = True
            break  # first valid thumbnail evaluated; stop here
        except Exception:
            pass
        time.sleep(1.5)  # rate-limit between scan attempts
    if evaluated:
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
    previous = load_json(OUT / "_catalog.json", {})
    candidates = discover(api, thumbnail_mentions_okoc, previous, OKOC_PLAYLIST_ID)
    for video in candidates:
        if "playlist" in video["sources"]:
            PLAYLIST_IDS.add(video["id"])
        if FILTER.search(video["title"]) or "playlist" in video.get("sources", []):
            yield video

failed = set(load_json(FAILED_PATH, []))

def save_failed():
    save_json(FAILED_PATH, sorted(failed))

def extraction_prompt(vid, independent=False):
    prompt = video_prompt(vid)
    if independent:
        prompt += ("\nIndependently verify the episode from the source. Reconstruct the "
                   "speaker roster and every explicit list from the conversation. Pay special "
                   "attention to who speaks each item and to introductions. Return only "
                   "evidence-supported names and lists; use uncertain when classification is unclear.")
    return prompt

def gemini_extract_youtube(vid, independent=False, prompt=None):
    model = VERIFY_MODEL if independent else MODEL
    d = get_json(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        {"contents": [{"parts": [
            {"file_data": {
                "mime_type": "video/mp4",
                "file_uri": f"https://www.youtube.com/watch?v={vid}",
            }},
            {"text": prompt or extraction_prompt(vid, independent)},
        ]}], "generationConfig": {
            "responseMimeType": "application/json",
            "mediaResolution": "MEDIA_RESOLUTION_LOW",
        }},
        {"Content-Type": "application/json", "x-goog-api-key": KEY},
    )
    return json.loads(d["candidates"][0]["content"]["parts"][0]["text"])

def gemini_extract_youtube_with_retry(vid, independent=False, prompt=None):
    """Retry temporary Gemini capacity and rate-limit errors before falling back."""
    retryable = ("HTTP 429:", "HTTP 500:", "HTTP 502:", "HTTP 503:", "HTTP 504:")
    for attempt in range(4):
        try:
            return gemini_extract_youtube(vid, independent, prompt)
        except RuntimeError as e:
            if attempt == 3 or not any(code in str(e) for code in retryable):
                raise
            delay = 15 * (2 ** attempt)
            print(f"gemini-video {vid}: temporary API error; retrying in {delay}s")
            time.sleep(delay)

def gemini_extract_transcript(text, vid, independent=False, prompt=None):
    model = VERIFY_MODEL if independent else MODEL
    d = get_json(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        {"contents": [{"parts": [
            {"text": text},
            {"text": prompt or extraction_prompt(vid, independent)},
        ]}], "generationConfig": {
            "responseMimeType": "application/json",
        }},
        {"Content-Type": "application/json", "x-goog-api-key": KEY},
    )
    return json.loads(d["candidates"][0]["content"]["parts"][0]["text"])


def extract_pass(vid, cache, independent=False, prompt=None):
    try:
        return gemini_extract_youtube_with_retry(vid, independent, prompt)
    except RuntimeError as error:
        print(f"gemini-video {vid} failed: {error}")
    if "transcript" not in cache:
        cache["transcript"] = transcript_text(vid)
    if not cache["transcript"]:
        raise RuntimeError("no transcript (and direct video URL failed)")
    return gemini_extract_transcript(cache["transcript"], vid, independent, prompt)


def validated(vid, out):
    if not isinstance(out, dict) or not isinstance(out.get("lists"), list):
        raise RuntimeError("Gemini response is missing a lists array")
    episode_type = out.get("episode_type")
    if episode_type not in {"podcast", "other", "uncertain"}:
        raise RuntimeError("Gemini response is missing a valid episode type")
    if vid in ROSTER_CONFIG["videos"]:
        episode_type = "podcast"
    roster = speaker_roster(vid, out.get("speakers"))
    lists, rejected = curate_lists(out["lists"], roster)
    return episode_type, roster, lists, rejected


def adjudicate(vid, cache, first, second):
    """Resolve candidate disagreements using the source video or transcript."""
    candidates = [
        {"pass": label, **item}
        for label, result in (("first", first), ("second", second))
        for item in result[2]
    ]
    if not candidates or first[0] != "podcast" or second[0] != "podcast":
        return None
    prompt = video_prompt(vid) + """
Two independent passes disagreed. Review the source again and adjudicate every
candidate below. Check the actual speaker, explicit list format, item names and
timestamps in the source. Merge duplicate candidates into one list. Correct a
candidate only when the source supports the correction. Reject unsupported
candidates. Use uncertain when the source cannot settle a candidate. Do not
add unrelated lists. Return the usual JSON plus a decisions array containing
one entry per candidate: {"candidate": zero_based_index, "verdict":
"supported"|"rejected"|"uncertain", "list_index": zero_based_index_or_null,
"reason": "brief source evidence or reason for rejection"}. A supported
candidate must point to its corrected list in the returned lists array.
""" + "\nCandidates: " + json.dumps(candidates, ensure_ascii=False)
    output = extract_pass(vid, cache, independent=True, prompt=prompt)
    episode_type, roster, lists, rejected = validated(vid, output)
    decisions = output.get("decisions")
    if episode_type != "podcast" or rejected or not isinstance(decisions, list):
        return None
    seen, referenced = set(), set()
    uncertain = False
    for decision in decisions:
        if not isinstance(decision, dict):
            return None
        index, verdict, target = (decision.get(k) for k in ("candidate", "verdict", "list_index"))
        if (type(index) is not int or index not in range(len(candidates)) or index in seen
                or not isinstance(decision.get("reason"), str) or not decision["reason"].strip()):
            return None
        seen.add(index)
        if verdict == "supported":
            if type(target) is not int or target not in range(len(lists)):
                return None
            referenced.add(target)
        elif verdict == "uncertain" and target is None:
            uncertain = True
        elif verdict != "rejected" or target is not None:
            return None
    if len(seen) != len(candidates) or referenced != set(range(len(lists))) or not roster:
        return None
    return episode_type, roster, lists, decisions, not uncertain

matched = list(videos())
existing = {v["id"] for v in matched if is_curated_record(OUT / f"{v['id']}.json")}
pending = [
    v for v in matched
    if v["id"] not in existing
    and (RETRY_FAILED or v["id"] not in failed)
]
# Reserve capacity for recent releases while the historical backfill drains.
# Persistent failures remain behind untouched videos.
recent_cutoff = (datetime.now(timezone.utc) - timedelta(days=14)).date().isoformat()
untouched = [video for video in pending if video["id"] not in failed]
recent = [video for video in untouched if video["published_at"][:10] >= recent_cutoff]
priority = sorted(recent, key=lambda video: video["published_at"], reverse=True)[:max(1, MAX_NEW_VIDEOS // 4)]
priority_ids = {video["id"] for video in priority}
remaining = [video for video in untouched if video["id"] not in priority_ids]
pending = priority + [video for video in remaining if not (OUT / f"{video['id']}.json").exists()] + [
    video for video in remaining if (OUT / f"{video['id']}.json").exists()
] + [
    video for video in pending if video["id"] in failed
]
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

# Keep the complete upload inventory, including videos whose extraction failed
# or has not yet run, available to the manual review queue.
if FILTER.pattern == ".*":
    catalog_path = OUT / "_catalog.json"
    catalog = json.dumps({"discovery_version": DISCOVERY_VERSION, "videos": matched}, ensure_ascii=False, indent=2)
    if not catalog_path.exists() or catalog_path.read_text() != catalog:
        catalog_path.write_text(catalog)

done = 0
started_at = time.monotonic()
for v in pending:
    path = OUT / f"{v['id']}.json"
    if done >= MAX_NEW_VIDEOS: break  # oldest unfinished videos drain first
    if time.monotonic() - started_at >= 4 * 60 * 60:
        print("Stopping batch to leave time to publish; remaining videos will run next time.")
        break
    done += 1
    try:
        cache = {}
        first = validated(v["id"], extract_pass(v["id"], cache))
        second = validated(v["id"], extract_pass(v["id"], cache, independent=True))
        episode_type, roster, curated, disagreement = reconcile(*first[:3], *second[:3], first[3], second[3])
        decisions = None
        if disagreement:
            try:
                resolved = adjudicate(v["id"], cache, first, second)
                if resolved:
                    episode_type, roster, curated, decisions, complete = resolved
                    disagreement = not complete
            except Exception as error:
                print(f"adjudication {v['id']}: {type(error).__name__} {error}")
        previous = {}
        if path.exists():
            previous = json.loads(path.read_text())
        prior = previous.get("verification", {}) if previous.get("curation_version") == CURATION_VERSION else {}
        attempts = (prior.get("attempts", 0) % MAX_VERIFICATION_ATTEMPTS) + 1
        verification = {
            "status": "partial" if disagreement else "confirmed",
            "extract_model": MODEL, "verify_model": VERIFY_MODEL,
            "attempts": attempts,
            "last_attempt_at": datetime.now(timezone.utc).isoformat(),
            "first_lists": len(first[2]), "second_lists": len(second[2]),
            "confirmed_lists": len(curated),
        }
        if decisions is not None:
            verification["method"] = "source_adjudication"
            verification["decisions"] = decisions
        if disagreement:
            verification["candidates"] = {"first": first[2], "second": second[2]}
        candidate = {
            **v, "episode_type": episode_type, "speakers": roster, "lists": curated,
            "curation_version": CURATION_VERSION, "approved": True, "verification": verification,
        }
        # Retain the strongest corroborated result across retries.
        if previous.get("curation_version") in {5, CURATION_VERSION} and previous.get("approved") is True and disagreement:
            old_score = (previous.get("episode_type") != "uncertain",
                         len(previous.get("lists", [])), len(previous.get("speakers", [])))
            new_score = (episode_type != "uncertain", len(curated), len(roster))
            if old_score > new_score:
                candidate.update({key: previous[key] for key in ("episode_type", "speakers", "lists")})
                verification["retained_previous"] = True
                verification["confirmed_lists"] = len(candidate["lists"])
        path.write_text(json.dumps(candidate, ensure_ascii=False, indent=2))
        if disagreement:
            print(f"verification {v['id']}: partial, attempt {attempts}/{MAX_VERIFICATION_ATTEMPTS}")
        failed.discard(v["id"])
        save_failed()
        print("ok", v["title"])
    except Exception as e:
        failed.add(v["id"])
        save_failed()
        print("skip", v["id"], type(e).__name__, e)
    time.sleep(60)
