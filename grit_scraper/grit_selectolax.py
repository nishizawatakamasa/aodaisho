from __future__ import annotations

from collections.abc import Callable, Iterator
import re
import unicodedata as ud
from typing import Any

from loguru import logger
from selectolax.lexbor import LexborHTMLParser, LexborNode


def parse_html(html: str | bytes, **kwargs: Any) -> LexborHTMLParser | None:
    try:
        return LexborHTMLParser(html, **kwargs)
    except Exception as e:
        logger.error(f'[parse_html] {type(e).__name__}: {e}')
        return None


_NODE_NEXT = 'next'
_NODE_PREV = 'prev'
_NODE_PARENT = 'parent'


def _collect_str[T](items: list[T], getter: Callable[[T], str | None]) -> list[str]:
    return [v for item in items if (v := getter(item))]


def grit_parser(parser: LexborHTMLParser | None) -> GritParser:
    return GritParser(parser)


def grit_node(node: LexborNode | None) -> GritNode:
    return GritNode(node)


def grit_node_group(nodes: list[GritNode]) -> GritNodeGroup:
    return GritNodeGroup(nodes)


class GritParser:
    def __init__(self, parser: LexborHTMLParser | None) -> None:
        self._parser = parser

    def __bool__(self) -> bool:
        return self._parser is not None

    @property
    def raw(self) -> LexborHTMLParser | None:
        return self._parser

    def into(self, selector: str) -> GritNode:
        if self._parser is None:
            return grit_node(None)
        try:
            node = self._parser.css_first(selector)
            return grit_node(node)
        except Exception as e:
            logger.warning(f'[into] {type(e).__name__}: {e} | selector={selector!r}')
            return grit_node(None)

    def into_every(self, selector: str) -> GritNodeGroup:
        if self._parser is None:
            return grit_node_group([])
        try:
            nodes = self._parser.css(selector)
            return grit_node_group([grit_node(n) for n in nodes])
        except Exception as e:
            logger.warning(f'[into_every] {type(e).__name__}: {e} | selector={selector!r}')
            return grit_node_group([])


class GritNode:
    def __init__(self, node: LexborNode | None) -> None:
        self._node = node

    def __bool__(self) -> bool:
        return self._node is not None

    @property
    def raw(self) -> LexborNode | None:
        return self._node

    def into(self, selector: str) -> GritNode:
        if self._node is None:
            return grit_node(None)
        try:
            for n in self._node.css(selector):
                if n.mem_id != self._node.mem_id:
                    return grit_node(n)
            return grit_node(None)
        except Exception as e:
            logger.warning(f'[into] {type(e).__name__}: {e} | selector={selector!r}')
            return grit_node(None)

    def into_every(self, selector: str) -> GritNodeGroup:
        if self._node is None:
            return grit_node_group([])
        try:
            nodes = [n for n in self._node.css(selector) if n.mem_id != self._node.mem_id]
            return grit_node_group([grit_node(n) for n in nodes])
        except Exception as e:
            logger.warning(f'[into_every] {type(e).__name__}: {e} | selector={selector!r}')
            return grit_node_group([])

    def _self_matches(self, node: LexborNode, selector: str) -> bool:
        found = node.css_first(selector)
        return found is not None and found.mem_id == node.mem_id

    def _walk_relative(self, selector: str, axis: str, label: str) -> GritNode:
        if self._node is None:
            return grit_node(None)
        try:
            cur = getattr(self._node, axis)
            while cur is not None:
                if cur.is_element_node and self._self_matches(cur, selector):
                    return grit_node(cur)
                cur = getattr(cur, axis)
            return grit_node(None)
        except Exception as e:
            logger.warning(f'[{label}] {type(e).__name__}: {e} | selector={selector!r}')
            return grit_node(None)

    def after(self, selector: str) -> GritNode:
        return self._walk_relative(selector, _NODE_NEXT, 'after')

    def before(self, selector: str) -> GritNode:
        return self._walk_relative(selector, _NODE_PREV, 'before')

    def out(self, selector: str) -> GritNode:
        return self._walk_relative(selector, _NODE_PARENT, 'out')

    @property
    def text(self) -> str | None:
        if self._node is None:
            return None
        return text if (text := self._node.text()) else None

    def attr(self, attr_name: str) -> str | None:
        if self._node is None:
            return None
        return attr if (attr := self._node.attributes.get(attr_name)) else None


class GritNodeGroup:
    def __init__(self, nodes: list[GritNode]) -> None:
        self._nodes = nodes

    def __iter__(self) -> Iterator[GritNode]:
        return iter(self._nodes)

    def __len__(self) -> int:
        return len(self._nodes)

    def __getitem__(self, key: int | slice) -> GritNode | GritNodeGroup:
        if isinstance(key, slice):
            return GritNodeGroup(self._nodes[key])
        n = len(self._nodes)
        if isinstance(key, int) and (key >= n or key < -n):
            return grit_node(None)
        return self._nodes[key]

    def __add__(self, other: GritNodeGroup) -> GritNodeGroup:
        if not isinstance(other, GritNodeGroup):
            raise TypeError(
                'GritNodeGroup 同士のみ + で結合できます '
                f'（右辺は {type(other).__name__}）'
            )
        return GritNodeGroup(self._nodes + other._nodes)

    @property
    def raw(self) -> list[GritNode]:
        return self._nodes

    @property
    def seeking(self) -> GritNodeSeeker:
        """text を NFKC して strip したものをラベルにし、正規表現で探す。"""
        pairs: list[tuple[str, GritNode]] = []
        for n in self._nodes:
            if (t := n.text) and (t := ud.normalize('NFKC', t).strip()):
                pairs.append((t, n))
        return GritNodeSeeker(pairs)

    @property
    def texts(self) -> list[str]:
        return _collect_str(self._nodes, lambda n: n.text)

    def attrs(self, attr_name: str) -> list[str]:
        return _collect_str(self._nodes, lambda n: n.attr(attr_name))


class GritNodeSeeker:
    def __init__(self, pairs: list[tuple[str, GritNode]]) -> None:
        self._pairs = pairs

    def one(self, pattern: str) -> GritNode:
        try:
            prog = re.compile(pattern)
            for text, n in self._pairs:
                if prog.search(text):
                    return n
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
        return grit_node(None)

    def all(self, pattern: str) -> GritNodeGroup:
        try:
            prog = re.compile(pattern)
            filtered = [n for text, n in self._pairs if prog.search(text)]
            return grit_node_group(filtered)
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
            return grit_node_group([])
