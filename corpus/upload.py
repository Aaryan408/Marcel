"""Upload every prepared PDF. Safe to run twice: identical files are recognised."""
import json, pathlib, sys, urllib.request, uuid

from session import sign_in

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
WEB = sign_in(BASE)
DIR = pathlib.Path(__file__).resolve().parent.parent / "data" / "corpus"
ORDER = ["Northwind", "Apple_10-K_FY2022", "Microsoft_10-K_FY2022", "Alphabet_10-K_FY2022", "DocVQA"]
files = sorted(DIR.glob("*.pdf"), key=lambda p: (next((i for i, o in enumerate(ORDER) if p.name.startswith(o)), 99), p.name))
for p in files:
    b = uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{p.name}"\r\nContent-Type: application/pdf\r\n\r\n').encode() + p.read_bytes() + f"\r\n--{b}--\r\n".encode()
    r = json.load(WEB.open(urllib.request.Request(f"{BASE}/api/documents?shared=true", body, {"Content-Type": f"multipart/form-data; boundary={b}"}), timeout=120))
    print(p.name, r["document"]["page_count"], "pages", "queued" if r["created"] else "already uploaded")
