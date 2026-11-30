#!/usr/bin/env python3
"""EduPage Help -> samostatna PDF, spolecne PDF a CSV soupis."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

DEFAULT = "https://help.edupage.org/?p=u1/u17"
HOSTS = {"help.edupage.org", "www.help.edupage.org",
         "pomoc.edupage.org", "www.pomoc.edupage.org"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) EduPagePDF/1.0"
PATH_RE = re.compile(r"(?:[eu]\d+/)*[eu]\d+\Z")


def normalize_section(url: str) -> tuple[str, str]:
    """Add Czech language unless explicitly specified; restrict to official help."""
    u = urlsplit(url.strip())
    if u.scheme != "https" or u.hostname not in HOSTS or u.username or u.password:
        raise ValueError("Zadejte HTTPS adresu sekce help.edupage.org.")
    q = parse_qsl(u.query)
    scope = next((v for k, v in reversed(q) if k == "p" and PATH_RE.fullmatch(v)), None)
    if not scope:
        raise ValueError("Adresa musí obsahovat parametr p s cestou sekce, např. p=u1/u17.")
    if not any(k == "lang_id" for k, _ in q):
        q.append(("lang_id", "8"))
    return urlunsplit((u.scheme, u.netloc, u.path or "/", urlencode(q), "")), scope


class Anchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.href = None
        self.words: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.words = []

    def handle_data(self, data):
        if self.href is not None:
            self.words.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            self.links.append((self.href, " ".join("".join(self.words).split())))
            self.href = None


def discover(html: str, section_url: str, scope: str) -> list[tuple[str, str, str]]:
    """Actual EduPage links carry a language marker p=lang_id=… and a path."""
    parser = Anchors()
    parser.feed(html)
    seen = set()
    articles = []
    for href, title in parser.links:
        if not title:
            continue
        url = urljoin(section_url, href)
        u = urlsplit(url)
        if u.scheme != "https" or u.hostname not in HOSTS:
            continue
        q = parse_qsl(u.query)
        parts = [v for k, v in q if k == "p"]
        # Actual article links have a marker distinguishing them from menus,
        # language switches and category headings. Preserve server's link.
        lang_marker = any(re.fullmatch(r"lang_id=\d+", v) for v in parts)
        path = next((v for v in reversed(parts) if PATH_RE.fullmatch(v)), "")
        if lang_marker and path.startswith(scope + "/"):
            article_id = path.split("/")[-1]
        else:
            continue
        if article_id in seen:
            continue
        seen.add(article_id)
        articles.append((article_id, title, url))
    return articles


def filename(title: str, number: int, article_id: str) -> str:
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")
    safe = safe[:85].rstrip(" .") or "Navod"
    return f"{number:03d}_{article_id}_{safe}.pdf"


def fetch_section(url: str) -> str:
    req = Request(url, headers={"User-Agent": UA})
    with urlopen(req, timeout=45) as response:
        if urlsplit(response.geturl()).hostname not in HOSTS:
            raise RuntimeError("Neočekávané přesměrování mimo EduPage.")
        return response.read().decode(response.headers.get_content_charset() or "utf-8", errors="replace")


def render(page, url: str, destination: Path) -> tuple[str, int]:
    response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if response is None or not response.ok or urlsplit(page.url).hostname not in HOSTS:
        raise RuntimeError(f"Stránku nelze otevřít (HTTP {getattr(response, 'status', '?')}).")
    header = page.locator("#content h1").first
    header.wait_for(state="visible", timeout=15000)
    title = header.inner_text().strip()
    # Ensure article screenshots are loaded, even if lazily loaded.
    missing = page.evaluate("""async () => {
        const imgs = [...document.querySelectorAll('#content img')];
        for (const i of imgs) i.loading = 'eager';
        await Promise.race([
            Promise.all(imgs.map(i => i.decode().catch(() => {}))),
            new Promise(resolve => setTimeout(resolve, 30000))
        ]);
        return imgs.filter(i => !i.complete || !i.naturalWidth).length;
    }""")
    page.emulate_media(media="print")
    page.add_style_tag(content="""
      html, body, main, #content {
        height: auto !important;
        max-height: none !important;
        overflow: visible !important;
      }
      #content {
        max-width: none !important;
        width: auto !important;
        margin: 0 !important;
      }
      header, #content nav { display: none !important; }
      #content img { max-width: 100% !important; height: auto !important; }
      #content h1, #content h2, #content h3 { break-after: avoid; }
    """)
    temp = destination.with_suffix(".part.pdf")
    try:
        page.pdf(path=str(temp), format="A4", print_background=True,
                 margin={"top": "12mm", "bottom": "12mm", "left": "12mm", "right": "12mm"})
        from pypdf import PdfReader
        if not PdfReader(temp).pages:
            raise RuntimeError("Vytvořené PDF je prázdné.")
        temp.replace(destination)
    finally:
        if temp.exists():
            temp.unlink()
    return title, missing


def launch_browser(playwright, executable=None):
    if executable:
        return playwright.chromium.launch(executable_path=executable, headless=True)
    # Windows usually already has Edge. Use the installed browser without
    # requiring the user to download a second one.
    errors = []
    channels = ["msedge", "chrome", None] if sys.platform == "win32" else [None]
    for channel in channels:
        try:
            opts = {"headless": True}
            if channel:
                opts["channel"] = channel
            return playwright.chromium.launch(**opts)
        except Exception as exc:
            errors.append(f"{channel or 'chromium'}: {exc}")
    raise RuntimeError("Nelze spustit Edge, Chrome ani Chromium. "
                       "Zkuste: python -m playwright install chromium. "
                       + " | ".join(errors)[:700])


def merge_pdfs(entries: list[tuple[Path, str]], output: Path) -> None:
    from pypdf import PdfWriter
    writer = PdfWriter()
    try:
        for pdf, title in entries:
            writer.append(str(pdf), outline_item=title, import_outline=False)
        writer.add_metadata({"/Title": "EduPage – návody", "/Subject": "Nápověda EduPage"})
        temp = output.with_suffix(".part.pdf")
        try:
            writer.write(str(temp))
            temp.replace(output)
        finally:
            if temp.exists():
                temp.unlink()
    finally:
        writer.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("url", nargs="?", help="Adresa sekce nápovědy EduPage")
    ap.add_argument("--output", type=Path, help="Výstupní složka (výchozí: vedle skriptu)")
    ap.add_argument("--limit", type=int, help="Volitelný limit pro zkušební stažení")
    ap.add_argument("--list-only", action="store_true", help="Pouze vypsat nalezené články")
    ap.add_argument("--browser-executable", help=argparse.SUPPRESS)
    args = ap.parse_args()
    entered = args.url or input(f"Adresa sekce EduPage (Enter = {DEFAULT}): ").strip() or DEFAULT
    url, scope = normalize_section(entered)
    articles = discover(fetch_section(url), url, scope)
    print(f"Nalezeno {len(articles)} jedinečných návodů.", flush=True)
    if not articles:
        print("Žádné články. Zkontrolujte, zda URL vede na seznam návodů.")
        return 1
    if args.list_only:
        for i, (_, title, link) in enumerate(articles, 1):
            print(f"{i:03d}. {title} — {link}")
        return 0
    if args.limit is not None:
        if args.limit < 1:
            raise ValueError("Limit musí být kladný.")
        articles = articles[:args.limit]
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
    base = args.output if args.output else Path(__file__).resolve().parent / "Vystup"
    folder = base / f"EduPage_{scope.replace('/', '_')}_{stamp}"
    separate = folder / "Jednotlive_navody"
    separate.mkdir(parents=True, exist_ok=False)
    print(f"Výstup: {folder}", flush=True)
    from playwright.sync_api import sync_playwright
    entries: list[tuple[Path, str]] = []
    errors = 0
    warnings = 0
    with (folder / "Seznam_navodu.csv").open("w", encoding="utf-8-sig", newline="") as report:
        log = csv.writer(report, delimiter=";")
        log.writerow(["Pořadí", "ID", "Název", "URL", "Soubor", "Stav", "Poznámka"])
        with sync_playwright() as p:
            browser = launch_browser(p, args.browser_executable)
            context = browser.new_context(viewport={"width": 1120, "height": 800}, locale="cs-CZ")
            page = context.new_page()
            try:
                for i, (article_id, name, link) in enumerate(articles, 1):
                    print(f"[{i}/{len(articles)}] {name}", flush=True)
                    pdf = separate / filename(name, i, article_id)
                    exception = ""
                    for attempt in (1, 2):
                        try:
                            title, missing = render(page, link, pdf)
                            entries.append((pdf, title))
                            note = f"Nenačtené obrázky: {missing}" if missing else ""
                            if missing:
                                warnings += 1
                                print("  POZOR: " + note, flush=True)
                            log.writerow([i, article_id, title, link, pdf.name,
                                          "VAROVÁNÍ" if missing else "OK", note])
                            break
                        except Exception as exc:
                            exception = str(exc).replace("\n", " ")[:500]
                            if attempt == 1:
                                print("  Opakuji po chybě...", flush=True)
                                time.sleep(2)
                    else:
                        errors += 1
                        log.writerow([i, article_id, name, link, "", "CHYBA", exception])
                        print("  CHYBA: " + exception, flush=True)
                    report.flush()
                    time.sleep(0.35)
            finally:
                browser.close()
        if entries:
            print("Slučuji PDF a vytvářím záložky...", flush=True)
            merge_pdfs(entries, folder / "EduPage_prirucka.pdf")
    print(f"Hotovo: {len(entries)}/{len(articles)} PDF; chyb: {errors}; varování: {warnings}.")
    print(f"Složka s výsledky: {folder}")
    if errors or warnings:
        print("Zkontrolujte Seznam_navodu.csv; příručka může být neúplná.")
    return 1 if errors or warnings or not entries else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nPřerušeno uživatelem. Již vytvořené soubory zůstaly ve výstupní složce.")
        raise SystemExit(130)
    except Exception as exc:
        print(f"CHYBA: {exc}", file=sys.stderr)
        raise SystemExit(1)
