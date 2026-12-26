"""Finding evidence: local documents and the web.

Ranking is BM25 (word matching) rather than embeddings: no second model, no VRAM, no extra
dependency, and it is easy to see why a passage was chosen. The cost is that a question sharing no
words with the text will miss it.
"""
import base64
import concurrent.futures as cf
import html
import http.client
import io
import ipaddress
import json
import math
import os
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser

from . import registry

DOCS_PATH = os.path.join(registry.ROOT, "data", "documents.json")
MAX_FILE = 10 * 1024 * 1024
MAX_TEXT = 2_000_000
MAX_PAGE = 2 * 1024 * 1024
AGENT = "local-llm-6gb/1.0 (personal offline-first chat)"
_lock = threading.Lock()
STOP = set("a an and are as at be been but by can could did do does for from had has have how i if in into is it its "
           "me my no not of on or our please should so tell than that the their them then there these they this to "
           "was we were what when where which who whom whose why will with would you your about also any many much "
           "give show find say says said according document documents text file".split())


# ------------------------------------------------------------------ ranking
def words(text):
    out = []
    for w in re.findall(r"[^\W_]+(?:[.,]\d+)*", text.lower()):
        if w in STOP:
            continue
        for end in ("ies", "ing", "ed", "es", "s"):  # light stemming: refunds/refunded -> refund
            if w.endswith(end) and len(w) - len(end) >= 4 and not w.endswith("ss"):
                w = w[:-len(end)] + ("y" if end == "ies" else "")
                if end in ("ing", "ed") and len(w) > 4 and w[-1] == w[-2] and w[-1] not in "sz":
                    w = w[:-1]  # cancelled -> cancel
                break
        out.append(w.rstrip("e") if len(w) > 4 else w)
    return out


def chunks(text, size=170, overlap=40):
    """Split into passages of about `size` words, preferring paragraph borders."""
    out, cur = [], []
    for para in re.split(r"\n\s*\n", text):
        w = para.split()
        while w:
            room = size - len(cur)
            if len(w) > room and len(cur) >= size // 2:
                out.append(" ".join(cur))
                cur = cur[-overlap:]
                continue
            cur, w = cur + w[:room], w[room:]
            if len(cur) >= size:
                out.append(" ".join(cur))
                cur = cur[-overlap:] if w else []
        if cur and cur[-1] != "\n":
            cur.append("\n")
    tail = " ".join(cur).strip()
    if tail and (not out or not out[-1].endswith(tail)):
        out.append(tail)
    return [re.sub(r" ?\n ?", "\n", c).strip() for c in out if c.strip()]


def rank(query, passages, k=5, min_cover=0.34, whole=0):
    """Top k passages by BM25. `cover` is the share of the query's word weight found in the passage;
    passages below min_cover are dropped, so an off-topic question returns nothing. If everything together
    has at most `whole` words, nothing is left out: it all fits in the prompt."""
    q = set(words(query))
    if not q or not passages:
        return []
    docs = [words(p.get("title", "") + " " + p["text"]) for p in passages]
    n, avg = len(docs), sum(map(len, docs)) / len(docs) or 1
    if whole and sum(len(p["text"].split()) for p in passages) <= whole:
        return list(passages)
    idf = {t: math.log(1 + (n - df + 0.5) / (df + 0.5)) for t in q for df in [sum(t in d for d in map(set, docs))]}
    total = sum(1 + v for v in idf.values())
    scored = []
    for p, d in zip(passages, docs):
        score = cover = 0.0
        for t in q:
            tf = d.count(t)
            if tf:
                score += idf[t] * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(d) / avg))
                cover += 1 + idf[t]
        if score and cover / total >= min_cover:
            scored.append((score, p))
    scored.sort(key=lambda x: -x[0])
    return [p for _, p in scored[:k]]


# ------------------------------------------------------------------ documents
class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "template"}
    VOID = {"br", "img", "hr", "input", "meta", "link", "wbr", "source", "col", "area", "embed", "track", "base"}
    # reference lists and menus match every keyword but answer nothing
    NOISE = re.compile(r"(?:^|\s)(?:mw-jump-link|reference|references|reflist|refbegin|navbox|mw-editsection|hatnote|sidebar|"
                       r"cookie\S*|breadcrumbs?|toc|noprint|catlinks|metadata)(?:\s|$)")
    BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section", "article", "br", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lead, self.in_p, self.tables = [], False, 0   # lead: running text of the first paragraphs
        self.out, self.skip, self.depth, self.title, self.in_title = [], None, 0, "", False

    def handle_starttag(self, tag, attrs):
        if self.skip:  # inside a skipped element: only track nesting of the same tag
            self.depth += tag == self.skip
        elif tag in self.SKIP or (tag not in self.VOID and self.NOISE.search(dict(attrs).get("class") or "")):
            self.skip, self.depth = tag, 1
        elif tag == "title":
            self.in_title = True
        elif tag in self.BLOCK:
            self.tables += tag == "table"
            self.in_p = tag == "p" and not self.tables
            self.lead += ["\n"] * self.in_p
            self.out.append("\n\n" if tag not in ("br", "tr") else "\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if self.skip:
            self.depth -= tag == self.skip
            if self.depth <= 0:
                self.skip = None
        elif tag == "title":
            self.in_title = False
        elif tag == "table":
            self.tables = max(0, self.tables - 1)
        elif tag == "p":
            self.in_p = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)
            if self.in_p:
                self.lead.append(data)


