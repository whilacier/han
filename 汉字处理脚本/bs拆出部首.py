import json
import os
from collections import defaultdict

# 输入文件路径（请根据实际位置修改）
input_file = 'word.json'
# 输出目录
output_dir = 'radicals_split'

# 确保输出目录存在
os.makedirs(output_dir, exist_ok=True)

# 读取原始数据
with open(input_file, 'r', encoding='utf-8') as f:
    data = json.load(f)

# 按 radicals 分组，并只保留指定字段
groups = defaultdict(list)
for entry in data:
    radicals = entry.get('radicals', '')
    if not radicals:
        continue  # 跳过无部首条目
    # 提取所需字段
    simplified_entry = {
        'word': entry.get('word', ''),
        'oldword': entry.get('oldword', ''),
        'strokes': entry.get('strokes', ''),
        'pinyin': entry.get('pinyin', ''),
        'radicals': entry.get('radicals', '')
    }
    groups[radicals].append(simplified_entry)

# 为每个部首生成 JSON 文件
for radicals, entries in groups.items():
    # 用部首字符串作为文件名（若包含特殊字符，可做替换，这里直接使用）
    filename = f"{radicals}.json"
    filepath = os.path.join(output_dir, filename)
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)

print(f"完成！共生成 {len(groups)} 个文件，仅保留指定字段。")