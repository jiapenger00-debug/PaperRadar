"""Adapted from md2feishu2md f315c5e. Only document and directory operations."""
import json
import os
import threading
import time

import httpx

from .md2feishu import inline_elements

API = "https://open.feishu.cn/open-apis"
BATCH = 40  # 一次 children 请求的块数上限

# 飞书限流错误码：HTTP 400（旧版）/ 429（新版）+ 99991400「频率超限」
RATE_LIMIT_CODES = {99991400, 99991401}


class FeishuError(Exception):
    """飞书 API 错误：code 为飞书错误码（非 0），msg 为错误信息"""

    def __init__(self, code, msg=""):
        self.code = code
        self.msg = msg
        super().__init__(f"飞书错误 {code}: {msg}")


class RateLimiter:
    """线程安全最小间隔限流器（令牌桶容量=1 的保守形式）。

    acquire() 保证相邻请求间隔 >= 1/qps 秒，任意滑动窗口内 QPS 不超上限。
    比标准令牌桶（带突发额度）更保守，对飞书限流保护更安全。
    """

    def __init__(self, qps=2.5):
        self.interval = 1.0 / qps
        self._lock = threading.Lock()
        self._last = 0.0

    def set_qps(self, qps):
        if qps <= 0:
            raise ValueError("qps 必须大于 0")
        self.interval = 1.0 / qps

    def acquire(self):
        with self._lock:
            now = time.monotonic()
            wait = self._last + self.interval - now
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()


# 全局共享限流器：所有 FeishuClient 默认共用，保证跨 worker 池的总 QPS ≤ 上限
_GLOBAL_LIMITER = RateLimiter(qps=2.5)


def set_global_qps(qps):
    """设置全局限流 QPS（UI 并发配置调用）"""
    _GLOBAL_LIMITER.set_qps(qps)


def get_credentials(config_path="config.json"):
    """获取飞书凭据：env 优先 → config.json 回退（桌面应用用 config.json）。

    config.json 字段：{"app_id": "...", "app_secret": "..."}
    找不到时抛 FeishuError。
    """
    app_id = os.environ.get("FEISHU_APP_ID", "").strip()
    app_secret = os.environ.get("FEISHU_APP_SECRET", "").strip()
    if app_id and app_secret:
        return app_id, app_secret
    try:
        with open(config_path, encoding="utf-8") as f:
            cfg = json.load(f)
        app_id = (cfg.get("app_id") or "").strip()
        app_secret = (cfg.get("app_secret") or "").strip()
        if app_id and app_secret:
            return app_id, app_secret
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    raise FeishuError(
        "NO_CREDENTIALS",
        "缺少凭据：请设置环境变量 FEISHU_APP_ID/FEISHU_APP_SECRET 或 config.json",
    )


