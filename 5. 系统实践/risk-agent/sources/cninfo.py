"""巨潮资讯网：公告查询、原文下载。

两步走：先按股票代码换 orgId，再用 orgId 查公告列表，最后按 adjunctUrl 下 PDF。
orgId 不写死——代码和 orgId 的对应关系由接口给，硬编码一次过期就全废。

接口是 POST 表单返回 JSON，PDF 走静态域名。请求带 UA 和 Referer，裸请求会被拒。
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

QUERY_URL = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
SEARCH_URL = "http://www.cninfo.com.cn/new/information/topSearch/query"
STATIC_BASE = "http://static.cninfo.com.cn/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Referer": "http://www.cninfo.com.cn/",
}
ANNUAL_CATEGORY = "category_ndbg_szsh"

BASE = Path(__file__).resolve().parents[1]
PDF_DIR = BASE / "data" / "cninfo" / "pdf"


@dataclass
class Announcement:
    sec_code: str
    title: str
    published: str
    category: str
    pdf_url: str

    @property
    def filename(self) -> str:
        return self.pdf_url.rsplit("/", 1)[-1]


def _post(url, payload, timeout=25):
    data = urllib.parse.urlencode(payload).encode()
    request = urllib.request.Request(url, data=data, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def _date_of(value) -> str:
    """巨潮返回毫秒时间戳，直接截前 10 位会得到 1970 年的日期。"""
    if value in (None, ""):
        return ""
    text = str(value)
    if text.isdigit():
        seconds = int(text) / (1000 if len(text) >= 13 else 1)
        return datetime.fromtimestamp(seconds).strftime("%Y-%m-%d")
    return text[:10]


class CninfoSource:
    name = "巨潮资讯"

    def __init__(self, code: str, column: str = "sse"):
        self.code = code
        self.column = column
        self._org_id = None
        self._name = None

    def search_meta(self) -> dict:
        """一次请求同时拿 orgId 和中文简称，两个都要。"""
        if self._org_id is None:
            found = _post(SEARCH_URL, {"keyWord": self.code, "maxSecNum": "10"})
            match = next((item for item in found if item.get("code") == self.code), None)
            if match is None:
                raise LookupError(f"巨潮查不到 {self.code} 的 orgId")
            self._org_id = str(match["orgId"])
            self._name = str(match.get("zwjc") or self.code)
        return {"org_id": self._org_id, "name": self._name}

    def org_id(self) -> str:
        return self.search_meta()["org_id"]

    def company_name(self) -> str:
        return self.search_meta()["name"]

    def list_documents(self, category: str = "", since: str | None = None, limit: int = 20):
        start = since or f"{date.today().year - 2}-01-01"
        end = date.today().isoformat()
        payload = {
            "pageNum": "1",
            "pageSize": str(limit),
            "column": self.column,
            "tabName": "fulltext",
            "stock": f"{self.code},{self.org_id()}",
            "searchkey": "",
            "plate": "",
            "trade": "",
            "seDate": f"{start}~{end}",
            "category": category,
            "isHLtitle": "true",
        }
        result = _post(QUERY_URL, payload)
        items = result.get("announcements") or []
        return [
            Announcement(
                sec_code=self.code,
                title=str(item.get("announcementTitle") or ""),
                published=_date_of(item.get("announcementTime")),
                category=str(item.get("category") or ""),
                pdf_url=STATIC_BASE + str(item.get("adjunctUrl") or ""),
            )
            for item in items
            if item.get("adjunctUrl")
        ]

    def download(self, announcement: Announcement, directory: Path | None = None) -> Path:
        """下到磁盘，已存在就跳过。年报二三十兆，重复下没意义。

        巨潮给的扩展名是大写 .PDF，统一改成小写，否则 glob("*.pdf") 扫不到。
        """
        target_dir = directory or PDF_DIR
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = announcement.filename.rsplit(".", 1)[0]
        target = target_dir / f"{stem}.pdf"
        if target.exists() and target.stat().st_size > 0:
            return target
        request = urllib.request.Request(announcement.pdf_url, headers=HEADERS)
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read()
        if not data.startswith(b"%PDF"):
            raise ValueError(f"不是 PDF：{announcement.pdf_url}")
        target.write_bytes(data)
        return target

    def annual_reports(self, limit: int = 3):
        return self.list_documents(category=ANNUAL_CATEGORY, limit=limit)
