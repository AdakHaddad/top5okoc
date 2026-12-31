# OKOC top 5 (no server)

1. The dashboard is served from Celim at https://celim.id/top5okoc. Data is stored in Turso.
2. In GitHub Actions secrets, configure `YOUTUBE_API_KEY`, `GEMINI_API_KEY`,
   `TURSO_DATABASE_URL`, and `TURSO_AUTH_TOKEN`. Optional `YOUTUBE_COOKIES_B64`
   supports caption fallback when YouTube requires sign-in.
3. Historical discovery uses the [OKOC playlist](https://youtube.com/playlist?list=PLk3sZ1oPY0YYoX1LWFWCH5Zk_CEX-0JCm)
   and keeps videos published from **2025-01-01** onward. Only playlist entries and recent OKOC-tagged channel uploads appear in the review queue and dashboard. Override the playlist ID
   with the `OKOC_PLAYLIST_ID` repository variable if needed.
4. Every six hours, Actions refreshes the playlist and checks recent uploads on
   @KemalPaleviTV and @PodcastKeselAje. Channel discovery checks titles and
   thumbnails for OKOC, with up to 60 new thumbnail checks per run. Discovered
   videos stay in the inventory after the 60-day channel window.
5. Untick `list_only` to extract. The default run processes 20 videos, reserving
   a portion for recent releases while draining older episodes. Use
   `title_filter=.*` for the full inventory. A manual run can change the batch
   size or disable thumbnail checks. `list_only` prints the discovered queue.
6. Actions loads the resulting records into Turso. The public dashboard shows
   podcast-classified videos only. The optional review page handles exceptions.

## Dataset rules

The dashboard only includes explicit Top 3, Top 5, and Honorable Mention compilations. Each compilation must have a confidently identified speaker and a topic. Top 3 and Top 5 lists must have exactly 3 or 5 distinct picks ranked in order; honorable mentions are stored separately with unranked items. Known host-name variants are normalized to Oza Rangkuti, Kemal Palevi, and Oslo Ibrahim; guest names remain attributed as stated.

Legacy review files without the current curation version, a compilation type, a speaker, or complete list contents are treated as unfinished and re-extracted by the normal oldest-first backfill. The Turso loader also filters out invalid or untyped records and refuses to replace the database when it finds no valid compilations.

Speaker attribution uses a participant roster for each video. Add reviewed participant IDs and names to `speaker-rosters.json` when an episode needs correction. Other episodes require an introduction or direct address with a timestamp. Each list references a participant ID, and lists with an unresolved speaker are withheld. The Sukraj episode has a reviewed roster for Sukraj, Oza Rangkuti, Oslo Ibrahim, and Kemal Palevi.

The catalog retains discovered videos even when they contain no qualifying lists. Each extracted record includes the episode classification and identified participants. The public dashboard shows only podcast-classified videos. Existing reviews are reprocessed when the curation version or playlist source requires it.

To create the cookie secret, export YouTube cookies in Netscape format and base64-encode the file locally (for example, `base64 -w 0 cookies.txt` on Linux). Add the resulting string as the GitHub Actions secret `YOUTUBE_COOKIES_B64`; never commit the cookies file. Cookies expire, so export and update the secret again if YouTube later rejects it. Without this secret, the scraper still tries public timedtext captions and then unauthenticated `yt-dlp`.

## Turso data store

The Celim dashboard reads Turso directly through its Cloudflare Worker. The OKOC GitHub Actions workflow requires `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` to refresh the database after extraction. Set the same Turso URL and a server-side token in both the OKOC and Zawaj repositories. Netlify Database is no longer used as a fallback.


## Manual review di Celim

Buka [Review kompilasi](https://celim.id/top5okoc/review) dan gunakan secret admin Celim
(`ADMIN_APPROVE_SECRET`). Antrean mencakup unggahan yang ditemukan oleh workflow,
termasuk video yang ekstraksinya belum berhasil. Putar video, koreksi pembicara dan
daftar, lalu simpan draf atau pilih **Setujui dan terbitkan**.

Persetujuan tersimpan di Turso dan diterapkan kembali saat impor berikutnya.
Draf tidak mengubah dasbor publik. Jalankan workflow dengan `title_filter=.*`
untuk memperbarui inventaris unggahan lengkap.


## Autonomous verification

The extractor makes two source-based passes. The first uses `GEMINI_MODEL`
(default `gemini-3.5-flash-lite` in Actions), and the second uses
`GEMINI_VERIFY_MODEL` (default `gemini-3.6-flash`). Set either GitHub Actions
repository variable to change the model. Check your project's free-tier access
and quotas before a large backfill.

Only speakers and lists corroborated by both passes are retained. Lists must
agree on speaker, type, ordered items, a similar topic, and timestamps within
120 seconds. Disagreements are retried on later runs up to three successful
verification attempts. Remaining partial results retain only corroborated
entries. Manual approvals in Turso continue to override automated imports.

Version 5 reprocesses older records in batches. Two model passes can still
agree on a mistake or both miss a list. Review remains available for exceptions.
