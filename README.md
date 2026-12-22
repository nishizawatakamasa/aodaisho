# 非汎用

## 要素探索の思想

今いる要素から見て「どの方向に探すか」を、短い単語で表す。  
`grit_playwright`（ブラウザ）と `grit_selectolax`（保存済みHTML）で、同じ書き方ができる。

| 書き方 | 探す範囲 | 返すもの |
| --- | --- | --- |
| `into(selector)` | 内側（子孫） | 最初の1つ |
| `into_every(selector)` | 内側（子孫） | 全部（グループ） |
| `after(selector)` | 後ろの兄弟 | 一番近い1つ |
| `before(selector)` | 前の兄弟 | 一番近い1つ |
| `out(selector)` | 外側（祖先） | 一番近い1つ |
| `seeking.one(pattern)` | グループの中をテキストで | 最初の1つ |
| `seeking.all(pattern)` | グループの中をテキストで | 全部（グループ） |
| `until(selector)` | 内側に現れるまで待つ（`grit_playwright` のみ） | 最初の1つ |

- **自身は対象外**：`into` / `into_every` / `after` / `before` / `out` は、自身が selector に一致しても返さない。
- **兄弟は隣とは限らない**：`after` / `before` は、一致するまで兄弟を順にたどる。兄弟の中身までは探さない。
- **構造は selector、文言は `seeking`**：`into_every` で候補を集め、`seeking` で絞る。pattern は正規表現の部分一致。テキストは NFKC 正規化と strip をしてから照合するので、pattern は `（１）` ではなく `\(1\)` のように書く。
- **見つからなくても止まらない**：1つを返すものは空の要素、全部を返すものは空のグループを返す。どちらも `if` で偽になり、空の要素からそのまま探索を続けても例外にならず、最後の `.text` や `.attr()` が `None` になる。
- **失敗も「見つからない」と同じ扱い**：selector や pattern の誤り、`until` の時間切れは、ログに残して空を返す。

```html
<dl>
  <dt>価格</dt>
  <dd><span>1,280</span>万円</dd>
</dl>
```

```python
# dt を集める → 「価格」を選ぶ → 後ろの dd へ → 中の span へ
doc.into_every('dt').seeking.one('価格').after('dd').into('span').text  # '1,280'

# 途中で見つからなくても None になるだけ
doc.into_every('dt').seeking.one('間取り').after('dd').into('span').text  # None
```

## インストール

`uv add grit-scraper`

`open_patchright` を使うとき：Google ChromeをPCにインストールしておく。  
`open_camoufox` を使うとき：`uv run camoufox fetch`

## 使用例

### db_path.py

```python
DB_PATH = 'data/2026-10-18_030000.db'
```

### create_db.py

```python
from grit_scraper.utils import file_dir
from grit_scraper.db import create_sqlite, open_sqlite

from db_path import DB_PATH

HERE = file_dir(__file__)
create_sqlite(HERE / DB_PATH)
with open_sqlite(HERE / DB_PATH) as db:
    db.create_table('urls', {
        'url': 'TEXT',
        'list_price': 'TEXT',
        'saved_at': 'TEXT',
    })
    db.create_table('pages', {
        'request_url': 'TEXT UNIQUE',
        'final_url': 'TEXT',
        'http_status': 'INTEGER',
        'list_price': 'TEXT',
        'saved_at': 'TEXT',
        'html_zstd': 'BLOB',
    })
```

### info_db.ipynb

```python
from grit_scraper.db import open_sqlite
```
```python
with open_sqlite('data/2026-10-18_030000.db') as db:
    db.info()
```
```python
with open_sqlite('data/2026-10-11_030000.db') as db:
    db.info()
```

### crawl.py

