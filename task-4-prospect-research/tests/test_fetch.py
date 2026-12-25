import pytest

from prospect_research import fetch
from prospect_research.fetch import Fetcher, Skip, choose_links, is_challenge, normalise_url, site_key
from prospect_research.robots import Robots

from .site_server import FIXTURES

WORDS = " ".join(["drainage"] * 60)


def page(body, status=200, kind="text/html; charset=utf-8", **headers):
    return status, {"Content-Type": kind, **headers}, f"<html><body><main><p>{body}</p></main></body></html>".encode()


def redirect(to):
    return 302, {"Location": to}, b""


def test_reads_home_about_projects_careers(serve, fetcher):
    server = serve(FIXTURES / "northbank")
    site = fetcher.fetch_site(server.url)
    assert [p.url[len(server.url):] for p in site.pages] == ["", "about", "projects", "careers"]
    assert server.hits[0] == "/robots.txt" and len(server.hits) == 5
    assert site.name == "Northbank Sample Consultants" and not site.skipped
    assert all(a.startswith("ProspectResearchBot/") for a in server.agents)


def test_contact_goes_in_user_agent_without_line_breaks():
    agent = Fetcher(contact="me@example.org\r\nX: y").session.headers["User-Agent"]
    assert "contact: me@example.orgX: y" in agent and "\n" not in agent


def test_robots_matching():
    r = Robots("User-agent: *\nDisallow: /private\nDisallow: /*.php$\nAllow: /private/open\nCrawl-delay: 7\n"
               "User-agent: ProspectResearchBot\nUser-agent: other\nDisallow: /careers", "ProspectResearchBot")
    assert not r.allows("/careers") and r.allows("/private")  # our own group replaces "*"
    r = Robots("User-agent: *\nDisallow: /private\nDisallow: /*.php$\nAllow: /private/open\nCrawl-delay: 7", "x")
    assert not r.allows("/private/a") and r.allows("/private/open") and not r.allows("/a/b.php")
    assert r.allows("/a.php5") and r.crawl_delay == 7


@pytest.mark.parametrize("status,allowed", [(401, False), (403, False), (404, True), (429, False), (500, False)])
def test_robots_status(serve, fetcher, status, allowed):
    server = serve(routes={"/robots.txt": (status, {}, b""), "/": page(WORDS)})
    site = fetcher.fetch_site(server.url)
    assert bool(site.pages) is allowed
    assert ("/" in server.hits) is allowed


def test_robots_timeout_skips_site(serve, fetcher, monkeypatch):
    import requests

    def slow(*a, **k):
        raise requests.Timeout()

    monkeypatch.setattr(fetcher.session, "get", slow)
    site = fetcher.fetch_site("http://127.0.0.1:1/")
    assert not site.pages and "robots.txt" in site.skipped[0][1]


def test_crawl_delay_is_waited_for_and_huge_delay_skips(serve):
    routes = {"/robots.txt": (200, {}, b"User-agent: *\nCrawl-delay: 9"), "/": page(WORDS)}
    waits = []
    Fetcher(delay=0, allow_private=True, sleep=waits.append).fetch_site(serve(routes=routes).url)
    assert 8 < waits[0] <= 9
    server = serve(routes={**routes, "/robots.txt": (200, {}, b"User-agent: *\nCrawl-delay: 600")})
    site = Fetcher(delay=0, allow_private=True, sleep=waits.append).fetch_site(server.url)
    assert not site.pages and server.hits == ["/robots.txt"]


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_refusals_are_logged_and_not_retried(serve, fetcher, status):
    server = serve(routes={"/": page("no", status)})
    site = fetcher.fetch_site(server.url)
    assert not site.pages and site.skipped == [(server.url, f"HTTP {status}")]
    assert server.hits.count("/") == 1


def test_429_on_a_subpage_stops_the_site(serve, fetcher):
    home = page(WORDS + '<a href="/about">About</a><a href="/projects">Projects</a>')
    server = serve(routes={"/": home, "/about": page("", 429), "/projects": page(WORDS)})
    assert len(fetcher.fetch_site(server.url).pages) == 1
    assert "/projects" not in server.hits


def test_offsite_redirect_is_not_followed(serve, fetcher):
    other = serve(routes={"/": page(WORDS)})
    server = serve(routes={"/": redirect(other.url)})
    site = fetcher.fetch_site(server.url)
    assert not site.pages and "another site" in site.skipped[0][1] and not other.hits


def test_redirect_target_is_checked_against_robots(serve, fetcher):
    server = serve(routes={"/robots.txt": (200, {}, b"User-agent: *\nDisallow: /hidden"),
                           "/": redirect("/hidden"), "/hidden": page(WORDS)})
    site = fetcher.fetch_site(server.url)
    assert not site.pages and "/hidden" not in server.hits


