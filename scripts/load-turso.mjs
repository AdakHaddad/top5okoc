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

const startDate = "2025-01-01";
const isInDateRange = (video) => typeof video.published_at === "string" && video.published_at.slice(0, 10) >= startDate;
let catalog = null;
try {
  catalog = JSON.parse(await readFile(path.join(reviewDir, "_catalog.json"), "utf8"));
} catch (error) {
  if (error?.code !== "ENOENT") throw error;
}
// Once the curated inventory exists, only import its discovered videos.
const allowedIds = catalog?.discovery_version === 2
  ? new Set((catalog.videos || []).filter(isInDateRange).map((video) => video.id)) : null;

const files = (await readdir(reviewDir))
  .filter((file) => file.endsWith(".json") && !file.startsWith(".") && file !== "_catalog.json")
  .sort();

const videos = [];
for (const file of files) {
  const video = JSON.parse(await readFile(path.join(reviewDir, file), "utf8"));
  if (video.approved !== true || !isInDateRange(video) || (allowedIds && !allowedIds.has(video.id))) continue;
  if (!video.id || !video.title || !Array.isArray(video.lists)) {
    throw new Error(`Invalid approved review file: ${file}`);
  }
  const speakers = videoSpeakers(video);
  const lists = video.lists.map((list) => curateList(list, video, speakers)).filter(Boolean);
  const participants = [...new Set([...speakers.values(), ...lists.map((list) => list.speaker)])];
  const guests = participants.filter((name) => !knownHosts.has(name));
  const discovered = catalog?.discovery_version === 2
    ? catalog.videos.find((entry) => entry.id === video.id) : null;
  const sources = discovered?.sources || video.sources || [];
  // Playlist membership is the channel owner's curated OKOC episode signal.
  const episodeType = sources.includes("playlist") ? "podcast"
    : ["podcast", "other", "uncertain"].includes(video.episode_type)
      ? video.episode_type : rosterConfig.videos[video.id] ? "podcast" : "uncertain";
  const extractionStatus = video.verification?.status === "partial" ? "partial" : "complete";
  videos.push({ ...video, lists, guests, participants, episodeType, sources, extractionStatus });
}

// Include discovered uploads even when AI extraction has not succeeded yet.
// They remain hidden from the public podcast view until classified.
if (catalog) {
  const loaded = new Set(videos.map((video) => video.id));
  for (const video of Array.isArray(catalog.videos) ? catalog.videos : []) {
    if (!/^[A-Za-z0-9_-]{11}$/.test(video.id) || !video.title || !isInDateRange(video) || loaded.has(video.id)) continue;
    const sources = Array.isArray(video.sources) ? video.sources : [];
    videos.push({ ...video, lists: [], participants: [], guests: [],
      episodeType: sources.includes("playlist") ? "podcast" : "pending", sources, extractionStatus: "pending" });
    loaded.add(video.id);
  }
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
      episode_type TEXT NOT NULL DEFAULT 'uncertain',
      sources_json TEXT NOT NULL DEFAULT '[]',
      extraction_status TEXT NOT NULL DEFAULT 'complete'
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
    sql: "INSERT INTO videos (id, title, published_at, guests_json, speakers_json, episode_type, sources_json, extraction_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
    args: [video.id, video.title, video.published_at ?? null, JSON.stringify(video.guests),
      JSON.stringify(video.participants), video.episodeType, JSON.stringify(video.sources || []), video.extractionStatus],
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

// Reapply human approvals inside the same write batch as the rebuild. Drafts
// remain separate and never replace published data.
statements.push(
  { sql: `DELETE FROM items WHERE list_id IN (
      SELECT l.id FROM lists l JOIN okoc_manual_reviews r ON r.video_id = l.video_id
      WHERE r.published_json IS NOT NULL)` },
  { sql: `DELETE FROM lists WHERE video_id IN (
      SELECT video_id FROM okoc_manual_reviews WHERE published_json IS NOT NULL)` },
  { sql: `UPDATE videos SET
      episode_type = (SELECT json_extract(r.published_json, '$.episode_type') FROM okoc_manual_reviews r WHERE r.video_id = videos.id),
      speakers_json = (SELECT json_group_array(json_extract(s.value, '$.name'))
        FROM okoc_manual_reviews r, json_each(r.published_json, '$.speakers') s WHERE r.video_id = videos.id),
      guests_json = (SELECT json_group_array(json_extract(s.value, '$.name'))
        FROM okoc_manual_reviews r, json_each(r.published_json, '$.speakers') s
        WHERE r.video_id = videos.id AND json_extract(s.value, '$.role') = 'guest')
      WHERE id IN (SELECT video_id FROM okoc_manual_reviews WHERE published_json IS NOT NULL)` },
  { sql: `UPDATE videos SET extraction_status = 'complete'
      WHERE id IN (SELECT video_id FROM okoc_manual_reviews WHERE published_json IS NOT NULL)` },
  { sql: `INSERT INTO lists (id, video_id, topic, speaker, compilation_type)
      SELECT r.video_id || ':manual:' || l.key, r.video_id,
        json_extract(l.value, '$.topic'),
        (SELECT json_extract(s.value, '$.name') FROM json_each(r.published_json, '$.speakers') s
          WHERE json_extract(s.value, '$.id') = json_extract(l.value, '$.speaker_id') LIMIT 1),
        json_extract(l.value, '$.compilation_type')
      FROM okoc_manual_reviews r JOIN videos v ON v.id = r.video_id,
        json_each(r.published_json, '$.lists') l WHERE r.published_json IS NOT NULL` },
  { sql: `INSERT INTO items (list_id, rank, raw_name, canonical_name, timestamp_s)
      SELECT r.video_id || ':manual:' || l.key, json_extract(i.value, '$.rank'),
        json_extract(i.value, '$.name'), lower(trim(json_extract(i.value, '$.name'))),
        json_extract(i.value, '$.timestamp_s')
      FROM okoc_manual_reviews r JOIN videos v ON v.id = r.video_id,
        json_each(r.published_json, '$.lists') l, json_each(l.value, '$.items') i
      WHERE r.published_json IS NOT NULL` },
);

const db = createClient({ url, authToken });
try {
  await db.execute(`CREATE TABLE IF NOT EXISTS okoc_manual_reviews (
    video_id TEXT PRIMARY KEY, draft_json TEXT NOT NULL, published_json TEXT,
    status TEXT NOT NULL, revision TEXT NOT NULL, updated_at TEXT NOT NULL
  )`);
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
  if (videoColumns.rows.length && !videoColumns.rows.some((column) => column.name === "sources_json")) {
    await db.execute("ALTER TABLE videos ADD COLUMN sources_json TEXT NOT NULL DEFAULT '[]'");
  }
  if (videoColumns.rows.length && !videoColumns.rows.some((column) => column.name === "extraction_status")) {
    await db.execute("ALTER TABLE videos ADD COLUMN extraction_status TEXT NOT NULL DEFAULT 'complete'");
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
