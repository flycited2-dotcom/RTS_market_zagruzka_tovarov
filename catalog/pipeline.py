"""Explicit local jobs. Nothing here contacts an exchange or publishes files."""
from pathlib import Path
from . import review,rts
from .store import database,ingest,source_by_id


def draft(root,sid,price=None):
    """Refresh one source and build both regional drafts from the same revision."""
    root=Path(root)
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        src=source_by_id(db,sid)
        if price:
            ingest(db,price,src["name"])
            src=source_by_id(db,sid)
        path=root/"reviews"/f"source-{sid}-v{src['rev']}.html"
        review.write(db,src,path)
        print(path)
        # Repeated invocations on the same version reuse existing drafts.
        for zone in rts.ZONES:
            prev=db.execute("""SELECT filename FROM exports WHERE source=? AND rev=?
                AND json_extract(section,'$.zone')=? AND json_extract(section,'$.picked')=1
                AND json_extract(section,'$.sample')=0 ORDER BY id DESC LIMIT 1""",(sid,src["rev"],zone)).fetchone()
            if prev and (root/"exports"/prev[0]).exists():
                print(prev[0])
                continue
            extra=" AND fee IS NOT NULL" if zone=="south" else ""
            if not db.execute("""SELECT 1 FROM delivery WHERE source=? AND issue=''
                    AND sku IN (SELECT sku FROM picks WHERE source=?)"""+extra,(sid,sid)).fetchone():
                print("Нет позиций для выгрузки —",rts.ZONES[zone])
                continue
            _,name,n=rts.build(db,src,root/"exports",dict(picked=True),zone=zone)
            print(name,n)
