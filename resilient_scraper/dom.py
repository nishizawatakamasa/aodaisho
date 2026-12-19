from __future__ import annotations

from collections.abc import Callable, Iterator
import random
import re
import time
import unicodedata as ud
from pathlib import Path
from typing import Any, Literal

from loguru import logger
from patchright.sync_api import Frame as PatchFrame, Page as PatchPage, ElementHandle as PatchElementHandle, Response as PatchResponse
from playwright.sync_api import Frame as PlayFrame, Page as PlayPage, ElementHandle as PlayElementHandle, Response as PlayResponse
from selectolax.lexbor import LexborHTMLParser, LexborNode


Page = PatchPage | PlayPage
ElementHandle = PatchElementHandle | PlayElementHandle
Response = PatchResponse | PlayResponse
Frame = PatchFrame | PlayFrame

WaitState = Literal['attached', 'detached', 'visible', 'hidden']

_UNUSABLE_INLINE_URL = re.compile(r'(?i)^(?:#|javascript:|mailto:|tel:|data:)')

_ELEMENT_NEXT = 'nextElementSibling'
_ELEMENT_PREV = 'previousElementSibling'
_ELEMENT_PARENT = 'parentElement'

_NODE_NEXT = 'next'
_NODE_PREV = 'prev'
_NODE_PARENT = 'parent'


def _collect_str[T](items: list[T], getter: Callable[[T], str | None]) -> list[str]:
    return [v for item in items if (v := getter(item))]


def _nfkc(s: str) -> str:
    return ud.normalize('NFKC', s)


def _page_url_for_log(page: Page) -> str:
    try:
        return page.url
    except Exception:
        return '?'


def safe_page(page: Page) -> SafePage:
    return SafePage(page)


def safe_element(page: Page, elem: ElementHandle | None) -> SafeElement:
    return SafeElement(page, elem)


def safe_element_group(page: Page, elems: list[SafeElement]) -> SafeElementGroup:
    return SafeElementGroup(page, elems)


def safe_frame(page: Page, frame: Frame | None) -> SafeFrame:
    return SafeFrame(page, frame)


def safe_shadow_root(page: Page, host: ElementHandle | None) -> SafeShadowRoot:
    return SafeShadowRoot(page, host)


class _PageScoped:
    _page: Page

    def safe_element(self, elem: ElementHandle | None) -> SafeElement:
        return safe_element(self._page, elem)

    def safe_element_group(self, elems: list[SafeElement]) -> SafeElementGroup:
        return safe_element_group(self._page, elems)

    def safe_frame(self, frame: Frame | None) -> SafeFrame:
        return safe_frame(self._page, frame)

    def safe_shadow_root(self, host: ElementHandle | None) -> SafeShadowRoot:
        return safe_shadow_root(self._page, host)


def safe_parser(parser: LexborHTMLParser | None) -> SafeParser:
    return SafeParser(parser)


def safe_node(node: LexborNode | None) -> SafeNode:
    return SafeNode(node)


def safe_node_group(nodes: list[SafeNode]) -> SafeNodeGroup:
    return SafeNodeGroup(nodes)


