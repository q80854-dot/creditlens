from django.http import JsonResponse
from django.shortcuts import render

from .middleware import current_request_id

MESSAGES = {
    400: "請求格式不正確。",
    401: "請先登入。",
    403: "您沒有執行此操作的權限。",
    404: "找不到資源或您無權存取。",
    405: "不支援的請求方法。",
    409: "資源狀態衝突。",
    413: "上傳內容超過限制。",
    429: "請求過於頻繁，請稍後再試。",
    500: "系統發生錯誤，請洽管理者並提供 request_id。",
    503: "服務暫時無法使用（稽核或資料庫不可用時，敏感操作會停止）。",
}


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str | None = None, retry_after: int | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message or MESSAGES.get(status, "錯誤")
        self.retry_after = retry_after


def wants_json(request) -> bool:
    return request.path.startswith("/api/")


def error_response(request, status: int, code: str, message: str | None = None, retry_after: int | None = None):
    msg = message or MESSAGES.get(status, "錯誤")
    rid = getattr(request, "request_id", current_request_id())
    if wants_json(request):
        resp = JsonResponse({"code": code, "message": msg, "request_id": rid}, status=status)
    else:
        resp = render(request, "error.html", {"status": status, "code": code, "message": msg, "request_id": rid}, status=status)
    if retry_after:
        resp["Retry-After"] = str(retry_after)
    return resp