```python
from urllib.parse import urlencode

from loguru import logger

from grit_scraper.grit_playwright import RecycleEvery, open_patchright, grit_page
from grit_scraper.utils import file_dir, now_jst, nap, save_log
from grit_scraper.db import open_sqlite

from db_path import DB_PATH

HERE = file_dir(__file__)
save_log(HERE / 'log/crawling.log')
db_path = HERE / DB_PATH

with (
    open_sqlite(db_path) as db,
    open_patchright(
        browser_options={'channel': 'chrome', 'headless': False},
        context_options={'viewport': {'width': 1920, 'height': 1080}},
        recycle=RecycleEvery(browser=300, context=100, page=20),
    ) as session,
):
    urls_table = db.table('urls')

    page = grit_page(session.next_page())
    page.goto('https://home.katitas.jp/buyers_search')
    prefecture_urls = page.into_every('div ul li a[href^="https://home.katitas.jp/buyers_search/area"]').urls

    n = len(prefecture_urls)
    for i, prefecture_url in enumerate(prefecture_urls, 1):
        print(f'prefecture_url {i}/{n}')
        for page_num in range(1, 200):
            page = grit_page(session.next_page())
            response = page.goto(f'{prefecture_url}?{urlencode({"page": page_num})}')
            nap(1, 2)
            nap(4, 8, chance=0.15)
            nap(20, 40, chance=0.02)
            if not response:
                logger.error(f'goto failed: {prefecture_url!r} page={page_num}')
                continue
            if response.status in (403, 429, 503):
                logger.error(f'HTTP {response.status}, abort: {response.url!r}')
                raise SystemExit(1)
            if response.status != 200:
                logger.warning(f'HTTP {response.status}: {response.url!r}')
                continue
            if page.into_every('main div').seeking.one('現在掲載中の物件はありません'):
                break
            bukken_cards = page.into_every('ul li a[href^="https://katitas.jp/buyers_search/property/"]:has(p)')
            if not bukken_cards:
                logger.warning(f'no listings: {prefecture_url!r} page={page_num}')
            for bukken_card in bukken_cards:
                urls_table.insert({
                    'url': bukken_card.url,
                    'list_price': bukken_card.into_every('span:not(:has(span))').seeking.one('万円').before('span').text,
                    'saved_at': now_jst(),
                })
        else:
            logger.warning(f'page limit reached: {prefecture_url!r}')
```

### scrape.py

