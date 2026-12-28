import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import { createClient } from "@libsql/client";

const url = process.env.TURSO_DATABASE_URL;
const authToken = process.env.TURSO_AUTH_TOKEN;
if (!url || !authToken) {
  throw new Error("TURSO_DATABASE_URL and TURSO_AUTH_TOKEN are required.");
}

const reviewDir = path.resolve("review");
const aliasData = JSON.parse(await readFile("aliases.json", "utf8"));
const aliases = new Map(
  Object.entries(aliasData).map(([key, value]) => [normalize(key), value]),
);
const files = (await readdir(reviewDir))
  .filter((file) => file.endsWith(".json") && !file.startsWith("."))
  .sort();

const videos = [];
for (const file of files) {
  const video = JSON.parse(await readFile(path.join(reviewDir, file), "utf8"));
  if (video.approved !== true) continue;
  if (!video.id || !video.title || !Array.isArray(video.lists)) {
    throw new Error(`Invalid approved review file: ${file}`);
  }
  videos.push(video);
}

if (videos.length === 0) {
  throw new Error("No approved review files found; refusing to clear the database.");
}

function normalize(value) {
  return value.toLocaleLowerCase().trim().split(/\s+/).join(" ");
}

const statements = [
  {
    sql: `CREATE TABLE IF NOT EXISTS videos (
      id TEXT PRIMARY KEY,
      title TEXT NOT NULL,
      published_at TEXT
    )`,
  },
  {
    sql: `CREATE TABLE IF NOT EXISTS lists (
      id TEXT PRIMARY KEY,
      video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
      topic TEXT NOT NULL,
      speaker TEXT
    )`,
  },
  {
    sql: `CREATE TABLE IF NOT EXISTS items (
      list_id TEXT NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
      rank INTEGER,
      raw_name TEXT NOT NULL,
      canonical_name TEXT NOT NULL,
      timestamp_s INTEGER
    )`,
  },
  { sql: "CREATE INDEX IF NOT EXISTS items_canonical_name_idx ON items(canonical_name)" },
  { sql: "CREATE INDEX IF NOT EXISTS lists_video_id_idx ON lists(video_id)" },
  { sql: "DELETE FROM items" },
  { sql: "DELETE FROM lists" },
  { sql: "DELETE FROM videos" },
];

let listCount = 0;
let itemCount = 0;
for (const video of videos) {
  statements.push({
    sql: "INSERT INTO videos (id, title, published_at) VALUES (?, ?, ?)",
    args: [video.id, video.title, video.published_at ?? null],
  });
  video.lists.forEach((list, listIndex) => {
    const listId = `${video.id}:${listIndex}`;
    statements.push({
      sql: "INSERT INTO lists (id, video_id, topic, speaker) VALUES (?, ?, ?, ?)",
      args: [listId, video.id, list.topic || "", list.speaker ?? null],
    });
    listCount += 1;
    for (const item of list.items || []) {
      const name = String(item.name || "").trim();
      if (!name) continue;
      statements.push({
        sql: `INSERT INTO items (list_id, rank, raw_name, canonical_name, timestamp_s)
              VALUES (?, ?, ?, ?, ?)`,
        args: [
          listId,
          item.rank ?? null,
          name,
          aliases.get(normalize(name)) || normalize(name),
          item.timestamp_s ?? null,
        ],
      });
      itemCount += 1;
    }
  });
}

const db = createClient({ url, authToken });
try {
  await db.batch(statements, "write");
  console.log(`loaded ${videos.length} videos, ${listCount} lists, ${itemCount} items into Turso`);
} finally {
  db.close();
}
