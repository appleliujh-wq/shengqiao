"""Display the latest official quota snapshot without blocking either audio route."""

from datetime import datetime
from decimal import Decimal
import threading
import tkinter as tk

from quota_cloud import QuotaError, query_balance, query_quota


PACKS = "同传资源包"
BALANCE = "账户可用余额"
POLL_MS = 60_000
TOKEN_NAMES = {"input_audio_tokens": "语音输入", "output_audio_tokens": "语音输出",
               "output_text_tokens": "译文输出"}


def number(value):
    text = format(Decimal(str(value)), ",f")
    return text.rstrip("0").rstrip(".") if "." in text else text


class QuotaMonitor:
    def __init__(self, root, publish):
        self.root, self.publish = root, publish
        self.view = None
        self.ak, self.sk = tk.StringVar(root), tk.StringVar(root)
        self.project, self.mode = tk.StringVar(root, "default"), tk.StringVar(root, PACKS)
        self.choice, self.detail, self.status = (tk.StringVar(root) for _ in range(3))
        self.caption, self.usage_caption = tk.StringVar(root), tk.StringVar(root)
        self.timer = None
        self.generation = 0
        self.busy = False
        self.closed = False
        self.call_receipts = {}
        self.usage_caption.set("通话用量回执 · 暂无")
        for var in (self.ak, self.sk, self.project, self.mode):
            var.trace_add("write", self._reset)
        self._reset()

    def _cancel_timer(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None

    def _reset(self, *_):
        self._cancel_timer()
        self.generation += 1
        self.busy = False
        self.last_sync = ""
        self.last_error = ""
        self.amounts = {}
        self.choice.set("")
        self.detail.set("尚未查询")
        self.caption.set("同传额度 · 点击查看" if self.mode.get() == PACKS else "账户余额 · 点击查看")
        self.status.set("填写只读查询密钥后点「刷新额度」，也可以直接查看官方控制台。")
        if self.view is not None:
            self.view.quota_choices(())
            self.view.quota_loading(False)

    def close(self):
        self.closed = True
        self.generation += 1
        self._cancel_timer()

    def refresh(self):
        if self.busy or self.closed:
            return
        self._cancel_timer()
        access, secret = self.ak.get().strip(), self.sk.get().strip()
        project, mode = self.project.get().strip(), self.mode.get()
        if not access or not secret:
            self.status.set("请在下方填入查询用的 Access Key ID 和 Secret Access Key。")
            return
        if mode == PACKS and not project:
            self.status.set("请填写豆包语音项目名称，默认项目是 default。")
            return
        ticket = self.generation
        self.busy = True
        self.view.quota_loading(True)
        self.status.set("正在向火山引擎查询…" + (f"  上次同步 {self.last_sync}" if self.last_sync else ""))

        def read():
            try:
                result = query_quota(access, secret, project) if mode == PACKS else query_balance(access, secret)
                self.publish(("quota_result", ticket, result, ""))
            except QuotaError as exc:
                self.publish(("quota_result", ticket, None, str(exc)))
            except Exception:
                # Unexpected library exceptions can contain request headers; never echo them.
                self.publish(("quota_result", ticket, None, "查询失败，请稍后刷新或查看官方控制台。"))

        threading.Thread(target=read, daemon=True).start()

    def complete(self, ticket, result, error):
        if self.closed or ticket != self.generation:
            return
        self.busy = False
        self.view.quota_loading(False)
        self.last_error = error
        if error:
            self.status.set(error + (f"  上次同步 {self.last_sync}" if self.last_sync else ""))
            if self.last_sync and not self.caption.get().startswith("上次 · "):
                self.caption.set("上次 · " + self.caption.get())
            elif not self.last_sync:
                self.caption.set("同传额度 · 查询失败" if self.mode.get() == PACKS else "账户余额 · 查询失败")
        else:
            self.last_sync = datetime.now().strftime("%m-%d %H:%M:%S")
            if self.mode.get() == BALANCE:
                amount = number(result)
                self.caption.set(f"账户可用余额 {amount} · {self.last_sync[-8:]}")
                self.detail.set(f"账户可用余额 {amount}（账户结算币种）")
            else:
                previous = self.choice.get()
                self.amounts = {f"{row.label}（{row.unit}）": row for row in result}
                labels = tuple(self.amounts)
                self.view.quota_choices(labels)
                selection = previous if previous in labels else ""
                self.choice.set(labels[0] if len(labels) == 1 else selection)
                self.select()
            self.status.set(f"上次同步 {self.last_sync} · 每 60 秒刷新，平台结算可能延迟。")
        if self.last_sync:
            self.timer = self.root.after(POLL_MS, self.refresh)

    def select(self, event=None):
        row = self.amounts.get(self.choice.get())
        if row is not None:
            remaining = f"{number(row.remaining)} {row.unit}"
            caption = f"同传余量 {remaining}"
            if len(self.amounts) > 1:
                caption = f"{row.label} · 余 {remaining}"
            self.detail.set(f"{row.label}剩余 {remaining}，已用 {number(row.used)}，总额 {number(row.purchased)}。")
        elif self.amounts:
            caption = "同传额度 · 选择额度项"
            self.detail.set("项目有多种额度项，请选择要在通话页跟踪的一项。")
        else:
            caption = "同传额度 · 未查到资源包"
            self.detail.set("此项目未返回生效的同传资源包。按量付费可切换至「账户可用余额」。")
        clock = f" · {self.last_sync[-8:]}" if self.last_sync else ""
        self.caption.set(("上次 · " if self.last_error else "") + caption + clock)

    def begin_call(self):
        self.call_receipts.clear()
        self.usage_caption.set("本次用量回执 · 等待火山引擎返回")

    def receipt(self, direction, values):
        self.call_receipts[direction] = values
        lines = ["最近用量回执（Token）"]
        for key in ("发给客户", "播到耳机"):
            if key in self.call_receipts:
                data = self.call_receipts[key]
                parts = [f"{label} {number(data[field])}" for field, label in TOKEN_NAMES.items() if field in data]
                lines.append(key + " · " + "，".join(parts))
        self.usage_caption.set("\n".join(lines))
