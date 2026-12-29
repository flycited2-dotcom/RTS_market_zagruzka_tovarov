import json
import re
import secrets
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

from flask import Flask, abort, jsonify, render_template, request, send_from_directory
from openpyxl.utils.exceptions import InvalidFileException
from xlrd.biffh import XLRDError

from . import rts, shop, review
from .store import HOME, clean, database, ingest, init, selection, source_by_id


def hundredths(v, maximum):
    v = str(v).strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,8}(\.\d{1,2})?", v):
        raise ValueError("Укажите положительное число или ноль, до двух знаков после запятой.")
    a, _, b = v.partition(".")
    n = int(a)*100 + int(b.ljust(2, "0"))
    if n > maximum:
        raise ValueError(f"Допустимый максимум {maximum/100:g}.")
    return n


def rows(db, sql, args=()):
    return [dict(r) for r in db.execute(sql, args)]


def update_settings(db, sid, data):
    vals = [clean(data.get(key)) for key in ("shop", "company", "url", "region")]
    if any(len(s) > 400 for s in vals):
        raise ValueError("Слишком длинное название, адрес или регион.")
    if vals[2]:
        parsed = urlsplit(vals[2])
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.query:
            raise ValueError("Введите адрес сайта с https:// без пароля и параметров.")
    stars = int(data["stars"])
    if stars not in range(4):
        raise ValueError("Проверьте правило наличия.")
    markup = hundredths(data["markup"], 100000) if data["markup"] != "" else None
    overhead = hundredths(data["overhead"], 1000000000)
    if "freight" in data:
        rates = [hundredths(data["freight"][k],100000000) for k in ("compact","medium","large")]
        if any(n%100 for n in rates) or rates!=sorted(rates):
            raise ValueError("Укажите тарифы в целых рублях по возрастанию.")
        db.execute("INSERT OR REPLACE INTO freight VALUES(?,?,?,?)", (sid,*rates))
    db.execute("""UPDATE sources SET shop=?, company=?, url=?,region=?,markup=?,overhead=?,stars=?
        WHERE id=?""", (*vals, markup, overhead, stars, sid))
    db.execute("DELETE FROM margins WHERE source=?", (sid,))
    for section, rate in data["margins"].items():
        if rate != "":
            db.execute("INSERT INTO margins VALUES(?,?,?)", (sid, section, hundredths(rate, 100000)))


