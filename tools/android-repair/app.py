"""Minimal Windows GUI for safe Android device diagnostics."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, scrolledtext

from device_diagnostics import collect_report, list_adb_devices, list_fastboot_devices


class RepairAssistant(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Android Repair Assistant — Diagnostics")
        self.geometry("820x580")
        self.minsize(680, 460)

        header = tk.Label(
            self,
            text="Android Repair Assistant",
            font=("Segoe UI", 16, "bold"),
        )
        header.pack(padx=12, pady=(12, 2), anchor="w")
        tk.Label(
            self,
            text="Free, read-only diagnostics • OPPO A12 first • No PIN bypass or destructive actions",
            font=("Segoe UI", 9),
        ).pack(padx=12, pady=(0, 10), anchor="w")

        actions = tk.Frame(self)
        actions.pack(fill="x", padx=12)
        tk.Button(actions, text="Refresh ADB devices", command=self.refresh_adb).pack(side="left")
        tk.Button(actions, text="Refresh Fastboot", command=self.refresh_fastboot).pack(side="left", padx=8)
        tk.Button(actions, text="Collect report", command=self.collect).pack(side="left")
        tk.Button(actions, text="Copy report", command=self.copy_report).pack(side="left", padx=8)

        self.output = scrolledtext.ScrolledText(self, wrap="word", font=("Consolas", 10))
        self.output.pack(fill="both", expand=True, padx=12, pady=12)
        self.output.insert(
            "end",
            "Connect the phone by USB, then refresh device lists.\n\n"
            "Note: A locked phone normally will not authorize ADB unless USB debugging "
            "was enabled and this PC was already trusted.\n"
        )

    def show_result(self, title: str, result) -> None:
        self.output.insert("end", f"\n## {title}\n{result.stdout or result.stderr}\n")
        self.output.see("end")

    def refresh_adb(self) -> None:
        self.show_result("ADB devices", list_adb_devices())

    def refresh_fastboot(self) -> None:
        self.show_result("Fastboot devices", list_fastboot_devices())

    def collect(self) -> None:
        self.output.insert("end", "\n" + collect_report() + "\n")
        self.output.see("end")

    def copy_report(self) -> None:
        text = self.output.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(text)
        messagebox.showinfo("Copied", "Diagnostic text copied to clipboard.")


if __name__ == "__main__":
    RepairAssistant().mainloop()