```python
from loguru import logger
from tqdm import tqdm

from grit_scraper.grit_playwright import RecycleEvery, open_patchright, grit_page
from grit_scraper.utils import file_dir, now_jst, nap, save_log, zstd_compress
from grit_scraper.grit_curl_cffi import open_curl, grit_session
from grit_scraper.grit_selectolax import parse_html, grit_parser
from grit_scraper.db import open_sqlite

from db_path import DB_PATH

HERE = file_dir(__file__)
save_log(HERE / 'log/scraping.log')
db_path = HERE / DB_PATH

# 前回分を流用するときは None の行を消し、こちらを使う
# PREV_PATH = 'data/2026-10-11_030000.db'
PREV_PATH = None
USE_BROWSER = True

with open_sqlite(db_path) as db:
    pages_table = db.table('pages')

    done = db.read_sql(
        '''
        SELECT request_url FROM pages
        WHERE http_status = 200 AND html_zstd IS NOT NULL
        '''
    )['request_url']
    df_urls = db.read_sql('''
        SELECT url, list_price
        FROM urls
        WHERE url IS NOT NULL
    ''').drop_duplicates('url', keep='last')
    df_todo = df_urls[~df_urls['url'].isin(done)]


    if PREV_PATH is None:
        scrape_targets = df_todo.to_dict('records')
    else:
        priced = df_todo['list_price'].notna() & df_todo['list_price'].ne('')
        scrape_targets = df_todo[~priced].to_dict('records')
        with open_sqlite(HERE / PREV_PATH) as prev_db:
            for row in df_todo[priced].to_dict('records'):
                found = prev_db.read_sql(
                    '''
                    SELECT * FROM pages
                    WHERE request_url = ?
                      AND list_price = ?
                      AND http_status = 200
                      AND html_zstd IS NOT NULL
                    ''',
                    [row['url'], row['list_price']],
                )
                if len(found) == 1:
                    prev = found.iloc[0]
                    pages_table.upsert({
                        'saved_at': prev['saved_at'],
                        'request_url': prev['request_url'],
                        'final_url': prev['final_url'],
                        'http_status': prev['http_status'],
                        'html_zstd': prev['html_zstd'],
                        'list_price': prev['list_price'],
                    }, on='request_url')
                else:
                    scrape_targets.append(row)

    if scrape_targets:
        if USE_BROWSER:
            with open_patchright(
                browser_options={'channel': 'chrome', 'headless': False},
                context_options={'viewport': {'width': 1920, 'height': 1080}},
                recycle=RecycleEvery(browser=300, context=100, page=20),
            ) as session:
                for row in tqdm(scrape_targets):
                    page = grit_page(session.next_page())
                    request_url = row['url']
                    response = page.goto(request_url)
                    status = response.status if response else None
                    nap(1, 2)
                    nap(4, 8, chance=0.15)
                    nap(20, 40, chance=0.02)
                    pages_table.upsert({
                        'saved_at': now_jst(),
                        'request_url': request_url,
                        'final_url': page.raw.url if status else None,
                        'http_status': status,
                        'html_zstd': zstd_compress(html) if status == 200 and page.into('dt') and (html := page.content()) else None,
                        'list_price': row['list_price'],
                    }, on='request_url')
                    if status in (403, 429, 503):
                        logger.error(f'HTTP {status}, abort: {request_url!r}')
                        raise SystemExit(1)
        else:
            with open_curl(impersonate='chrome', recycle=100) as pool:
                for row in tqdm(scrape_targets):
                    session = grit_session(pool.next_session())
                    request_url = row['url']
                    response = session.get(request_url)
                    status = response.status_code if response else None
                    raw = response.content if response else None
                    doc = grit_parser(parse_html(raw) if raw else None)
                    nap(1, 2)
                    nap(4, 8, chance=0.15)
                    nap(20, 40, chance=0.02)
                    pages_table.upsert({
                        'saved_at': now_jst(),
                        'request_url': request_url,
                        'final_url': response.url if status else None,
                        'http_status': status,
                        'html_zstd': zstd_compress(raw) if status == 200 and doc.into('dt') and raw else None,
                        'list_price': row['list_price'],
                    }, on='request_url')
                    if status in (403, 429, 503):
                        logger.error(f'HTTP {status}, abort: {request_url!r}')
                        raise SystemExit(1)
```

### discover.py

```python
from typing import Any

import pyperclip

from grit_scraper.grit_selectolax import parse_html, grit_parser
from grit_scraper.utils import file_dir, nfkc, zstd_decompress
from grit_scraper.db import map_sqlite

from db_path import DB_PATH


def main() -> None:
    HERE = file_dir(__file__)
    db_path = HERE / DB_PATH
    results = map_sqlite(db_path, 'pages', labels_in_row)
    labels = sorted({label for row in results for label in row['labels']})
    pyperclip.copy('\n'.join(labels))


def labels_in_row(row: dict[str, Any]) -> dict:
    blob = row['html_zstd']
    doc = grit_parser(parse_html(zstd_decompress(blob)) if blob else None)
    return {
        'labels': [s for t in doc.into_every('dt').texts if (s := nfkc(t).strip())],
    }


if __name__ == '__main__':
    main()
```

### extract.py

