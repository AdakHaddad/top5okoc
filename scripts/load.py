"""Push review files marked "approved": true into Postgres. Safe to re-run."""
import json, os, pathlib, psycopg

raw_aliases = json.loads(pathlib.Path("aliases.json").read_text())
aliases = {" ".join(k.lower().split()): v for k, v in raw_aliases.items()}
review_dir = pathlib.Path("review")

approved_ids = set()
with psycopg.connect(os.environ["DATABASE_URL"]) as db:
    for f in review_dir.glob("*.json"):
        if f.name.startswith("."):
            continue  # skip .scanned_thumbnails.json, .failed_videos.json, etc.
        v = json.loads(f.read_text())
        if not v.get("approved"):
            continue
        vid = v["id"]
        approved_ids.add(vid)
        db.execute("DELETE FROM videos WHERE id=%s", (vid,))
        db.execute("INSERT INTO videos VALUES (%s,%s,%s)", (vid, v["title"], v["published_at"]))
        for l in v["lists"]:
            lid = db.execute("INSERT INTO lists (video_id,topic,speaker) VALUES (%s,%s,%s) RETURNING id",
                             (vid, l["topic"], l["speaker"])).fetchone()[0]
            for i in l["items"]:
                key = " ".join(i["name"].lower().split())
                db.execute("INSERT INTO items VALUES (%s,%s,%s,%s,%s)",
                           (lid, i["rank"], i["name"], aliases.get(key, key), i["timestamp_s"]))
        print("loaded", v["title"])

    # Remove videos whose IDs are no longer approved in review/ (cascades to lists/items).
    if approved_ids:
        placeholders = ",".join(["%s"] * len(approved_ids))
        db.execute(f"DELETE FROM videos WHERE id NOT IN ({placeholders})", tuple(approved_ids))
    else:
        db.execute("DELETE FROM videos")
