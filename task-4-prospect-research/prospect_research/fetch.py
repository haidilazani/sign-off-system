"""Read a few public pages of one site, politely. Anything that says "no" is skipped and logged;
there is deliberately no retry, header change or browser fallback."""
import ipaddress
import re
import socket
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Tuple
from urllib.parse import unquote, urldefrag, urljoin, urlsplit

import requests
import trafilatura
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

from .robots import Robots

AGENT = "ProspectResearchBot"
MAX_PAGES = 4
MAX_BYTES = 2_000_000
MAX_WORDS = 1500
MIN_WORDS = 30          # fewer than this means the page needs JavaScript (or says nothing)
DELAY_S = 3.0
MAX_DELAY_S = 30.0      # a site asking for more is left alone rather than fetched faster
TIMEOUT = (10, 20)
MAX_REDIRECTS = 5


class Skip(Exception):
    def __init__(self, url: str, reason: str, stop_site: bool = False):
        super().__init__(reason)
        self.url, self.reason, self.stop_site = url, reason, stop_site


@dataclass
class Page:
    url: str
    text: str


@dataclass
class Site:
    url: str
    name: str = ""
    pages: List[Page] = field(default_factory=list)
    skipped: List[Tuple[str, str]] = field(default_factory=list)


def normalise_url(url: str) -> str:
    """Add https:// if missing. Raises ValueError for anything that is not a plain web address."""
    url = url.strip()
    if url and "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError(f"not a web address: {url!r}")
    parts.port  # raises ValueError if the port is not a number
    return urldefrag(url)[0]


def site_key(url: str) -> str:
    """What makes two addresses the same firm: the host, ignoring www and the default port."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    host = host[4:] if host.startswith("www.") else host
    port = parts.port
    return host if port in (None, 80, 443) else f"{host}:{port}"


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


class _BlockedPeer(Exception):
    pass


def _only_public(sock):
    """DNS can change between our check and the connection, so look at who actually answered,
    before anything is sent."""
    if not _is_public(sock.getpeername()[0]):
        sock.close()
        raise _BlockedPeer()
    return sock


class _Http(HTTPConnection):
    def _new_conn(self):
        return _only_public(super()._new_conn())


class _Https(HTTPSConnection):
    def _new_conn(self):
        return _only_public(super()._new_conn())


class _HttpPool(HTTPConnectionPool):
    ConnectionCls = _Http


class _HttpsPool(HTTPSConnectionPool):
    ConnectionCls = _Https


class _PublicOnly(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _HttpPool, "https": _HttpsPool}


# Markers that appear only on a challenge or block page.
_STRONG = ("cf_chl_opt", "cf-browser-verification", "px-captcha", "geo.captcha-delivery.com/captcha")
_TITLES = re.compile(r"just a moment|attention required|access denied|are you (a )?(human|robot)|"
                     r"verify(ing)? (that )?you are|security check|bot verification", re.I)
# Also found on ordinary pages (contact forms), so they count only when the page says almost nothing else.
_WEAK = ("g-recaptcha", "h-captcha", "cf-turnstile", "captcha", "_incapsula_resource",
         "verify you are human", "verify you are a human", "checking your browser", "unusual traffic")


def is_challenge(html: str, headers, words: int) -> bool:
    low = html.lower()
    title = re.search(r"<title[^>]*>(.*?)</title>", low, flags=re.S)
    return ("cf-mitigated" in headers
            or any(m in low for m in _STRONG)
            or bool(title and words < 150 and _TITLES.search(title.group(1)))
            or (words < 100 and any(m in low for m in _WEAK)))


def extract_text(html: str) -> str:
    """The page's main text. BeautifulSoup is the fallback when trafilatura finds very little."""
    text = trafilatura.extract(html, include_comments=False, include_tables=True, favor_recall=True) or ""
    if len(text.split()) < MIN_WORDS:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "template", "svg", "head"]):
            tag.decompose()
        other = soup.get_text("\n", strip=True)
        text = other if len(other.split()) > len(text.split()) else text
    return text


def trim_words(text: str, limit: int = MAX_WORDS) -> str:
    words = list(re.finditer(r"\S+", text))
    return text if len(words) <= limit else text[:words[limit - 1].end()]


