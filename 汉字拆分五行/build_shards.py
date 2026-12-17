#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把缩写版汉字拆解数据按“编码前两位”切成小分片，供网页按需加载。

背景：整份 JSON 约 2MB，若每次打开页面都全量加载，既费流量也拖慢首屏。
这里把 14809 条记录按 Unicode 编码的前两位十六进制分组，
生成 82 个 24KB 左右的分片；网页只需取目标字所在的那一片。
"""

import json
import os
from collections import defaultdict

SRC = "hanzi_recursive_result_min.json"
OUT_DIR = os.path.join("hanzi_split_view", "data")


def main():
    with open(SRC, encoding="utf-8") as f:
        data = json.load(f)

    # 下划线开头的是元信息（缩写说明、结构代码表、部件结构补充表）
    meta = {k: v for k, v in data.items() if k.startswith("_")}
    records = {k: v for k, v in data.items() if not k.startswith("_")}

    os.makedirs(OUT_DIR, exist_ok=True)

    # 公共元信息单独一个小文件，所有分片共用，避免重复存储
    meta_obj = {
        "abbr": meta.get("_abbr", {}),
        "cm": meta.get("_cm", {}),
        "ps": meta.get("_ps", {}),
    }
    meta_path = os.path.join(OUT_DIR, "meta.js")
    with open(meta_path, "w", encoding="utf-8") as f:
        f.write("window.__HZM__=" +
                json.dumps(meta_obj, ensure_ascii=False, separators=(",", ":")) + ";\n")

    groups = defaultdict(dict)
    for k, v in records.items():
        groups[k[:2]][k] = v

    total = 0
    biggest = ("", 0)
    for pre, obj in sorted(groups.items()):
        obj = {k: obj[k] for k in sorted(obj)}
        path = os.path.join(OUT_DIR, pre + ".js")
        payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        with open(path, "w", encoding="utf-8") as f:
            f.write("window.__HZD__=window.__HZD__||{};\n")
            f.write('window.__HZD__["' + pre + '"]=' + payload + ";\n")
        size = os.path.getsize(path)
        if size > biggest[1]:
            biggest = (pre, size)
        total += len(obj)

    print("数据源:", SRC)
    print("分片目录:", OUT_DIR)
    print("分片数:", len(groups), "| 记录总数:", total)
    print("最大分片: %s.js (%.1f KB)" % (biggest[0], biggest[1] / 1024))
    print("meta.js (%.1f KB)" % (os.path.getsize(meta_path) / 1024))


if __name__ == "__main__":
    main()
