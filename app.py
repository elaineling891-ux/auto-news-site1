import os, sqlite3, re, hashlib, textwrap, random
from datetime import datetime
from urllib.parse import urlparse

from flask import (
    Flask, render_template, request, abort,
    Response
)
import feedparser
from bs4 import BeautifulSoup
from slugify import slugify

APP_TITLE = os.getenv("SITE_NAME", "Daily Pulse")
APP_TAGLINE = os.getenv("SITE_TAGLINE", "Fresh headlines, simplified")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "changeme")
BASE_URL = os.getenv("BASE_URL", "")  # e.g. https://yourdomain.com (for sitemap)
REWRITE_LEVEL = int(os.getenv("REWRITE_LEVEL", "2"))  # 1=light, 2=medium, 3=strong

DB_NAME = "news.db"

# ---------- Public RSS sources (edit as needed; keep it reasonable & compliant) ----------
RSS_SOURCES = [
    ("World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("Business", "https://feeds.reuters.com/reuters/businessNews"),
    ("Technology", "https://feeds.arstechnica.com/arstechnica/technology"),
    ("Entertainment", "https://www.theverge.com/rss/frontpage"),
    ("Asia", "https://www.malaymail.com/feed"),
]

app = Flask(__name__)

# ---------------------- DB Helpers ----------------------
def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE,
            title TEXT,
            category TEXT,
            summary TEXT,
            body TEXT,
            source_url TEXT,
            source_name TEXT,
            published_at TEXT,
            created_at TEXT,
            content_hash TEXT
        )
        """
    )
    c.execute("CREATE INDEX IF NOT EXISTS idx_articles_created ON articles(created_at DESC)")
    conn.commit()
    conn.close()

# ---------------------- Rewrite Engine ----------------------
# Lightweight, deterministic paraphraser (no external APIs)
# Techniques:
#  - HTML strip + normalization
#  - synonym maps & phrase swaps
#  - sentence splitting + mild shuffling
#  - template expansion: What happened / Why it matters / The context

_SYNONYMS = [
    (r"\baccording to\b", "as reported by"),
    (r"\breportedly\b", "is said to"),
    (r"\bin a statement\b", "in an announcement"),
    (r"\bhighlights?\b", "spotlights"),
    (r"\blaunch(es|ed)?\b", "rolls out"),
    (r"\bannounce(s|d)?\b", "reveals"),
    (r"\breveals?\b", "discloses"),
    (r"\bshows?\b", "indicates"),
    (r"\bwarns?\b", "cautions"),
    (r"\bsees?\b", "experiences"),
    (r"\bboost\b", "lift"),
]

_KEYWORD_TO_TAGLINE = {
    "economy": "Why it matters: it could influence prices, jobs, and investment.",
    "inflation": "Why it matters: it affects the cost of living and policy moves.",
    "ai": "Why it matters: it may reshape productivity and regulation.",
    "chip": "Why it matters: chips underpin phones, cars, and data centers.",
    "startup": "Why it matters: funding trends hint at risk appetite.",
    "election": "Why it matters: policy direction and markets could shift.",
}

_DEF_INTROS = [
    "Here is the quick version:",
    "The short read:",
    "What you need to know:",
]

def clean_html(text: str) -> str:
    if not text:
        return ""
    soup = BeautifulSoup(text, "html.parser")
    return soup.get_text(" ", strip=True)

def normalize_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()

def split_sentences(s: str):
    parts = re.split(r"(?<=[.!?])\s+", s)
    return [p.strip() for p in parts if p.strip()]

def synonym_swap(s: str) -> str:
    out = s
    for pat, rep in _SYNONYMS:
        out = re.sub(pat, rep, out, flags=re.IGNORECASE)
    return out

def light_paraphrase(text: str) -> str:
    s = synonym_swap(text)
    sents = split_sentences(s)
    if len(sents) > 3:
        middle = sents[1:-1]
        random.shuffle(middle)
        sents = [sents[0], *middle, sents[-1]]
    return " ".join(sents)

def expand_with_templates(title: str, summary: str) -> str:
    base = light_paraphrase(summary)
    title_l = title.lower()
    why = None
    for k, v in _KEYWORD_TO_TAGLINE.items():
        if k in title_l or k in base.lower():
            why = v
            break
    intro = random.choice(_DEF_INTROS)
    blocks = [
        f"{intro} {base}",
        f"What happened: {base}",
    ]
    if why:
        blocks.append(why)
    blocks.append("The context: This brief was generated from public headlines and rewritten for clarity.")
    return "\n\n".join(blocks)

def rewrite_text(title: str, summary: str, level: int = 2) -> str:
    """Return rewritten body based on level.
    level 1: slight paraphrase
    level 2: paraphrase + template expansion
    level 3: stronger shuffling + bullet points
    """
    summary = normalize_spaces(clean_html(summary))
    if not summary:
        summary = title

    if level <= 1:
        return light_paraphrase(summary)

    body = expand_with_templates(title, summary)

    if level >= 3:
        sents = split_sentences(summary)
        bullets = "\n".join([f"- {synonym_swap(x)}" for x in sents[:5]])
        body = f"{body}\n\nKey points:\n{bullets}"
    return body

# ---------------------- Fetch & Ingest ----------------------
def canonical_hash(title: str, link: str) -> str:
    base = f"{normalize_spaces(title)}|{urlparse(link).netloc}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()

def fetch_once():
    conn = get_db(); c = conn.cursor()
    inserted = 0
    for category, feed_url in RSS_SOURCES:
        feed = feedparser.parse(feed_url)
        for e in feed.entries[:20]:
            title = normalize_spaces(getattr(e, "title", "").strip())
            link = getattr(e, "link", "")
            if not title or not link:
                continue
            summary = normalize_spaces(clean_html(getattr(e, "summary", getattr(e, "description", ""))))
            source_name = urlparse(link).netloc
            pub = None
            if getattr(e, "published", None):
                try:
                    pub = datetime(*e.published_parsed[:6]).isoformat()
                except Exception:
                    pub = None
            created = datetime.utcnow().isoformat()

            ch = canonical_hash(title, link)
            c.execute("SELECT id FROM articles WHERE content_hash=?", (ch,))
            if c.fetchone():
                continue  # skip duplicates

            body = rewrite_text(title, summary, REWRITE_LEVEL)
            slug = slugify(title)[:70]

            c.execute(
                """
                INSERT INTO articles (slug, title, category, summary, body, source_url, source_name,
                                      published_at, created_at, content_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (slug, title, category, summary, body, link, source_name, pub, created, ch)
            )
            inserted += 1
    conn.commit(); conn.close()
    return inserted

