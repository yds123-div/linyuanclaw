"""测试各模块导入耗时"""
import sys, os, time

sys.path.insert(0, os.path.dirname(__file__))

results = []
def bench(name, fn):
    t = time.perf_counter()
    fn()
    elapsed = time.perf_counter() - t
    results.append((name, elapsed))
    print(f"  {name:40s} {elapsed:.3f}s")

print("=" * 60)
print("启动耗时分析")
print("=" * 60)

# 第一阶段：安全检查模拟（跳过）
bench("安全检查(跳过)", lambda: None)

# 第二阶段：标准库
bench("标准库(logging/signal/subprocess/threading/time/atexit)", lambda: (
    __import__('logging'), __import__('signal'), __import__('subprocess'),
    __import__('threading'), __import__('time'), __import__('atexit'),
    __import__('collections', fromlist=['deque']),
    __import__('datetime'), __import__('pathlib'), __import__('typing'),
))

# 第三阶段：核心依赖
bench("fastapi 全量导入", lambda: (
    __import__('fastapi'),
    __import__('fastapi.responses'),
    __import__('fastapi.middleware.cors'),
    __import__('fastapi.staticfiles'),
    __import__('pydantic'),
))

bench("httpx + httpcore + h11 + anyio", lambda: (
    __import__('httpx'),
    __import__('httpcore'),
    __import__('h11'),
    __import__('anyio'),
))

bench("uvicorn", lambda: __import__('uvicorn'))

# 第四阶段：AI / 图像 / OCR
bench("cv2 (OpenCV)", lambda: __import__('cv2'))
bench("numpy", lambda: __import__('numpy'))
bench("PIL (Pillow)", lambda: (
    __import__('PIL'),
    __import__('PIL.Image'),
    __import__('PIL.ImageGrab'),
))

# 第五阶段：项目模块
bench("config_manager", lambda: __import__('config_manager'))

bench("detection (Monitor + RedDot + RateLimiter + Bubble)", lambda: (
    __import__('detection.message_monitor'),
    __import__('detection.red_dot_detector'),
    __import__('detection.rate_limiter'),
    __import__('detection.bubble_verifier'),
))

bench("ai (vision + reply + memory + transfer + modes + kb)", lambda: (
    __import__('ai.vision_analyzer'),
    __import__('ai.reply_generator'),
    __import__('ai.chat_memory'),
    __import__('ai.human_transfer'),
    __import__('ai.chat_modes'),
    __import__('ai.knowledge_base'),
    __import__('ai.token_stats_storage'),
))

bench("rpa (executor + interception + pyclick)", lambda: (
    __import__('rpa.executor'),
))

bench("core (globals + app_helpers + chat_replier + chat_recognizer)", lambda: (
    __import__('core.globals'),
    __import__('core.app_helpers'),
    __import__('core.chat_replier'),
    __import__('core.chat_recognizer'),
))

bench("其他 (auth + business_api + ocr + utils + api routes)", lambda: (
    __import__('auth'),
    __import__('business_api'),
    __import__('ocr.ocr_engine'),
    __import__('utils.window_helper'),
    __import__('api.routes_memory'),
    __import__('api.routes_features'),
    __import__('api.routes_report'),
))

# 汇总
total = sum(e for _, e in results)
print("=" * 60)
print(f"{'模块':40s} {'耗时':>8s} {'占比':>6s}")
print("-" * 60)
for name, elapsed in results:
    pct = f"{elapsed/total*100:.0f}%" if total > 0 else "0%"
    print(f"  {name:38s} {elapsed:.3f}s  {pct}")
print("-" * 60)
print(f"  {'总计':38s} {total:.3f}s")
print("=" * 60)
