from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass, fields
import random
import re
import time
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Self
import unicodedata as ud

from camoufox.sync_api import Camoufox
from loguru import logger
from patchright.sync_api import (
    BrowserContext as PatchrightBrowserContext,
    ElementHandle as PatchrightElementHandle,
    Frame as PatchrightFrame,
    Page as PatchrightPage,
    Playwright,
    Response as PatchrightResponse,
    sync_playwright,
)
from playwright.sync_api import (
    BrowserContext as PlaywrightBrowserContext,
    ElementHandle as PlaywrightElementHandle,
    Frame as PlaywrightFrame,
    Page as PlaywrightPage,
    Response as PlaywrightResponse,
)

Page = PatchrightPage | PlaywrightPage
Context = PatchrightBrowserContext | PlaywrightBrowserContext


@dataclass(frozen=True, slots=True)
class RecycleEvery:
    browser: int | None = None
    context: int | None = None
    page: int | None = None

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            if value is not None and value < 1:
                raise ValueError(f'{f.name} は 1 以上で指定してください (got {value})')


class _PlaywrightSessionBase:
    def __init__(
        self,
        *,
        browser_options: dict[str, Any] | None = None,
        context_options: dict[str, Any] | None = None,
        recycle: RecycleEvery | None = None,
        setup_context: Callable[[Context], None] | None = None,
    ) -> None:
        self._recycle_every = recycle or RecycleEvery()
        self._browser_options = browser_options or {}
        self._context_options = context_options or {}
        self._setup_context = setup_context
        self._browser = None
        self._context: Context | None = None
        self._page: Page | None = None
        self._page_crashed = False
        self._recycle_calls = 0
        self._entered = False

    def next_page(self) -> Page:
        """Playwright の Page を返す。

        初回は browser → context → page を遅延オープンする。
        ブラウザが切断されていればブラウザから、context が無ければ context から、
        ページが無い・閉じている・クラッシュしていればページだけを作り直す。
        これらはカウントせず、その回はそこで終わる。
        準備ができている呼び出しだけ内部カウンタが進み、``RecycleEvery`` の閾値で page / context / browser を再生成する。
        """
        if not self._entered:
            raise RuntimeError('with ブロックの外で next_page() を呼べません')
        if self._prepare():
            return self._page
        self._recycle_calls += 1
        self._recycle()
        return self._page

    def _prepare(self) -> bool:
        """未準備なら開き直す。そのとき True。"""
        if self._browser is None:
            self._open_browser()
            return True
        if not self._browser.is_connected():
            try:
                self._close_browser()
            except Exception as e:
                logger.warning(f'[next_page] {type(e).__name__}: {e}')
            self._open_browser()
            logger.warning('[next_page] browser disconnected, reopened')
            return True
        if self._context is None:
            self._open_context()
            logger.warning('[next_page] context missing, reopened')
            return True
        if self._page is not None and not self._page.is_closed() and not self._page_crashed:
            try:
                # title() のような同期呼び出しを挟み、listener を走らせる。
                # title() が例外になったときに _page_crashed = True にするのは保険。
                self._page.title()
            except Exception as e:
                logger.warning(f'[next_page] {type(e).__name__}: {e}')
                self._page_crashed = True
        if self._page_crashed:
            try:
                self._close_page()
            except Exception as e:
                logger.warning(f'[next_page] {type(e).__name__}: {e}')
            self._open_page()
            logger.warning('[next_page] page crashed, reopened')
            return True
        if self._page is None or self._page.is_closed():
            self._open_page()
            logger.warning('[next_page] page missing or closed, reopened')
            return True
        return False

    def _recycle(self) -> None:
        """間隔に達していれば browser、context、page の順で作り直す。"""
        if (b := self._recycle_every.browser) and self._recycle_calls % b == 0:
            self._close_browser()
            self._open_browser()
        elif (c := self._recycle_every.context) and self._recycle_calls % c == 0:
            self._close_context()
            self._open_context()
        elif (p := self._recycle_every.page) and self._recycle_calls % p == 0:
            self._close_page()
            self._open_page()

    def _on_page_crash(self, page: Page) -> None:
        if page is self._page:
            self._page_crashed = True

    def _open_page(self) -> None:
        self._page_crashed = False
        self._page = self._context.new_page()
        self._page.on('crash', self._on_page_crash)

    def _close_page(self) -> None:
        try:
            if self._page is not None:
                self._page.close()
        finally:
            self._page = None
            self._page_crashed = False

    def _open_context(self) -> None:
        self._context = self._browser.new_context(**self._context_options)
        if self._setup_context is not None:
            self._setup_context(self._context)
        self._open_page()

    def _close_context(self) -> None:
        try:
            self._close_page()
        finally:
            try:
                if self._context is not None:
                    self._context.close()
            finally:
                self._context = None


