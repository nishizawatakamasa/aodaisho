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
    content: .url は要素の baseURI で解決し、フレームは要素に持たせない
    status: completed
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

[aodaisho/tree.py](aodaisho/tree.py) の `TreeElement._resolved_url_from_attr` は、属性を要素の文書に聞いて解決する。`getAttribute` と `new URL(値, el.baseURI)` を一つの `evaluate` で行い、往復は一回。`#` / `javascript:` / `mailto:` / `tel:` / `data:` は、解決後ではなく元の属性に対して今の正規表現で捨てる。

フレームは要素や shadow に持たせない。`TreeFrame._frame` は検索のためだけに残る。`_PageScoped` に `_frame` は置かない。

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
