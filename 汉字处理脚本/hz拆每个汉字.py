import json
import os

# 读取原始 word.json
with open('word.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

# 创建 hanzi 文件夹（如果不存在）
os.makedirs('hanzi', exist_ok=True)

# 遍历每个汉字对象
for item in data:
    word = item.get('word')
    if not word:
        continue  # 跳过没有 word 字段的条目
    # 构建文件路径（注意：如果汉字是特殊字符，系统通常支持）
    file_path = os.path.join('hanzi', f'{word}.json')
    # 写入该汉字对应的完整数据
    with open(file_path, 'w', encoding='utf-8') as out_f:
        json.dump(item, out_f, ensure_ascii=False, indent=2)

print(f'成功生成 {len(data)} 个汉字 JSON 文件到 hanzi 文件夹。')