class PatchrightSession(_PlaywrightSessionBase):
    def __init__(
        self,
        *,
        browser_options: dict[str, Any] | None = None,
        context_options: dict[str, Any] | None = None,
        recycle: RecycleEvery | None = None,
        setup_context: Callable[[Context], None] | None = None,
    ) -> None:
        super().__init__(
            browser_options=browser_options,
            context_options=context_options,
            recycle=recycle,
            setup_context=setup_context,
        )
        self._pw: Playwright | None = None

    def __enter__(self) -> Self:
        self._pw = sync_playwright().start()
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
            self._close_browser()
        finally:
            try:
                if self._pw is not None:
                    self._pw.stop()
            finally:
                self._pw = None
                self._recycle_calls = 0
                self._entered = False

    def _open_browser(self) -> None:
        self._browser = self._pw.chromium.launch(**self._browser_options)
        self._open_context()

    def _close_browser(self) -> None:
        try:
            self._close_context()
        finally:
            try:
                if self._browser is not None:
                    self._browser.close()
            finally:
                self._browser = None


class CamoufoxSession(_PlaywrightSessionBase):
    def __init__(
        self,
        *,
        browser_options: dict[str, Any] | None = None,
        context_options: dict[str, Any] | None = None,
        recycle: RecycleEvery | None = None,
        setup_context: Callable[[Context], None] | None = None,
    ) -> None:
        super().__init__(
            browser_options=browser_options,
            context_options=context_options,
            recycle=recycle,
            setup_context=setup_context,
        )
        if self._browser_options.get('persistent_context'):
            raise ValueError('persistent_context=True は指定できません')
        self._stack: ExitStack | None = None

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
            self._close_browser()
        finally:
            self._recycle_calls = 0
            self._entered = False

    def _open_browser(self) -> None:
        fox = Camoufox(**self._browser_options)
        self._stack = ExitStack()
        self._browser = self._stack.enter_context(fox)
        self._open_context()

    def _close_browser(self) -> None:
        try:
            self._close_context()
        finally:
            try:
                if self._stack is not None:
                    self._stack.close()
            finally:
                self._stack = None
                self._browser = None


def open_patchright(
    *,
    browser_options: dict[str, Any] | None = None,
    context_options: dict[str, Any] | None = None,
    recycle: RecycleEvery | None = None,
    setup_context: Callable[[Context], None] | None = None,
) -> PatchrightSession:
    """Patchright ブラウザセッションを開く。

    例::

        with open_patchright(
            browser_options={'channel': 'chrome', 'headless': False},
            context_options={'viewport': {'width': 1920, 'height': 1080}},
            recycle=RecycleEvery(browser=300, context=100, page=20),
        ) as session:
            page = session.next_page()
    """
    return PatchrightSession(
        browser_options=browser_options,
        context_options=context_options,
        recycle=recycle,
        setup_context=setup_context,
    )


def open_camoufox(
    *,
    browser_options: dict[str, Any] | None = None,
    context_options: dict[str, Any] | None = None,
    recycle: RecycleEvery | None = None,
    setup_context: Callable[[Context], None] | None = None,
) -> CamoufoxSession:
    """Camoufox ブラウザセッションを開く。

    例::

        with open_camoufox(
            browser_options={'headless': False, 'humanize': True},
            context_options={'viewport': {'width': 1920, 'height': 1080}},
            recycle=RecycleEvery(browser=300, context=100, page=20),
        ) as session:
            page = session.next_page()
    """
    return CamoufoxSession(
        browser_options=browser_options,
        context_options=context_options,
        recycle=recycle,
        setup_context=setup_context,
    )


ElementHandle = PatchrightElementHandle | PlaywrightElementHandle
Response = PatchrightResponse | PlaywrightResponse
Frame = PatchrightFrame | PlaywrightFrame

WaitState = Literal['attached', 'visible']

_UNUSABLE_INLINE_URL = re.compile(r'(?i)^(?:#|javascript:|mailto:|tel:|data:)')

