import os
import sqlite3
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing, contextmanager
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from loguru import logger
from tqdm import tqdm

def _sqlite_value(value: Any) -> Any:
    '''pandas の NumPy スカラーと pd.NA を、sqlite3 がバインドできる型にする。

    register_adapter では足りない。np.int64 は buffer を持つので、
    sqlite3 がアダプタより先に BLOB として結び付ける。
    '''
    if value is pd.NA:
        return None
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    return value


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _quote_ident(name: str) -> str:
    if not name or '"' in name:
        raise ValueError(f'invalid identifier: {name!r}')
    return f'"{name}"'


def _connect(path: Path, *, mode: str) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + f'?mode={mode}'
    conn = sqlite3.connect(uri, uri=True, timeout=30.0, autocommit=True)
    if mode != 'ro':
        try:
            conn.execute('PRAGMA journal_mode = WAL')
            conn.execute('PRAGMA synchronous = NORMAL')
        except Exception:
            conn.close()
            raise
    return conn


class Table:
    def __init__(self, conn: sqlite3.Connection, name: str) -> None:
        self._conn = conn
        self._name = name
        self._quoted_name = _quote_ident(name)

    def _insert_sql(self, cols: Sequence[str]) -> str:
        quoted_cols = ', '.join(_quote_ident(c) for c in cols)
        placeholders = ', '.join(['?'] * len(cols))
        return f'INSERT INTO {self._quoted_name} ({quoted_cols}) VALUES ({placeholders})'

    def _write(self, op: str, sql: str, values: Sequence[Any]) -> None:
        try:
            self._conn.execute(sql, tuple(_sqlite_value(v) for v in values))
        except Exception as e:
            logger.error(f'[{op}] {self._name} {type(e).__name__}: {e}')
            raise

    def insert(self, row: Mapping[str, Any]) -> None:
        if not row:
            logger.error(f'[insert] {self._name} empty row')
            raise ValueError('empty row')
        sql = self._insert_sql(list(row))
        self._write('insert', sql, tuple(row.values()))

    def upsert(self, row: Mapping[str, Any], on: str) -> None:
        '''on で指定した列の値が同じならレコード上書き。対象列はスキーマで TEXT UNIQUE のようにする。'''
        if on not in row:
            logger.error(f'[upsert] {self._name} {on!r} missing from row')
            raise ValueError(f'{on!r} missing from row')
        sets = ', '.join(
            f'{_quote_ident(c)}=excluded.{_quote_ident(c)}' for c in row if c != on
        )
        action = f'UPDATE SET {sets}' if sets else 'NOTHING'
        sql = f'{self._insert_sql(list(row))} ON CONFLICT({_quote_ident(on)}) DO {action}'
        self._write('upsert', sql, tuple(row.values()))


class SqliteDb:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def create_table(self, name: str, schema: Mapping[str, str]) -> None:
        '''schema（列名 → SQL の型断片）でテーブルを作成する。既にあればエラー。

        値は TEXT や TEXT UNIQUE のように列定義へそのまま埋める。列名だけをクォートする。
        '''
        if not schema:
            raise ValueError('schema must not be empty')
        col_sql = ', '.join(f'{_quote_ident(col)} {typ}' for col, typ in schema.items())
        sql = f'CREATE TABLE {_quote_ident(name)} ({col_sql})'
        try:
            self._conn.execute(sql)
        except Exception as e:
            logger.error(f'[create_table] {name} {type(e).__name__}: {e}')
            raise

    def info(self) -> None:
        '''各テーブルの CREATE 文、現在の行数、NULLを含むカラムを表示する。'''
        try:
            tables = self._conn.execute(
                '''
                SELECT name, sql FROM sqlite_schema
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                ORDER BY name
                '''
            ).fetchall()
            for i, (name, sql) in enumerate(tables):
                q_name = _quote_ident(name)
                cols = [
                    r[1] for r in self._conn.execute(f'PRAGMA table_info({q_name})')
                ]
                aggs = ['COUNT(*)'] + [
                    f'COUNT(*) - COUNT({_quote_ident(c)})' for c in cols
                ]
                total, *null_counts = self._conn.execute(
                    f'SELECT {", ".join(aggs)} FROM {q_name}'
                ).fetchone()
                if i:
                    print()
                print(sql)
                print(f'rows: {total:,}')
                for col, cnt in zip(cols, null_counts):
                    if cnt > 0:
                        print(f'  NULL {col}: {cnt:,} ({cnt / total * 100:.1f}%)')
        except Exception as e:
            logger.error(f'[info] {type(e).__name__}: {e}')
            raise

    def table(self, name: str) -> Table:
        return Table(self._conn, name)

    def read_sql(self, sql: str, params: Sequence[Any] | None = None) -> pd.DataFrame:
        '''sql を実行し、結果を DataFrame で返す。プレースホルダの値は params に置く。'''
        try:
            return pd.read_sql_query(sql, self._conn, params=params)
        except Exception as e:
            logger.error(f'[read_sql] {type(e).__name__}: {e}')
            raise


