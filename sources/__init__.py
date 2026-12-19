"""来源注册表：code -> 来源模块。

加一个新网站：在 sources/ 新建 bj_xxx.py（暴露 CODE / NAME / fetch(since)），
在这里 import 并加入 _MODULES，然后在 docs/sources.md 登记、在 config.yaml 里
添加开关即可；weekly.py 主流程不需要改动。
"""
from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType
from typing import Callable

from . import bj_fgw, bj_ggzy, bj_ghzrzyw, bj_jtw, bj_swj, bj_zjw
from .common import Item, filter_items

# 这里的顺序 = 邮件正文里来源分组的默认顺序
_MODULES: list[ModuleType] = [
    bj_ggzy,
    bj_jtw,
    bj_swj,
    bj_fgw,
    bj_zjw,
    bj_ghzrzyw,
]


@dataclass(frozen=True)
class SourceSpec:
    code: str
    name: str
    fetch: Callable[[object], list[Item]]


SOURCES: dict[str, SourceSpec] = {
    module.CODE: SourceSpec(
        code=module.CODE,
        name=module.NAME,
        fetch=module.fetch,
    )
    for module in _MODULES
}


def get_source(code: str) -> SourceSpec:
    try:
        return SOURCES[code]
    except KeyError as exc:
        known = ", ".join(SOURCES)
        raise KeyError(f"未知来源 {code!r}；已注册来源：{known}") from exc


__all__ = ["Item", "SourceSpec", "SOURCES", "get_source", "filter_items"]