def create_app(root=HOME):
    root = Path(root).resolve()
    init(root)
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=64*1024*1024, TRUSTED_HOSTS=["127.0.0.1", "localhost"])
    csrf = secrets.token_urlsafe(32)

    @app.before_request
    def guard():
        if request.method == "POST" and request.headers.get("X-Catalog") != csrf:
            abort(403)

    @app.after_request
    def secure(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
        return response

    @app.errorhandler(ValueError)
    def invalid(e):
        return jsonify(error=str(e)), 400

    @app.errorhandler(413)
    def too_big(e):
        return jsonify(error="Файл больше 64 МБ."), 413

    @app.get("/")
    def home():
        return render_template("index.html", token=csrf)

    @app.get("/api/sources")
    def sources():
        with database(root) as db:
            return jsonify(rows(db, "SELECT id,name FROM sources ORDER BY id"))

    @app.post("/api/import")
    def upload():
        f = request.files["file"]
        name = Path(f.filename).name
        with TemporaryDirectory(dir=root) as folder:
            path = Path(folder) / ("upload" + Path(name).suffix)
            f.save(path)
            try:
                with database(root) as db:
                    sid, changed = ingest(db, path, request.form["source"], name)
            except (BadZipFile, ParseError, XLRDError, InvalidFileException, KeyError, OSError) as exc:
                raise ValueError("Не удалось прочитать прайс. Проверьте формат и пароль файла.") from exc
        return jsonify(id=sid, changed=changed)

    @lru_cache(maxsize=12)
    def summary(sid, rev):
        with database(root) as db:
            db.execute("BEGIN")
            src = source_by_id(db, sid, rev)
            problems = dict(db.execute("SELECT issue,count(*) FROM products WHERE source=? GROUP BY issue", (sid,)))
            groups = dict(db.execute("SELECT section,count(*) FROM items WHERE batch=? GROUP BY section ORDER BY count(*) DESC",
                                     (src["current"],)))
            margins = dict(db.execute("SELECT section,markup FROM margins WHERE source=?", (sid,)))
            picked = db.execute("SELECT count(*) FROM picks WHERE source=?", (sid,)).fetchone()[0]
            eligible = db.execute("""SELECT count(*) FROM products WHERE source=? AND issue=''
                AND sku IN (SELECT sku FROM picks WHERE source=?)""", (sid, sid)).fetchone()[0]
            history = rows(db, "SELECT * FROM batches WHERE source=? ORDER BY id DESC LIMIT 20", (sid,))
            freight = db.execute("SELECT compact,medium,large FROM freight WHERE source=?", (sid,)).fetchone()
            tariffs = dict(freight) if freight else dict(compact=200000,medium=500000,large=1000000)
            south = db.execute("""SELECT count(*) FROM delivery WHERE source=? AND issue='' AND fee IS NOT NULL
                AND sku IN (SELECT sku FROM picks WHERE source=?)""",(sid,sid)).fetchone()[0]
            check = rows(db, """SELECT state,count(*) AS n,max(updated) AS updated,max(checked) AS checked,
                sum(picture!='') AS photos FROM comparisons WHERE batch=? AND sku IN
                (SELECT sku FROM picks WHERE source=?) GROUP BY state""", (src["current"],sid))
            return dict(src=dict(src), groups=groups, issues=problems, margins=margins, picked=picked,
                        eligible=eligible, south=south, freight=tariffs, history=history, checks=check)

    @app.get("/api/<int:sid>/info")
    def info(sid):
        with database(root) as db:
            rev = source_by_id(db, sid)["rev"]
            files = rows(db, "SELECT * FROM exports WHERE source=? ORDER BY id DESC LIMIT 30", (sid,))
            for f in files:
                f["zone"] = rts.ZONES.get(json.loads(f["section"]).get("zone"),"Черновик без региона")
        return jsonify(**summary(sid, rev), files=files)

    @app.get("/api/<int:sid>/items")
    def items(sid):
        where, args = selection(sid, request.args)
        page = max(1, request.args.get("page", 1, type=int))
        sort = {"price": "price IS NULL,price,line", "expensive": "price DESC,line",
                "stock": "available,line"}.get(request.args.get("sort"), "line")
        with database(root) as db:
            db.execute("BEGIN")
            src = source_by_id(db, sid, request.args["rev"])
            total = db.execute(f"SELECT count(*) FROM delivery WHERE {where}", args).fetchone()[0]
            result = rows(db, f"""SELECT line,sku,title,brand,part,category,stock,cost,price,issue,rate,raw_cost,kind,fee,
                (SELECT state FROM comparisons WHERE batch=p.batch AND sku=p.sku) AS site,
                (SELECT link FROM comparisons WHERE batch=p.batch AND sku=p.sku) AS link,
                sku IN (SELECT sku FROM picks WHERE source=?) AS picked,
                (SELECT old.cost FROM items old WHERE old.batch=(SELECT previous FROM batches WHERE id=?)
                 AND old.sku=p.sku LIMIT 1) AS previous
                FROM delivery p WHERE {where} ORDER BY {sort} LIMIT 50 OFFSET ?""",
                [sid, src["current"], *args, (page-1)*50])
            gone = []
            if request.args.get("picked"):
                gone = [r[0] for r in db.execute("""SELECT sku FROM picks p WHERE source=?
                     AND NOT EXISTS(SELECT 1 FROM items WHERE batch=? AND sku=p.sku)""", (sid,src["current"]))]
        return jsonify(rows=result, total=total, gone=gone)

    @app.post("/api/<int:sid>/<action>")
    def modify(sid, action):
        data = request.get_json()
        with database(root) as db:
            if action == "compare":
                return jsonify(total=shop.compare(db,sid,data["rev"]))
            db.execute("BEGIN IMMEDIATE")
            src = source_by_id(db, sid, data["rev"])
            if action == "export":
                zone = data.get("zone","crimea")
                available = summary(sid, src["rev"])["south" if zone=="south" else "eligible"]
                if not available or available != int(data["count"]):
                    raise ValueError("Количество изменилось. Обновите список.")
                eid, name, count = rts.build(db, src, root/"exports", {"picked": True},zone=zone)
                if count != available:
                    raise ValueError("Проверьте дубликаты в подборке.")
                return jsonify(id=eid, filename=name, count=count)
            if action == "settings":
                update_settings(db, sid, data)
            elif action == "size":
                kind = data["kind"]
                keys = set(data["skus"])
                if not keys or len(keys)>5000 or kind not in ("","compact","medium","large"):
                    raise ValueError("Проверьте размер и список артикулов.")
                if kind:
                    db.executemany("""INSERT OR REPLACE INTO sizes
                        SELECT ?,sku,? FROM items WHERE batch=? AND sku=? AND sku!=''""",
                        [(sid,kind,src["current"],k) for k in keys])
                else:
                    db.executemany("DELETE FROM sizes WHERE source=? AND sku=?",[(sid,k) for k in keys])
            elif action == "pick" or action == "hide":
                table = "picks" if action == "pick" else "hidden"
                keys = set(data["skus"])
                if len(keys) > 5000 or "" in keys:
                    raise ValueError("Выберите от 1 до 5000 артикулов.")
                if data["add"]:
                    db.executemany(f"""INSERT OR IGNORE INTO {table}
                        SELECT ?,sku FROM items WHERE batch=? AND sku=?""",
                        [(sid, src["current"], k) for k in keys])
                else:
                    db.executemany(f"DELETE FROM {table} WHERE source=? AND sku=?", [(sid,k) for k in keys])
            elif action == "rollback":
                batch_id = int(data["batch"])
                if not db.execute("SELECT 1 FROM batches WHERE source=? AND id=?", (sid,batch_id)).fetchone():
                    raise ValueError("Нет такого импорта.")
                db.execute("UPDATE sources SET current=? WHERE id=?", (batch_id,sid))
            else:
                abort(404)
            db.execute("UPDATE sources SET rev=rev+1 WHERE id=?", (sid,))
        return jsonify(ok=True)

    @app.get("/files/<int:eid>")
    def download(eid):
        with database(root) as db:
            row = db.execute("SELECT filename FROM exports WHERE id=?", (eid,)).fetchone()
            if not row:
                abort(404)
            return send_from_directory(root/"exports", row[0], as_attachment=True)

    @app.post("/api/<int:sid>/review")
    def generate_report(sid):
        with database(root) as db:
            db.execute("BEGIN")
            src = source_by_id(db,sid,request.get_json()["rev"])
            name = f"source-{sid}-v{src['rev']}.html"
            review.write(db,src,root/"reviews"/name)
            return send_from_directory(root/"reviews",name,as_attachment=True)

    return app
