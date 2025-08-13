# Auto News Site (Flask • RSS • Rewrite • AdSense-ready)

Free, auto-updating news site:
- Pulls headlines from public RSS
- Rewrites summaries to produce original briefs (no paid API)
- SQLite storage
- AdSense placeholders included
- `/cron/fetch?token=...` endpoint for Render Cron

## Quick Deploy (Render - Free)
1. Fork / upload this repo to GitHub.
2. On Render → New → Web Service → pick this repo.
3. Build: `pip install -r requirements.txt`  
   Start: `gunicorn app:app`  
   Plan: Free
4. Env Vars:
   - `ADMIN_TOKEN` = long random value
   - `REWRITE_LEVEL` = 2 (1..3)
   - `SITE_NAME`, `SITE_TAGLINE`, `BASE_URL` (set BASE_URL after first deploy)
5. First run: visit `/cron/fetch?token=YOUR_TOKEN` to ingest.
6. (Optional) Add a Cron Job to hit that URL hourly.

## AdSense
Paste your AdSense script into `templates/base.html` (see commented line). Keep source links, avoid copying full text.

## Customize
Edit `RSS_SOURCES` in `app.py` for your region/language.
