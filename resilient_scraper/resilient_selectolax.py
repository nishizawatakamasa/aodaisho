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


def parse_html(html: str | bytes, **kwargs: Any) -> LexborHTMLParser | None:
    try:
        return LexborHTMLParser(html, **kwargs)
    except Exception as e:
        logger.error(f'[parse_html] {type(e).__name__}: {e}')
        return None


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
