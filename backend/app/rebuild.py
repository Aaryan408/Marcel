"""Rebuild tables, facts and chunks after changing those rules, without reading any page again: python -m app.rebuild"""
from . import db
from .pipeline import advance, do_structure


def main() -> None:
    for d in db.rows("""SELECT * FROM documents d WHERE EXISTS (SELECT 1 FROM tasks WHERE document_id = d.id AND stage = 'structure' AND status = 'done')"""):
        save = do_structure({}, d)
        with db.tx() as c:
            c.execute("UPDATE documents SET status = 'processing' WHERE id = %s", (d["id"],))
            save(c)
        advance(d["id"])
        print("rebuilt", d["filename"], flush=True)


if __name__ == "__main__":
    main()
