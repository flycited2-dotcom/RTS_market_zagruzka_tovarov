import hashlib
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .reader import records, clean

HOME = Path(__file__).resolve().parents[1] / "catalog-data"
MSK = timezone(timedelta(hours=3))
SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
 id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, current INTEGER, rev INTEGER DEFAULT 0,
 markup INTEGER, overhead INTEGER DEFAULT 0, stars INTEGER DEFAULT 0,
 shop TEXT DEFAULT '', company TEXT DEFAULT '', url TEXT DEFAULT '', region TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS batches(
 id INTEGER PRIMARY KEY, source INTEGER REFERENCES sources, filename TEXT, stamp TEXT,
 digest TEXT, total INTEGER, added INTEGER, changed INTEGER, removed INTEGER, previous INTEGER);
CREATE TABLE IF NOT EXISTS items(
 batch INTEGER REFERENCES batches, line INTEGER, sku TEXT, title TEXT, brand TEXT, part TEXT,
 section TEXT, category TEXT, stock TEXT, cost INTEGER, raw_cost TEXT,
 description TEXT, photo TEXT, unit TEXT, search TEXT, problem TEXT, available INTEGER,
 PRIMARY KEY(batch,line));
CREATE INDEX IF NOT EXISTS by_sku ON items(batch,sku);
CREATE INDEX IF NOT EXISTS by_section ON items(batch,section);
CREATE TABLE IF NOT EXISTS hidden(source INTEGER,sku TEXT,PRIMARY KEY(source,sku));
CREATE TABLE IF NOT EXISTS picks(source INTEGER,sku TEXT,PRIMARY KEY(source,sku));
CREATE TABLE IF NOT EXISTS freight(source INTEGER PRIMARY KEY,
 compact INTEGER DEFAULT 200000, medium INTEGER DEFAULT 500000, large INTEGER DEFAULT 1000000);
CREATE TABLE IF NOT EXISTS sizes(source INTEGER,sku TEXT,kind TEXT CHECK(kind IN ('compact','medium','large')),
 PRIMARY KEY(source,sku));
CREATE TABLE IF NOT EXISTS comparisons(batch INTEGER,sku TEXT,state TEXT,link TEXT,updated TEXT,
 picture TEXT,checked TEXT,PRIMARY KEY(batch,sku));
CREATE TABLE IF NOT EXISTS margins(source INTEGER,section TEXT,markup INTEGER,PRIMARY KEY(source,section));
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS exports(id INTEGER PRIMARY KEY, source INTEGER,batch INTEGER,rev INTEGER,
 stamp TEXT,section TEXT,count INTEGER,filename TEXT,checksum TEXT);
CREATE VIEW IF NOT EXISTS products AS
 SELECT i.*,s.id AS source,COALESCE(m.markup,s.markup) AS rate,
 ((i.cost+s.overhead)*(10000+COALESCE(m.markup,s.markup))+500000)/1000000*100 AS price,
 CASE WHEN h.sku IS NOT NULL THEN 'Исключено вручную'
 WHEN i.problem!='' THEN i.problem
 WHEN i.available<0 AND (s.stars=0 OR -i.available<s.stars) THEN 'Проверить наличие'
 WHEN COALESCE(m.markup,s.markup) IS NULL THEN 'Нет наценки'
 WHEN ((i.cost+s.overhead)*(10000+COALESCE(m.markup,s.markup))+500000)/1000000*100
        < i.cost+s.overhead THEN 'Проверить округление'
 WHEN ((i.cost+s.overhead)*(10000+COALESCE(m.markup,s.markup))+500000)/1000000=0 THEN 'Проверить округление'
 ELSE '' END AS issue
 FROM sources s JOIN items i ON i.batch=s.current
 LEFT JOIN hidden h ON h.source=s.id AND h.sku=i.sku
 LEFT JOIN margins m ON m.source=s.id AND m.section=i.section;
CREATE VIEW IF NOT EXISTS delivery AS
 SELECT p.*,sz.kind,
    CASE sz.kind WHEN 'compact' THEN coalesce(f.compact,200000)
      WHEN 'medium' THEN coalesce(f.medium,500000)
      WHEN 'large' THEN coalesce(f.large,1000000) END AS fee
 FROM products p
 LEFT JOIN sizes sz ON sz.source=p.source AND sz.sku=p.sku
 LEFT JOIN freight f ON f.source=p.source;