def test_www_and_bare_host_are_the_same_site():
    assert site_key("https://www.Example.org/a") == site_key("http://example.org:80/")
    assert site_key("https://jobs.example.org") != site_key("https://example.org")


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://10.0.0.5/", "http://192.168.1.1/", "http://[::1]/",
                                 "http://169.254.169.254/latest", "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/",
                                 "http://localhost/"])
def test_private_addresses_are_blocked(url):
    f = Fetcher(delay=0)
    f.session.get = lambda *a, **k: pytest.fail("a request was made")
    site = f.fetch_site(url)
    assert not site.pages and "private or local" in site.skipped[0][1]


def test_redirect_to_private_address_is_blocked(serve, monkeypatch):
    # The first host passes as public; its www form resolves to a private address.
    f = Fetcher(delay=0, sleep=lambda s: None)
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda host, *a, **k: [
        (0, 0, 0, "", ("10.1.1.1" if host.startswith("www.") else "93.184.216.34", 80))])
    seen = []

    class Reply:
        headers = {"location": "http://www.firm.example/next"}
        raw = None

        def __init__(self, url):
            self.status_code = 404 if url.endswith("robots.txt") else 302

        def close(self):
            pass

    f.session.get = lambda url, **k: seen.append(url) or Reply(url)
    site = f.fetch_site("http://firm.example/")
    assert "private or local" in site.skipped[0][1]
    assert not any("www." in u for u in seen)


def test_private_peer_is_caught_even_if_dns_said_public(serve, monkeypatch):
    server = serve(routes={"/": page(WORDS)})
    real = fetch.socket.getaddrinfo
    calls = []

    def rebinding(host, port, *a, **k):
        calls.append(host)
        if len(calls) == 1:
            return [(0, 0, 0, "", ("93.184.216.34", port))]
        return real(host, port, *a, **k)

    monkeypatch.setattr(fetch.socket, "getaddrinfo", rebinding)
    with pytest.raises(Skip, match="private or local"):
        Fetcher(delay=0)._send(server.url, 0)
    assert server.hits == []  # nothing was sent


@pytest.mark.parametrize("url", ["ftp://example.org", "http://user:pw@example.org", "javascript:alert(1)", ""])
def test_bad_urls_are_refused(url):
    with pytest.raises(ValueError):
        normalise_url(url)


def test_html_only_and_size_cap(serve, fetcher, monkeypatch):
    server = serve(routes={"/": page(WORDS, kind="application/pdf")})
    assert fetcher.fetch_site(server.url).skipped[0][1] == "not an HTML page"
    monkeypatch.setattr(fetch, "MAX_BYTES", 200)
    server = serve(routes={"/": page(WORDS)})
    assert fetcher.fetch_site(server.url).skipped[0][1] == "page is too large"


def test_text_is_trimmed(serve, fetcher):
    server = serve(routes={"/": page(" ".join(f"w{i}." for i in range(3000)))})
    assert len(fetcher.fetch_site(server.url).pages[0].text.split()) == 1500


def test_javascript_only_page(serve, fetcher):
    site = fetcher.fetch_site(serve(FIXTURES / "pivotline").url)
    assert not site.pages and "JavaScript" in site.skipped[0][1]


def test_challenge_detection():
    contact = '<title>Contact us</title><div class="g-recaptcha"></div><script src="/_Incapsula_Resource"></script>'
    assert not is_challenge(contact, {}, 300)
    assert is_challenge(contact, {}, 12)
    assert is_challenge("<title>Just a moment...</title>", {}, 20)
    assert is_challenge("<script>window._cf_chl_opt={}</script>", {}, 500)
    assert is_challenge("", {"cf-mitigated": "challenge"}, 500)
    assert not is_challenge('<script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js"></script>', {}, 40)
    assert not is_challenge("<title>Security check services for buildings</title>", {}, 400)


def test_challenge_page_is_skipped(serve, fetcher):
    server = serve(routes={"/": page("Please verify you are human. " + WORDS[:300])})
    site = fetcher.fetch_site(server.url)
    assert not site.pages and "CAPTCHA" in site.skipped[0][1]


def test_links_come_from_the_page_and_stay_on_site():
    html = """<a href="/about-us/history/old">History</a><a href="/about-us">About</a>
    <a href="https://elsewhere.example/projects">Projects</a><a href="/files/projects.pdf">Projects</a>
    <a href="/x1">Our work</a><a href="/work-with-us">Work with us</a><a href="mailto:a@b.c">Careers</a>
    <a href="/network">Network</a>"""
    assert choose_links(html, "https://firm.example/") == [
        "https://firm.example/about-us", "https://firm.example/x1", "https://firm.example/work-with-us"]
