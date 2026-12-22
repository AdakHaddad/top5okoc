# OKOC top 5 (no server)

1. Push this folder to a GitHub repo (branch `main`) and link the repo to a Netlify site. Deploying creates the tables.
2. In GitHub, Settings > Secrets and variables > Actions:
   - Secrets: YOUTUBE_API_KEY, GEMINI_API_KEY, DATABASE_URL (production Netlify Database connection string)
   - Variables:
     - TITLE_FILTER (regex on video titles, default `okoc`)
     - SCAN_THUMBNAILS (set `true` to also Gemini-scan the thumbnail when the title doesn't match; adds one Gemini call per candidate video)
     - MAX_THUMB_SCANS (max new thumbnail Gemini scans per run, default `60`)
3. Actions > okoc > Run workflow with "list_only" ticked. Check the log lists the right episodes.
4. Run again unticked. It adds up to 5 episodes to `review/`.
5. Edit a file there, set `"approved": true`, commit. It loads into the database.

After that it runs every Monday.
