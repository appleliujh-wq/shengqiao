"""Translate connection errors into actionable feedback without echoing server payloads or keys."""

import re


def connection_failure(error):
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    detail = str(error).casefold()
    status = getattr(getattr(error, "response", None), "status_code", None)
    if not status:
        match = re.search(r"\bhttp\s+([1-5]\d\d)\b", detail)
        status = int(match.group(1)) if match else None
    if status == 401 or "invalid_api_key" in detail or "unauthorized" in detail:
        return "连接失败：服务商未接受这把翻译 API Key，请核对密钥与所选服务。"
    if status == 403:
        return "连接失败（403）。请检查这把 Key 所属项目是否已开通实时翻译、是否有可用额度。"
    if status == 429 or "insufficient_quota" in detail:
        return "连接受限。请检查余额、额度和并发占用，稍后再试。"
    if isinstance(error, TimeoutError) or "超时" in detail:
        return "连接超时。请检查网络后重试，暂时无法判断密钥是否有效。"
    if status:
        return f"连接失败（HTTP {status}）。请检查服务状态和网络后重试。"
    if isinstance(error, OSError):
        return "无法连接语音服务。请检查网络、代理和系统时间后重试。"
    match = re.search(r"会话失败（(\d{1,10})）", detail)
    code = f"（{match.group(1)}）" if match else ""
    return f"双向连接未通过{code}。请核对翻译 API Key、项目权限、客户语言和复刻音色设置。"