```python
import re
from typing import Any

from grit_scraper.grit_selectolax import parse_html, grit_parser
from grit_scraper.utils import file_dir, write_parquet, save_log, zstd_decompress
from grit_scraper.db import map_sqlite

from db_path import DB_PATH


def main() -> None:
    HERE = file_dir(__file__)
    save_log(HERE / 'log/extract.log')
    db_path = HERE / DB_PATH
    rows = map_sqlite(db_path, 'pages', extract)
    write_parquet(HERE / 'parquet/extract.parquet', rows)


def extract(row: dict[str, Any]) -> dict:
    blob = row['html_zstd']
    doc = grit_parser(parse_html(zstd_decompress(blob)) if blob else None)
    p_seeker = doc.into_every('div > p').seeking
    dt_seeker = doc.into_every('dt').seeking

    def dd_text(pattern: str) -> str | None:
        return dt_seeker.one(re.escape(pattern)).after('dd').text
    
    dt_texts = [
        '価格',
        '交通',
        '総戸数',
        '月々の支払い目安額',
        'セットバック',
        '所在階',
        '土地面積',
        '取引態様',
        '設備・条件',
        '最寄りの学校',
        '専有面積',
        '接道状況',
        '間取り',
        '備考',
        '建ぺい率 /容積率',
        '物件種別',
        '管理会社',
        '次回更新予定日',
        '管理形態',
        '構造・階建て',
        '土地権利',
        '修繕積立費',
        '管理費',
        '物件番号',
        '都市計画',
        '車庫区分',
        '現況',
        '敷地の権利形態',
        'バルコニー面積・方位',
        '地目',
        '国土法提出',
        '建築確認番号',
        '建築条件',
        '駐車場',
        '用途地域',
        '情報更新日',
        '所在地',
        '建物構造',
        '築年月',
        '建物面積',
        '引渡し',
        '引渡日(入居予定日)',
        '引渡日(引渡予定日)',
        '私道面積',
    ]

    return {
        'saved_at': row['saved_at'],
        'request_url': row['request_url'],
        'final_url': row['final_url'],
        'goto_status': row['http_status'],
        '取り扱い店舗': p_seeker.one('取り扱い店舗').after('p').text,
        'スタッフからのコメント': doc.into('.js-staff_comment').text,
        '物件の魅力': p_seeker.one('物件の魅力').after('p').text,
        'img_desc': '\n'.join(doc.into_every('p.text-left').seeking.one(r'画像を(?:クリック|タップ)すると拡大画像がご覧に').after('ul').into_every('li').texts),
    } | {dt_text: dd_text(dt_text) for dt_text in dt_texts}

if __name__ == '__main__':
    main()
```

### clean.ipynb