# Careers is checked first so that "work with us" is not taken for a projects page.
_LINKS = (
    ("careers", re.compile(r"\b(careers?|jobs|vacanc(y|ies)|hiring|join( us| our team)?|work with us)\b")),
    ("projects", re.compile(r"\b(projects?|portfolio|our work|work|case stud(y|ies))\b")),
    ("about", re.compile(r"\b(about( us)?|who we are|our (story|firm|company|practice)|company|profile)\b")),
)
_NOT_PAGES = re.compile(r"\.(pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|mp4|xml|json)$", re.I)


def choose_links(html: str, base_url: str) -> List[str]:
    """One about, one projects and one careers link, only from links the home page really has."""
    best: Dict[str, Tuple[tuple, str]] = {}
    home = urlsplit(base_url).path.rstrip("/")
    for position, a in enumerate(BeautifulSoup(html, "html.parser").find_all("a", href=True)):
        try:
            url = normalise_url(urljoin(base_url, a["href"].strip()))
        except ValueError:
            continue
        path = urlsplit(url).path
        if site_key(url) != site_key(base_url) or path.rstrip("/") == home or _NOT_PAGES.search(path):
            continue
        words = re.sub(r"[-_/+.]+", " ", unquote(path)).lower()
        anchor = " ".join(a.get_text(" ", strip=True).lower().split())
        for kind, pattern in _LINKS:
            if pattern.search(words) or (len(anchor) < 40 and pattern.search(anchor)):
                rank = (path.rstrip("/").count("/"), len(path), position)  # prefer the section's front page
                if kind not in best or rank < best[kind][0]:
                    best[kind] = (rank, url)
                break
    return list(dict.fromkeys(best[k][1] for k in ("about", "projects", "careers") if k in best))


