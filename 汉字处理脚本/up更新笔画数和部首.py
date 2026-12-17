import json

# 加载字典数据
with open('Dictionary.json', 'r', encoding='utf-8') as f:
    dict_data = json.load(f)

# 读取你的原始JSON
with open('word.json', 'r', encoding='utf-8') as f:
    your_data = json.load(f)

# 统计
total = len(your_data)
updated_strokes = 0
updated_radicals = 0
skipped_radicals = 0
not_found = 0

for item in your_data:
    word = item.get('word', '')
    if not word:
        continue
    if word not in dict_data:
        not_found += 1
        continue
    info = dict_data[word]

    # 更新笔画数（总是更新）
    if 'strokes_total' in info:
        new_strokes = str(info['strokes_total'])
        if item.get('strokes') != new_strokes:
            item['strokes'] = new_strokes
            updated_strokes += 1

    # 更新部首，但仅当原字段不存在或为空时
    if 'radical' in info:
        new_radical = info['radical']
        # 检查原数据是否有radicals且非空
        current_radical = item.get('radicals')
        if current_radical and current_radical.strip():
            # 已有部首，跳过更新
            skipped_radicals += 1
        else:
            # 没有部首或为空，则更新
            item['radicals'] = new_radical
            updated_radicals += 1

print(f"总条目: {total}")
print(f"更新笔画数: {updated_strokes}")
print(f"新增部首: {updated_radicals}")
print(f"已有部首保留: {skipped_radicals}")
print(f"未找到的字: {not_found}")

with open('your-data-updated.json', 'w', encoding='utf-8') as f:
    json.dump(your_data, f, ensure_ascii=False, indent=2)

print("完成")