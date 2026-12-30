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
const rosterConfig = JSON.parse(await readFile("speaker-rosters.json", "utf8"));
const speakerAliases = new Map(Object.entries(rosterConfig.aliases));
const knownHosts = new Set(speakerAliases.values());
const compilationCounts = new Map([
  ["top_3", 3],
  ["top_5", 5],
  ["honorable_mention", null],
]);
const unknownSpeakerLabels = new Set([
  "unknown", "unknown speaker", "speaker unknown", "not identified",
  "unidentified", "anonymous", "n/a", "na", "none", "null",
  "tidak diketahui", "tidak dikenal", "riza rangkuti",
]);

function canonicalSpeaker(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  const name = value.trim().split(/\s+/).join(" ");
  const key = normalize(name);
  return unknownSpeakerLabels.has(key) ? null : speakerAliases.get(key) || name;
}

function videoSpeakers(video) {
  const reviewed = rosterConfig.videos[video.id];
  if (reviewed) return new Map(Object.entries(reviewed));
  const speakers = new Map();
  const names = new Set();
  for (const person of Array.isArray(video.speakers) ? video.speakers : []) {
    const name = canonicalSpeaker(person?.name);
    if (!name || typeof person.id !== "string" || !/^[a-z0-9_]+$/.test(person.id)
      || !["introduced", "addressed"].includes(person.basis)
      || !Number.isInteger(person.timestamp_s) || person.timestamp_s < 0
      || speakers.has(person.id) || names.has(normalize(name))) continue;
    speakers.set(person.id, name);
    names.add(normalize(name));
  }
  return speakers;
}

function curateList(list, video, speakers) {
  if (!list || typeof list !== "object" || !compilationCounts.has(list.compilation_type)) return null;
  if (typeof list.topic !== "string" || !list.topic.trim() || !Array.isArray(list.items)) return null;
  let speaker;
  if (video.curation_version >= 3) {
    speaker = speakers.get(list.speaker_id);
  } else {
    speaker = canonicalSpeaker(list.speaker);
    const allowed = rosterConfig.videos[video.id]
      ? new Set(Object.values(rosterConfig.videos[video.id])) : knownHosts;
    if (!allowed.has(speaker)) return null;
  }
  if (!speaker) return null;
  const expected = compilationCounts.get(list.compilation_type);
  if (expected !== null && list.items.length !== expected) return null;
  if (expected === null && (list.items.length < 1 || list.items.length > 5)) return null;

  const names = new Set();
  const items = [];
  for (const [index, item] of list.items.entries()) {
    if (!item || typeof item !== "object" || typeof item.name !== "string" || !item.name.trim()) return null;
    if (!Number.isInteger(item.timestamp_s) || item.timestamp_s < 0) return null;
    const rank = expected === null ? null : index + 1;
    if (item.rank !== rank) return null;
    const name = item.name.trim().split(/\s+/).join(" ");
    const key = normalize(name);
    if (names.has(key)) return null;
    names.add(key);
    items.push({ rank, name, timestamp_s: item.timestamp_s });
  }

  return {
    compilation_type: list.compilation_type,
    topic: list.topic.trim().split(/\s+/).join(" "),
    speaker,
    items,
  };
}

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
  const speakers = videoSpeakers(video);
  const lists = video.lists.map((list) => curateList(list, video, speakers)).filter(Boolean);
  const participants = [...new Set([...speakers.values(), ...lists.map((list) => list.speaker)])];
  const guests = participants.filter((name) => !knownHosts.has(name));
  const episodeType = ["podcast", "other", "uncertain"].includes(video.episode_type)
    ? video.episode_type : rosterConfig.videos[video.id] ? "podcast" : "uncertain";
  videos.push({ ...video, lists, guests, participants, episodeType });
}

if (!videos.some((video) => video.lists.length)) {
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
      published_at TEXT,
      guests_json TEXT NOT NULL DEFAULT '[]',
      speakers_json TEXT NOT NULL DEFAULT '[]',
      episode_type TEXT NOT NULL DEFAULT 'uncertain'
    )`,
  },
  {
    sql: `CREATE TABLE IF NOT EXISTS lists (
      id TEXT PRIMARY KEY,
      video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
      topic TEXT NOT NULL,
      speaker TEXT,
      compilation_type TEXT NOT NULL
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
    sql: "INSERT INTO videos (id, title, published_at, guests_json, speakers_json, episode_type) VALUES (?, ?, ?, ?, ?, ?)",
    args: [video.id, video.title, video.published_at ?? null, JSON.stringify(video.guests),
      JSON.stringify(video.participants), video.episodeType],
  });
  video.lists.forEach((list, listIndex) => {
    const listId = `${video.id}:${listIndex}`;
    statements.push({
      sql: "INSERT INTO lists (id, video_id, topic, speaker, compilation_type) VALUES (?, ?, ?, ?, ?)",
      args: [listId, video.id, list.topic, list.speaker, list.compilation_type],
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
  const videoColumns = await db.execute("PRAGMA table_info(videos)");
  if (videoColumns.rows.length && !videoColumns.rows.some((column) => column.name === "guests_json")) {
    await db.execute("ALTER TABLE videos ADD COLUMN guests_json TEXT NOT NULL DEFAULT '[]'");
  }
  if (videoColumns.rows.length && !videoColumns.rows.some((column) => column.name === "speakers_json")) {
    await db.execute("ALTER TABLE videos ADD COLUMN speakers_json TEXT NOT NULL DEFAULT '[]'");
  }
  if (videoColumns.rows.length && !videoColumns.rows.some((column) => column.name === "episode_type")) {
    await db.execute("ALTER TABLE videos ADD COLUMN episode_type TEXT NOT NULL DEFAULT 'uncertain'");
  }
  const columns = await db.execute("PRAGMA table_info(lists)");
  if (columns.rows.length && !columns.rows.some((column) => column.name === "compilation_type")) {
    await db.execute("ALTER TABLE lists ADD COLUMN compilation_type TEXT");
  }
  await db.batch(statements, "write");
  console.log(`loaded ${videos.length} videos, ${listCount} lists, ${itemCount} items into Turso`);
} finally {
  db.close();
}