_ELEMENT_NEXT = 'nextElementSibling'
_ELEMENT_PREV = 'previousElementSibling'
_ELEMENT_PARENT = 'parentElement'


def _collect_str[T](items: list[T], getter: Callable[[T], str | None]) -> list[str]:
    return [v for item in items if (v := getter(item))]


def _nfkc(s: str) -> str:
    return ud.normalize('NFKC', s)


def _page_url_for_log(page: Page) -> str:
    try:
        return page.url
    except Exception:
        return '?'


def resilient_page(page: Page) -> ResilientPage:
    return ResilientPage(page)


def resilient_element(page: Page, elem: ElementHandle | None) -> ResilientElement:
    return ResilientElement(page, elem)


def resilient_element_group(page: Page, elems: list[ResilientElement]) -> ResilientElementGroup:
    return ResilientElementGroup(page, elems)


def resilient_frame(page: Page, frame: Frame | None) -> ResilientFrame:
    return ResilientFrame(page, frame)


def resilient_shadow_root(page: Page, host: ElementHandle | None) -> ResilientShadowRoot:
    return ResilientShadowRoot(page, host)


class _PageScoped:
    _page: Page

    def resilient_element(self, elem: ElementHandle | None) -> ResilientElement:
        return resilient_element(self._page, elem)

    def resilient_element_group(self, elems: list[ResilientElement]) -> ResilientElementGroup:
        return resilient_element_group(self._page, elems)

    def resilient_frame(self, frame: Frame | None) -> ResilientFrame:
        return resilient_frame(self._page, frame)

    def resilient_shadow_root(self, host: ElementHandle | None) -> ResilientShadowRoot:
        return resilient_shadow_root(self._page, host)


