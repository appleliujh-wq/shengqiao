"""User-chosen persistence for translation service keys, independent of billing credentials."""

import os
import tkinter as tk


class TranslationKeys:
    def __init__(self, root, vault, providers):
        self.vault = vault
        self.providers = providers
        self.keys = {}
        self.remember = {}
        self.notes = {}
        for label, (provider_id, variable) in providers.items():
            value = os.environ.get(variable, "")
            note = "从环境变量载入。" if value else "默认仅在本次使用。勾选后可保存到当前 Windows 账户。"
            stored = None
            if vault is not None:
                try:
                    stored = vault.read(provider_id)
                    if stored:
                        value = stored
                        note = "已从当前 Windows 账户的凭据管理器载入。"
                except (OSError, ValueError):
                    note = "未能读取 Windows 凭据管理器。可以手动输入后使用。"
            self.keys[label] = tk.StringVar(root, value=value)
            self.remember[label] = tk.BooleanVar(root, value=bool(stored))
            self.notes[label] = tk.StringVar(root, value=note)
            self.keys[label].trace_add("write", lambda *_, name=label: self.edited(name))

    def edited(self, label):
        if self.remember[label].get():
            self.notes[label].set("已修改输入，点「保存」后下次打开会使用新密钥。")
        else:
            self.notes[label].set("输入的密钥仅在本次使用。")

    def toggle(self, label):
        if self.remember[label].get():
            if self.keys[label].get().strip():
                self.save(label)
            else:
                self.notes[label].set("粘贴 API Key 后点「保存」。")
            return
        try:
            if self.vault is not None:
                self.vault.delete(self.providers[label][0])
            self.notes[label].set("已取消记住，本次仍可使用输入框中的密钥。")
        except (OSError, ValueError):
            self.remember[label].set(True)
            self.notes[label].set("未能删除已保存的密钥，请重试。")

    def save(self, label):
        if not self.remember[label].get():
            return
        value = self.keys[label].get().strip()
        if not value:
            self.notes[label].set("请先粘贴 API Key。要删除已保存的密钥，请取消勾选。")
            return
        if self.vault is not None:
            try:
                self.vault.write(self.providers[label][0], value)
                self.notes[label].set("已保存到当前 Windows 账户，下次打开声桥会自动填入。")
                return
            except (OSError, ValueError):
                pass
        self.notes[label].set("未能保存到 Windows 凭据管理器。本次仍可使用，请检查密钥并重试。")
