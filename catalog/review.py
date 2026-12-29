"""A portable internal price comparison. Never put this in the public YML directory."""
import os
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

from .store import stamp

SIZES = {"compact":"Компактный","medium":"Средний","large":"Крупный",None:"Не выбран"}


def rub(n):
    if n is None:
        return "—"
    return f"{n/100:,.2f}".replace(","," ").replace(".",",").removesuffix(",00") + " ₽"


def write(db, src, path):
    sid = src["id"]
    products = db.execute("""SELECT p.*, c.state, c.updated
        FROM delivery p LEFT JOIN comparisons c ON p.batch=c.batch AND p.sku=c.sku
        WHERE p.source=? AND p.sku IN (SELECT sku FROM picks WHERE source=?)
        ORDER BY p.kind,p.price,p.sku""", (sid,sid)).fetchall()
    batch = db.execute("SELECT filename FROM batches WHERE id=?", (src["current"],)).fetchone()
    missing = db.execute("""SELECT sku FROM picks WHERE source=? AND sku NOT IN
                (SELECT sku FROM items WHERE batch=?)""",(sid,src["current"])).fetchall()
    ready = sum(not r["issue"] for r in products)
    south = sum(not r["issue"] and r["fee"] is not None for r in products)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile("w",encoding="utf-8",dir=path.parent,delete=False) as out:
        out.write(f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<title>Каталог · Сверка цен</title>
<style>
body{{margin:3vw auto;padding:0 3vw;max-width:1450px;background:#f5f8fa;color:#153245;font:15px/1.45 Segoe UI,sans-serif}}
small,p{{color:#536b7d}}table{{border-collapse:collapse;width:100%;font-size:14px;background:white}}
td,th{{padding:13px;border-bottom:1px solid #dfe5eb;text-align:left}}td:not(:first-child){{white-space:nowrap;font-variant-numeric:tabular-nums}}
th{{background:#163749;color:white;position:sticky;top:0}}b{{color:#006656}}em{{color:#9e4800;font-style:normal}}
tr{{break-inside:avoid}}@media print{{body{{padding:0}}td,th{{font-size:10px;padding:5px}}th{{color:black}}}}
</style>
<small>ВНУТРЕННИЙ ОТЧЁТ · СОДЕРЖИТ ЗАКУПОЧНЫЕ ЦЕНЫ · {stamp()[:16].replace('T',' ')} МСК</small>
<h1>{escape(src['shop'])} · Сверка цен по регионам</h1>
<p>{escape(src['company'])} · {escape(batch[0])} · версия {src['rev']}</p>
<p>Крым и Севастополь — {ready} поз. с включённой доставкой. Запорожская и Херсонская области — {south} поз.
Вторая цена включает доставку за единицу сверх первой цены. Габариты требуют проверки. Налог отдельно не добавлен.</p>
<p>Для наличия использован прайс. В последнем столбце приведена отдельная сверка по сайту магазина.</p>
<table><thead><tr><th>Товар</th><th>Закупка</th><th>Крым и<br>Севастополь</th><th>Доставка</th><th>Запорожская и<br>Херсонская обл.</th><th>Сайт</th></tr></thead><tbody>""")
        for r in products:
            base = None if r["issue"] else r["price"]
            other = base+r["fee"] if base is not None and r["fee"] is not None else None
            out.write(f"""<tr><td>{escape(r['title'])}<br><small>№ {escape(r['sku'])} · {escape(r['stock'])}
            · {escape(r['part'])}</small> <em>{escape(r['issue'])}</em></td>
            <td>{rub(r['cost'])}</td><td><b>{rub(base)}</b></td><td>{rub(r['fee'])}<br><small>{SIZES[r['kind']]}</small></td>
            <td><b>{rub(other)}</b></td><td>{escape(r['state'] or 'Не сверено')}<br><small>{escape(r['updated'] or '')}</small></td></tr>""")
        out.write("</tbody></table>")
        if missing:
            out.write("<p>Отсутствуют в этом прайсе — "+", ".join(escape(r[0]) for r in missing)+"</p>")
        out.write("</html>")
    os.replace(out.name,path)
