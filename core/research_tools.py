"""AutoLearn Pro core — web research helpers (R5 decoupling).

Moved verbatim (minus domain vocabulary) out of bin/autolearn.py so the
domain adapters can use live search / fetch / claim extraction WITHOUT
importing the executor module. The old adapter -> autolearn import is gone:
adapters now import only `core.*`.

Claim extraction keeps a GENERIC keyword set only. Domain-flavoured
keywords (field-specific terms) live in the domain adapter's
`claim_keywords()` hook and are passed in by callers that know the domain.
"""
import re
import time

# Generic claim-sentence signals only: rules, ranges, definitions,
# comparisons. No domain vocabulary here — the core must not know which
# field is being learned.
_GENERIC_CLAIM_KEYS = ("must", "should", "range", "is ", "are ", "never",
                       "always", "avoid", "use ", "rule", "than", "between",
                       "octave", "voice", "lines", "independent", "together",
                       "different", "usually", "because", "example", "means",
                       "idea", "blend", "unified", "similar")


# ---------------------------------------------------------------- boilerplate
# R6-C1 (item 1): page chrome must never become a knowledge claim. The R5
# Rimsky run committed two chrome units that had to be revoked:
#   k-research-ww-eng-horn        "Horn In F Transposition Calculator -
#                                  CMUSE Skip to content Menu HOME ..."
#   k-research-ww-double-tonguing "Log in Personal tools Donate Create
#                                  account Log in Contents move to sidebar
#                                  hide ... Toggle the table of contents ..."
# fetch_url_text strips tags but keeps the visible chrome text, and the
# extractor then kept the first chrome sentence because it happened to
# contain a claim keyword ("is ", "use ", ...). The filter below drops a
# sentence BEFORE the keyword test when it is recognisably chrome:
#   (a) it contains a known navigation / account / legal / maintenance
#       phrase, (b) it is a run of repeated "Label N" control values
#       ("Octave 0 Octave 1 Octave 2 ..."), or (c) it is (almost) all
#       capitalised label words with no sentence structure (nav lists,
#       calculator output tables, navbox lists). Rule (c) needs >= 8
#       alphabetic tokens and >= 60% capitalised, so ordinary claims
#       ("Standard horn in F sounds a perfect fifth lower ...", one
#       capitalised token in fifteen) are untouched.
_BOILERPLATE_PHRASES = (
    # site navigation / account chrome
    "skip to content", "jump to content", "skip to main", "main menu",
    "move to sidebar", "table of contents", "toggle the table",
    "personal tools", "create account", "log in", "sign in", "sign up",
    "log out", "contact us", "edit links", "view history",
    "read edit view", "edit view", "article talk",
    "download as pdf", "printable version", "get shortened url",
    "page information", "cite this page", "what links here",
    "related changes", "upload file", "special pages", "recent changes",
    "community portal", "random article", "current events",
    "learn to edit", "about wikipedia", "in other projects",
    "switch to legacy", "print/export", "search appearance",
    "appearance move", "contents move", "save tools",
    "tools move to sidebar",
    # legal / footer chrome
    "terms of use", "privacy policy", "cookie policy",
    "all rights reserved", "creative commons", "registered trademark",
    "wikimedia foundation",
    # maintenance banners
    "last edited", "needs more citations", "unsourced material",
    "please help improve", "adding citations to reliable sources",
    "remove this message", "find sources:",
    # tool / calculator output chrome
    "print results",
    # footer affiliate / site self-description chrome
    "associates program", "affiliate advertising", "entertainment website",
)
# Repeated "Label N" control values, e.g. "Octave 0 Octave 1 Octave 2".
_LABEL_NUMBER_RUN_RE = re.compile(r"(?:\b[A-Za-z]{2,} \d+\b[\s,;]*){3,}")


def is_boilerplate(sentence):
    """True when a candidate sentence is page chrome (navigation, header /
    footer, copyright, account UI, maintenance banner, calculator control
    text) rather than a knowledge statement. Conservative: a sentence is
    dropped only on a listed chrome phrase, a repeated label-number run,
    or an overwhelmingly capitalised label list."""
    low = (sentence or "").lower()
    if any(p in low for p in _BOILERPLATE_PHRASES):
        return True
    if _LABEL_NUMBER_RUN_RE.search(sentence or ""):
        return True
    # CJK characters count as (lowercase) words: without this, a mixed
    # Chinese/English caption ("图 1-1 ... "All Star", "Arranged in F by
    # Elliot Croghan ...") has only a handful of Latin words, most of them
    # capitalised titles, and trips the ratio although it is real content.
    words = re.findall(r"[A-Za-z]+|[\u4e00-\u9fff]", sentence or "")
    if len(words) >= 8:
        capped = sum(1 for w in words if w[0].isupper())
        if capped / len(words) >= 0.6:
            return True
    return False


