def nav_context(request):
    return {
        "nav_role": getattr(getattr(request, "membership", None), "role", None),
        "nav_workspace": getattr(request, "workspace", None),
        "nav_dataset": getattr(request, "dataset", None),
        "request_id": getattr(request, "request_id", ""),
    }
