import csv
import hashlib
import random
import time
import unicodedata as ud
from datetime import datetime, timedelta, timezone
from pathlib import Path

import zstandard as zstd
from loguru import logger


def zstd_compress(data: str | bytes, level: int = 3) -> bytes:
    if isinstance(data, str):
        data = data.encode('utf-8')
    return zstd.ZstdCompressor(level=level).compress(data)


def zstd_decompress(data: bytes) -> bytes:
    return zstd.ZstdDecompressor().decompress(data)


def file_dir(file: str) -> Path:
    '''``file`` があるディレクトリを返す。'''
    return Path(file).resolve().parent


def now_jst() -> str:
    return datetime.now(timezone(timedelta(hours=9))).isoformat()


def nfkc(s: str) -> str:
    return ud.normalize('NFKC', s)


def nap(lo: float, hi: float | None = None, *, chance: float = 1.0) -> float:
    '''``lo``〜``hi`` の範囲で寝る。``hi`` を省略すると ``lo`` 秒ちょうど。
    ``chance`` はその確率でのみ寝る（既定 1.0）。寝た秒数を返す。'''
    if hi is None:
        hi = lo
    if not 0 <= chance <= 1:
        raise ValueError(f'chance は 0〜1 で指定してください (got {chance})')
    if lo < 0 or hi < 0:
        raise ValueError(f'lo と hi は 0 以上で指定してください (got {lo}, {hi})')
    if lo > hi:
        raise ValueError(f'lo <= hi で指定してください (got {lo} > {hi})')
    if random.random() < chance:
        time.sleep(delay := random.uniform(lo, hi))
        return delay
    return 0.0


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def write_csv(path: str | Path, rows: list[dict]) -> None:
    '''``rows`` を CSV ファイルとして書き出す（上書き）。

    Excel 互換のため UTF-8 BOM（``utf-8-sig``）とヘッダ行を付ける。
    ``rows`` が空なら警告し、ヘッダなしの空ファイルで上書きする。
    ``rows`` が ``None`` なら ``TypeError``。
    列順は全行のキーを、最初に現れた順に集めたもの。欠けたキーは空文字。
    書き込み失敗はログしたあと例外を再送出する。
    '''
    path = Path(path)
    try:
        if rows is None:
            raise TypeError('rows は None にできません')
        _ensure_parent(path)
        if not rows:
            logger.warning(f'[write_csv] {path} no rows')
            with open(path, mode='w', newline='', encoding='utf-8-sig'):
                pass
            return
        names = list(dict.fromkeys(k for row in rows for k in row))
        with open(path, mode='w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=names)
            w.writeheader()
            w.writerows(rows)
    except Exception as e:
        logger.error(f'[write_csv] {path} {type(e).__name__}: {e}')
        raise


def write_parquet(path: str | Path, rows: list[dict]) -> None:
    '''``rows`` を Parquet ファイルとして書き出す（上書き）。

    pyarrow を直接使う（pandas 非依存）。``rows`` が空なら警告し、0 行の
    テーブルで上書きする。``rows`` が ``None`` なら ``TypeError``。
    列名は全行のキーを、最初に現れた順に集める。先頭行に無いキーは ``None`` として
    その行に載せる（``from_pylist`` は先頭行のキーを列にするため）。
    列スキーマは各列の最初の non-None 値から推論されるので、**同一キーで型が
    混在するとエラーになる**ことがある点に注意。
    書き込み失敗はログしたあと例外を再送出する。
    '''
    import pyarrow as pa
    import pyarrow.parquet as pq

    path = Path(path)
    try:
        if rows is None:
            raise TypeError('rows は None にできません')
        _ensure_parent(path)
        if not rows:
            logger.warning(f'[write_parquet] {path} no rows')
            pq.write_table(pa.Table.from_pylist([]), path)
            return
        names = list(dict.fromkeys(k for row in rows for k in row))
        if list(rows[0]) != names:
            rows = [{k: rows[0].get(k) for k in names}, *rows[1:]]
        pq.write_table(pa.Table.from_pylist(rows), path)
    except Exception as e:
        logger.error(f'[write_parquet] {path} {type(e).__name__}: {e}')
        raise


def hash_name(key: str) -> str:
    return hashlib.md5(key.encode()).hexdigest()


def write_bytes(path: str | Path, data: bytes) -> bool:
    path = Path(path)
    try:
        _ensure_parent(path)
        path.write_bytes(data)
        return True
    except Exception as e:
        logger.error(f'[write_bytes] {path} {type(e).__name__}: {e}')
        return False


_log_paths: set[Path] = set()


def save_log(path: str | Path, level: str = 'WARNING') -> None:
    '''``level`` 以上のログを指定ファイルにも残す。同じ path への再呼び出しは無視する。'''
    path = Path(path).resolve()
    if path in _log_paths:
        return
    _ensure_parent(path)
    logger.add(path, level=level, encoding='utf-8')
    _log_paths.add(path)
