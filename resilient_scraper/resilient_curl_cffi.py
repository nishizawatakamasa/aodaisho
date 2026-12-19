import random
import time
from types import TracebackType
from typing import Any, Self

from curl_cffi.requests import Response, Session
from loguru import logger


class CurlSession:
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
        self._uses = 0
        self._entered = False

    def __enter__(self) -> Self:
        self._open()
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
            self._uses = 0
            self._entered = False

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
        例外のあとは Session を作り直す。尽きたら ``None``。
        ステータス付きの応答（403 など）はそのまま返す。
        ステータスは ``status_code``、最終 URL は ``url``、本文は ``content``。
        ``kwargs`` は ``Session.get`` に渡す。
        """
        if not self._entered:
            raise RuntimeError('with ブロックの外で get() を呼べません')
        if not url:
            return None
        self._maybe_recycle()
        session = self._session
        if session is None:
            raise RuntimeError('with ブロックの外で get() を呼べません')
        for i in range(try_cnt):
            try:
                response = session.get(url, **kwargs)
                self._uses += 1
                return response
            except Exception as e:
                reason = f'{type(e).__name__}: {e}'
            logger.warning(f'[get] retry ({i + 1}/{try_cnt}) {reason}: {url!r}')
            self._close()
            session = self._open()
            if i + 1 < try_cnt:
                time.sleep(random.uniform(*wait_range))
        logger.error(f'[get] retries exhausted ({try_cnt}): {url!r}')
        return None

    def _maybe_recycle(self) -> None:
        """``recycle`` 回の応答が済んでいれば、この取得の前に Session を作り直す。"""
        if self._recycle and self._uses and self._uses % self._recycle == 0:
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
            if self._session is not None:
                self._session.close()
        finally:
            self._session = None


def open_curl(
    *,
    impersonate: str = 'chrome',
    recycle: int | None = None,
    **session_options: Any,
) -> CurlSession:
    """curl_cffi のセッションを開く。

    URL の列に対して HTML を取る用途。``impersonate`` と ``session_options`` は
    ``Session`` に渡す。同じキーは ``impersonate`` 引数が優先する。
    ``retry`` は 0、``raise_for_status`` は False に固定する。
    ``recycle`` 回の応答ごとに Session を作り直し、次の ``get`` を始める前に閉じる。

    例::

        with open_curl(impersonate='chrome', recycle=100) as session:
            response = session.get(url)
    """
    return CurlSession(
        impersonate=impersonate,
        recycle=recycle,
        session_options=session_options,
    )