def html_text(raw):
    """(title, text, lead) of an HTML page; lead is the first ~150 words of running text."""
    p = _Text()
    p.feed(raw)
    text = re.sub(r"[ \t\r\f]+", " ", "".join(p.out))
    text = re.sub(r"\[\d+\]", "", text)  # footnote marks would look like our own [n] citations
    lead = " ".join(re.sub(r"\[\d+\]", "", "".join(p.lead)).split()[:150])
    return " ".join(p.title.split()), re.sub(r"\s*\n\s*\n\s*", "\n\n", text).strip(), lead


def extract(name, data):
    """Plain text from an uploaded file. Raises ValueError with a message for the user."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".pdf":
        try:
            import pypdf
        except ImportError:
            raise ValueError("PDF support needs one extra package: pip install pypdf") from None
        try:
            text = "\n\n".join((page.extract_text() or "") for page in pypdf.PdfReader(io.BytesIO(data)).pages)
        except Exception as ex:  # noqa: BLE001 - pypdf raises many types on damaged files
            raise ValueError(f"Could not read this PDF ({type(ex).__name__}).") from ex
    elif ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                info = z.getinfo("word/document.xml")
                if info.file_size > 30 * MAX_TEXT:
                    raise ValueError("This document is too large.")
                xml = z.read(info).decode("utf-8", "replace")
        except (zipfile.BadZipFile, KeyError) as ex:
            raise ValueError("This is not a valid .docx file.") from ex
        xml = re.sub(r"<w:tab/>|</w:tc>", " ", re.sub(r"</w:p>|<w:br/>", "\n\n", xml))
        text = html.unescape(re.sub(r"<[^>]+>", "", xml))
    elif ext in (".txt", ".md", ".csv", ".json", ".log", ".html", ".htm", ".py", ".js", ".yaml", ".yml"):
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            text = data.decode("utf-16", "replace")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1252", "replace")
        if ext in (".html", ".htm"):
            text = html_text(text)[1]
    else:
        raise ValueError(f"{ext or 'This type'} is not supported. Use PDF, DOCX, TXT, MD, CSV or HTML.")
    text = text.replace("\x00", "").strip()
    if len(text) < 20:
        raise ValueError("No readable text found. Scanned PDFs need OCR first.")
    if len(text) > MAX_TEXT:
        raise ValueError("This document is too large (limit: 2 million characters).")
    return text


def _load():
    try:
        with open(DOCS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def _save(docs):
    os.makedirs(os.path.dirname(DOCS_PATH), exist_ok=True)
    with open(DOCS_PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(docs, f, ensure_ascii=False)
    os.replace(DOCS_PATH + ".tmp", DOCS_PATH)


def list_docs():
    return [{"id": d["id"], "name": d["name"], "passages": len(d["chunks"])} for d in _load()]


def add_doc(name, b64):
    name = os.path.basename(str(name).replace("\\", "/"))[:120] or "document"
    try:
        data = base64.b64decode(b64, validate=True)
    except (ValueError, TypeError) as ex:
        raise ValueError("The upload was damaged. Try again.") from ex
    if len(data) > MAX_FILE:
        raise ValueError("Files can be up to 10 MB.")
    parts = chunks(extract(name, data))
    with _lock:
        docs = [d for d in _load() if d["name"] != name]  # uploading again replaces the old version
        docs.append({"id": secrets.token_hex(6), "name": name, "chunks": parts})
        _save(docs)
    return list_docs()


def delete_doc(doc_id):
    with _lock:
        _save([d for d in _load() if d["id"] != doc_id])
    return list_docs()


def search_docs(query, k=5):
    return rank(query, [{"title": d["name"], "text": c, "kind": "document", "part": i + 1}
                        for d in _load() for i, c in enumerate(d["chunks"])], k, whole=900)


# ------------------------------------------------------------------ web
def _tls():
    """Python on Windows only trusts root certificates Windows has already used; certifi fills the gap."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except ImportError:
        pass
    return ctx