def _site_name(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.find("meta", property="og:site_name")
    if meta and meta.get("content", "").strip():
        return meta["content"].strip()[:80]
    title = soup.title.get_text(strip=True) if soup.title else ""
    parts = [p.strip() for p in re.split(r"\s+[|\u2013\u2014-]\s+|\s*\|\s*", title) if p.strip()]
    parts = [p for p in parts if p.lower() not in ("home", "homepage", "welcome")]
    return parts[0][:80] if parts else ""


class Fetcher:
    """allow_private exists for the tests and the offline demo only; no setting or command turns it on."""

    def __init__(self, *, contact: str = "", delay: float = DELAY_S, allow_private: bool = False,
                 sleep: Callable[[float], None] = time.sleep):
        self.delay, self.allow_private, self.sleep = delay, allow_private, sleep
        self.session = requests.Session()
        self.session.trust_env = False  # no netrc logins, and no proxy hiding which address we reach
        if not allow_private:
            for scheme in ("http://", "https://"):
                self.session.mount(scheme, _PublicOnly())
        note = re.sub(r"[^\x20-\x7e]", "", contact).strip()[:100]
        self.session.headers["User-Agent"] = (
            f"{AGENT}/0.1 (reads up to {MAX_PAGES} public pages; obeys robots.txt"
            + (f"; contact: {note}" if note else "") + ")")
        self._robots: Dict[str, Robots] = {}
        self._last: Dict[str, float] = {}

    def _check_address(self, url: str) -> None:
        if self.allow_private:
            return
        parts = urlsplit(url)
        try:
            found = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
        except (OSError, UnicodeError):
            raise Skip(url, "host name could not be resolved", stop_site=True) from None
        if not all(_is_public(info[4][0]) for info in found):
            raise Skip(url, "address is private or local, blocked", stop_site=True)

    def _wait(self, url: str, delay: float) -> None:
        key = site_key(url)
        if key in self._last:
            left = delay - (time.monotonic() - self._last[key])
            if left > 0:
                self.sleep(left)
        self._last[key] = time.monotonic()

    def _send(self, url: str, delay: float) -> requests.Response:
        self._check_address(url)
        self._wait(url, delay)
        try:
            r = self.session.get(url, timeout=TIMEOUT, allow_redirects=False, stream=True)
        except _BlockedPeer:
            raise Skip(url, "address is private or local, blocked", stop_site=True) from None
        except requests.RequestException as e:
            raise Skip(url, f"request failed ({type(e).__name__})") from None
        return r

    def _body(self, r: requests.Response, url: str, limit: int) -> str:
        data, started = bytearray(), time.monotonic()
        try:
            for chunk in r.iter_content(16384):
                data += chunk
                if len(data) > limit:
                    raise Skip(url, "page is too large")
                if time.monotonic() - started > 60:
                    raise Skip(url, "page took too long to download")
        except requests.RequestException as e:
            raise Skip(url, f"download failed ({type(e).__name__})") from None
        finally:
            r.close()
        if "charset=" in r.headers.get("content-type", "").lower():
            try:
                return data.decode(r.encoding or "utf-8", "replace")
            except LookupError:
                pass
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("cp1252", "replace")

    def _robots_for(self, url: str) -> Robots:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc.lower()}"
        if origin in self._robots:
            return self._robots[origin]
        target = origin + "/robots.txt"
        for _ in range(MAX_REDIRECTS + 1):
            try:
                r = self._send(target, self.delay)
            except Skip as e:
                raise Skip(target, f"robots.txt: {e.reason}", stop_site=True) from None
            code = r.status_code
            if 300 <= code < 400:
                target = urljoin(target, r.headers.get("location", ""))
                r.close()
                if site_key(target) != site_key(url):
                    raise Skip(target, "robots.txt redirects to another site", stop_site=True)
                continue
            if code == 200:
                text = self._body(r, target, 500_000)
            else:
                r.close()
                if code in (401, 403):
                    text = "User-agent: *\nDisallow: /"
                elif 400 <= code < 500 and code != 429:
                    text = ""
                else:
                    raise Skip(target, f"robots.txt returned HTTP {code}", stop_site=True)
            self._robots[origin] = Robots(text, AGENT)
            return self._robots[origin]
        raise Skip(target, "robots.txt redirects too many times", stop_site=True)

    def get_page(self, url: str) -> Tuple[str, str, str]:
        """(final url, html, text). Every redirect hop is checked like a new address."""
        home = site_key(url)
        for _ in range(MAX_REDIRECTS + 1):
            if site_key(url) != home:
                raise Skip(url, "redirects to another site, not followed")
            self._check_address(url)
            robots = self._robots_for(url)
            parts = urlsplit(url)
            if not robots.allows((parts.path or "/") + (f"?{parts.query}" if parts.query else "")):
                raise Skip(url, "robots.txt disallows this page")
            delay = max(self.delay, robots.crawl_delay or 0)
            if delay > MAX_DELAY_S:
                raise Skip(url, f"robots.txt asks for {delay:g} s between requests", stop_site=True)
            r = self._send(url, delay)
            code = r.status_code
            if 300 <= code < 400 and r.headers.get("location"):
                r.close()
                try:
                    url = normalise_url(urljoin(url, r.headers["location"]))
                except ValueError:
                    raise Skip(url, "redirects to something that is not a web address") from None
                continue
            kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
            challenged = "cf-mitigated" in r.headers
            if code != 200 or kind not in ("text/html", "application/xhtml+xml"):
                r.close()
                if challenged:
                    raise Skip(url, "bot challenge page", stop_site=True)
                if code != 200:
                    raise Skip(url, f"HTTP {code}", stop_site=code == 429)
                raise Skip(url, "not an HTML page")
            html = self._body(r, url, MAX_BYTES)
            text = extract_text(html)
            if is_challenge(html, r.headers, len(text.split())):
                raise Skip(url, "CAPTCHA or bot challenge page", stop_site=True)
            return url, html, text
        raise Skip(url, "too many redirects")

    def fetch_site(self, start: str) -> Site:
        site = Site(url=start)
        queue, tried, is_home = [start], 0, True
        while queue and tried < MAX_PAGES:
            url = queue.pop(0)
            tried += 1
            try:
                final, html, text = self.get_page(url)
                if is_home:
                    site.name = _site_name(html)
                    queue += [u for u in choose_links(html, final) if u != final]
                if len(text.split()) < MIN_WORDS:
                    raise Skip(final, "almost no text without JavaScript")
                if all(p.url != final for p in site.pages):
                    site.pages.append(Page(final, trim_words(text)))
            except Skip as e:
                site.skipped.append((e.url, e.reason))
                if e.stop_site:
                    break
            is_home = False
        return site
