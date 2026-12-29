import io
import re
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import Workbook

from . import rts, shop
from .store import database, ingest, source_by_id
from .web import create_app

HEADER = "Артикул;Вендор;Группа1;Наименование;Наличие;Цена безнал + ГД;Part#\n"
ROW = "0001;Марка;Энергия;ИБП A & B;***;100,42;AA-1\n"


class CatalogTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = create_app(self.root)
        self.app.testing = True
        self.client = self.app.test_client()
        token = re.search('name="csrf" content="(.*?)"', self.client.get('/').text)[1]
        self.headers = {"X-Catalog":token}

    def upload(self, data, name="A"):
        return self.client.post("/api/import",headers=self.headers,
            data={"source":name,"file":(io.BytesIO(data.encode()),"price.csv")})

    def post(self, action, rev=1, **values):
        return self.client.post("/api/1/"+action,json=dict(rev=rev,**values),headers=self.headers)

    def prepare(self, extra=""):
        self.assertEqual(self.upload(HEADER+ROW+extra).status_code,200)
        result = self.post("settings",markup="20",overhead="0",stars="1",margins={},
                           shop="Быт & Тех",company="Быт",url=shop.SITE)
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.post("pick",2,add=True,skus=["0001"]).status_code,200)

    def test_duplicates_unknown_stocks_rounding(self):
        self.prepare(ROW+"2;X;Y;A;*;0.07;XX\n3;X;Y;B;?;100;XX\n4;X;Y;C;***;Обратитесь к менеджеру;XX\n")
        self.assertEqual(self.client.get("/api/1/info").json["issues"],
                         {"Повтор артикула":2,"Проверить округление":1,
                          "Неизвестный остаток":1,"Цена по запросу":1})
        self.assertEqual(self.post("export",3,count=0).status_code,400)

    def test_real_route_and_escaping(self):
        self.prepare("2;X;Y;Второй;*;120;XX\n")
        self.assertEqual(self.post("export",1,count=1).status_code,400)
        report = self.post("export",3,count=1)
        self.assertEqual(report.json["count"],1)
        with self.client.get("/files/1") as file:
            body = file.data
        self.assertNotIn(b"100.42",body)
        self.assertNotIn(b"100,42",body)
        tree=ET.fromstring(body)
        self.assertEqual(tree.findtext("shop/name"),"Быт & Тех")
        offers=tree.findall(".//offer")
        self.assertEqual(len(offers),1)
        self.assertEqual(offers[0].get("id"),"1-0001")
        self.assertEqual(offers[0].findtext("price"),"121.00")
        self.assertEqual(offers[0].findtext("name"),"ИБП A & B")
        self.assertEqual(self.client.get("/api/1/items?rev=3&q=ибп").json["total"],1)

    def test_atomic_refresh_and_rollback(self):
        self.prepare()
        self.assertFalse(self.upload(HEADER+ROW).json["changed"])
        self.assertEqual(self.upload("заголовок\n1234").status_code,400)
        self.assertEqual(self.client.get("/api/1/info").json["src"]["rev"],3)
        self.upload(HEADER+ROW.replace("0001","2"))
        self.assertEqual(self.client.get("/api/1/items?rev=4&picked=1").json["gone"],["0001"])
        self.assertEqual(self.client.get("/api/1/info").json["history"][0]["removed"],1)
        self.assertEqual(self.post("rollback",4,batch=1).status_code,200)
        self.assertEqual(self.client.get("/api/1/info").json["eligible"],1)
        self.upload(HEADER+ROW.replace("***","0"))
        self.assertEqual(self.client.get("/api/1/info").json["eligible"],0)
        self.assertEqual(self.client.get("/api/1/info").json["history"][0]["changed"],1)

    def test_xlsx_and_shop(self):
        f=self.root/"p.xlsx"
        book=Workbook()
        book.active.append(["Заголовок"])
        book.active.append(HEADER.strip().split(";"))
        book.active.append([None,None,"Группа"])
        book.active.append([456,"A","Группа","ИБП","***",100,"part1"])
        book.save(f)
        with database(self.root) as db:
            ingest(db,f,"supplier")
            db.execute("UPDATE sources SET shop='S',company='C',stars=1,markup=2000,url=?", (shop.SITE,))
            db.execute("INSERT INTO picks VALUES(1,'456')")
        with database(self.root) as db:
            shop.compare(db,1,1,lambda keys:{"456":{"part":" part1","slug":"abc",
                "images":[{"id":"photo"}],"isAvailable":True}},lambda u:u)
            _,name,n=rts.build(db,source_by_id(db,1),self.root,dict(picked=True))
        self.assertEqual(n,1)
        self.assertEqual(ET.parse(self.root/name).findtext(".//picture"),shop.SITE+"/api/product-images/photo")

    def test_source_isolation_and_csrf(self):
        self.prepare()
        self.upload(HEADER+ROW,"B")
        self.assertEqual(self.client.get("/api/2/info").json["picked"],0)
        self.assertEqual(self.client.post("/api/1/pick",json={}).status_code,403)
        self.assertEqual(self.post("rollback",3,batch=2).status_code,400)
        self.assertEqual(self.client.get("/",headers={"Host":"example.org"}).status_code,400)

    def test_margins_and_overhead(self):
        self.prepare()
        self.post("settings",3,markup="20",overhead="3.58",stars="3",margins={"Энергия":"25"})
        self.assertEqual(self.client.get("/api/1/items?rev=4").json["rows"][0]["price"],13000)

    def test_delivery_separate_exports_and_private_review(self):
        self.prepare()
        self.assertEqual(self.post("export",3,count=1,zone="south").status_code,400)
        self.assertEqual(self.post("size",3,skus=["0001"],kind="medium").status_code,200)
        self.assertEqual(self.client.get("/api/1/info").json["south"],1)
        for zone,price in (("crimea","121.00"),("south","5121.00")):
            eid=self.post("export",4,zone=zone,count=1).json["id"]
            with self.client.get(f"/files/{eid}") as r:
                el=ET.fromstring(r.data)
                self.assertEqual(el.findtext(".//price"),price)
                self.assertNotIn(b"100.42",r.data)
        with self.post("review",4) as report:
            self.assertIn("100,42",report.text)
        self.assertEqual(self.post("size",4,skus=["0001"],kind="large").status_code,200)
        self.assertEqual(self.client.get("/api/1/items?rev=5").json["rows"][0]["fee"],1000000)

    def test_automated_draft_idempotent(self):
        from .pipeline import draft
        self.prepare()
        self.post("size",3,kind="compact",skus=["0001"])
        draft(self.root,1)
        draft(self.root,1)
        self.assertEqual(len(list((self.root/"exports").glob("*.yml"))),2)


if __name__ == "__main__":
    unittest.main()
