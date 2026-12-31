# OKOC top 5 (no server)

1. Push this folder to a GitHub repo (branch `main`). The OKOC dashboard is served from Celim at `https://celim.id/top5okoc`; its data is stored in Turso.
2. In GitHub, Settings > Secrets and variables > Actions:
   - Secrets: YOUTUBE_API_KEY, GEMINI_API_KEY, TURSO_DATABASE_URL, TURSO_AUTH_TOKEN. If YouTube blocks caption downloads, add `YOUTUBE_COOKIES_B64` as a base64-encoded Netscape-format cookies file exported from a signed-in YouTube browser.
   - Variables:
     - GEMINI_MODEL (default `gemini-3.5-flash-lite`)
     - TITLE_FILTER (regex on video titles, default `okoc`)
     - SCAN_THUMBNAILS (set `true` to also Gemini-scan the thumbnail when the title doesn't match; adds one Gemini call per candidate video)
     - MAX_THUMB_SCANS (max new thumbnail Gemini scans per run, default `60`)
3. Actions > okoc > Run workflow with "list_only" ticked to inspect the catalog. The log reports matched, extracted, pending, and failed videos.
4. The default title regex is `.*`, which scans every upload from both configured channels. Leave "list_only" unticked to extract. The scheduled workflow processes 20 unfinished uploads every six hours, oldest first, then retries failures after untouched uploads. You can also dispatch batches of 30 manually. Thumbnail scanning is unnecessary with `.*`.
5. Newly extracted files are approved automatically and loaded into Turso after extraction. To keep a file out of the dashboard, change its `approved` field to `false` before the loader runs.

## Dataset rules

The dashboard only includes explicit Top 3, Top 5, and Honorable Mention compilations. Each compilation must have a confidently identified speaker and a topic. Top 3 and Top 5 lists must have exactly 3 or 5 distinct picks ranked in order; honorable mentions are stored separately with unranked items. Known host-name variants are normalized to Oza Rangkuti, Kemal Palevi, and Oslo Ibrahim; guest names remain attributed as stated.

Legacy review files without the current curation version, a compilation type, a speaker, or complete list contents are treated as unfinished and re-extracted by the normal oldest-first backfill. The Turso loader also filters out invalid or untyped records and refuses to replace the database when it finds no valid compilations.

Speaker attribution uses a participant roster for each video. Add reviewed participant IDs and names to `speaker-rosters.json` when an episode needs correction. Other episodes require an introduction or direct address with a timestamp. Each list references a participant ID, and lists with an unresolved speaker are withheld. The Sukraj episode has a reviewed roster for Sukraj, Oza Rangkuti, Oslo Ibrahim, and Kemal Palevi.

The catalog retains scanned uploads even when they contain no qualifying lists. Each record includes the episode classification and all identified participants. The dashboard shows podcast and unclassified videos by default, with an option to include other uploads. Existing reviews are reprocessed under the current curation version.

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
