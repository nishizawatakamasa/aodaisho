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


def _nfkc(s: str) -> str:
    return ud.normalize('NFKC', s)


def _self_matches(node: LexborNode, selector: str) -> bool:
    found = node.css_first(selector)
    return found is not None and found.mem_id == node.mem_id


def _descendant_matches(node: LexborNode, selector: str) -> list[LexborNode]:
    return [n for n in node.css(selector) if n.mem_id != node.mem_id]


def _first_descendant_match(node: LexborNode, selector: str) -> LexborNode | None:
    for n in node.css(selector):
        if n.mem_id != node.mem_id:
            return n
    return None


def resilient_parser(parser: LexborHTMLParser | None) -> ResilientParser:
    return ResilientParser(parser)


def resilient_node(node: LexborNode | None) -> ResilientNode:
    return ResilientNode(node)


def resilient_node_group(nodes: list[ResilientNode]) -> ResilientNodeGroup:
    return ResilientNodeGroup(nodes)


class ResilientParser:
    def __init__(self, parser: LexborHTMLParser | None) -> None:
        self._parser = parser

    def __bool__(self) -> bool:
        return self._parser is not None

    @property
    def raw(self) -> LexborHTMLParser | None:
        return self._parser

    def into(self, selector: str) -> ResilientNode:
        if self._parser is None:
            return resilient_node(None)
        try:
            node = self._parser.css_first(selector)
            return resilient_node(node)
        except Exception as e:
            logger.warning(f'[into] {type(e).__name__}: {e} | selector={selector!r}')
            return resilient_node(None)

    def into_every(self, selector: str) -> ResilientNodeGroup:
        if self._parser is None:
            return resilient_node_group([])
        try:
            nodes = self._parser.css(selector)
            return resilient_node_group([resilient_node(n) for n in nodes])
        except Exception as e:
            logger.warning(f'[into_every] {type(e).__name__}: {e} | selector={selector!r}')
            return resilient_node_group([])


class ResilientNode:
    def __init__(self, node: LexborNode | None) -> None:
        self._node = node

    def __bool__(self) -> bool:
        return self._node is not None

    @property
    def raw(self) -> LexborNode | None:
        return self._node

    def into(self, selector: str) -> ResilientNode:
        if self._node is None:
            return resilient_node(None)
        try:
            return resilient_node(_first_descendant_match(self._node, selector))
        except Exception as e:
            logger.warning(f'[into] {type(e).__name__}: {e} | selector={selector!r}')
            return resilient_node(None)

    def into_every(self, selector: str) -> ResilientNodeGroup:
        if self._node is None:
            return resilient_node_group([])
        try:
            nodes = _descendant_matches(self._node, selector)
            return resilient_node_group([resilient_node(n) for n in nodes])
        except Exception as e:
            logger.warning(f'[into_every] {type(e).__name__}: {e} | selector={selector!r}')
            return resilient_node_group([])

    def _walk_relative(self, selector: str, axis: str, label: str) -> ResilientNode:
        if self._node is None:
            return resilient_node(None)
        try:
            cur = getattr(self._node, axis)
            while cur is not None:
                if cur.is_element_node and _self_matches(cur, selector):
                    return resilient_node(cur)
                cur = getattr(cur, axis)
            return resilient_node(None)
        except Exception as e:
            logger.warning(f'[{label}] {type(e).__name__}: {e} | selector={selector!r}')
            return resilient_node(None)

    def after(self, selector: str) -> ResilientNode:
        return self._walk_relative(selector, _NODE_NEXT, 'after')

    def before(self, selector: str) -> ResilientNode:
        return self._walk_relative(selector, _NODE_PREV, 'before')

    def out(self, selector: str) -> ResilientNode:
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


class ResilientNodeGroup:
    def __init__(self, nodes: list[ResilientNode]) -> None:
        self._nodes = nodes

    def __iter__(self) -> Iterator[ResilientNode]:
        return iter(self._nodes)

    def __len__(self) -> int:
        return len(self._nodes)

    def __getitem__(self, key: int | slice) -> ResilientNode | ResilientNodeGroup:
        if isinstance(key, slice):
            return ResilientNodeGroup(self._nodes[key])
        n = len(self._nodes)
        if isinstance(key, int) and (key >= n or key < -n):
            return resilient_node(None)
        return self._nodes[key]

    def __add__(self, other: ResilientNodeGroup) -> ResilientNodeGroup:
        if not isinstance(other, ResilientNodeGroup):
            raise TypeError(
                'ResilientNodeGroup 同士のみ + で結合できます '
                f'（右辺は {type(other).__name__}）'
            )
        return ResilientNodeGroup(self._nodes + other._nodes)

    @property
    def raw(self) -> list[ResilientNode]:
        return self._nodes

    @property
    def seeking(self) -> ResilientNodeSeeker:
        """text を NFKC して strip したものをラベルにし、正規表現で探す。"""
        pairs: list[tuple[str, ResilientNode]] = []
        for n in self._nodes:
            if (t := n.text) and (t := _nfkc(t).strip()):
                pairs.append((t, n))
        return ResilientNodeSeeker(pairs)

    @property
    def texts(self) -> list[str]:
        return _collect_str(self._nodes, lambda n: n.text)

    def attrs(self, attr_name: str) -> list[str]:
        return _collect_str(self._nodes, lambda n: n.attr(attr_name))


class ResilientNodeSeeker:
    def __init__(self, pairs: list[tuple[str, ResilientNode]]) -> None:
        self._pairs = pairs

    def one(self, pattern: str) -> ResilientNode:
        try:
            prog = re.compile(pattern)
            for text, n in self._pairs:
                if prog.search(text):
                    return n
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
        return resilient_node(None)

    def all(self, pattern: str) -> ResilientNodeGroup:
        try:
            prog = re.compile(pattern)
            filtered = [n for text, n in self._pairs if prog.search(text)]
            return resilient_node_group(filtered)
        except Exception as e:
            logger.warning(f'[seeking] {type(e).__name__}: {e} | pattern={pattern!r}')
            return resilient_node_group([])
