"""Signs the scripts in. Uses MARCEL_EMAIL and MARCEL_PASSWORD from the environment or .env, and creates the account the first time."""
import http.cookiejar, json, os, pathlib, sys, urllib.error, urllib.request


def sign_in(base: str) -> urllib.request.OpenerDirector:
    env = pathlib.Path(__file__).resolve().parent.parent / ".env"
    saved = dict(x.split("=", 1) for x in env.read_text(encoding="utf-8").splitlines() if "=" in x and not x.startswith("#")) if env.exists() else {}
    email, password = (os.environ.get(k) or saved.get(k, "").strip() for k in ("MARCEL_EMAIL", "MARCEL_PASSWORD"))
    if not email or not password:
        sys.exit("Set MARCEL_EMAIL and MARCEL_PASSWORD in .env. The account is created if it does not exist.")
    web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    why = ""
    for path, body in (("login", {}), ("signup", {"name": "Scripts"}), ("login", {})):
        try:
            web.open(urllib.request.Request(f"{base}/api/auth/{path}", json.dumps({"email": email, "password": password, **body}).encode(), {"content-type": "application/json"}), timeout=60)
            if path == "login":
                return web
        except urllib.error.HTTPError as e:
            why = e.read().decode()
            if e.code not in (401, 409):
                break
    sys.exit(f"Could not sign in as {email}: {why}")
