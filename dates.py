#!/usr/bin/env python3
"""Fecha de publicación de los artículos que no la traen (AnyDecentMusic y music-fuzzy) → dates.db.

    ~/.local/share/venvs/Music_articles/bin/python -I dates.py            # todo lo que falte
    ~/.local/share/venvs/Music_articles/bin/python -I dates.py --limit 50  # muestra al azar

La saca de la URL si la lleva (/2015/07/…) y si no visita la página (metadatos, JSON-LD, <time>; ver
fetch.page_date). Va web a web, varias a la vez, con el intervalo de fetch.Net en cada una.
Apunta también las que no tienen fecha (published NULL) para no repetirlas; --rehacer las reintenta.
Va en un fichero aparte para no pelearse con fetch.py, que escribe en articles.db.
"""
import argparse
import random
import sqlite3
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fetch import DB as ARTICLES_DB, MUSIC_FUZZY_DB, URL_DATE, Net, iso_date, page_date  # noqa: E402

DATES_DB = HERE / 'dates.db'
SCHEMA = '''CREATE TABLE IF NOT EXISTS pubdate (
    url       TEXT PRIMARY KEY,
    published TEXT,                        -- AAAA-MM-DD o AAAA-MM; NULL si no se encontró
    how       TEXT,                        -- url | page | none | error
    at        TEXT NOT NULL DEFAULT (datetime('now'))
)'''


def pending(rehacer):
    urls = set()
    if ARTICLES_DB.exists():
        ar = sqlite3.connect(f'file:{ARTICLES_DB}?mode=ro', uri=True, timeout=60)
        urls |= {u for (u,) in ar.execute('SELECT url FROM article WHERE published IS NULL')}
    mf = sqlite3.connect(f'file:{MUSIC_FUZZY_DB}?mode=ro', uri=True)
    urls |= {u for (u,) in mf.execute("""SELECT post_url FROM feeds WHERE entity_type = 'album'
        AND NOT (origen IN ('review_aoty','review_metacritic') AND feed_name IN ('albumoftheyear.org','metacritic.com'))""")}
    db = sqlite3.connect(DATES_DB)
    db.execute(SCHEMA)
    q = "SELECT url FROM pubdate WHERE how != 'error'" if rehacer is False else "SELECT url FROM pubdate WHERE published IS NOT NULL"
    done = {u for (u,) in db.execute(q)}
    return sorted(urls - done)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--rehacer', action='store_true', help='reintentar también las que no tenían fecha')
    ap.add_argument('--webs', type=int, default=24, help='webs a la vez')
    args = ap.parse_args()

    urls = pending(args.rehacer)
    if args.limit:
        urls = random.sample(urls, min(args.limit, len(urls)))   # muestra al azar, para probar
    db = sqlite3.connect(DATES_DB, timeout=60)
    # Las que llevan la fecha en la URL no hace falta visitarlas.
    rest = []
    for u in urls:
        m = URL_DATE.search(u)
        d = iso_date('-'.join(g for g in m.groups() if g)) if m else None
        if d:
            db.execute('INSERT OR REPLACE INTO pubdate (url, published, how) VALUES (?,?,?)', (u, d, 'url'))
        else:
            rest.append(u)
    db.commit()
    print(f'{len(urls)} sin fecha: {len(urls) - len(rest)} por la URL, {len(rest)} por visitar', flush=True)

    by_host = defaultdict(list)
    for u in rest:
        by_host[urlparse(u).netloc].append(u)
    net = Net()

    def host_job(urls):
        out = []
        for u in urls:
            r = net.get(u)
            if r is None or r.status_code != 200:
                out.append((u, None, 'error'))
                continue
            d = page_date(r.text, r.url) if 'html' in r.headers.get('content-type', '') else None
            out.append((u, d, 'page' if d else 'none'))
        return out

    found = done = 0
    with ThreadPoolExecutor(max_workers=args.webs) as pool:
        # Las webs con más páginas primero: son las que marcan cuánto dura.
        jobs = [pool.submit(host_job, us) for _, us in sorted(by_host.items(), key=lambda kv: -len(kv[1]))]
        for fut in as_completed(jobs):
            rows = fut.result()
            db.executemany('INSERT OR REPLACE INTO pubdate (url, published, how) VALUES (?,?,?)', rows)
            db.commit()
            done += len(rows)
            found += sum(1 for r in rows if r[1])
            host = urlparse(rows[0][0]).netloc if rows else '?'
            print(f'{host}: {sum(1 for r in rows if r[1])}/{len(rows)} — total {found}/{done} de {len(rest)}', flush=True)


if __name__ == '__main__':
    main()
