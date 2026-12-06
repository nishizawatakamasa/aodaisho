---
name: five agreed fixes
overview: 合意した5点だけを入れる。NumPy と pd.NA の SQLite アダプタ、ページ HTML の失敗を None で返す content()、shadow の until の引数、iframe の URL 解決、selectolax 1.0 への更新と parse_html の引数転送。
todos:
  - id: sqlite-adapters
    content: vault.py で NumPy スカラーと pd.NA の sqlite3 アダプタを登録する
    status: completed
  - id: page-content
    content: TreePage.content() は失敗と空文字を None にし、README の scrape 例をそれに寄せる
    status: completed
  - id: shadow-until
    content: TreeShadowRoot.until の wait_for_function に arg= を付ける
    status: pending
  - id: iframe-frame
    content: _frame は into_frame で新しい TreeFrame にだけ付き、子へコピーして URL の base に使う
    status: pending
  - id: selectolax-parse
    content: selectolax>=1.0.1 にし、parse_html の引数を LexborHTMLParser へ転送する
    status: pending
isProject: false
---

# 合意した5点の実装

対象はライブラリと、README の scrape 例だけ。説明文は足さない。discover / extract の呼び出しは変えない。

## 1. SQLite アダプタ

[aodaisho/vault.py](aodaisho/vault.py) の `Table._write` で、バインド直前に変換する。`register_adapter` は使わない。`np.int64` は buffer を持つので、sqlite3 がアダプタより先に BLOB にしてしまう。`bytes` の BLOB はそのまま。

- `np.integer` → `int`
- `np.floating` → `float`（NaN は SQLite が NULL にする。`IS NULL` で拾える）
- `np.bool_` → `bool`
- `pd.NA` → `None`

## 2. `TreePage.content()`

[aodaisho/tree.py](aodaisho/tree.py) の `TreePage` に置く。例外は warning して `None`。空文字も `None` にする。`text` や `attr` と同じで、長さ 0 は文書が取れていないものとして扱う。`<html>...` の骨格は空文字ではないので、そのまま返す。

```python
def content(self) -> str | None:
    try:
        return self._page.content() or None
    except Exception as e:
        logger.warning(f'[content] {type(e).__name__}: {e} | url={self._page.url!r}')
        return None
```

[README.md](README.md) の scrape 例は、200 のときだけこれを使い、HTML が無ければ `html_zstd` は `None` のまま upsert する。`http_status` は 200 のまま残す。

```python
html = tree.content() if status == 200 else None
# upsert の html_zstd は zstd_compress(html) if html else None
```

## 3. shadow の `until`

[aodaisho/tree.py](aodaisho/tree.py) の `TreeShadowRoot.until` で、リストを `arg=` で渡す。待ち方と、その後の `into` はそのまま。

```python
frame.wait_for_function(
    '([el, sel]) => Boolean(el.shadowRoot?.querySelector(sel))',
    arg=[self._host, selector],
    timeout=timeout,
)
```

## 4. iframe の相対 URL

`_page` はタブ、`_frame` は今いる文書。`None` は iframe の中ではない、という意味で `_PageScoped` に置く。URL の base は、フレームがあればその `frame.url`、無ければ `page.url`。文字列のコピーは持たない。

文書が切り替わるのは `into_frame` のときだけ。呼んだ要素の `_frame` は書き換えず、`content_frame()` で新しい `TreeFrame` が生まれ、その `_frame` がその iframe になる。

```python
return self.tree_frame(self._elem.content_frame())
```

その後の `into`、`after`、`before`、shadow は、そのフレームを子へコピーするだけ。そこで取り直したり上書きしたりしない。ネストした iframe は、その要素で再び `into_frame` したときだけ、内側のフレームを持つ新しい `TreeFrame` になる。

- `tree_element` と `tree_shadow_root` は、省略可能な `frame` を受け、`_PageScoped` 側は `self._frame` を渡す。既存の2引数呼び出しはそのまま動く。
- `TreeElement` は受け取った frame を保持し、`_resolved_url_from_attr` の `urljoin` の base に使う。
- `TreeShadowRoot` も同じ frame を保持する。shadow はホストの文書のまま。
- `TreeFrame` は既に `_frame` を持っているので、`into` / `into_every` / `until` の中身は変えない。そこから作る要素にフレームが渡る。
- メインページは `_frame is None` のまま。

## 5. selectolax と `parse_html`

[pyproject.toml](pyproject.toml) の依存を `selectolax>=1.0.1` にする。1.0 で Modest は消えるが、このリポジトリは lexbor だけを使っている。

[aodaisho/kit.py](aodaisho/kit.py) の `parse_html` は、受け取ったキーワードを `LexborHTMLParser` にそのまま渡す。

```python
def parse_html(html: str | bytes, **kwargs: Any) -> LexborHTMLParser | None:
    try:
        return LexborHTMLParser(html, **kwargs)
    except Exception as e:
        logger.error(f'[parse_html] {type(e).__name__}: {e}')
        return None
```

既定の `encoding=False` が、UTF-8 で保存した HTML に合う。discover / extract には `encoding=True` を付けない。

## 確認

ブラウザも外部サイトも使わない。メモリ上の SQLite で NumPy スカラー、NaN、`pd.NA`、`bytes` を書き、NaN が `IS NULL` になることと BLOB が bytes のまま戻ることを見る。`parse_html` は UTF-8 の bytes を宣言付きでもそのまま読めることと、`encoding=True` を渡せることを見る。`content` と iframe の実ブラウザ確認はしない。
