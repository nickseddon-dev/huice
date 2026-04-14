"""
V6.16-P0 压力测试注入文件生成器
将所有 L3 时刻的 short 权重强制压低到 7%（低于地板最低值 ~9%）
"""
import json

with open('/tmp/w6_markowitz_cache.json') as f:
    data = json.load(f)

TARGET_SHORT = 0.07   # 强制 short 总权重 = 7%

inject = {}
report = []

for key, weights in data.items():
    short_sids = [sid for sid in weights if 'short' in sid.lower() or 'bear' in sid.lower()]
    long_sids  = [sid for sid in weights if sid not in short_sids]

    new_weights = dict(weights)
    current_short = sum(new_weights[s] for s in short_sids)

    if not short_sids or current_short <= TARGET_SHORT:
        # short 已低于目标（如 bear 期极端情况），保持不变
        inject[key] = new_weights
        report.append((key, current_short, current_short, '保持不变'))
        continue

    # 释放的权重
    deficit = current_short - TARGET_SHORT

    # 按比例缩小 short 到 7%
    scale = TARGET_SHORT / current_short
    for s in short_sids:
        new_weights[s] = weights[s] * scale

    # 等比补充给 long 策略
    long_total = sum(weights[l] for l in long_sids)
    if long_total > 0:
        for l in long_sids:
            new_weights[l] = weights[l] + deficit * (weights[l] / long_total)

    # 归一化
    total = sum(new_weights.values())
    new_weights = {k: v / total for k, v in new_weights.items()}

    inject[key] = new_weights
    actual_short = sum(new_weights[s] for s in short_sids)
    report.append((key, current_short, actual_short, '✅ 压低'))

with open('/tmp/w6_stress_inject.json', 'w') as f:
    json.dump(inject, f, indent=2)

print(f'注入文件生成完毕：{len(inject)} 条\n')
print(f'{"L3#":<4} {"Key":<45} {"原Short%":>8} {"注入Short%":>10} {"操作":>10}')
print('-'*82)
for i, (key, orig, actual, note) in enumerate(report, 1):
    print(f'#{i:<3} {key:<45} {orig*100:>7.1f}% {actual*100:>9.1f}% {note}')

# 归一化校验
errors = [k for k, w in inject.items() if abs(sum(w.values()) - 1.0) > 1e-6]
print()
print(f'归一化校验: {"✅ 全部通过" if not errors else "❌ " + str(errors)}')
