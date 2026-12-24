"""Print the downloaded filings to PDF with headless Chrome or Edge."""
import base64, json, mimetypes, os, pathlib, re, subprocess, tempfile

from fetch_sec import get

ROOT = pathlib.Path(__file__).resolve().parent
RAW, OUT = ROOT / "raw", ROOT.parent / "data" / "corpus"
BROWSERS = [os.environ.get("CHROME", ""), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"]


def with_pictures(html: str, folder: str) -> str:
    """Put the filing's pictures inside the page. SEC refuses them to a browser that does not say who is asking, and the PDF would show empty boxes."""
    def inline(m):
        path = RAW / m[2].rsplit("/", 1)[-1]
        if not path.exists():
            path.write_bytes(get(f"{folder}/{m[2]}"))
        return f"{m[1]}data:{mimetypes.guess_type(path.name)[0]};base64,{base64.b64encode(path.read_bytes()).decode()}{m[3]}"
    return re.sub(r'(<img[^>]*?src=")(?!data:|https?:)([^"]+)(")', inline, html, flags=re.I)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    browser = next(b for b in BROWSERS if b and pathlib.Path(b).exists())
    for f in json.loads((RAW / "filings.json").read_text()):
        src, dst = RAW / f["html"], OUT / (pathlib.Path(f["html"]).stem + ".pdf")
        if dst.exists():
            continue
        html = src.read_text(encoding="utf-8", errors="replace")
        folder = f["url"].rsplit("/", 1)[0]
        html = with_pictures(html, folder)
        i = html.lower().find("<head>")
        base = f'<base href="{folder}/">'
        html = html[: i + 6] + base + html[i + 6:] if i >= 0 else base + html
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            page = pathlib.Path(tmp) / "f.html"
            page.write_text(html, encoding="utf-8")
            subprocess.run([browser, "--headless=new", "--disable-gpu", f"--user-data-dir={tmp}/p", "--no-pdf-header-footer",
                            "--virtual-time-budget=20000", f"--print-to-pdf={dst}", page.as_uri()], check=True, timeout=240, capture_output=True)
        print(dst.name, dst.stat().st_size)


if __name__ == "__main__":
    main()