class SafePage(_PageScoped):
    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def raw(self) -> Page:
        return self._page

    def into(self, selector: str) -> SafeElement:
        try:
            elem = self._page.query_selector(selector)
        except Exception as e:
            logger.warning(
                f'[into] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.safe_element(None)
        return self.safe_element(elem)

    def into_every(self, selector: str) -> SafeElementGroup:
        try:
            elems = self._page.query_selector_all(selector)
        except Exception as e:
            logger.warning(
                f'[into_every] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.safe_element_group([])
        return self.safe_element_group([self.safe_element(e) for e in elems])

    def until(self, selector: str, state: WaitState = 'attached', timeout: int = 15000) -> SafeElement:
        try:
            elem = self._page.wait_for_selector(selector, state=state, timeout=timeout)
            return self.safe_element(elem)
        except Exception as e:
            logger.warning(f'[until] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}')
            return self.safe_element(None)

    def goto(
        self,
        url: str | None,
        *,
        try_cnt: int = 3,
        wait_range: tuple[float, float] = (3, 6),
        **kwargs: Any,
    ) -> Response | None:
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
        new_page = self._page.context.new_page()
        try:
            res = safe_page(new_page).goto(url)
            if not res:
                return None
            if res.ok:
                return res.body()
            logger.warning(
                f'[bytes_at] HTTP {res.status} {res.status_text!r} | url={url!r} | response_url={res.url!r}'
            )
            return None
        except Exception as e:
            logger.warning(f'[bytes_at] {type(e).__name__}: {e} | url={url!r}')
            return None
        finally:
            new_page.close()


class SafeElement(_PageScoped):
    def __init__(self, page: Page, elem: ElementHandle | None) -> None:
        self._page = page
        self._elem = elem

    def __bool__(self) -> bool:
        return self._elem is not None

    @property
    def raw(self) -> ElementHandle | None:
        return self._elem

    def into(self, selector: str) -> SafeElement:
        if self._elem is None:
            return self.safe_element(None)
        try:
            elem = self._elem.query_selector(selector)
        except Exception as e:
            logger.warning(
                f'[into] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.safe_element(None)
        return self.safe_element(elem)

    def into_every(self, selector: str) -> SafeElementGroup:
        if self._elem is None:
            return self.safe_element_group([])
        try:
            elems = self._elem.query_selector_all(selector)
        except Exception as e:
            logger.warning(
                f'[into_every] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.safe_element_group([])
        return self.safe_element_group([self.safe_element(e) for e in elems])

    @property
    def frame(self) -> SafeFrame:
        if self._elem is None:
            return self.safe_frame(None)
        try:
            return self.safe_frame(self._elem.content_frame())
        except Exception as e:
            logger.error(f'[frame] {type(e).__name__}: {e}')
            return self.safe_frame(None)

    @property
    def shadow(self) -> SafeShadowRoot:
        return self.safe_shadow_root(self._elem)

    def _walk_relative(self, selector: str, axis: str, label: str) -> SafeElement:
        if self._elem is None:
            return self.safe_element(None)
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
            return self.safe_element(elem)
        except Exception as e:
            logger.error(f'[{label}] {self._elem} {type(e).__name__}: {e}')
            return self.safe_element(None)

    def after(self, selector: str) -> SafeElement:
        return self._walk_relative(selector, _ELEMENT_NEXT, 'after')

    def before(self, selector: str) -> SafeElement:
        return self._walk_relative(selector, _ELEMENT_PREV, 'before')

    def out(self, selector: str) -> SafeElement:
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


class SafeElementGroup(_PageScoped):
    def __init__(self, page: Page, elems: list[SafeElement]) -> None:
        self._page = page
        self._elems = elems

    def __iter__(self) -> Iterator[SafeElement]:
        return iter(self._elems)

    def __len__(self) -> int:
        return len(self._elems)

    def __getitem__(self, key: int | slice) -> SafeElement | SafeElementGroup:
        if isinstance(key, slice):
            return SafeElementGroup(self._page, self._elems[key])
        n = len(self._elems)
        if isinstance(key, int) and (key >= n or key < -n):
            return self.safe_element(None)
        return self._elems[key]

    def __add__(self, other: SafeElementGroup) -> SafeElementGroup:
        if not isinstance(other, SafeElementGroup):
            raise TypeError(
                'SafeElementGroup 同士のみ + で結合できます '
                f'（右辺は {type(other).__name__}）'
            )
        if self._page is not other._page:
            raise ValueError('異なる Page に紐づいた SafeElementGroup は結合できません')
        return SafeElementGroup(self._page, self._elems + other._elems)

    @property
    def raw(self) -> list[SafeElement]:
        return self._elems

    @property
    def seeking(self) -> SafeElementSeeker:
        """text を NFKC して strip したものをラベルにし、正規表現で探す。"""
        pairs: list[tuple[str, SafeElement]] = []
        for e in self._elems:
            if (t := e.text) and (t := _nfkc(t).strip()):
                pairs.append((t, e))
        return SafeElementSeeker(self._page, pairs)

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


class SafeElementSeeker(_PageScoped):
    def __init__(self, page: Page, pairs: list[tuple[str, SafeElement]]) -> None:
        self._page = page
        self._pairs = pairs

    def one(self, pattern: str) -> SafeElement:
        try:
            prog = re.compile(pattern)
            for text, e in self._pairs:
                if prog.search(text):
                    return e
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
        return self.safe_element(None)

    def all(self, pattern: str) -> SafeElementGroup:
        try:
            prog = re.compile(pattern)
            filtered = [e for text, e in self._pairs if prog.search(text)]
            return self.safe_element_group(filtered)
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
            return self.safe_element_group([])


class SafeFrame(_PageScoped):
    def __init__(self, page: Page, frame: Frame | None) -> None:
        self._page = page
        self._frame = frame

    def __bool__(self) -> bool:
        return self._frame is not None

    @property
    def raw(self) -> Frame | None:
        return self._frame

    def into(self, selector: str) -> SafeElement:
        if self._frame is None:
            return self.safe_element(None)
        try:
            elem = self._frame.query_selector(selector)
        except Exception as e:
            logger.warning(
                f'[into] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.safe_element(None)
        return self.safe_element(elem)

    def into_every(self, selector: str) -> SafeElementGroup:
        if self._frame is None:
            return self.safe_element_group([])
        try:
            elems = self._frame.query_selector_all(selector)
        except Exception as e:
            logger.warning(
                f'[into_every] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.safe_element_group([])
        return self.safe_element_group([self.safe_element(e) for e in elems])

    def until(self, selector: str, state: WaitState = 'attached', timeout: int = 15000) -> SafeElement:
        if self._frame is None:
            return self.safe_element(None)
        try:
            elem = self._frame.wait_for_selector(selector, state=state, timeout=timeout)
            return self.safe_element(elem)
        except Exception as e:
            logger.warning(
                f'[until] {type(e).__name__}: {e} | selector={selector!r} | url={_page_url_for_log(self._page)!r}'
            )
            return self.safe_element(None)


class SafeShadowRoot(_PageScoped):
    def __init__(self, page: Page, host: ElementHandle | None) -> None:
        self._page = page
        self._host = host

    def __bool__(self) -> bool:
        if self._host is None:
            return False
        try:
            return bool(self._host.evaluate('el => Boolean(el.shadowRoot)'))
        except Exception as e:
            logger.error(f'[shadow] {type(e).__name__}: {e}')
            return False

    def into(self, selector: str) -> SafeElement:
        if not self:
            return self.safe_element(None)
        try:
            elem = self._host.evaluate_handle(
                '(el, sel) => el.shadowRoot?.querySelector(sel) ?? null',
                selector,
            ).as_element()
            return self.safe_element(elem)
        except Exception as e:
            logger.error(f'[shadow into] {type(e).__name__}: {e} | selector={selector!r}')
            return self.safe_element(None)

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

    def into_every(self, selector: str) -> SafeElementGroup:
        if not self:
            return self.safe_element_group([])
        try:
            elems = self._shadow_matches(selector)
            return self.safe_element_group([self.safe_element(e) for e in elems])
        except Exception as e:
            logger.error(
                f'[shadow into_every] {type(e).__name__}: {e} | selector={selector!r}'
            )
            return self.safe_element_group([])

    def until(self, selector: str, timeout: int = 15000) -> SafeElement:
        '''
        wait_for_selector は shadow root を同じようには扱えない。
        代わりに wait_for_function を使う（state='attached' 相当に固定）。
        '''
        if not self:
            return self.safe_element(None)
        frame = self._host.owner_frame()
        if frame is None:
            logger.warning('[shadow until] owner_frame is None')
            return self.safe_element(None)
        try:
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
            return self.safe_element(None)


class SafeParser:
    def __init__(self, parser: LexborHTMLParser | None) -> None:
        self._parser = parser

    def __bool__(self) -> bool:
        return self._parser is not None

    @property
    def raw(self) -> LexborHTMLParser | None:
        return self._parser

    def into(self, selector: str) -> SafeNode:
        if self._parser is None:
            return safe_node(None)
        node = self._parser.css_first(selector)
        return safe_node(node)

    def into_every(self, selector: str) -> SafeNodeGroup:
        if self._parser is None:
            return safe_node_group([])
        nodes = self._parser.css(selector)
        return safe_node_group([safe_node(n) for n in nodes])


class SafeNode:
    def __init__(self, node: LexborNode | None) -> None:
        self._node = node

    def __bool__(self) -> bool:
        return self._node is not None

    @property
    def raw(self) -> LexborNode | None:
        return self._node

    def into(self, selector: str) -> SafeNode:
        if self._node is None:
            return safe_node(None)
        node = self._node.css_first(selector)
        return safe_node(node)

    def into_every(self, selector: str) -> SafeNodeGroup:
        if self._node is None:
            return safe_node_group([])
        nodes = self._node.css(selector)
        return safe_node_group([safe_node(n) for n in nodes])

    def _walk_relative(self, selector: str, axis: str) -> SafeNode:
        if self._node is None:
            return safe_node(None)
        cur = getattr(self._node, axis)
        while cur is not None:
            if cur.is_element_node and cur.css_matches(selector):
                return safe_node(cur)
            cur = getattr(cur, axis)
        return safe_node(None)

    def after(self, selector: str) -> SafeNode:
        return self._walk_relative(selector, _NODE_NEXT)

    def before(self, selector: str) -> SafeNode:
        return self._walk_relative(selector, _NODE_PREV)

    def out(self, selector: str) -> SafeNode:
        return self._walk_relative(selector, _NODE_PARENT)

    @property
    def text(self) -> str | None:
        if self._node is None:
            return None
        return text if (text := self._node.text()) else None

    def attr(self, attr_name: str) -> str | None:
        if self._node is None:
            return None
        return attr if (attr := self._node.attributes.get(attr_name)) else None


class SafeNodeGroup:
    def __init__(self, nodes: list[SafeNode]) -> None:
        self._nodes = nodes

    def __iter__(self) -> Iterator[SafeNode]:
        return iter(self._nodes)

    def __len__(self) -> int:
        return len(self._nodes)

    def __getitem__(self, key: int | slice) -> SafeNode | SafeNodeGroup:
        if isinstance(key, slice):
            return SafeNodeGroup(self._nodes[key])
        n = len(self._nodes)
        if isinstance(key, int) and (key >= n or key < -n):
            return safe_node(None)
        return self._nodes[key]

    def __add__(self, other: SafeNodeGroup) -> SafeNodeGroup:
        if not isinstance(other, SafeNodeGroup):
            raise TypeError(
                'SafeNodeGroup 同士のみ + で結合できます '
                f'（右辺は {type(other).__name__}）'
            )
        return SafeNodeGroup(self._nodes + other._nodes)

    @property
    def raw(self) -> list[SafeNode]:
        return self._nodes

    @property
    def seeking(self) -> SafeNodeSeeker:
        """text を NFKC して strip したものをラベルにし、正規表現で探す。"""
        pairs: list[tuple[str, SafeNode]] = []
        for n in self._nodes:
            if (t := n.text) and (t := _nfkc(t).strip()):
                pairs.append((t, n))
        return SafeNodeSeeker(pairs)

    @property
    def texts(self) -> list[str]:
        return _collect_str(self._nodes, lambda n: n.text)

    def attrs(self, attr_name: str) -> list[str]:
        return _collect_str(self._nodes, lambda n: n.attr(attr_name))


class SafeNodeSeeker:
    def __init__(self, pairs: list[tuple[str, SafeNode]]) -> None:
        self._pairs = pairs

    def one(self, pattern: str) -> SafeNode:
        try:
            prog = re.compile(pattern)
            for text, n in self._pairs:
                if prog.search(text):
                    return n
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
        return safe_node(None)

    def all(self, pattern: str) -> SafeNodeGroup:
        try:
            prog = re.compile(pattern)
            filtered = [n for text, n in self._pairs if prog.search(text)]
            return safe_node_group(filtered)
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
            return safe_node_group([])
