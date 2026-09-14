"""
headlessgui.py — Desktop widget for the headless.py server.

Same look & feel as the main app (src/gui.py), but it never talks to
Telecom Egypt directly: it renders whatever the headless server's API
returns, so the machine holding your credentials can stay headless.

Usage:
    python headlessgui.py

The server URL is stored as SERVER_URL in config.json and can be
changed via the widget's settings (gear icon). Endpoints used:
    GET  {server}/api/quota
    POST {server}/api/relogin
"""

import json
import threading
import time
import urllib.error
import urllib.request
import tkinter as tk
from tkinter import messagebox

try:
    from src.gui import (QuotaWidget, load_config, save_config, keep_desktop_behavior,
                         safe_print, setup_entry_context_menu)
except ImportError:
    from gui import (QuotaWidget, load_config, save_config, keep_desktop_behavior,
                     safe_print, setup_entry_context_menu)

CONFIG_KEY = "SERVER_URL"
DEFAULT_SERVER_URL = "http://127.0.0.1:8787"


# ---------------------------------------------------------------------------
# Tiny API client (standard library only)
# ---------------------------------------------------------------------------

def api_get(url, timeout=10):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def api_post(url, timeout=15):
    req = urllib.request.Request(url, data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def normalize_url(url):
    url = url.strip().rstrip("/")
    if url and "://" not in url:
        url = "http://" + url
    return url


# ---------------------------------------------------------------------------
# Server URL settings dialog (mirrors the app's SettingsDialog style)
# ---------------------------------------------------------------------------

class ServerDialog(tk.Toplevel):
    BG      = "#0f1117"
    SURFACE = "#1c1f2e"
    FG      = "#f5f6fa"
    SUB     = "#a4b0be"
    ACCENT  = "#8c7ae6"
    DANGER  = "#e84118"
    BORDER  = "#2f3640"

    def __init__(self, parent, current="", on_save=None, on_close=None):
        super().__init__(parent)
        self.on_save = on_save
        self.on_close = on_close

        self.overrideredirect(True)
        self.configure(bg=self.BG)
        self.resizable(False, False)
        self.transient(parent)
        self.attributes("-topmost", True)
        self.grab_set()
        self.lift()
        self.focus_force()

        self._build_ui()
        self._position_dialog(parent)

        self._drag_x = self._drag_y = 0
        self._title_bar.bind("<ButtonPress-1>", self._drag_start)
        self._title_bar.bind("<B1-Motion>",     self._drag_motion)
        self._title_lbl.bind("<ButtonPress-1>", self._drag_start)
        self._title_lbl.bind("<B1-Motion>",     self._drag_motion)
        self.bind("<Escape>", lambda _: self.destroy())

    def destroy(self):
        try:
            self.grab_release()
        except Exception:
            pass
        if self.on_close:
            try:
                self.on_close()
            except Exception:
                pass
        super().destroy()

    def _build_ui(self):
        W = 350

        self._title_bar = tk.Frame(self, bg=self.SURFACE, height=36, width=W)
        self._title_bar.pack(fill=tk.X)
        self._title_bar.pack_propagate(False)

        self._title_lbl = tk.Label(
            self._title_bar, text="Server Settings",
            fg=self.FG, bg=self.SURFACE,
            font=("Segoe UI", 10, "bold"), anchor="w"
        )
        self._title_lbl.place(x=12, y=7)

        btn_close = tk.Label(
            self._title_bar, text="✕", fg=self.SUB, bg=self.SURFACE,
            font=("Segoe UI", 10), cursor="hand2"
        )
        btn_close.place(x=W - 28, y=8)
        btn_close.bind("<Button-1>", lambda _: self.destroy())
        btn_close.bind("<Enter>",    lambda _: btn_close.config(fg=self.DANGER))
        btn_close.bind("<Leave>",    lambda _: btn_close.config(fg=self.SUB))

        tk.Frame(self, bg=self.BORDER, height=1).pack(fill=tk.X)

        body = tk.Frame(self, bg=self.BG, padx=20, pady=16)
        body.pack(fill=tk.BOTH, expand=True)

        tk.Label(body, text="Headless Server URL", fg=self.SUB, bg=self.BG,
                 font=("Segoe UI", 8), anchor="w").pack(fill=tk.X, pady=(8, 2))

        self._var = tk.StringVar(value=current or DEFAULT_SERVER_URL)

        entry = tk.Entry(
            body, textvariable=self._var,
            bg=self.SURFACE, fg=self.FG, insertbackground=self.FG,
            relief=tk.FLAT, font=("Segoe UI", 10),
            highlightthickness=1, highlightbackground=self.BORDER,
            highlightcolor=self.ACCENT
        )
        entry.pack(fill=tk.X, ipady=6)
        entry.bind("<Return>", lambda _: self._save())
        setup_entry_context_menu(entry)

        tk.Label(
            body,
            text="e.g. http://192.168.1.10:8787 — run headless.py on that machine.",
            fg=self.SUB, bg=self.BG, font=("Segoe UI", 7, "italic")
        ).pack(pady=(8, 0))

        btn_row = tk.Frame(body, bg=self.BG)
        btn_row.pack(fill=tk.X, pady=(14, 0))

        cancel_btn = tk.Button(
            btn_row, text="Cancel", command=self.destroy,
            bg=self.SURFACE, fg=self.SUB, relief=tk.FLAT,
            font=("Segoe UI", 9), padx=16, pady=6,
            cursor="hand2", activebackground=self.BORDER,
            activeforeground=self.FG, borderwidth=0
        )
        cancel_btn.pack(side=tk.RIGHT, padx=(6, 0))

        save_btn = tk.Button(
            btn_row, text="Save", command=self._save,
            bg=self.ACCENT, fg="white", relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"), padx=20, pady=6,
            cursor="hand2", activebackground="#7b6bd4",
            activeforeground="white", borderwidth=0
        )
        save_btn.pack(side=tk.RIGHT)

    def _save(self):
        url = normalize_url(self._var.get())
        if not url:
            messagebox.showerror("Validation", "Server URL cannot be empty.", parent=self)
            return

        cfg = load_config()
        cfg[CONFIG_KEY] = url
        save_config(cfg)

        if self.on_save:
            self.on_save(url)
        self.destroy()

    def _position_dialog(self, parent):
        self.update_idletasks()
        pw = parent.winfo_rootx()
        py = parent.winfo_rooty()
        ph = parent.winfo_height()
        pw_w = parent.winfo_width()
        dw = self.winfo_reqwidth()
        dh = self.winfo_reqheight()

        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()

        x = pw + (pw_w - dw) // 2
        y = py + (ph - dh) // 2

        margin = 16
        if x + dw > screen_w - margin:
            x = screen_w - dw - margin
        if x < margin:
            x = margin
        if y + dh > screen_h - margin:
            y = screen_h - dh - margin
        if y < margin:
            y = margin

        self.geometry(f"+{x}+{y}")

    def _drag_start(self, event):
        self._drag_x = event.x
        self._drag_y = event.y

    def _drag_motion(self, event):
        dx = event.x - self._drag_x
        dy = event.y - self._drag_y
        x = self.winfo_x() + dx
        y = self.winfo_y() + dy
        self.geometry(f"+{x}+{y}")


# ---------------------------------------------------------------------------
# Widget: inherits the whole UI/behaviour from QuotaWidget, swaps the
# data source (headless server API) and the settings dialog.
# ---------------------------------------------------------------------------

class HeadlessQuotaWidget(QuotaWidget):

    def __init__(self, root):
        # Must exist before super().__init__(): on_startup() (called there) reads it.
        self.server_url = normalize_url(load_config().get(CONFIG_KEY) or "")
        super().__init__(root)
        self.root.title("WE Quota Tracker (Remote)")
        self.lbl_footer.config(text=f"Created by SPY  •  {self.server_url or 'no server'}")

    # -- startup & settings ------------------------------------------------

    def on_startup(self):
        if not self.server_url:
            self.root.after(300, self.open_settings)
        else:
            self.schedule_refresh(0)

    def open_settings(self):
        self.is_settings_open = True
        ServerDialog(self.root, current=self.server_url,
                     on_save=self._on_server_saved,
                     on_close=self._on_settings_closed)

    def _on_settings_closed(self):
        self.is_settings_open = False

    def _on_server_saved(self, url):
        self.server_url = url
        self.lbl_footer.config(text=f"Created by SPY  •  {url}")
        self.schedule_refresh(0)

    # -- data source: the headless server API -------------------------------

    def refresh_job(self):
        if not self.server_url:
            return

        def fetch_thread():
            try:
                data = api_get(f"{self.server_url}/api/quota")
            except Exception as e:
                data = {"status": "unreachable", "message": f"Cannot reach server: {e}"}
            self.root.after(0, self.on_api_done, data)

        threading.Thread(target=fetch_thread, daemon=True).start()

    def manual_refresh(self):
        if self.is_refreshing:
            return

        if self.btn_refresh.cget("text") == "Relogin":
            if not self.server_url:
                return
            self.is_refreshing = True
            self.btn_refresh.config(state="disabled", text="Logging in...")
            self.canvas.itemconfig(self.lbl_gb,      text="Login...")
            self.canvas.itemconfig(self.lbl_percent, text="requested")
            self.canvas.itemconfig(self.lbl_total,   text="")
            self.lbl_timestamp.config(text="Asking server to relogin...")

            def relogin_thread():
                try:
                    api_post(f"{self.server_url}/api/relogin")
                except Exception as e:
                    safe_print(f"Relogin request failed: {e}")
                time.sleep(1.5)
                self.root.after(0, self.refresh_job)

            threading.Thread(target=relogin_thread, daemon=True).start()
            return

        self.is_refreshing = True
        self.lbl_timestamp.config(text="Refreshing...")
        self.btn_refresh.config(state="disabled", text="Refreshing...")
        self.refresh_job()

    def on_api_done(self, data):
        self.is_refreshing = False
        status = data.get("status")
        now_str = time.strftime("%I:%M:%S %p")

        if status == "ok":
            self.btn_refresh.config(state="normal", text="Refresh")
            remain = float(data.get("remain") or 0.0)
            total  = float(data.get("total") or 0.0)
            days   = data.get("remaining_days")

            fraction = max(0.0, min(1.0, remain / total)) if total > 0 else 0.0
            ring_color = self.green if fraction >= 0.5 else (self.yellow if fraction >= 0.2 else self.red)

            self.canvas.itemconfig(self.lbl_gb,      text=f"{remain:.2f} GB", fill=ring_color)
            self.canvas.itemconfig(self.lbl_percent, text=f"{fraction * 100:.0f}% remaining")
            self.canvas.itemconfig(self.lbl_total,   text=f"of {total:.0f} GB")

            extent = -360.0 * fraction
            if abs(extent) < 0.001:
                extent = 0.0001
            self.canvas.itemconfig(self.arc, extent=extent, outline=ring_color)

            if days is None:
                self.lbl_days.config(text="")
            else:
                day_color = self.red if days <= 3 else (self.yellow if days <= 7 else self.green)
                word = "day" if days == 1 else "days"
                self.lbl_days.config(text=f"⏳ {days} {word} until renewal", fg=day_color)

            self.lbl_offer.config(text=data.get("offer_name", "") or "")

            used_30 = data.get("used_last_30_min")
            self.lbl_recent.config(text=f"Last 30 min: {used_30} GB used" if used_30 is not None else "")

            updated = data.get("last_updated")
            self.lbl_timestamp.config(text=f"Updated: {updated}" if updated else f"Updated: {now_str}")

            try:
                tip = f"WE Quota Tracker - {remain:.1f} GB left"
                if days is not None:
                    tip += f", {days}d to renewal"
                self.tray.update_tooltip(tip)
            except Exception:
                pass

        elif status == "manual_relogin_required":
            self.btn_refresh.config(state="normal", text="Relogin")
            self.canvas.itemconfig(self.lbl_gb,      text="Login limit", fill=self.red)
            self.canvas.itemconfig(self.lbl_percent, text="3 auto-logins/hour used")
            self.canvas.itemconfig(self.lbl_total,   text="Click Relogin")
            self.canvas.itemconfig(self.arc, extent=0, outline=self.red)
            self.lbl_days.config(text="")
            self.lbl_recent.config(text="")
            self.lbl_timestamp.config(text=data.get("message") or "Manual relogin required")

        elif status == "login_pending":
            self.btn_refresh.config(state="normal", text="Refresh")
            self.canvas.itemconfig(self.lbl_gb,      text="Login...")
            self.canvas.itemconfig(self.lbl_percent, text="please wait")
            self.canvas.itemconfig(self.lbl_total,   text="")
            self.lbl_timestamp.config(text="Server is logging in...")

        elif status == "login_failed":
            self.btn_refresh.config(state="normal", text="Refresh")
            self.canvas.itemconfig(self.lbl_gb,      text="Login failed", fill=self.red)
            self.canvas.itemconfig(self.lbl_percent, text="server will retry")
            self.canvas.itemconfig(self.lbl_total,   text="")
            self.lbl_timestamp.config(text=data.get("message") or "Login failed on server")

        else:  # unreachable or unknown
            self.btn_refresh.config(state="normal", text="Refresh")
            self.canvas.itemconfig(self.lbl_gb,      text="Offline", fill=self.red)
            self.canvas.itemconfig(self.lbl_percent, text="server unreachable")
            self.canvas.itemconfig(self.lbl_total,   text="")
            self.lbl_timestamp.config(text=(data.get("message") or "Cannot reach server")[:60])

        self.schedule_refresh(120000)


def main():
    root = tk.Tk()
    root.withdraw()
    app = HeadlessQuotaWidget(root)
    root.deiconify()
    keep_desktop_behavior(root, app)
    root.mainloop()


if __name__ == "__main__":
    main()
