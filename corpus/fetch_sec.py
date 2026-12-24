"""Download the original 10-K HTML filings from SEC EDGAR. Needs SEC_CONTACT in .env."""
import json, os, pathlib, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
RAW = ROOT / "raw"
COMPANIES = {"Apple": 320193, "Microsoft": 789019, "Alphabet": 1652044}
YEARS = {"2021", "2022"}


def contact() -> str:
    if os.environ.get("SEC_CONTACT"):
        return os.environ["SEC_CONTACT"]
    for line in (ROOT.parent / ".env").read_text().splitlines():
        if line.startswith("SEC_CONTACT=") and line.split("=", 1)[1].strip():
            return line.split("=", 1)[1].strip()
    raise SystemExit("Set SEC_CONTACT in .env first")


def get(url: str) -> bytes:
    time.sleep(0.5)
    req = urllib.request.Request(url, headers={"User-Agent": f"docqa-assessment {contact()}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def main() -> None:
    RAW.mkdir(exist_ok=True)
    out = []
    for name, cik in COMPANIES.items():
        sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
        batches = [sub["filings"]["recent"]]
        for f in sub["filings"].get("files", []):
            if f["filingFrom"] <= "2023-01-01" and f["filingTo"] >= "2021-06-01":
                batches.append(json.loads(get("https://data.sec.gov/submissions/" + f["name"])))
        for b in batches:
            for form, acc, doc, rep in zip(b["form"], b["accessionNumber"], b["primaryDocument"], b["reportDate"]):
                if form != "10-K" or rep[:4] not in YEARS:
                    continue
                url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}"
                path = RAW / f"{name}_10-K_FY{rep[:4]}.html"
                if not path.exists():
                    path.write_bytes(get(url))
                out.append({"company": name, "fiscal_year": int(rep[:4]), "period_end": rep, "url": url, "html": path.name})
                print(name, rep, path.stat().st_size, url)
    (RAW / "filings.json").write_text(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
