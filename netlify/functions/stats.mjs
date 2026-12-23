import { getDatabase } from "@netlify/database";

export default async () => {
  const db = getDatabase();
  const rows = await db.sql`
    SELECT i.canonical_name AS name, i.rank, i.timestamp_s AS t,
           l.topic, l.speaker, v.id AS video, v.title, v.published_at
    FROM items i JOIN lists l ON l.id = i.list_id JOIN videos v ON v.id = l.video_id
    ORDER BY v.published_at DESC, l.id, i.rank`;
  return Response.json(rows, { headers: { "Cache-Control": "public, max-age=300" } });
};

export const config = { path: "/api/stats" };
