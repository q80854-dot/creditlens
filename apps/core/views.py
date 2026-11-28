from .errors import error_response


def csrf_failure(request, reason=""):
    return error_response(request, 403, "CSRF_FAILED", "安全驗證失敗（CSRF/Origin），請重新整理頁面後再試。")


def handler400(request, exception=None):
    return error_response(request, 400, "BAD_REQUEST")


def handler403(request, exception=None):
    return error_response(request, 403, "FORBIDDEN")


def handler404(request, exception=None):
    return error_response(request, 404, "NOT_FOUND")


def handler500(request):
    return error_response(request, 500, "INTERNAL_ERROR")
