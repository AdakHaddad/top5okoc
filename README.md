# OKOC top 5 (no server)

1. Push this folder to a GitHub repo (branch `main`) and link the repo to a Netlify site. Deploying creates the tables.
2. In GitHub, Settings > Secrets and variables > Actions:
   - Secrets: YOUTUBE_API_KEY, GEMINI_API_KEY, DATABASE_URL (temporary Netlify Database fallback), TURSO_DATABASE_URL, TURSO_AUTH_TOKEN. If YouTube blocks caption downloads, add `YOUTUBE_COOKIES_B64` as a base64-encoded Netscape-format cookies file exported from a signed-in YouTube browser.
   - Variables:
     - GEMINI_MODEL (default `gemini-3.5-flash-lite`)
     - TITLE_FILTER (regex on video titles, default `okoc`)
     - SCAN_THUMBNAILS (set `true` to also Gemini-scan the thumbnail when the title doesn't match; adds one Gemini call per candidate video)
     - MAX_THUMB_SCANS (max new thumbnail Gemini scans per run, default `60`)
     - MAX_NEW_VIDEOS (max new episodes extracted per run, default `10`; increase to `20` or `30` to backfill faster)
3. Actions > okoc > Run workflow with "list_only" ticked. Check the log lists the right episodes.
4. Run again unticked. It adds up to 10 oldest unfinished episodes to `review/` (oldest uploads are processed first).
5. Newly extracted files are approved automatically and loaded into the database by the workflow. To keep a file out of the site, change its `approved` field to `false` before the loader runs.

After that it runs every Monday.

To create the cookie secret, export YouTube cookies in Netscape format and base64-encode the file locally (for example, `base64 -w 0 cookies.txt` on Linux). Add the resulting string as the GitHub Actions secret `YOUTUBE_COOKIES_B64`; never commit the cookies file. Cookies expire, so export and update the secret again if YouTube later rejects it. Without this secret, the scraper still tries public timedtext captions and then unauthenticated `yt-dlp`.

## Move data storage to Turso

The dashboard and loader use Turso when both Turso variables are configured. Until then, the existing Netlify Database remains the fallback, so the site keeps serving its current data during setup.

1. Create a Turso **libSQL** database named `okoc` in your Turso account. Get its URL with `turso db show --url okoc` and create an auth token with `turso db tokens create okoc`.
2. In GitHub repository Settings → Secrets and variables → Actions, add `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN`.
3. In the Netlify site’s environment variables, add those same two values and deploy the site.
4. Run Actions → `okoc` → Run workflow. The loader creates the schema and copies every approved `review/*.json` into Turso in one transaction. The stats function then reads from Turso.
5. Check `/api/stats` and the dashboard. Keep `DATABASE_URL` configured until the Turso-backed endpoint is confirmed; it remains the rollback path.

The auth token stays server-side in Netlify and GitHub Actions; it is never sent to the browser. Zawaj’s separate database and Cloudflare deployment are not part of this migration.