class FeishuClient:
    _serializable = False  # 阻止 pywebview js_bridge 暴露内部方法（app_secret 在实例上）

    def __init__(self, app_id, app_secret, limiter=None):
        self.app_id = app_id
        self.app_secret = app_secret
        self.limiter = limiter if limiter is not None else _GLOBAL_LIMITER
        self._token = None
        self._token_expire = 0.0
        self._token_lock = threading.Lock()

    # ------------------------------------------------------------ token
    def _headers(self):
        """获取带缓存的请求头（tenant_access_token 有效期约 2h，提前 5 分钟刷新）"""
        import logging

        log = logging.getLogger("md2feishu2md")
        now = time.monotonic()
        if self._token and now < self._token_expire:
            return {"Authorization": f"Bearer {self._token}"}
        log.info("_headers 尝试获取 token（等锁）")
        with self._token_lock:
            # double-check：拿到锁后可能已被其他线程刷新
            if self._token and time.monotonic() < self._token_expire:
                return {"Authorization": f"Bearer {self._token}"}
            log.info("_headers 发 token 请求")
            try:
                r = httpx.post(
                    f"{API}/auth/v3/tenant_access_token/internal",
                    json={"app_id": self.app_id, "app_secret": self.app_secret},
                    timeout=15,
                ).json()
            except httpx.HTTPError as e:
                log.error("token 请求网络异常: %r", e)
                raise FeishuError("NETWORK_ERROR", f"获取 token 失败: {e}") from e
            log.info("token 请求返回 code=%s", r.get("code"))
            if r.get("code") != 0:
                raise FeishuError(r.get("code"), r.get("msg", "获取 token 失败"))
            self._token = r["tenant_access_token"]
            self._token_expire = now + (r.get("expire", 7200) - 300)
            return {"Authorization": f"Bearer {self._token}"}

    # ------------------------------------------------------------ 请求入口
    def _request(self, method, url, *, retries=3, timeout=60, **kwargs):
        """统一请求入口：限流 + 识别限流错误指数退避重试。返回 httpx.Response。

        成功与否由业务层检查返回体的 code 字段；这里只管 HTTP 层与限流重试。
        网络/超时异常统一包装为 FeishuError。
        """
        last_code = None
        last_msg = ""
        resp = None
        for attempt in range(retries + 1):
            self.limiter.acquire()
            try:
                resp = httpx.request(method, url, headers=self._headers(), timeout=timeout, **kwargs)
            except httpx.HTTPError as e:
                raise FeishuError("NETWORK_ERROR", f"网络请求失败: {e}") from e
            if resp.status_code in (200, 201):
                return resp
            # 解析错误码判断是否限流
            try:
                data = resp.json()
            except Exception:
                data = {}
            code = data.get("code") if isinstance(data, dict) else None
            last_code, last_msg = code, (data.get("msg", "") if isinstance(data, dict) else "")
            if code in RATE_LIMIT_CODES and attempt < retries:
                time.sleep(2 ** attempt)  # 1s, 2s, 4s 指数退避
                continue
            break
        status = resp.status_code if resp is not None else 0
        text = resp.text[:200] if resp is not None else ""
        raise FeishuError(last_code or status, last_msg or text)

    def _json(self, resp):
        """解析响应体并检查飞书业务 code，非 0 抛 FeishuError"""
        data = resp.json()
        if data.get("code") != 0:
            raise FeishuError(data.get("code"), data.get("msg", ""))
        return data

    # ------------------------------------------------------------ 文档操作
    def add_children(self, doc_id, children, parent_id=None, index=-1):
        """批量添加子块，返回创建后的 block 列表（与 children 等长）。

        parent_id 默认文档根；指定列表/引用块 id 时挂为其子块
        （用于列表项内嵌行内图片：飞书列表块不能内嵌图片元素，
        抽出后作为子块缩进显示）。
        """
        pid = parent_id or doc_id
        resp = self._request(
            "POST", f"{API}/docx/v1/documents/{doc_id}/blocks/{pid}/children",
            json={"children": children, "index": index},
        )
        return self._json(resp)["data"]["children"]

    def create_table(self, doc_id, item, index=-1):
        """表格两步创建：先建空表（接口上限 9x9），超限逐行/列扩，再批量填 text。

        飞书新建空表时每个 cell 已自带一个空 text block，直接批量
        update_text_elements 更新其内容——比逐格 POST children 快一个数量级，
        且不产生多余空块（实测逐格方式会在每个 cell 残留一个空块）。
        """
        rows = item["rows"]
        n_rows = len(rows)
        n_cols = max(len(r) for r in rows)
        created = self.add_children(doc_id, [{
            "block_type": 31,
            "table": {"property": {"row_size": min(n_rows, 9), "column_size": min(n_cols, 9)}},
        }], index=index)
        tid = created[0]["block_id"]

        # 超过 9x9 的部分：batch_update 逐行/列扩表（同一 block 不能在一次 batch 里重复出现）
        for _ in range(n_rows - 9):
            self._batch_update(doc_id, [{"block_id": tid, "insert_table_row": {"row_index": -1}}])
        for _ in range(n_cols - 9):
            self._batch_update(doc_id, [{"block_id": tid, "insert_table_column": {"column_index": -1}}])

        # 扩表后 cells 已变，重新拉取表格块拿 cells（一维扁平 cell block_id 数组）
        data = self._get_block(doc_id, tid)
        cells = data["data"]["block"]["table"]["cells"]

        # 建立 cell block_id → 自带 text block_id 映射（新建空表每个 cell 自带一个空 text block）
        cell_to_text = {}
        for b in self.read_blocks(doc_id):
            if b.get("block_type") == 32:  # table_cell
                ch = b.get("children") or []
                if ch:
                    cell_to_text[b["block_id"]] = ch[0]

        # 批量填充：update_text_elements 更新自带 text block；无自带块的 cell 回退逐格新建
        requests = []
        for ri, row in enumerate(rows):
            for ci in range(n_cols):
                txt = row[ci] if ci < len(row) else ""
                cell_id = cells[ri * n_cols + ci]
                elements = inline_elements(txt)
                text_id = cell_to_text.get(cell_id)
                if text_id:
                    requests.append({"block_id": text_id, "update_text_elements": {"elements": elements}})
                else:
                    self._request(
                        "POST", f"{API}/docx/v1/documents/{doc_id}/blocks/{cell_id}/children",
                        json={"children": [{"block_type": 2, "text": {"elements": elements}}], "index": -1},
                    )
        # batch_update 单次上限 100 个 request，分批发送
        for i in range(0, len(requests), 100):
            self._batch_update(doc_id, requests[i:i + 100])
        return tid

    def _batch_update(self, doc_id, requests):
        resp = self._request(
            "PATCH", f"{API}/docx/v1/documents/{doc_id}/blocks/batch_update",
            json={"requests": requests},
        )
        return self._json(resp)

    def _get_block(self, doc_id, block_id):
        resp = self._request("GET", f"{API}/docx/v1/documents/{doc_id}/blocks/{block_id}")
        return self._json(resp)

    # ------------------------------------------------------------ 图片三步上传
    def read_blocks(self, doc_id):
        """拉取文档全量块。

        飞书「获取文档所有块」接口（GET /blocks）本身已返回全部块（扁平、文档序），
        含根 page 块（block_type=1, parent_id=""），无需再递归拉子块。
        """
        all_blocks = []
        page_token = None
        while True:
            params = {"page_size": 500}
            if page_token:
                params["page_token"] = page_token
            data = self._json(self._request(
                "GET", f"{API}/docx/v1/documents/{doc_id}/blocks", params=params,
            ))
            all_blocks.extend(data["data"]["items"])
            if not data["data"].get("has_more"):
                break
            page_token = data["data"]["page_token"]
        return all_blocks

    # ------------------------------------------------------------ 图片下载
    def list_wiki_spaces(self):
        """列出知识库列表"""
        spaces, page = [], None
        while True:
            params = {"page_size": 50}
            if page:
                params["page_token"] = page
            data = self._json(self._request("GET", f"{API}/wiki/v2/spaces", params=params))
            spaces += data["data"].get("items", [])
            if not data["data"].get("has_more"):
                return spaces
            page = data["data"].get("page_token")

    def list_wiki_nodes(self, space_id, parent_node_token=None):
        """列出知识库某节点（None=顶层）的子节点"""
        nodes, page = [], None
        while True:
            params = {"page_size": 50}
            if parent_node_token:
                params["parent_node_token"] = parent_node_token
            if page:
                params["page_token"] = page
            data = self._json(self._request(
                "GET", f"{API}/wiki/v2/spaces/{space_id}/nodes", params=params,
            ))
            nodes += data["data"].get("items", [])
            if not data["data"].get("has_more"):
                return nodes
            page = data["data"].get("page_token")

    def get_wiki_node(self, node_token):
        """通过 node_token 查询知识库节点信息（含 obj_token/obj_type，用于 /wiki/ 链接反查文档）"""
        data = self._json(self._request(
            "GET", f"{API}/wiki/v2/spaces/get_node", params={"token": node_token},
        ))
        return data["data"].get("node", {}) or {}

    def list_folder_children(self, folder_token=""):
        """列出云空间文件夹内容（folder_token 空串 = 根目录）"""
        files, page = [], None
        while True:
            params = {"page_size": 200, "folder_token": folder_token}
            if page:
                params["page_token"] = page
            data = self._json(self._request("GET", f"{API}/drive/v1/files", params=params))
            files += data["data"].get("files", [])
            if not data["data"].get("has_more"):
                return files
            page = data["data"].get("page_token")