"""


def stamp():
    return datetime.now(MSK).isoformat(timespec="seconds")


@contextmanager
def database(root=HOME):
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(root / "catalog.sqlite", timeout=60)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    try:
        with db:
            yield db
    finally:
        db.close()


def init(root=HOME):
    with database(root) as db:
        db.executescript(SCHEMA)


def check(row):
    stock = row["stock"].casefold()
    if re.fullmatch(r"\*{1,3}", stock):
        qty = -len(stock)
    elif stock in ("да", "в наличии", "есть"):
        qty = 1
    elif re.fullmatch(r"\d{1,9}", stock):
        qty = int(stock)
    else:
        qty = 0
    if not row["sku"] or len(row["sku"]) > 120:
        issue = "Проверить артикул"
    elif not row["title"]:
        issue = "Нет названия"
    elif not row["cost"]:
        issue = "Цена по запросу" if "менеджер" in row["raw_cost"].casefold() else "Проверить цену"
    elif not qty:
        issue = "Нет в наличии" if stock in ("0", "нет", "нет в наличии") else "Неизвестный остаток"
    elif row["section"] == "Без категории":
        issue = "Нет категории"
    else:
        issue = ""
    return qty, issue


def prepared(path, batch):
    for row in records(path):
        row["batch"] = batch
        row["available"], row["problem"] = check(row)
        row["search"] = " ".join(row[k] for k in ("sku", "part", "title", "brand", "category")).casefold()
        yield row


def source_by_id(db, sid, rev=None):
    s = db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    if not s:
        raise ValueError("Источник не найден.")
    if rev is not None and str(s["rev"]) != str(rev):
        raise ValueError("Каталог изменился. Обновите страницу и заново проверьте выбор.")
    return s


def ingest(db, path, source, filename=None):
    source = clean(source)
    if not source or len(source) > 80:
        raise ValueError("Укажите название источника до 80 символов.")
    path = Path(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    db.execute("INSERT OR IGNORE INTO sources(name) VALUES (?)", (source,))
    s = db.execute("SELECT * FROM sources WHERE name=?", (source,)).fetchone()
    prev, sid = s["current"], s["id"]
    if db.execute("SELECT 1 FROM batches WHERE id=? AND digest=?", (prev, digest)).fetchone():
        return sid, False
    batch = db.execute("""INSERT INTO batches(source,filename,stamp,digest,previous)
        VALUES(?,?,?,?,?)""", (sid, filename or path.name, stamp(), digest, prev)).lastrowid
    db.executemany("""INSERT INTO items VALUES(:batch,:line,:sku,:title,:brand,:part,:section,:category,
        :stock,:cost,:raw_cost,:description,:photo,:unit,:search,:problem,:available)""", prepared(path, batch))
    total = db.execute("SELECT count(*) FROM items WHERE batch=?", (batch,)).fetchone()[0]
    if not total or not db.execute("""SELECT 1 FROM items WHERE batch=? AND cost IS NOT NULL
            AND sku!='' AND title!='' LIMIT 1""", (batch,)).fetchone():
        raise ValueError("Не найдено товаров с артикулом, названием и числовой ценой. Проверьте столбцы.")
    db.execute("""UPDATE items SET problem='Повтор артикула' WHERE batch=? AND sku IN
        (SELECT sku FROM items WHERE batch=? GROUP BY sku HAVING count(*)>1)""", (batch, batch))
    categories = [r[0] for r in db.execute("SELECT DISTINCT category FROM items WHERE batch=?", (batch,))]
    paths = {part for c in categories for part in hierarchy(c)}
    db.executemany("INSERT OR IGNORE INTO categories(name) VALUES (?)", [(p,) for p in sorted(paths)])
    added = missing_count(db, batch, prev)
    removed = missing_count(db, prev, batch)
    changed = db.execute("""SELECT count(*) FROM items a WHERE a.batch=? AND EXISTS
        (SELECT 1 FROM items b WHERE b.batch=? AND b.sku=a.sku
        AND (b.cost IS NOT a.cost OR b.stock!=a.stock))""", (batch, prev)).fetchone()[0]
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Исходный файл изменился во время чтения. Повторите импорт.")
    db.execute("UPDATE batches SET total=?,added=?,changed=?,removed=? WHERE id=?",
               (total, added, changed, removed, batch))
    db.execute("UPDATE sources SET current=?,rev=rev+1 WHERE id=?", (batch, sid))
    return sid, True


def hierarchy(c):
    parts = c.split(" / ")
    return [" / ".join(parts[:i+1]) for i in range(len(parts))]


def missing_count(db, a, b):
    return db.execute("""SELECT count(*) FROM items a WHERE a.batch=? AND NOT EXISTS
        (SELECT 1 FROM items b WHERE b.batch=? AND a.sku=b.sku)""", (a, b)).fetchone()[0]


def selection(sid, filters):
    where = ["source=?"]
    args = [sid]
    if filters.get("picked"):
        where.append("sku IN (SELECT sku FROM picks WHERE source=?)")
        args.append(sid)
    if filters.get("size") == "unknown":
        where.append("kind IS NULL")
    elif filters.get("size") in ("compact","medium","large"):
        where.append("kind=?")
        args.append(filters["size"])
    if filters.get("sized"):
        where.append("fee IS NOT NULL")
    if filters.get("stars") in ("1","2","3"):
        where.append("available<=?")
        args.append(-int(filters["stars"]))
    preset = filters.get("preset")
    if preset:
        if preset not in PRESETS:
            raise ValueError("Неизвестный раздел")
        where.append(PRESETS[preset])
    for key in ("section", "category", "brand"):
        if filters.get(key):
            where.append(key + "=?")
            args.append(filters[key])
    for term in clean(filters.get("q")).casefold().split()[:10]:
        where.append("instr(search,?)>0")
        args.append(term)
    if filters.get("status") == "ready":
        where.append("issue=''")
    elif filters.get("status") == "hold":
        where.append("issue!=''")
    elif filters.get("status"):
        where.append("issue=?")
        args.append(filters["status"])
    return " AND ".join(where), args


PRESETS = {
    "ups": """(category LIKE '% / ИБП и аксессуары' AND (search LIKE '%источник бесперебойного питания%'
       OR search LIKE '%источника бесперебойного питания%' OR title LIKE 'ИБП %')
       AND (title LIKE 'Источник %' OR title LIKE 'ИБП %' OR title LIKE 'Комплект %'))""",
    "inverter": """(category LIKE '% / ИБП и аксессуары' AND search LIKE '%инвертор%'
       AND search LIKE '%бесперебойного питания%')""",
    "stabilizer": """(title LIKE 'Стабилизатор напряжения %' OR title LIKE 'Стабилизатор %ВА %')""",
    "pc": "category LIKE '% / Компьютеры'",
    "monitor": "category LIKE '% / Мониторы'",
    "aio": "category LIKE '% / Моноблоки'",
    "printer": "category LIKE '% / Принтеры и МФУ'",
    "ink": "category LIKE '% / Расходные материалы для печати' AND title LIKE 'Картридж %'",
}
