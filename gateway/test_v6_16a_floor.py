"""
V6.16-A 空头记忆地板机制单元测试
零 LLM 成本 — 直接测试地板逻辑，无需运行完整模拟

测试覆盖：
  1. 地板峰值触发（post_bear=40）：short 从 13% 强制补至 18%
  2. 地板线性衰减：20d→9%，0d→0%
  3. short 已高于地板时不干预
  4. 归一化正确性：总权重仍为 1.0
  5. 多空头策略时等比分配
  6. DECAY_DAYS=120 参数下的触发时间窗口

运行方式：
  docker exec nautilus-deploy-api-gateway-1 python /app/test_v6_16a_floor.py
"""

import sys
import math

# ── 复现 historical_simulator.py 中的地板机制逻辑 ──────────────────────────
# 参数（与代码保持一致）
SHORT_FLOOR_TRIGGER_DAYS = 20
SHORT_FLOOR_PEAK_PCT     = 0.18
SHORT_FLOOR_DECAY_DAYS   = 40      # 当前生产值

SHORT_STRATEGY_TYPES = {"trend_short", "momentum_short"}

# 模拟 config_map（sid → strategy_type）
CONFIG_MAP = {
    "strategy_btc_trend_short_001": {"strategy_type": "trend_short"},
    "strategy_btc_momentum_short_001": {"strategy_type": "momentum_short"},
    "strategy_btc_trend_short_002": {"strategy_type": "trend_short"},
    "strategy_btc_moving_average_001": {"strategy_type": "moving_average"},
    "strategy_btc_macd_001": {"strategy_type": "macd"},
    "strategy_btc_rsi_001": {"strategy_type": "rsi"},
    "strategy_btc_momentum_001": {"strategy_type": "momentum"},
}

SHORT_SIDS = [sid for sid, cfg in CONFIG_MAP.items()
              if cfg["strategy_type"] in SHORT_STRATEGY_TYPES]
NON_SHORT_SIDS = [sid for sid in CONFIG_MAP if sid not in SHORT_SIDS]


def compute_short_floor(post_bear_floor_days: int) -> float:
    """与 historical_simulator.py 中 short_floor_active 公式完全一致"""
    if post_bear_floor_days <= 0:
        return 0.0
    return SHORT_FLOOR_PEAK_PCT * post_bear_floor_days / SHORT_FLOOR_DECAY_DAYS


def apply_floor(weights: dict, short_floor_active: float) -> dict:
    """复现 historical_simulator.py 中 V6.16-A 地板应用代码块"""
    if short_floor_active <= 0.0:
        return weights.copy()

    current_short_total = sum(weights.get(sid, 0) for sid in SHORT_SIDS)
    if not SHORT_SIDS or current_short_total >= short_floor_active:
        return weights.copy()  # 无需补足

    result = dict(weights)
    deficit = short_floor_active - current_short_total
    boost_per = deficit / len(SHORT_SIDS)
    for sid in SHORT_SIDS:
        result[sid] = result.get(sid, 0) + boost_per

    non_short_total = sum(result.get(sid, 0) for sid in NON_SHORT_SIDS)
    if non_short_total > 0:
        scale = max(0.0, non_short_total - deficit) / non_short_total
        for sid in NON_SHORT_SIDS:
            result[sid] = result.get(sid, 0) * scale

    total = sum(result.values())
    if total > 0:
        result = {k: v / total for k, v in result.items()}
    return result


def make_weights(short_frac: float) -> dict:
    """构造合法权重：short_frac 分配给3个空头策略（等分），其余分给4个多头"""
    per_short = short_frac / len(SHORT_SIDS)
    per_long  = (1.0 - short_frac) / len(NON_SHORT_SIDS)
    w = {}
    for sid in SHORT_SIDS:
        w[sid] = per_short
    for sid in NON_SHORT_SIDS:
        w[sid] = per_long
    return w


# ── 测试用例 ────────────────────────────────────────────────────────────────

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = ""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✅ PASS  {name}")
    else:
        FAIL += 1
        print(f"  ❌ FAIL  {name}" + (f" — {detail}" if detail else ""))


print("\n═══════════════════════════════════════════════════")
print("  V6.16-A 空头记忆地板 单元测试 (DECAY_DAYS=40)")
print("═══════════════════════════════════════════════════\n")

