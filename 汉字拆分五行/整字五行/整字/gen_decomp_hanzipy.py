# -*- coding: utf-8 -*-
"""
拆字部件表生成器（基于 hanzipy 的 HanziDecomposer）

用途：为字表里的全部汉字重新拆解，生成 拆字部件.json，
      供 zhengzi_wuxing_v6.py 的"拆字部件兜底"使用。

拆解档位：取 hanzipy 的
  once     —— 一级拆解（整字拆成最直接的几块，如 鹰 -> 䧹 + 鸟）
  radical  —— 部首级拆解（继续下拆到部首/基础形，如 鹰 -> 广 + 亻 + 隹 + 鸟）
两档取并集，一级拆解在前、部首级拆解在后，保证"含义明显的偏旁部首"优先命中。

过滤：
  1. hanzipy 的缺字占位符 "No glyph available"；
  2. CJK 笔画图元（U+31C0–U+31E3，如 ㇒ ㇆ ㇉ ），它们只是笔画形状、无语义；
  3. 重复构件。
注意：一、丨、十、乙 等既是笔画又是部首，保留不过滤。

用法：
    pip install hanzipy
    python3 gen_decomp_hanzipy.py
输出：
    拆字部件.json   {汉字: [构件, ...]}
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
CHARTABLE = "字表_码点汉字.txt"
OUTFILE = "拆字部件.json"

BAD = {"No glyph available"}
STROKE_BLOCK = set(chr(cp) for cp in range(0x31C0, 0x31E4))


def norm(comps):
    """过滤占位符与笔画图元，去重，返回干净构件列表。"""
    out = []
    for c in comps:
        if not c or c in BAD:
            continue
        if set(c) <= STROKE_BLOCK:
            continue
        if c in out:
            continue
        out.append(c)
    return out


def load_chartable():
    p = os.path.join(BASE, CHARTABLE)
    chars = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 2:
                    chars.append(parts[1])
    return chars


def main():
    try:
        from hanzipy.decomposer import HanziDecomposer
    except ImportError:
        sys.exit("缺少依赖，请先执行：pip install hanzipy")

    chars = load_chartable()
    print("字表字数:", len(chars))

    d = HanziDecomposer()

    table = {}
    empty = []
    fail = []
    for ch in chars:
        try:
            dec = d.decompose(ch)
        except Exception:
            fail.append(ch)
            table[ch] = []
            continue
        once = dec.get("once") or []
        radical = dec.get("radical") or []
        comps = norm(list(once) + list(radical))
        if not comps:
            empty.append(ch)
        table[ch] = comps

    out = os.path.join(BASE, OUTFILE)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(table, f, ensure_ascii=False, separators=(",", ":"))

    total_comps = sum(len(v) for v in table.values())
    print("输出:", out)
    print("条目数:", len(table))
    print("平均构件数: %.2f" % (total_comps / max(1, len(table))))
    print("空构件条目:", len(empty), empty[:20])
    print("拆解失败:", len(fail), fail[:20])


if __name__ == "__main__":
    main()
