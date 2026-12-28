import { createClient } from "@libsql/client/web";

export default async () => {
  if (!process.env.TURSO_DATABASE_URL || !process.env.TURSO_AUTH_TOKEN) {
    return Response.json(
      { error: "Turso database is not configured." },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }

  const db = createClient({
    url: process.env.TURSO_DATABASE_URL,
    authToken: process.env.TURSO_AUTH_TOKEN,
  });
  try {
    const result = await db.execute(`
      SELECT i.canonical_name AS name, i.rank, i.timestamp_s AS t,
             l.topic, l.speaker, v.id AS video, v.title, v.published_at
      FROM items i JOIN lists l ON l.id = i.list_id JOIN videos v ON v.id = l.video_id
      ORDER BY v.published_at DESC, l.id, i.rank`);
    return Response.json(result.rows, { headers: { "Cache-Control": "public, max-age=300" } });
  } finally {
    db.close();
  }
};

export const config = { path: "/api/stats" };
