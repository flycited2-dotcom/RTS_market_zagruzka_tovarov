"""Strict, read-only import. No macros, formulas or external links are executed."""
import csv
import io
import re
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zipfile import ZipFile

import openpyxl
import xlrd

HEADERS = {
    "sku": ("артикул", "код товара", "sku"),
    "title": ("наименование", "название", "товар", "наименование товара"),
    "cost": ("цена безнал + гд", "закупка", "закупочная цена", "цена закупки", "цена"),
    "stock": ("наличие", "остаток", "остаток на складе", "количество"),
    "brand": ("вендор", "бренд", "производитель"),
    "part": ("part#", "код производителя", "partnumber", "партномер"),
    "g1": ("группа1", "категория", "группа"),
    "g2": ("группа2", "подкатегория"),
    "g3": ("группа3", "раздел"),
    "description": ("описание",),
    "photo": ("фото", "ссылка на фото"),
    "unit": ("единица", "ед. изм.", "единица измерения"),
}
REQUIRED = ("sku", "title", "stock", "cost")
BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def clean(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(BAD_XML.sub("", str(value)).split())


def pennies(value):
    text = clean(value).replace(" ", "").replace(",", ".").removesuffix("₽")
    if not re.fullmatch(r"\d{1,10}(\.\d{1,12})?", text):
        return None
    try:
        n = int((Decimal(text) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None
    return n if 0 < n <= 999999999999 else None


@contextmanager
def sheet(path):
    ext = Path(path).suffix.lower()
    if ext == ".xlsx":
        with ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > 600 * 1024**2:
                raise ValueError("Слишком большой объём распакованных данных.")
        book = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            tab = book.worksheets[0]
            if (tab.max_column or 0) > 512:
                raise ValueError("Оставьте в первом листе не более 512 столбцов.")
            yield tab.values
        finally:
            book.close()
    elif ext == ".xls":
        book = xlrd.open_workbook(str(path), on_demand=True)
        try:
            tab = book.sheet_by_index(0)
            yield (tab.row_values(i) for i in range(tab.nrows))
        finally:
            book.release_resources()
    elif ext == ".csv":
        raw = Path(path).read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1251")
        first = next((s for s in text.splitlines() if s.strip()), "")
        yield csv.reader(io.StringIO(text), delimiter=max(";\t,", key=first.count))
    else:
        raise ValueError("Поддерживаются только .xlsx, .xls и .csv.")


def records(path):
    with sheet(path) as rows:
        positions = {}
        for line, row in enumerate(rows, 1):
            if line > 400000:
                raise ValueError("Разделите файл на части по источникам, до 400 000 строк.")
            if not positions:
                names = [clean(x).casefold() for x in row]
                columns = {key: names.index(alias) for key, aliases in HEADERS.items()
                           for alias in reversed(aliases) if alias in names}
                if all(key in columns for key in REQUIRED):
                    if any(names.count(names[columns[k]]) > 1 for k in REQUIRED):
                        raise ValueError("Повтор заголовка обязательного столбца.")
                    positions = columns
                elif line >= 30:
                    break
                continue
            data = {k: clean(row[i]) if i < len(row) else "" for k, i in positions.items()}
            if not any(data[k] for k in REQUIRED):
                continue  # hierarchy heading
            if len(row) <= max(positions[k] for k in REQUIRED):
                raise ValueError(f"В строке {line} не хватает столбцов.")
            group = [data.get(k) for k in ("g1", "g2", "g3") if data.get(k)]
            photo = data.get("photo", "")
            if not re.fullmatch(r"https?://[^\s]+", photo):
                photo = ""
            yield dict(line=line, sku=data["sku"], title=data["title"],
                       brand=data.get("brand", ""), part=data.get("part", ""),
                       section=group[0] if group else "Без категории",
                       category=" / ".join(group) or "Без категории",
                       stock=data["stock"], cost=pennies(data["cost"]),
                       description=data.get("description", ""), photo=photo,
                       unit=data.get("unit", ""), raw_cost=data["cost"])
        if not positions:
            raise ValueError("В первых 30 строках первого листа нужны Артикул, Наименование, Наличие и Закупка.")