def create_sqlite(path: str | Path) -> None:
    '''空の SQLite ファイルを作る。既にあればエラー。'''
    path = Path(path)
    try:
        if path.exists():
            raise FileExistsError(path)
        _ensure_parent(path)
        with closing(_connect(path, mode='rwc')):
            pass
    except Exception as e:
        logger.error(f'[create_sqlite] {path} {type(e).__name__}: {e}')
        raise


@contextmanager
def open_sqlite(path: str | Path) -> Iterator[SqliteDb]:
    '''既存の SQLite ファイルを読み書きで開く。ファイルが無ければエラー。'''
    path = Path(path)
    try:
        conn = _connect(path, mode='rw')
    except Exception as e:
        logger.error(f'[open_sqlite] {path} {type(e).__name__}: {e}')
        raise
    with closing(conn):
        yield SqliteDb(conn)


def _read_rowids(path: Path, table: str) -> list[int]:
    sql = f'SELECT rowid FROM {_quote_ident(table)} ORDER BY rowid'
    with closing(_connect(path, mode='ro')) as conn:
        return [rowid for (rowid,) in conn.execute(sql)]


def _spans(rowids: Sequence[int], size: int) -> list[tuple[int, int]]:
    '''昇順の全 rowid を size 件ずつに切り、(先頭, 末尾) にする。

    リストがテーブル上の rowid を欠かさず昇順に並べたものなので、
    BETWEEN 先頭 AND 末尾 はその塊の行だけになる。
    欠番があっても、その間の rowid はテーブルに無い。
    '''
    return [(chunk[0], chunk[-1]) for chunk in batched(rowids, size)]


def _map_workers(workers: int | None) -> int:
    '''省略時のワーカー数。Windows の ProcessPoolExecutor は61が上限。'''
    if workers is not None:
        return workers
    n = os.process_cpu_count() or 1
    if os.name == 'nt':
        return min(n, 61)
    return n


def _auto_chunksize(n: int, workers: int) -> int:
    '''省略時の chunksize。1タスク最大64行で、タスク数はワーカー数のおよそ4倍。'''
    max_rows_per_task = 64
    tasks_per_worker = 4
    return max(1, min(max_rows_per_task, n // (workers * tasks_per_worker)))


def _map_row_error(rowid: int, exc: Exception) -> str:
    here = Path(__file__).name
    frames: list[str] = []
    for frame in traceback.extract_tb(exc.__traceback__):
        name = Path(frame.filename).name
        if name == here:
            continue
        frames.append(f'{name}:{frame.lineno} {frame.name}')
    message = f'rowid={rowid} {type(exc).__name__}: {exc}'
    if not frames:
        return message
    return f'{message} | {" > ".join(frames)}'


def _map_range[T](
    path: Path,
    table: str,
    fn: Callable[[dict[str, Any]], T],
    bounds: tuple[int, int],
) -> tuple[list[T], list[str]]:
    sql = f'SELECT rowid, * FROM {_quote_ident(table)} WHERE rowid BETWEEN ? AND ? ORDER BY rowid'
    results: list[T] = []
    errors: list[str] = []
    with closing(_connect(path, mode='ro')) as conn:
        cur = conn.execute(sql, bounds)
        # 先頭の rowid は失敗ログ用。fn に渡す dict には入れない。
        cols = [d[0] for d in cur.description[1:]]
        for rowid, *values in cur:
            try:
                results.append(fn(dict(zip(cols, values))))
            except Exception as e:
                errors.append(_map_row_error(rowid, e))
    return results, errors


def map_sqlite[T](
    path: str | Path,
    table: str,
    fn: Callable[[dict[str, Any]], T],
    *,
    workers: int | None = None,
    chunksize: int | None = None,
) -> list[T]:
    '''table の各行を dict にして fn に渡し、プロセス並列で処理した結果を rowid 順のリストで返す。

    fn はモジュールのトップレベルに定義すること（子プロセスへ pickle で渡すため）。
    fn が例外を出した行は結果から除き、rowid 付きで親プロセスのログに残す。
    '''
    # 子プロセスの作業ディレクトリに依存しないように絶対パスにする。
    path = Path(path).resolve()
    try:
        rowids = _read_rowids(path, table)
    except Exception as e:
        logger.error(f'[map_sqlite] {table} {type(e).__name__}: {e}')
        raise
    if not rowids:
        return []
    n_workers = _map_workers(workers)
    size = chunksize if chunksize is not None else _auto_chunksize(len(rowids), n_workers)
    spans = _spans(rowids, size)
    out: list[T] = []
    # map は投入順に返す。spans が rowid 順なので、結果も rowid 順になる。
    with ProcessPoolExecutor(max_workers=n_workers) as ex:
        parts = ex.map(partial(_map_range, path, table, fn), spans)
        with tqdm(total=len(rowids), unit='row', desc=table, disable=None) as pbar:
            for results, errors in parts:
                out.extend(results)
                for msg in errors:
                    logger.error(f'[map_sqlite] {table} {msg}')
                # 失敗行も進める。結果から除いてもバーが最後まで届く。
                pbar.update(len(results) + len(errors))
    return out
