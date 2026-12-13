"""Public web adapter. No user-specific goals or model decisions here."""
from hashlib import sha256
import http.client
from html.parser import HTMLParser
import ipaddress
import json
import re
import socket
import ssl
from urllib.parse import urljoin, urlsplit, urlunsplit

def terms(text):
    return set(re.findall(r"[^\W\d_]{2,}", text.casefold()))


def public_url(url, domain):
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.netloc.lower() != host or
                not (host == domain or host.endswith("."+domain)) or
                not re.fullmatch(r"[a-z0-9.-]+", host) or len(url) > 500 or
                re.search(r"[\s\\\x00-\x1f]", url) or parts.query):
            return ""
        return urlunsplit(("https", host, parts.path or "/", "", ""))
    except ValueError:
        return ""


def fetch(url):
    parts = urlsplit(url)
    host = parts.hostname
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or not all(ipaddress.ip_address(a[4][0]).is_global and
                                not ipaddress.ip_address(a[4][0]).is_multicast for a in addresses):
        raise ValueError("non-public address")
    # Pin the vetted IP and retain hostname verification and TLS SNI. Never follow redirects.
    class Direct(http.client.HTTPSConnection):
        def connect(self):
            raw = socket.create_connection((addresses[0][4][0], 443), self.timeout)
            self.sock = self._context.wrap_socket(raw, server_hostname=host)
    conn = Direct(host, timeout=8, context=ssl.create_default_context())
    try:
        conn.request("GET", parts.path, headers={"User-Agent": "LivingHermes/0.1", "Accept": "text/html"})
        response = conn.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "text/html":
            raise ValueError("invalid index")
        body = response.read(1_000_001)
        if len(body) > 1_000_000:
            raise ValueError("index too large")
        return body.decode(response.headers.get_content_charset() or "utf-8", "replace")
    finally:
        conn.close()


class Index(HTMLParser):
    def __init__(self, url, domain, words):
        super().__init__()
        self.url, self.domain, self.words = url, domain, words
        self.href, self.text, self.items = "", [], {}

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = public_url(urljoin(self.url, dict(attrs).get("href") or ""), self.domain)
            self.text = []

    def handle_data(self, data):
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            label = " ".join(" ".join(self.text).split())[:180]
            if (len(self.items) < 500 and self.href != self.url and
                    self.words & terms(label+" "+urlsplit(self.href).path.replace("-", " "))):
                self.items[sha256((self.href+" "+label.casefold()).encode()).hexdigest()] = self.href
            self.href = ""


def discover(invoke, domain, keywords):
    query = "site:"+domain+" "+" ".join(sorted(keywords)[:5])
    result = invoke("web_search", {"query": query, "limit": 5})
    if isinstance(result, str):
        result = json.loads(result)
    rows = result.get("data", {}).get("web") or result.get("results") or []
    choices = []
    for row in rows[:5]:
        url = public_url(row.get("url") or row.get("link") or "", domain)
        if url and not url.lower().endswith((".pdf", ".zip", ".docx")):
            score = len(terms(str(row.get("title"))+" "+urlsplit(url).path) & keywords)
            choices.append((score, url))
    return [url for score, url in sorted(choices, reverse=True) if score]
