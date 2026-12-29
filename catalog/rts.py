"""Write a self-contained simplified YML. This module has no network operations."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from .store import hierarchy, selection, stamp


def rub(n):
    return f"{n//100}.{n%100:02d}"


def identifier(source, sku):
    # Stable for the same source and SKU, including leading zeroes.
    raw = f"{source}-{sku}"
    if re.fullmatch(r"[0-9]+-[A-Za-z0-9_-]+", raw) and len(raw) <= 20:
        return raw
    return "x" + hashlib.sha256(raw.encode()).hexdigest()[:19]


ZONES = {"crimea":"Республика Крым и Севастополь", "south":"Запорожская и Херсонская области"}


def offer(sid, row, category_id, zone):
    # Separate IDs so importing a second list cannot update a first-list price by ID.
    price = row["price"]
    if zone == "south":
        price += row["fee"]
        sid = "2"+str(sid).zfill(8)
    el = ET.Element("offer", id=identifier(sid, row["sku"]), available="true")
    for tag, value in (
        ("price", rub(price)), ("currencyId", "RUR"), ("categoryId", str(category_id)),
        ("picture", row["photo"] or row["store_photo"]), ("name", row["title"]), ("vendor", row["brand"]),
        ("vendorCode", row["part"]), ("description", row["description"]),
    ):
        if value:
            ET.SubElement(el, tag).text = value
    if row["unit"]:
        ET.SubElement(el, "param", name="Единица измерения").text = row["unit"]
    return ET.tostring(el, encoding="unicode")


def validate(path):
    ids, categories = set(), set()
    for _, node in ET.iterparse(path):
        if node.tag == "category":
            categories.add(node.get("id"))
        elif node.tag == "offer":
            key = node.get("id")
            if not key or key in ids or node.findtext("categoryId") not in categories:
                raise ValueError("Повтор ID или неизвестная категория.")
            if not node.findtext("name") or not re.fullmatch(r"\d+\.\d\d", node.findtext("price", "")):
                raise ValueError("Нет названия или цены.")
            ids.add(key)
            node.clear()
    if not ids:
        raise ValueError("В выбранной группе нет доступных товаров с ценой.")
    return len(ids)


def build(db, src, folder, filters, sample=False, zone="crimea"):
    """Build a versioned local artifact for inspection, never replace a public feed."""
    sid = src["id"]
    if zone not in ZONES:
        raise ValueError("Выберите регион.")
    if not sample and not (src["shop"] and src["company"]):
        raise ValueError("В настройках укажите название магазина и продавца.")
    if filters.get("status", "") not in ("", "ready"):
        raise ValueError("Снимите фильтр проблемных позиций.")
    where, args = selection(sid, {**filters, "status": "ready"})
    if zone == "south":
        where += " AND fee IS NOT NULL"
    sql = f"""SELECT p.*, (SELECT picture FROM comparisons c WHERE c.sku=p.sku AND c.batch=p.batch
               AND ?='https://climat-simf.ru') AS store_photo FROM delivery p WHERE {where} ORDER BY line"""
    if sample:
        sql += " LIMIT 10"
    paths = {part for r in db.execute(f"SELECT DISTINCT category FROM delivery WHERE {where}", args)
             for part in hierarchy(r[0])}
    cat = {r["name"]: r["id"] for r in db.execute("SELECT * FROM categories") if r["name"] in paths}
    now = stamp()
    label = json.dumps(dict(filters, sample=sample, zone=zone), ensure_ascii=False)
    eid = db.execute("INSERT INTO exports(source,batch,rev,stamp,section) VALUES(?,?,?,?,?)",
                     (sid, src["current"], src["rev"], now, label)).lastrowid
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    tag = "sample" if sample else "rts"
    segment = "krym-sevastopol" if zone=="crimea" else "zaporozhye-kherson"
    filename = f"{tag}-{segment}-{sid}-{eid:05}.yml"
    with tempfile.NamedTemporaryFile("w", dir=folder, encoding="utf-8", delete=False) as out:
        tmp = Path(out.name)
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
            f.write(f'<yml_catalog date="{now[:16].replace("T", " ")}">\n<shop>\n')
            shop = src["shop"] if not sample else "Тестовый каталог"
            company = src["company"] if not sample else "Только для проверки"
            f.write(f"<name>{escape(shop)}</name>\n<company>{escape(company)}</company>\n")
            if src["url"]:
                f.write("<url>" + escape(src["url"]) + "</url>\n")
            f.write('<currencies><currency id="RUR" rate="1"/></currencies>\n<categories>\n')
            for path in sorted(cat):
                parent, sep, title = path.rpartition(" / ")
                attr = f' parentId="{cat[parent]}"' if sep else ""
                f.write(f'<category id="{cat[path]}"{attr}>{escape(title)}</category>\n')
            f.write("</categories>\n<offers>\n")
            for row in db.execute(sql, [src["url"].rstrip("/"),*args]):
                f.write(offer(sid, row, cat[row["category"]], zone) + "\n")
            f.write("</offers>\n</shop>\n</yml_catalog>\n")
        count = validate(tmp)
        checksum = hashlib.sha256(tmp.read_bytes()).hexdigest()
        db.execute("UPDATE exports SET count=?,filename=?,checksum=? WHERE id=?",
                   (count, filename, checksum, eid))
        os.replace(tmp, folder/filename)
        return eid, filename, count
    finally:
        tmp.unlink(missing_ok=True)