def extract_claim_sentences(text, max_claims=40, keywords=None):
    """Extract candidate claim sentences (UNVERIFIED). Splits on sentence
    boundaries; unpunctuated auto-captions (one giant chunk) are re-split
    into word-boundary windows. Keeps passages that state a rule, range,
    definition or comparison. This is extraction, not verification."""
    keys = tuple(keywords) if keywords else _GENERIC_CLAIM_KEYS
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    # unpunctuated text: split over-long chunks into ~300-char windows
    expanded = []
    for ch in parts:
        ch = ch.strip()
        if len(ch) > 400:
            words = ch.split()
            cur = ""
            for w in words:
                if len(cur) + len(w) + 1 > 300 and cur:
                    expanded.append(cur)
                    cur = w
                else:
                    cur = (cur + " " + w).strip()
            if cur:
                expanded.append(cur)
        elif ch:
            expanded.append(ch)
    out = []
    for s in expanded:
        s = s.strip()
        if is_boilerplate(s):
            continue
        if 40 <= len(s) <= 400 and any(k in s.lower() for k in keys):
            out.append(s)
        if len(out) >= max_claims:
            break
    return out


def web_search(query, n=3, attempts=3):
    """Live public-web search, no API key. Providers tried in order:
    Bing HTML, Wikipedia API, DuckDuckGo HTML. Returns [{title, url, provider}].
    Raises only when every provider fails. This is EXTERNAL research,
    distinct from reading a local seed. Free search endpoints on a shared
    egress IP are flaky (0-hit responses); retry up to `attempts` times."""
    last_exc = None
    for _attempt in range(attempts):
        try:
            out = _web_search_once(query, n)
            if out:
                return out
            # 0 hits is the flaky failure mode: retry, do not return empty
            last_exc = RuntimeError("search returned 0 hits")
        except Exception as e:
            last_exc = e
        time.sleep(5)
    if last_exc is not None and not isinstance(last_exc, RuntimeError):
        raise last_exc
    return []


def _web_search_once(query, n=3):
    import requests
    UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"}
    # 1. Bing HTML
    try:
        r = requests.get("https://www.bing.com/search", params={"q": query},
                         headers=UA, timeout=30)
        out = []
        for m in re.finditer(r'b_algo.*?<a href="(https?://[^"]+)"[^>]*>(.*?)</a>', r.text, re.S):
            url, title = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
            url = _unwrap_redirect(url)
            if url.startswith("http") and title and "bing.com" not in url and url not in [o["url"] for o in out]:
                out.append({"title": title, "url": url, "provider": "bing"})
            if len(out) >= n:
                break
        if out:
            return out
    except Exception:
        pass
    # 2. Wikipedia API (may 429 on shared egress; best effort)
    try:
        r = requests.get("https://en.wikipedia.org/w/api.php",
                         params={"action": "query", "list": "search", "srsearch": query, "format": "json"},
                         headers=UA, timeout=30)
        hits = r.json().get("query", {}).get("search", [])
        out = [{"title": h["title"],
                "url": "https://en.wikipedia.org/wiki/" + h["title"].replace(" ", "_"),
                "provider": "wikipedia-api"} for h in hits[:n]]
        if out:
            return out
    except Exception:
        pass
    # 3. DuckDuckGo HTML (RC1 F-fix (c): guarded like Bing/Wikipedia —
    # a DDG disconnect must degrade to [], not abort the whole search)
    try:
        r = requests.get("https://html.duckduckgo.com/html/",
                         params={"q": query}, headers=UA, timeout=30)
        r.raise_for_status()
        out = []
        for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', r.text, re.S):
            url = m.group(1)
            if url.startswith("//"):
                url = "https:" + url
            title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            url = _unwrap_redirect(url)
            if url.startswith("http") and title and url not in [o["url"] for o in out]:
                out.append({"title": title, "url": url, "provider": "duckduckgo"})
            if len(out) >= n:
                break
        return out
    except Exception:
        pass
    return []


def _unwrap_redirect(url):
    """Unwrap search-engine redirect links (DDG /l/?uddg=..., Bing /ck/a?u=...)
    to the real destination before the source filter sees them."""
    from urllib.parse import urlparse, parse_qs, unquote
    try:
        q = parse_qs(urlparse(url).query)
        for key in ("uddg", "u"):
            if key in q:
                target = unquote(q[key][0])
                if target.startswith("http"):
                    return target
    except Exception:
        pass
    return url


def fetch_url_text(url, max_chars=20000, timeout_s=60):
    """Fetch a page as text. timeout_s caps the call (R4 task 3.3: web fetch
    obeys the remaining wall budget via the caller's timeout)."""
    import requests
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"},
                     timeout=timeout_s)
    r.raise_for_status()
    r.encoding = r.apparent_encoding or "utf-8"
    text = re.sub(r"(?s)<script.*?</script>|<style.*?</style>", " ", r.text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()[:max_chars]


# Source filter for external research: blocklist, not a narrow allowlist.
# A narrow allowlist (wikipedia/imslp/gutenberg only) rejected legitimate
# public-domain sources (playablebook.com hosts McKay's full text,
# books.google.com hosts the book record). Blocked: social/short-form and
# known content farms. Everything else is admitted but recorded with its URL;
# the knowledge stays CANDIDATE/UNVERIFIED until practice-validated.
BLOCKED_DOMAINS = ("pinterest.", "facebook.com", "twitter.com", "x.com",
                   "instagram.com", "tiktok.com", "reddit.com", "quora.com",
                   "answers.com", "wikihow.com")


def domain_ok(url):
    host = url.split("/")[2].lower() if "://" in url else ""
    if not host or not url.startswith("https://"):
        return False
    return not any(b in host for b in BLOCKED_DOMAINS)
