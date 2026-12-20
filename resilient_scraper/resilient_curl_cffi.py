from __future__ import annotations

import random
import time
from types import TracebackType
from typing import Any, Self

from curl_cffi.requests import Response, Session
from loguru import logger


class CurlPool:
    def __init__(
        self,
        *,
        impersonate: str = 'chrome',
        recycle: int | None = None,
        session_options: dict[str, Any] | None = None,
    ) -> None:
        if recycle is not None and recycle < 1:
            raise ValueError(f'recycle は 1 以上で指定してください (got {recycle})')
        self._impersonate = impersonate
        self._recycle = recycle
        self._session_options = dict(session_options or {})
        self._session: Session | None = None
        self._recycle_calls = 0
        self._entered = False

    def __enter__(self) -> Self:
        self._entered = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if not self._entered:
            return
        try:
            self._close()
        finally:
            self._recycle_calls = 0
            self._entered = False

    def next_session(self) -> Session:
        """curl_cffi の Session を返す。

        初回は Session を遅延オープンする。閉じていれば開き直す。
        これらはカウントせず、その回はそこで終わる。
        準備ができている呼び出しだけ内部カウンタが進み、``recycle`` の閾値で Session を再生成する。
        """
        if not self._entered:
            raise RuntimeError('with ブロックの外で next_session() を呼べません')
        if self._prepare():
            return self._session
        self._recycle_calls += 1
        self._maybe_recycle()
        return self._session

    def _prepare(self) -> bool:
        """未準備なら開き直す。そのとき True。"""
        if self._session is None:
            self._open()
            return True
        if self._session._closed:
            self._close()
            self._open()
            logger.warning('[next_session] session closed, reopened')
            return True
        return False

    def _maybe_recycle(self) -> None:
        """間隔に達していれば Session を作り直す。"""
        if self._recycle and self._recycle_calls % self._recycle == 0:
            self._close()
            self._open()

    def _open(self) -> Session:
        options = dict(self._session_options)
        options['impersonate'] = self._impersonate
        options['retry'] = 0
        options['raise_for_status'] = False
        session = Session(**options)
        self._session = session
        return session

    def _close(self) -> None:
        try:
            if self._session is not None and not self._session._closed:
                self._session.close()
        finally:
            self._session = None


def open_curl(
    *,
    impersonate: str = 'chrome',
    recycle: int | None = None,
    **session_options: Any,
) -> CurlPool:
    """curl_cffi の Session を使い回すプールを開く。

    URL の列に対して HTML を取る用途。``impersonate`` と ``session_options`` は
    ``Session`` に渡す。同じキーは ``impersonate`` 引数が優先する。
    ``retry`` は 0、``raise_for_status`` は False に固定する。
    ``recycle`` 回 ``next_session`` したあと、次の ``next_session`` の前に Session を作り直す。

    例::

        with open_curl(impersonate='chrome', recycle=100) as pool:
            session = resilient_session(pool.next_session())
            response = session.get(url)
    """
    return CurlPool(
        impersonate=impersonate,
        recycle=recycle,
        session_options=session_options,
    )


def resilient_session(session: Session) -> ResilientSession:
    return ResilientSession(session)


class ResilientSession:
    def __init__(self, session: Session) -> None:
        self._session = session

    @property
    def raw(self) -> Session:
        return self._session

    def get(
        self,
        url: str | None,
        *,
        try_cnt: int = 3,
        wait_range: tuple[float, float] = (3, 6),
        **kwargs: Any,
    ) -> Response | None:
        """``url`` を取得する。

        例外のときだけ ``try_cnt`` 回まで試し、間隔は ``wait_range`` 秒。
        同じ Session でリトライする。尽きたら ``None``。
        ステータス付きの応答（403 など）はそのまま返す。
        ステータスは ``status_code``、最終 URL は ``url``、本文は ``content``。
        ``kwargs`` は ``Session.get`` に渡す。
        """
        if try_cnt < 1:
            raise ValueError(f'try_cnt は 1 以上で指定してください (got {try_cnt})')
        if len(wait_range) != 2:
            raise ValueError(f'wait_range は 2 要素で指定してください (got {wait_range})')
        lo, hi = wait_range
        if lo < 0 or hi < 0:
            raise ValueError(f'wait_range は 0 以上で指定してください (got {lo}, {hi})')
        if lo > hi:
            raise ValueError(f'wait_range は lo <= hi で指定してください (got {lo} > {hi})')
        if not url:
            return None
        for i in range(try_cnt):
            try:
                return self._session.get(url, **kwargs)
            except Exception as e:
                reason = f'{type(e).__name__}: {e}'
            logger.warning(f'[get] retry ({i + 1}/{try_cnt}) {reason}: {url!r}')
            if i + 1 < try_cnt:
                time.sleep(random.uniform(*wait_range))
        logger.error(f'[get] retries exhausted ({try_cnt}): {url!r}')
        return None