# ---------------------- Routes ----------------------
@app.route("/")
def home():
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT slug, title, category, created_at FROM articles ORDER BY created_at DESC LIMIT 30")
    items = c.fetchall(); conn.close()
    return render_template("index.html", items=items, title=APP_TITLE, tagline=APP_TAGLINE)

@app.route("/article/<slug>")
def article(slug):
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT * FROM articles WHERE slug=?", (slug,))
    row = c.fetchone(); conn.close()
    if not row:
        abort(404)
    return render_template("article.html", a=row, title=row["title"], tagline=APP_TAGLINE)

@app.route("/category/<name>")
def category(name):
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT slug, title, category, created_at FROM articles WHERE category=? ORDER BY created_at DESC LIMIT 50", (name,))
    items = c.fetchall(); conn.close()
    return render_template("category.html", items=items, name=name, title=f"{name} • {APP_TITLE}", tagline=APP_TAGLINE)

@app.route("/about")
def about():
    return render_template("about.html", title="About", tagline=APP_TAGLINE)

@app.route("/contact")
def contact():
    return render_template("contact.html", title="Contact", tagline=APP_TAGLINE)

@app.route("/privacy")
def privacy():
    return render_template("privacy.html", title="Privacy Policy", tagline=APP_TAGLINE)

@app.route("/robots.txt")
def robots():
    content = textwrap.dedent(
        f"""
        User-agent: *
        Allow: /
        Sitemap: {BASE_URL or ''}/sitemap.xml
        """
    ).strip()
    return Response(content, mimetype="text/plain")

@app.route("/sitemap.xml")
def sitemap():
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT slug, created_at FROM articles ORDER BY created_at DESC LIMIT 1000")
    rows = c.fetchall(); conn.close()
    base = BASE_URL.rstrip("/") if BASE_URL else ""
    urls = [
        f"<url><loc>{base}/</loc></url>",
        f"<url><loc>{base}/about</loc></url>",
        f"<url><loc>{base}/privacy</loc></url>",
        f"<url><loc>{base}/contact</loc></url>",
    ] + [f"<url><loc>{base}/article/{r['slug']}</loc></url>" for r in rows]
    xml = "<?xml version='1.0' encoding='UTF-8'?>\n<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>" + "".join(urls) + "</urlset>"
    return Response(xml, mimetype="application/xml")

@app.route("/cron/fetch")
def cron_fetch():
    token = request.args.get("token")
    if token != ADMIN_TOKEN:
        abort(403)
    inserted = fetch_once()
    return {"inserted": inserted, "level": REWRITE_LEVEL}

@app.before_first_request
def _ensure_db():
    init_db()
