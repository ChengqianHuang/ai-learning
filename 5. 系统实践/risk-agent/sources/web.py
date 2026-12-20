"""联网搜索适配器：Playwright 驱动本机 Chrome 搜 360。

只负责「线索发现」：返回标题、链接、摘要。是否采信、怎么归一由上层决定。
不依赖搜索 API key；本机 Chrome 路径可用环境变量 CHROME_PATH 覆盖。

选 360 的原因（实测，2026-12-20）：Bing 对自动化请求返回与查询无关的诱饵结果
（搜「招商银行 行政处罚」给出金田一动画、CNY 汇率页）；百度、搜狗直接出验证码；
360 正常返回结果且不跳验证码。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlparse

SO_URL = "https://www.so.com/s?q={query}"
CHROME_CANDIDATES = (
    os.getenv("CHROME_PATH", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
)
CAPTCHA_WORDS = ("验证码", "captcha", "异常流量", "unusual traffic", "人机验证", "安全验证")
CACHE_TTL = 600
CACHE_LIMIT = 200

_CACHE = {}
_CACHE_LOCK = threading.Lock()
# Playwright 同步对象不是线程安全的；一次只让一个调用开浏览器，避免并发起多份 Chrome。
_RUN_LOCK = threading.Lock()


def _chrome_path():
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def clean_hits(raw, count=6):
    """过滤 360 站内链接、非 http 链接和重复结果；优先取 data-mdurl 真实地址。"""
    hits = []
    seen = set()
    for item in raw:
        title = " ".join(str(item.get("title") or "").split())
        url = str(item.get("real_url") or item.get("href") or "").strip()
        snippet = " ".join(str(item.get("snippet") or "").split())
        if not title or not url.startswith(("http://", "https://")):
            continue
        host = urlparse(url).netloc
        if not host or host.endswith("so.com") or host.endswith("360.cn"):
            continue
        if url in seen:
            continue
        seen.add(url)
        hits.append(
            {
                "title": title[:120],
                "url": url,
                "site": host,
                "snippet": snippet[:300],
            }
        )
        if len(hits) >= count:
            break
    return hits


def _cached(key):
    with _CACHE_LOCK:
        found = _CACHE.get(key)
        if found and time.time() - found[0] < CACHE_TTL:
            return [dict(item) for item in found[1]]
    return None


def _remember(key, hits):
    with _CACHE_LOCK:
        if len(_CACHE) >= CACHE_LIMIT:
            oldest = min(_CACHE, key=lambda name: _CACHE[name][0])
            _CACHE.pop(oldest, None)
        _CACHE[key] = (time.time(), [dict(item) for item in hits])


# 360 的自然结果在 li.res-list；带 h3 的才是网页结果（AI 摘要块没有 h3）。
# 跳转链接的 a[data-mdurl] 上带真实地址，优先用它。
EXTRACT_JS = """
els => els.map(el => {
  const titleEl = el.querySelector('h3.res-title a') || el.querySelector('h3 a');
  if (!titleEl) return null;
  const clone = el.cloneNode(true);
  clone.querySelectorAll('h3').forEach(node => node.remove());
  const snippet = (clone.innerText || '').replace(/\\s+/g, ' ').trim();
  return {
    title: (titleEl.innerText || '').trim(),
    href: titleEl.getAttribute('href') || '',
    real_url: titleEl.getAttribute('data-mdurl') || '',
    snippet: snippet.slice(0, 340),
  };
}).filter(Boolean)
"""


def search_web(query, count=6, timeout_ms=30000):
    """360 网页搜索。没有结果返回 []；触发验证码或页面异常抛 RuntimeError；超时抛 TimeoutError。"""
    query = str(query or "").strip()
    if not query:
        raise ValueError("query 不能为空")
    count = max(1, min(int(count), 10))
    key = (query.lower(), count)
    cached = _cached(key)
    if cached is not None:
        return cached

    # 延迟导入：只有真的用联网搜索时才需要 playwright。
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    url = SO_URL.format(query=quote(query))
    with _RUN_LOCK:
        # 等锁期间别的调用可能已经搜过同一个词
        cached = _cached(key)
        if cached is not None:
            return cached
        with sync_playwright() as playwright:
            launch = {
                "headless": True,
                "args": ["--disable-blink-features=AutomationControlled", "--lang=zh-CN"],
            }
            executable = _chrome_path()
            if executable:
                launch["executable_path"] = executable
            browser = playwright.chromium.launch(**launch)
            try:
                context = browser.new_context(locale="zh-CN", viewport={"width": 1280, "height": 900})
                page = context.new_page()
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                except PlaywrightTimeout as error:
                    raise TimeoutError(f"360 搜索页加载超时（{timeout_ms}ms）") from error
                try:
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('li.res-list h3 a')]"
                        ".some(el => (el.innerText || '').trim().length > 0)",
                        timeout=15000,
                    )
                except PlaywrightTimeout:
                    body = ""
                    try:
                        body = page.locator("body").inner_text(timeout=3000)
                    except Exception:
                        pass
                    lowered = body.lower()
                    if any(word in lowered for word in CAPTCHA_WORDS):
                        raise RuntimeError("360 搜索触发验证码") from None
                    # 没结果也是正常结果
                    return []
                page.wait_for_timeout(600)
                raw = page.eval_on_selector_all("li.res-list", EXTRACT_JS)
            finally:
                browser.close()

    hits = clean_hits(raw, count)
    _remember(key, hits)
    return hits