def _public_ip(host, port):
    """Resolve host, refusing private, loopback and link-local addresses, so that neither a page nor
    a redirect can point this server at your router or other machines on your network."""
    ips = {i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    if not ips or any(not ipaddress.ip_address(ip.split("%")[0]).is_global for ip in ips):
        raise ValueError("That address is not on the public internet.")
    return sorted(ips, key=lambda ip: ":" in ip)[0]


def fetch(url, timeout=8, hops=4):
    """GET a public page. Returns (title, text, lead)."""
    for _ in range(hops):
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("Only http and https pages can be read.")
        port = u.port or (443 if u.scheme == "https" else 80)
        ip = _public_ip(u.hostname, port)
        c = http.client.HTTPSConnection(u.hostname, port, timeout=timeout, context=_tls()) \
            if u.scheme == "https" else http.client.HTTPConnection(u.hostname, port, timeout=timeout)
        # connect to the address that was checked, so a second DNS answer cannot swap it
        c._create_connection = lambda addr, t=timeout, src=None, ip=ip: socket.create_connection((ip, addr[1]), t, src)
        try:
            path = urllib.parse.quote(u.path or "/", safe="/%:@!$&'()*+,;=~-._") + ("?" + u.query if u.query else "")
            c.request("GET", path, headers={"User-Agent": AGENT, "Accept": "text/html,text/plain"})
            r = c.getresponse()
            if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                url = urllib.parse.urljoin(url, r.getheader("Location"))
                continue
            if r.status != 200:
                raise ValueError(f"The page answered with status {r.status}.")
            ctype = r.getheader("Content-Type") or ""
            if "html" not in ctype and "text/plain" not in ctype:
                raise ValueError("That link is not a text page.")
            m = re.search(r"charset=([\w-]+)", ctype)
            raw = r.read(MAX_PAGE)
            try:
                text = raw.decode(m.group(1) if m else "utf-8", "replace")
            except LookupError:
                text = raw.decode("utf-8", "replace")
            return html_text(text) if "html" in ctype else ("", text, "")
        finally:
            c.close()
    raise ValueError("Too many redirects.")


def _json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/json", **(headers or {})})
    for wait in (0.7, 1.5, None):  # busy (429/5xx), slow or dropped: wait briefly, then give up
        try:
            with urllib.request.urlopen(req, timeout=6, context=_tls()) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as ex:
            if wait is None or ex.code not in (429, 500, 502, 503, 504):
                raise
        except (OSError, http.client.HTTPException):
            if wait is None:
                raise
        time.sleep(wait)


def _wikipedia(query):
    api = "https://en.wikipedia.org/w/"
    hits = _json(api + "rest.php/v1/search/page?" + urllib.parse.urlencode({"q": query, "limit": 4}))["pages"]
    return [{"title": h["title"], "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(h["key"]),
             "snippet": html_text(h.get("excerpt") or "")[1]} for h in hits]


def _searxng(query, base):
    d = _json(base.rstrip("/") + "/search?" + urllib.parse.urlencode({"q": query, "format": "json"}))
    return [{"title": h.get("title", ""), "url": h["url"], "snippet": h.get("content") or ""} for h in d["results"][:5]]


def _brave(query, key):
    d = _json("https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": query, "count": 5}),
              {"X-Subscription-Token": key})
    return [{"title": h["title"], "url": h["url"], "snippet": html_text(h.get("description") or "")[1]}
            for h in d.get("web", {}).get("results", [])]


def find_pages(query, conf):
    provider = conf.get("provider") or "wikipedia"
    if provider == "searxng":
        return _searxng(query, conf["url"])
    if provider == "brave":
        return _brave(query, conf["key"])
    return _wikipedia(query)


def search_web(query, question, conf, k=5):
    """Search, read the top pages, return the passages that best match. Raises OSError if search is down."""
    links = re.findall(r"https?://[^\s<>\"')\]]+", question)[:3]
    if links:  # the user pointed at pages: read exactly those
        hits = [{"title": "", "url": u.rstrip(".,;!?"), "snippet": ""} for u in links]
    else:
        try:
            hits = [h for h in find_pages(query, conf) if h["url"].startswith(("http://", "https://"))][:4]
        except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError) as ex:
            raise OSError(f"Web search failed ({getattr(ex, 'code', None) or type(ex).__name__}). Try again in a moment") from ex

    def read(h):
        try:
            title, text, lead = fetch(h["url"])
        except (OSError, ValueError, http.client.HTTPException) as ex:
            if links:
                raise OSError(f"Could not read {h['url']} ({ex})") from ex
            title, text, lead = "", h["snippet"], ""
        return {"title": h["title"] or title or h["url"], "url": h["url"], "text": text or h["snippet"], "lead": lead}

    with cf.ThreadPoolExecutor(4) as ex:
        pages = [p for p in ex.map(read, hits) if p["text"]]
    passages = [{"title": p["title"], "url": p["url"], "text": c, "kind": "web"}
                for p in pages for c in chunks(p["text"][:300_000])]
    if links:  # "summarise this page" shares no words with the page, so fall back to its start
        return rank(question, passages, k, whole=900) or passages[:k]
    # The opening paragraph usually defines the subject, so the top two pages always contribute theirs.
    leads = [{"title": p["title"], "url": p["url"], "text": p["lead"], "kind": "web"} for p in pages[:2] if p["lead"]]
    return leads + rank(question + " " + query, passages, k - len(leads))