```python
import re

import pandas as pd
```
```python
# pd.read_parquet('parquet/extract.parquet').info()
```
```python
df_shikutyoson = pd.read_csv('./shikutyoson.csv')
cities = df_shikutyoson["市区町村"].dropna().sort_values(key=lambda x: x.str.len(), ascending=False)
shikutyoson_pattern = "|".join(cities.map(lambda x: re.escape(x)))
```
```python
df_raw = pd.read_parquet('parquet/extract.parquet')
str_cols = df_raw.select_dtypes('object').columns
df_raw[str_cols] = df_raw[str_cols].apply(lambda x: x.fillna('').str.normalize('NFKC').str.strip())
```
```python
# df_raw['現況'].unique()
```
```python
def normalize_ws(s):
    return s.replace(r'\s+', ' ', regex=True)
```
```python
df = df_raw.sort_values('saved_at')[['saved_at', 'request_url', 'final_url']].copy()

df['事例種別'] = df_raw['物件種別'].str.contains(r'中古|土地').map({True: '中古売出'})
df['総額'] = (
    df_raw['価格']
    .str.extract(r'([,\d]+)\s*万円', expand=False)
    .replace(',', '', regex=True)
    .pipe(lambda s: pd.to_numeric(s, errors='coerce') * 10000)
)
df['土地面積'] = df_raw['土地面積'].str.extract(r'([\d\.]+)', expand=False)

s1 = df_raw['建物面積'].str.extract(r'([\d\.]+)', expand=False)
s2 = df_raw['専有面積'].str.extract(r'([\d\.]+)', expand=False)
df['建物面積'] = s1.fillna(s2)

df['建物種別'] = df_raw['物件種別'].map({'中古戸建': '戸建て', '中古マンション': 'マンション', '土地': '土地'})
df[['所在都道府県', '所在市', '所在字', '所在番地']] = df_raw['所在地'].str.extract(fr'^(京都府|.+?[都道府県])({shikutyoson_pattern})(\D*)(.*)')

s1 = (
    df_raw['築年月']
    .replace({r'元年': r'1年'}, regex=True)
    .str.extract(r'(\d+)年', expand=False)
    .pipe(lambda s: pd.to_numeric(s, errors='coerce'))
)
s2 = df_raw['築年月'].str[:2].map({'令和': 2018, '平成': 1988, '昭和': 1925, '大正': 1911, '明治': 1867})
df['建築年'] = s1 + s2

s1 = df_raw['建物構造'].str.extract(r'^(\S+)', expand=False)
s2 = df_raw['構造・階建て'].str.extract(r'^(\S+)', expand=False)
df['構造体'] = s1.fillna(s2)

s1 = df_raw['建物構造'].str.extract(r'(\d+)階', expand=False)
s2 = df_raw['構造・階建て'].str.extract(r'(\d+)階', expand=False)
df['階層'] = s1.fillna(s2)

df['リノベ内容'] = df_raw['備考'].str.extract(r'(?s)^(20\d{2}/.*?)\n\D', expand=False)
df['間取り'] = normalize_ws(df_raw['間取り'])
df['成約年月'] = df_raw['現況'].map({
    '空': '販売中',
    '古家付': '販売中',
    '築後未入居': '販売中',
    '更地': '販売中',
    '居住中': '不明',
    '賃貸中': '不明',
})
df['私道負担'] = normalize_ws(df_raw['私道面積'])
df['接道'] = normalize_ws(df_raw['接道状況'])

s1 = df_raw['最寄りの学校'].str.extract(r'([^/\s【】・、(]+?小学校)', expand=False) 
s2 = df_raw['物件の魅力'].str.extract(r'([^/\s【】・、(]+?小学校)', expand=False)
s3 = df_raw['備考'].str.extract(r'([^/\s【】・、(]+?小学校)', expand=False)
s4 = df_raw['img_desc'].str.extract(r'([^/\s【】・、(]+?小学校)', expand=False) 
df['小学校'] = s1.fillna(s2).fillna(s3).fillna(s4)

s1 = df_raw['最寄りの学校'].str.extract(r'([^/\s【】・、(]+?中学校)', expand=False) 
s2 = df_raw['物件の魅力'].str.extract(r'([^/\s【】・、(]+?中学校)', expand=False)
s3 = df_raw['備考'].str.extract(r'([^/\s【】・、(]+?中学校)', expand=False)
s4 = df_raw['img_desc'].str.extract(r'([^/\s【】・、(]+?中学校)', expand=False) 
df['中学校'] = s1.fillna(s2).fillna(s3).fillna(s4)

df['周辺環境'] = df_raw['備考'].map(lambda x: '\n'.join(l for l in x.splitlines() if re.search(r'(?:\d分|\dm)$', l)))
df['都市計画'] = normalize_ws(df_raw['都市計画'])
df['用途地域'] = normalize_ws(df_raw['用途地域'])
df[['建ぺい率', '容積率']] = df_raw['建ぺい率 /容積率'].str.extract(r'(\d+%)\D*(\d+%)')
df['水道'] = df_raw['設備・条件'].str.extract(r'(公営水道|上水道)', expand=False)
df['下水'] = df_raw['設備・条件'].str.extract(r'(本下水|個別浄化槽|汲取|下水道)', expand=False)
df['ガス'] = df_raw['設備・条件'].str.extract(r'(個別LPG|集中LPG|都市ガス|プロパンガス|オール電化)', expand=False)
df['契約態様'] = normalize_ws(df_raw['取引態様'])
df['問合せ先'] = normalize_ws(df_raw['取り扱い店舗'])
df['駐車場'] = normalize_ws(df_raw['駐車場'])
df['交通'] = normalize_ws(df_raw['交通'])
df['物件の特徴'] = normalize_ws(df_raw['物件の魅力'])
df['仕様'] = normalize_ws(df_raw['設備・条件'])

df['土地権利'] = normalize_ws(df_raw['土地権利'])
df['地目'] = normalize_ws(df_raw['地目'])
df['引渡日(入居予定日)'] = normalize_ws(df_raw['引渡日(入居予定日)'])
df['物件番号'] = normalize_ws(df_raw['物件番号'])
df['情報更新日'] = normalize_ws(df_raw['情報更新日'])
```
```python
df.to_parquet('parquet/clean.parquet')
# df.to_clipboard(index=False)
```