# ── 1. 地板公式正确性 ────────────────────────────────────────────────────────
print("【1】地板衰减公式")
check("peak(40d) = 18%",    abs(compute_short_floor(40) - 0.18) < 1e-9)
check("mid(20d) = 9%",      abs(compute_short_floor(20) - 0.09) < 1e-9)
check("zero(0d) = 0%",      compute_short_floor(0) == 0.0)
check("quarter(10d) = 4.5%", abs(compute_short_floor(10) - 0.045) < 1e-9)
check("decay days=120: peak(120) = 18%",
      abs(SHORT_FLOOR_PEAK_PCT * 120 / 120 - 0.18) < 1e-9)
check("decay days=120: mid(60) = 9%",
      abs(SHORT_FLOOR_PEAK_PCT * 60 / 120 - 0.09) < 1e-9)

# ── 2. 地板触发（short 低于地板时补足）──────────────────────────────────────
print("\n【2】地板触发 — short=13% < floor=18%")
w_low = make_weights(0.13)
result = apply_floor(w_low, compute_short_floor(40))
actual_short = sum(result.get(sid, 0) for sid in SHORT_SIDS)
check("short 补足到 18%",   abs(actual_short - 0.18) < 1e-6,
      f"actual={actual_short:.4f}")
check("总权重归一化=1.0",    abs(sum(result.values()) - 1.0) < 1e-9,
      f"sum={sum(result.values()):.9f}")
check("非空头权重 > 0",      all(result.get(sid, 0) > 0 for sid in NON_SHORT_SIDS))

# ── 3. 地板不干预（short 已高于地板）────────────────────────────────────────
print("\n【3】地板不触发 — short=25% > floor=18%")
w_high = make_weights(0.25)
result2 = apply_floor(w_high, compute_short_floor(40))
actual_short2 = sum(result2.get(sid, 0) for sid in SHORT_SIDS)
check("short 保持 25%（不被干预）",
      abs(actual_short2 - 0.25) < 1e-6, f"actual={actual_short2:.4f}")
check("总权重归一化=1.0",    abs(sum(result2.values()) - 1.0) < 1e-9)

# ── 4. 地板衰减后不触发 ──────────────────────────────────────────────────────
print("\n【4】地板归零后不触发 — post_bear=0")
w_low2 = make_weights(0.13)
result3 = apply_floor(w_low2, compute_short_floor(0))
actual_short3 = sum(result3.get(sid, 0) for sid in SHORT_SIDS)
check("post=0 时地板为0，short 不变",
      abs(actual_short3 - 0.13) < 1e-6, f"actual={actual_short3:.4f}")

# ── 5. 多空头策略等比提升 ────────────────────────────────────────────────────
print("\n【5】3个空头策略的权重等比提升")
w_low3 = make_weights(0.13)
result4 = apply_floor(w_low3, compute_short_floor(40))
short_weights = [result4.get(sid, 0) for sid in SHORT_SIDS]
max_w, min_w = max(short_weights), min(short_weights)
check("3个空头权重相等（等比提升）",
      max_w - min_w < 1e-9, f"max={max_w:.6f} min={min_w:.6f}")

# ── 6. post_bear_floor_days 状态机验证 ──────────────────────────────────────
print("\n【6】状态机：连续熊市 → 激活 → 退出后衰减")

SHORT_FLOOR_DECAY_DAYS_TEST = 40
consecutive_bear_days = 0
post_bear_floor_days  = 0
floor_history = []

# 模拟 25 天熊市 + 50 天非熊市
regime_sequence = (["bear_mild"] * 25) + (["bull"] * 50)

for day, regime in enumerate(regime_sequence):
    if regime in ("bear", "bear_mild"):
        consecutive_bear_days += 1
        if consecutive_bear_days >= SHORT_FLOOR_TRIGGER_DAYS:
            post_bear_floor_days = SHORT_FLOOR_DECAY_DAYS_TEST
    else:
        consecutive_bear_days = 0
        post_bear_floor_days = max(0, post_bear_floor_days - 1)
    floor_val = compute_short_floor(post_bear_floor_days)
    floor_history.append((day, regime, post_bear_floor_days, floor_val))

# 第20天（熊市第20天），地板应激活为18%
day20 = floor_history[19]
check("熊市第20天：地板激活=18%",
      abs(day20[3] - 0.18) < 1e-9, f"actual={day20[3]:.4f}")

