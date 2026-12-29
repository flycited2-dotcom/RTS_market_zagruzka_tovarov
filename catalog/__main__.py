import argparse
import threading
import webbrowser
from pathlib import Path
from urllib.request import urlopen

from waitress import serve

from .store import HOME, database, ingest, init
from .web import create_app
from .pipeline import draft


def main():
    parser = argparse.ArgumentParser(description="Каталог поставщика")
    parser.add_argument("--import-file", type=Path)
    parser.add_argument("--source", help="Постоянное название источника")
    parser.add_argument("--draft", type=int, help="Собрать локальные файлы по номеру источника")
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    opts = parser.parse_args()
    if opts.draft:
        init()
        draft(HOME,opts.draft,opts.import_file)
        return
    if opts.import_file:
        if not opts.source:
            parser.error("--source обязателен при импорте")
        init()
        with database() as db:
            sid, changed = ingest(db, opts.import_file, opts.source)
        print(f"Источник {sid} —", "загружен" if changed else "без изменений")
        return
    address = f"http://127.0.0.1:{opts.port}/"
    try:
        with urlopen(address, timeout=1) as resp:
            if b"tenderdata-catalog" in resp.read(2048):
                if opts.open:
                    webbrowser.open(address)
                return
    except OSError:
        pass
    app = create_app(HOME)
    print(f"Каталог  {address}   Для остановки нажмите Ctrl+C.", flush=True)
    if opts.open:
        threading.Timer(1, webbrowser.open, args=[address]).start()
    serve(app, host="127.0.0.1", port=opts.port, max_request_body_size=65*1024*1024)


if __name__ == "__main__":
    main()
