#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
from typing import List

from hanzipy.decomposer import HanziDecomposer

decomposer = HanziDecomposer()

def get_components(char: str) -> List[str]:
    """
    拆解汉字，返回合并后的部件列表（once + radical 去重），
    并过滤掉无效部件（如包含 "No glyph" 的条目）
    """
    try:
        result = decomposer.decompose(char)
        if not isinstance(result, dict):
            return []
        
        once = result.get('once', [])
        radical = result.get('radical', [])
        combined = once + radical
        
        # 去重（保持顺序）
        seen = set()
        unique = []
        for item in combined:
            if item not in seen:
                seen.add(item)
                unique.append(item)
        
        # ===== 新增：过滤无效部件 =====
        filtered = []
        for item in unique:
            # 跳过空字符串
            if not item or not item.strip():
                continue
            # 跳过包含 "No glyph" 的（不区分大小写）
            if "no glyph" in item.lower():
                continue
            filtered.append(item)
        # ================================
        
        return filtered
    except Exception as e:
        print(f"拆解 '{char}' 出错: {e}")
        return []

def main():
    json_file = "word.json"
    backup_file = json_file + ".bak"
    
    if os.path.exists(json_file):
        os.rename(json_file, backup_file)
        print(f"已备份至 {backup_file}")
    
    with open(backup_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    for entry in data:
        word = entry.get("word")
        entry["components"] = get_components(word) if word else []
    
    # 关键改动：indent=None 使输出紧凑，数组不换行
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    
    print(f"完成，已更新 {json_file}")

if __name__ == "__main__":
    main()