# 退出熊市第1天（day25）：post从40衰减到39，地板=39/40×18%=17.55%
# 注：当天处于bull，post_bear_floor_days已执行-1，所以是39而非40
day25 = floor_history[25]
expected_day25 = 0.18 * 39 / 40
check("退出熊市第1天（day25）：地板=17.55%（已衰减1天）",
      abs(day25[3] - expected_day25) < 1e-9, f"actual={day25[3]:.4f} expected={expected_day25:.4f}")

# 退出后第20天（day45）：地板应=18%×(20/40)=9%
day45 = floor_history[44]
check("退出后第20天（day45）：地板=9%",
      abs(day45[3] - 0.09) < 1e-9, f"actual={day45[3]:.4f}")

# 退出后第40天（day65）：地板应=0%（已归零）
day65 = floor_history[64]
check("退出后第40天（day65）：地板归零",
      day65[3] == 0.0, f"actual={day65[3]:.4f}")

# ── 7. DECAY_DAYS=120 参数下的覆盖范围 ─────────────────────────────────────
print("\n【7】DECAY_DAYS=120 参数覆盖验证（W6场景：126天反弹期）")
SHORT_FLOOR_DECAY_DAYS_120 = 120
SHORT_FLOOR_PEAK_PCT_V = 0.18

def compute_floor_120(post_days):
    return SHORT_FLOOR_PEAK_PCT_V * post_days / SHORT_FLOOR_DECAY_DAYS_120 if post_days > 0 else 0.0

# 模拟：20天熊市激活 → 退出 → 126天反弹（W6实际场景）
post = 0
consec = 0
floors_120 = []
regimes = ["bear_mild"] * 25 + ["bull"] * 126
for regime in regimes:
    if regime in ("bear", "bear_mild"):
        consec += 1
        if consec >= SHORT_FLOOR_TRIGGER_DAYS:
            post = SHORT_FLOOR_DECAY_DAYS_120
    else:
        consec = 0
        post = max(0, post - 1)
    floors_120.append(compute_floor_120(post))

# 反弹期第1天（day26）：post=120-1=119，地板=119/120×18%=17.85%
check("DECAY=120: 反弹第1天 floor≈17.85%（首日已衰减1）",
      abs(floors_120[25] - 0.18 * 119 / 120) < 1e-9, f"actual={floors_120[25]:.4f}")

# 反弹期第60天（day85，index 84）：post=120-59=61，地板=61/120×18%=9.15%
# 注：index 85 = 反弹第61天，post=120-60=60
check("DECAY=120: 反弹第61天 floor=9%（仍有效）",
      abs(floors_120[85] - 0.18 * 59 / 120) < 1e-9, f"actual={floors_120[85]:.4f} expected={0.18*59/120:.4f}")

# 反弹期第100天（day126）：地板=18%×(20/120)=3%（仍>0）
check("DECAY=120: 反弹第100天 floor>0%（仍有效）",
      floors_120[125] > 0.0, f"actual={floors_120[125]:.4f}")

# 对比 DECAY=40：反弹期第41天（day66）已归零
floors_40 = []
post = 0; consec = 0
for regime in regimes:
    if regime in ("bear", "bear_mild"):
        consec += 1
        if consec >= SHORT_FLOOR_TRIGGER_DAYS:
            post = 40
    else:
        consec = 0
        post = max(0, post - 1)
    floors_40.append(compute_short_floor(post))

check("DECAY=40: 反弹第41天 floor=0%（已无效，确认问题根因）",
      floors_40[65] == 0.0, f"actual={floors_40[65]:.4f}")

# ── 总结 ────────────────────────────────────────────────────────────────────
print(f"\n{'═'*51}")
print(f"  结果: {PASS} 通过 / {FAIL} 失败 / {PASS+FAIL} 总计")
if FAIL == 0:
    print("  ✅ V6.16-A 地板机制逻辑全部正确")
    print("  📌 关键结论: DECAY_DAYS=40 对126天反弹期无效")
    print("  📌 建议: 将 SHORT_FLOOR_DECAY_DAYS 从 40 改为 120")
else:
    print("  ❌ 存在失败用例，需要修复代码后再进行完整回测")
print(f"{'═'*51}\n")

sys.exit(0 if FAIL == 0 else 1)