class ResilientPage(_PageScoped):
    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def raw(self) -> Page:
        return self._page

    def into(self, selector: str) -> ResilientElement:
        try:
            elem = self._page.query_selector(selector)
        except Exception as e:
            logger.warning(
                f'[into] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.resilient_element(None)
        return self.resilient_element(elem)

    def into_every(self, selector: str) -> ResilientElementGroup:
        try:
            elems = self._page.query_selector_all(selector)
        except Exception as e:
            logger.warning(
                f'[into_every] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.resilient_element_group([])
        return self.resilient_element_group([self.resilient_element(e) for e in elems])

    def until(self, selector: str, state: WaitState = 'attached', timeout: int = 15000) -> ResilientElement:
        try:
            elem = self._page.wait_for_selector(selector, state=state, timeout=timeout)
            return self.resilient_element(elem)
        except Exception as e:
            logger.warning(f'[until] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}')
            return self.resilient_element(None)

    def goto(
        self,
        url: str | None,
        *,
        try_cnt: int = 3,
        wait_range: tuple[float, float] = (3, 6),
        **kwargs: Any,
    ) -> Response | None:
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
                response = self._page.goto(url, **kwargs)
                if response is not None:
                    return response
                reason = 'response is None'
            except Exception as e:
                reason = f'{type(e).__name__}: {e}'
            logger.warning(f'[goto] retry ({i+1}/{try_cnt}) {reason}: {url!r}')
            if i + 1 < try_cnt:
                time.sleep(random.uniform(*wait_range))
        logger.error(f'[goto] retries exhausted ({try_cnt}): {url!r}')
        return None

    def content(self) -> str | None:
        try:
            return self._page.content() or None
        except Exception as e:
            logger.warning(f'[content] {type(e).__name__}: {e} | url={_page_url_for_log(self._page)!r}')
            return None

    def bytes_at(self, url: str | None) -> bytes | None:
        if not url:
            return None
        new_page = None
        data: bytes | None = None
        try:
            new_page = self._page.context.new_page()
            res = resilient_page(new_page).goto(url)
            if not res:
                return None
            if res.ok:
                data = res.body()
            else:
                logger.warning(
                    f'[bytes_at] HTTP {res.status} {res.status_text!r} | url={url!r} | response_url={res.url!r}'
                )
        except Exception as e:
            logger.warning(f'[bytes_at] {type(e).__name__}: {e} | url={url!r}')
            data = None
        finally:
            if new_page is not None:
                try:
                    new_page.close()
                except Exception as e:
                    logger.warning(f'[bytes_at] {type(e).__name__}: {e} | url={url!r}')
        return data


class ResilientElement(_PageScoped):
    def __init__(self, page: Page, elem: ElementHandle | None) -> None:
        self._page = page
        self._elem = elem

    def __bool__(self) -> bool:
        return self._elem is not None

    @property
    def raw(self) -> ElementHandle | None:
        return self._elem

    def into(self, selector: str) -> ResilientElement:
        if self._elem is None:
            return self.resilient_element(None)
        try:
            elem = self._elem.query_selector(selector)
        except Exception as e:
            logger.warning(
                f'[into] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.resilient_element(None)
        return self.resilient_element(elem)

    def into_every(self, selector: str) -> ResilientElementGroup:
        if self._elem is None:
            return self.resilient_element_group([])
        try:
            elems = self._elem.query_selector_all(selector)
        except Exception as e:
            logger.warning(
                f'[into_every] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.resilient_element_group([])
        return self.resilient_element_group([self.resilient_element(e) for e in elems])

    @property
    def frame(self) -> ResilientFrame:
        if self._elem is None:
            return self.resilient_frame(None)
        try:
            return self.resilient_frame(self._elem.content_frame())
        except Exception as e:
            logger.error(f'[frame] {type(e).__name__}: {e}')
            return self.resilient_frame(None)

    @property
    def shadow(self) -> ResilientShadowRoot:
        return self.resilient_shadow_root(self._elem)

    def _walk_relative(self, selector: str, axis: str, label: str) -> ResilientElement:
        if self._elem is None:
            return self.resilient_element(None)
        try:
            elem = self._elem.evaluate_handle(
                '''(el, args) => {
                    const [sel, axis] = args;
                    let cur = el[axis];
                    while (cur) {
                        if (cur.matches(sel)) return cur;
                        cur = cur[axis];
                    }
                    return null;
                }''',
                [selector, axis],
            ).as_element()
            return self.resilient_element(elem)
        except Exception as e:
            logger.error(f'[{label}] {self._elem} {type(e).__name__}: {e}')
            return self.resilient_element(None)

    def after(self, selector: str) -> ResilientElement:
        return self._walk_relative(selector, _ELEMENT_NEXT, 'after')

    def before(self, selector: str) -> ResilientElement:
        return self._walk_relative(selector, _ELEMENT_PREV, 'before')

    def out(self, selector: str) -> ResilientElement:
        return self._walk_relative(selector, _ELEMENT_PARENT, 'out')

    @property
    def text(self) -> str | None:
        if self._elem is None:
            return None
        try:
            return text if (text := self._elem.text_content()) else None
        except Exception as e:
            logger.warning(
                f'[text] {type(e).__name__}: {e} | url={_page_url_for_log(self._page)!r}'
            )
            return None

    def attr(self, attr_name: str) -> str | None:
        if self._elem is None:
            return None
        try:
            return attr if (attr := self._elem.get_attribute(attr_name)) else None
        except Exception as e:
            logger.warning(
                f'[attr] {type(e).__name__}: {e} | attr={attr_name!r} | url={_page_url_for_log(self._page)!r}'
            )
            return None

    def _resolved_url_from_attr(self, attr_name: str) -> str | None:
        if self._elem is None:
            return None
        try:
            got = self._elem.evaluate(
                '''(el, name) => {
                    const raw = el.getAttribute(name);
                    if (raw == null) return null;
                    const a = raw.trim();
                    if (!a) return null;
                    try {
                        return [a, new URL(a, el.baseURI).href];
                    } catch {
                        return [a, null];
                    }
                }''',
                attr_name,
            )
        except Exception as e:
            verb = 'src' if attr_name == 'src' else 'url'
            logger.warning(
                f'[{verb}] {type(e).__name__}: {e} | attr={attr_name!r} | url={_page_url_for_log(self._page)!r}'
            )
            return None
        if not got:
            return None
        raw, resolved = got
        if _UNUSABLE_INLINE_URL.search(raw):
            return None
        return resolved or None

    @property
    def url(self) -> str | None:
        return self._resolved_url_from_attr('href')

    @property
    def src(self) -> str | None:
        return self._resolved_url_from_attr('src')

    def scroll(self) -> None:
        if self._elem is None:
            logger.warning('[scroll] element is None')
            return
        try:
            self._elem.evaluate(
                '''(el) => el.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });'''
            )
            self._elem.wait_for_element_state('stable')
        except Exception as e:
            logger.warning(f'[scroll] {type(e).__name__}: {e} | url={_page_url_for_log(self._page)!r}')

    @staticmethod
    def _isolate_visibility_css(scope: str, attr: str) -> str:
        return (
            f'{scope} * {{\n'
            f'  visibility: hidden !important;\n'
            f'}}\n'
            f'[{attr}],\n'
            f'[{attr}] * {{\n'
            f'  visibility: visible !important;\n'
            f'}}\n'
        )

    def _isolate_apply(self, attr: str, css: str, style_id: str) -> None:
        self._elem.evaluate(
            '''(el, args) => {
                const [attr, css, styleId] = args;
                el.setAttribute(attr, '');
                const s = document.createElement('style');
                s.id = styleId;
                s.textContent = css;
                (document.head || document.documentElement).appendChild(s);
            }''',
            [attr, css, style_id],
        )

    def _isolate_remove(self, attr: str, style_id: str) -> None:
        try:
            self._elem.evaluate(
                '''(el, args) => {
                    const [attr, styleId] = args;
                    el.removeAttribute(attr);
                    const node = document.getElementById(styleId);
                    if (node) node.remove();
                }''',
                [attr, style_id],
            )
        except Exception as e:
            logger.warning(
                f'[screenshot isolate cleanup] {type(e).__name__}: {e} | url={_page_url_for_log(self._page)!r}'
            )

    def screenshot(
        self,
        path: Path,
        image_type: Literal['png', 'jpeg'] = 'png',
        *,
        isolate: bool = False,
        isolate_scope: str = 'body',
        isolate_attr: str = 'data-resilient-scraper-screenshot-root',
        isolate_style_id: str = 'resilient-scraper-screenshot-isolate',
    ) -> bool:
        if self._elem is None:
            logger.warning('[screenshot] element is None')
            return False
        if isolate:
            style_id = f'{isolate_style_id}-{time.time_ns()}'
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if isolate:
                css = self._isolate_visibility_css(isolate_scope, isolate_attr)
                self._isolate_apply(isolate_attr, css, style_id)
            self._elem.screenshot(
                path=path,
                type=image_type,
                animations='disabled',
            )
            return True
        except Exception as e:
            logger.warning(f'[screenshot] {type(e).__name__}: {e} | url={_page_url_for_log(self._page)!r}')
            return False
        finally:
            if isolate:
                self._isolate_remove(isolate_attr, style_id)


class ResilientElementGroup(_PageScoped):
    def __init__(self, page: Page, elems: list[ResilientElement]) -> None:
        self._page = page
        self._elems = elems

    def __iter__(self) -> Iterator[ResilientElement]:
        return iter(self._elems)

    def __len__(self) -> int:
        return len(self._elems)

    def __getitem__(self, key: int | slice) -> ResilientElement | ResilientElementGroup:
        if isinstance(key, slice):
            return ResilientElementGroup(self._page, self._elems[key])
        n = len(self._elems)
        if isinstance(key, int) and (key >= n or key < -n):
            return self.resilient_element(None)
        return self._elems[key]

    def __add__(self, other: ResilientElementGroup) -> ResilientElementGroup:
        if not isinstance(other, ResilientElementGroup):
            raise TypeError(
                'ResilientElementGroup 同士のみ + で結合できます '
                f'（右辺は {type(other).__name__}）'
            )
        if self._page is not other._page:
            raise ValueError('異なる Page に紐づいた ResilientElementGroup は結合できません')
        return ResilientElementGroup(self._page, self._elems + other._elems)

    @property
    def raw(self) -> list[ResilientElement]:
        return self._elems

    @property
    def seeking(self) -> ResilientElementSeeker:
        """text を NFKC して strip したものをラベルにし、正規表現で探す。"""
        pairs: list[tuple[str, ResilientElement]] = []
        for e in self._elems:
            if (t := e.text) and (t := _nfkc(t).strip()):
                pairs.append((t, e))
        return ResilientElementSeeker(self._page, pairs)

    @property
    def texts(self) -> list[str]:
        return _collect_str(self._elems, lambda e: e.text)

    def attrs(self, attr_name: str) -> list[str]:
        return _collect_str(self._elems, lambda e: e.attr(attr_name))

    @property
    def urls(self) -> list[str]:
        return _collect_str(self._elems, lambda e: e.url)

    @property
    def srcs(self) -> list[str]:
        return _collect_str(self._elems, lambda e: e.src)


class ResilientElementSeeker(_PageScoped):
    def __init__(self, page: Page, pairs: list[tuple[str, ResilientElement]]) -> None:
        self._page = page
        self._pairs = pairs

    def one(self, pattern: str) -> ResilientElement:
        try:
            prog = re.compile(pattern)
            for text, e in self._pairs:
                if prog.search(text):
                    return e
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
        return self.resilient_element(None)

    def all(self, pattern: str) -> ResilientElementGroup:
        try:
            prog = re.compile(pattern)
            filtered = [e for text, e in self._pairs if prog.search(text)]
            return self.resilient_element_group(filtered)
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
            return self.resilient_element_group([])


class ResilientFrame(_PageScoped):
    def __init__(self, page: Page, frame: Frame | None) -> None:
        self._page = page
        self._frame = frame

    @property
    def raw(self) -> Frame | None:
        return self._frame

    def into(self, selector: str) -> ResilientElement:
        if self._frame is None:
            return self.resilient_element(None)
        try:
            elem = self._frame.query_selector(selector)
        except Exception as e:
            logger.warning(
                f'[into] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.resilient_element(None)
        return self.resilient_element(elem)

    def into_every(self, selector: str) -> ResilientElementGroup:
        if self._frame is None:
            return self.resilient_element_group([])
        try:
            elems = self._frame.query_selector_all(selector)
        except Exception as e:
            logger.warning(
                f'[into_every] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.resilient_element_group([])
        return self.resilient_element_group([self.resilient_element(e) for e in elems])

    def until(self, selector: str, state: WaitState = 'attached', timeout: int = 15000) -> ResilientElement:
        if self._frame is None:
            return self.resilient_element(None)
        try:
            elem = self._frame.wait_for_selector(selector, state=state, timeout=timeout)
            return self.resilient_element(elem)
        except Exception as e:
            logger.warning(
                f'[until] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.resilient_element(None)


class ResilientShadowRoot(_PageScoped):
    def __init__(self, page: Page, host: ElementHandle | None) -> None:
        self._page = page
        self._host = host

    def into(self, selector: str) -> ResilientElement:
        if self._host is None:
            return self.resilient_element(None)
        try:
            elem = self._host.evaluate_handle(
                '(el, sel) => el.shadowRoot?.querySelector(sel) ?? null',
                selector,
            ).as_element()
            return self.resilient_element(elem)
        except Exception as e:
            logger.error(f'[shadow into] {type(e).__name__}: {e} | selector={selector!r}')
            return self.resilient_element(None)

    def _shadow_matches(self, selector: str) -> list[ElementHandle]:
        array_handle = self._host.evaluate_handle(
            '(el, sel) => el.shadowRoot?.querySelectorAll(sel) ?? []',
            selector,
        )
        try:
            props = array_handle.get_properties()
        finally:
            array_handle.dispose()
        adopted: list[ElementHandle] = []
        try:
            for key in sorted((k for k in props if k.isdigit()), key=int):
                handle = props.pop(key)
                elem = handle.as_element()
                if elem is None:
                    handle.dispose()
                    continue
                adopted.append(elem)
            return adopted
        except Exception:
            for elem in adopted:
                elem.dispose()
            raise
        finally:
            for handle in props.values():
                handle.dispose()

    def into_every(self, selector: str) -> ResilientElementGroup:
        if self._host is None:
            return self.resilient_element_group([])
        try:
            elems = self._shadow_matches(selector)
            return self.resilient_element_group([self.resilient_element(e) for e in elems])
        except Exception as e:
            logger.error(
                f'[shadow into_every] {type(e).__name__}: {e} | selector={selector!r}'
            )
            return self.resilient_element_group([])

    def until(self, selector: str, timeout: int = 15000) -> ResilientElement:
        '''
        wait_for_selector は shadow root を同じようには扱えない。
        代わりに wait_for_function を使う（state='attached' 相当に固定）。
        '''
        if self._host is None:
            return self.resilient_element(None)
        try:
            frame = self._host.owner_frame()
            if frame is None:
                logger.warning('[shadow until] owner_frame is None')
                return self.resilient_element(None)
            frame.wait_for_function(
                '([el, sel]) => Boolean(el.shadowRoot?.querySelector(sel))',
                arg=[self._host, selector],
                timeout=timeout,
            )
            return self.into(selector)
        except Exception as e:
            logger.warning(
                f'[shadow until] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.resilient_element(None)
