"""Optional read-only cross-check against the public storefront. No costs, cookies or credentials."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .reader import clean
from .store import source_by_id, stamp

SITE = "https://climat-simf.ru"


def fetch(skus):
    url = SITE + "/api/catalog/products-by-sku?sku=" + ",".join(skus)
    try:
        with urlopen(url, timeout=12) as res:
            products = json.loads(res.read(8_000_000))["products"]
    except (URLError, OSError, KeyError, ValueError) as err:
        raise ValueError("Магазин не ответил. Предыдущая сверка сохранена.") from err
    if not isinstance(products, list) or not products:
        raise ValueError("Сайт вернул пустой ответ. Предыдущая сверка сохранена.")
    return {str(p["sku"]): p for p in products if str(p.get("sku")) in skus}


def verify_photo(url):
    if not url:
        return ""
    try:
        with urlopen(Request(url, method="HEAD"), timeout=6) as res:
            if res.headers.get_content_type() in ("image/jpeg", "image/png", "image/webp"):
                return url
    except (URLError, OSError):
        pass
    return ""


def compare(db, sid, rev, loader=fetch, photo=verify_photo):
    src = source_by_id(db, sid, rev)
    if src["url"].rstrip("/") != SITE:
        raise ValueError("Сверка доступна только для https://climat-simf.ru/")
    keys = dict(db.execute("""SELECT sku,part FROM items WHERE batch=? AND sku IN
         (SELECT sku FROM picks WHERE source=?) AND problem!='Повтор артикула'""", (src["current"],sid)))
    nums = [k for k in keys if re.fullmatch(r"[1-9]\d{0,8}", k)]
    if not nums or len(nums)>500:
        raise ValueError("Для сверки выберите от 1 до 500 товаров с цифровым артикулом.")
    result = []
    for start in range(0,len(nums),32):
        chunk = nums[start:start+32]
        found = loader(chunk)
        for sku in chunk:
            p = found.get(sku)
            state,link,pic,updated = "Нет карточки","","",""
            if p:
                updated = str(p.get("updatedAt") or "")[:10]
                if not keys[sku] or clean(p.get("part")).casefold() != keys[sku].casefold():
                    state = "Проверить код"
                else:
                    state = "В наличии" if p.get("isAvailable") is True else "Нет на сайте"
                    link = SITE+"/product/"+quote(p["slug"],safe="")
                    if p.get("images"):
                        pic = SITE+"/api/product-images/"+quote(p["images"][0]["id"],safe="")
            result.append((src["current"],sku,state,link,updated,pic))
    with ThreadPoolExecutor(max_workers=4) as pool:
        pics = list(pool.map(photo,[r[-1] for r in result]))
    db.execute("BEGIN IMMEDIATE")
    source_by_id(db,sid,rev)
    db.executemany("INSERT OR REPLACE INTO comparisons VALUES(?,?,?,?,?,?,?)",
                   [(*r[:-1],url,stamp()) for r,url in zip(result,pics)])
    db.execute("UPDATE sources SET rev=rev+1 WHERE id=?", (sid,))
    return len(result)
