"""
Media Fetch - Desktop Application (CustomTkinter).
Strictly implements the Media Fetch Figma design system:
- Exact palette (#0b0f19 canvas, #111827 cards/sidebar, #182033 surface-2, #2563eb accent)
- Zero emojis, clean 220px sidebar with subtle #182033 active states and Queue badge
- Seamless header bars matching canvas (#0b0f19) with inline mode switcher pills
- Video Download (default) & Audio Extraction modes
- Integrated Playlist Inspector & Batch URL Importer
- Live Queue & Telemetry with filter tabs and Pause/Resume
- Dedicated Settings & About & Diagnostics views
"""

import io
import logging
import os
import subprocess
import sys
import threading
import traceback
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any, Dict, List, Optional

import customtkinter as ctk
from PIL import Image, ImageTk
import requests

from core.config import (
    load_config,
    save_config,
    load_library,
    save_library,
    get_data_dir,
    LOG_FILE,
    APP_VERSION,
)
from core.engine import (
    DownloaderEngine,
    is_valid_media_url,
    get_ffmpeg_location,
    download_portable_ffmpeg,
)
from core.models import DownloadTask
from core.queue import QueueManager
from core.updater import UpdateManager

# ================= PERSISTENCE & CRASH LOGGING ================= #

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    encoding="utf-8"
)

class _SafeStreamWriter:
    def write(self, s):
        if s and s.strip():
            logging.info(s.strip())
    def flush(self):
        pass

if sys.stdout is None:
    sys.stdout = _SafeStreamWriter()
if sys.stderr is None:
    sys.stderr = _SafeStreamWriter()

def _global_exception_handler(exc_type, exc_value, exc_tb):
    err_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    logging.critical("Fatal Unhandled Exception:\n%s", err_text)
    try:
        messagebox.showerror(
            "Media Fetch - Runtime Error",
            f"An unexpected error occurred:\n\n{exc_value}\n\nDiagnostics have been logged to:\n{LOG_FILE}"
        )
    except Exception:
        pass

sys.excepthook = _global_exception_handler


def get_resource_path(relative_path: str) -> str:
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


# ================= FIGMA EXACT DESIGN TOKENS ================= #

PALETTE = {
    "bg_canvas": ("#f8fafc", "#0b0f19"),
    "bg_card": ("#ffffff", "#111827"),
    "bg_surface_2": ("#e2e8f0", "#182033"),
    "bg_surface_2_hover": ("#cbd5e1", "#1e293b"),
    "border": ("#cbd5e1", "#1f2937"),
    "track_bg": ("#e2e8f0", "#1f2937"),

    "text_primary": ("#0f172a", "#f8fafc"),
    "text_secondary": ("#475569", "#94a3b8"),
    "text_muted": ("#64748b", "#64748b"),

    "primary": ("#2563eb", "#2563eb"),
    "primary_hover": ("#1d4ed8", "#1d4ed8"),
    "badge_blue": ("#1d4ed8", "#1d4ed8"),

    "success": ("#10b981", "#10b981"),
    "success_hover": ("#059669", "#059669"),
    "danger": ("#ef4444", "#dc2626"),
}


class MediaFetchApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.config_data = load_config()
        self.library_items = load_library()
        self.engine = DownloaderEngine()

        ctk.set_appearance_mode(self.config_data.get("theme", "Dark"))
        ctk.set_default_color_theme("blue")

        # Exact Figma Window Baseline: 1120x720
        self.title("Media Fetch")
        self.geometry("1120x720")
        self.minsize(1020, 660)
        self.configure(fg_color=PALETTE["bg_canvas"])

        self.after(250, self._set_window_icon)
        self.after(60, self._apply_windows_titlebar_theme)

        max_conc = int(self.config_data.get("max_concurrent", 3))
        self.queue_mgr = QueueManager(max_concurrent=max_conc)
        self.queue_mgr.add_listener(self._on_queue_task_updated)
        self.queue_mgr.add_completion_listener(self._on_queue_task_completed)

        # State
        self.current_tab = "downloader"
        self.downloader_mode = "video"  # Default: Video Download
        self.selected_video_res = "1080"
        self.selected_video_container = "mp4"
        self.selected_audio_preset = "MP3 320 kbps"
        self.playlist_batch_subview = "playlist"
        self.batch_preset = "320 kbps MP3"
        self.batch_embed_id3 = True
        self.queue_filter = "active"
        self.library_filter = "all"

        self.current_metadata: Optional[Dict[str, Any]] = None
        self._preview_req_id: int = 0
        self.playlist_entries: List[Dict[str, Any]] = []
        self.playlist_checkboxes: Dict[str, Any] = {}
        self.queue_widgets: Dict[str, Dict[str, Any]] = {}
        self.cached_update_info: Optional[Dict[str, Any]] = None
        self._is_updating: bool = False
        self._is_checking_updates: bool = False

        self._build_layout()
        self._show_tab("downloader")

        if self.config_data.get("auto_check_updates", True):
            self.after(3500, lambda: self._check_updates_async(show_popup_if_none=False))

    # ================= LAYOUT SHELL ================= #

    def _set_window_icon(self):
        try:
            ico_path = get_resource_path("app_icon.ico")
            if os.path.exists(ico_path):
                self.iconbitmap(ico_path)
            png_path = get_resource_path("app_icon.png")
            if os.path.exists(png_path):
                img = Image.open(png_path).convert("RGBA")
                self._icon_photo = ImageTk.PhotoImage(img)
                self.wm_iconphoto(True, self._icon_photo)
        except Exception:
            pass

    def _apply_windows_titlebar_theme(self):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            if not hwnd:
                hwnd = self.winfo_id()
            is_dark = (ctk.get_appearance_mode().lower() == "dark")
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(ctypes.c_int(1 if is_dark else 0)), 4
            )
            caption_color = 0x00190f0b if is_dark else 0x00fcfaf8
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 35, ctypes.byref(ctypes.c_int(caption_color)), 4
            )
        except Exception:
            pass

    def _truncate_title(self, text: str, max_len: int = 58) -> str:
        t = (text or "").strip()
        if len(t) <= max_len:
            return t
        return t[:max_len - 3].rstrip() + "..."

    def _build_brand_lockup(self, parent: ctk.CTkFrame, icon_size: int = 36, title_size: int = 16, sub_size: int = 8):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(anchor="w", fill="x")
        png_path = get_resource_path("app_icon.png")
        if os.path.exists(png_path):
            try:
                img = Image.open(png_path).convert("RGBA")
                ctk_icon = ctk.CTkImage(light_image=img, dark_image=img, size=(icon_size, icon_size))
                ctk.CTkLabel(row, text="", image=ctk_icon).pack(side="left", padx=(0, 10))
            except Exception:
                pass
        txt_stack = ctk.CTkFrame(row, fg_color="transparent")
        txt_stack.pack(side="left", fill="x")
        ctk.CTkLabel(
            txt_stack,
            text="Media Fetch",
            font=ctk.CTkFont(size=title_size, weight="bold"),
            text_color=PALETTE["text_primary"],
            anchor="w"
        ).pack(anchor="w")
        ctk.CTkLabel(
            txt_stack,
            text="INSTANT MEDIA EXTRACTION",
            font=ctk.CTkFont(size=sub_size, weight="bold"),
            text_color=PALETTE["text_muted"],
            anchor="w"
        ).pack(anchor="w")
        return row

    def _load_brand_banner(self, width: int, height: int) -> Optional[ctk.CTkImage]:
        p = get_resource_path("brand_banner.png")
        if os.path.exists(p):
            try:
                img = Image.open(p).convert("RGBA")
                return ctk.CTkImage(light_image=img, dark_image=img, size=(width, height))
            except Exception:
                pass
        return None

    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # 1. Sidebar (220px fixed, #111827)
        self.sidebar = ctk.CTkFrame(self, width=220, corner_radius=0, fg_color=PALETTE["bg_card"])
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        # Sidebar Top
        sb_top = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        sb_top.pack(fill="x", padx=16, pady=(18, 0))

        # Brand Lockup (Theme-aware Icon + Native Text)
        lockup_box = ctk.CTkFrame(sb_top, fg_color="transparent", height=48)
        lockup_box.pack(fill="x", pady=(0, 18))
        self._build_brand_lockup(lockup_box, icon_size=36, title_size=16, sub_size=8)

        self.nav_frames: Dict[str, ctk.CTkFrame] = {}
        self.nav_labels: Dict[str, ctk.CTkLabel] = {}
        self.queue_badge_lbl: Optional[ctk.CTkLabel] = None

        top_nav = [
            ("downloader", "Downloader"),
            ("playlist_batch", "Playlist & Batch"),
            ("queue", "Queue"),
            ("library", "Library"),
        ]
        for key, title in top_nav:
            self._create_nav_item(sb_top, key, title, pack_side="top")

        # Sidebar Bottom (Settings + About with v3.0.0 tag)
        sb_bot = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        sb_bot.pack(side="bottom", fill="x", padx=16, pady=(0, 18))

        self._create_nav_item(sb_bot, "settings", "Settings", pack_side="top")
        self._create_nav_item(sb_bot, "about", "About", right_tag=f"v{APP_VERSION}", pack_side="top")

        # 2. Main Content Canvas (#0b0f19)
        self.main_canvas = ctk.CTkFrame(self, fg_color=PALETTE["bg_canvas"], corner_radius=0)
        self.main_canvas.grid(row=0, column=1, sticky="nsew")
        self.main_canvas.grid_rowconfigure(2, weight=1)
        self.main_canvas.grid_columnconfigure(0, weight=1)

        # Optional Alert Banners (FFmpeg / Updates)
        self.ffmpeg_banner = ctk.CTkFrame(self.main_canvas, fg_color="#7c2d12", corner_radius=8)
        ctk.CTkLabel(self.ffmpeg_banner, text="FFmpeg not detected. Required for 1080p+ merging and audio extraction.", font=ctk.CTkFont(size=12, weight="bold"), text_color="#fdba74").pack(side="left", padx=14, pady=6)
        ctk.CTkButton(self.ffmpeg_banner, text="Install FFmpeg", width=110, height=26, corner_radius=6, fg_color="#ea580c", hover_color="#c2410c", command=self._start_ffmpeg_install).pack(side="right", padx=10, pady=6)
        if not self.engine.is_ffmpeg_available():
            self.ffmpeg_banner.grid(row=0, column=0, sticky="ew", padx=24, pady=(12, 0))

        self.update_banner = ctk.CTkFrame(self.main_canvas, fg_color="#14532d", corner_radius=8)
        self.update_banner_lbl = ctk.CTkLabel(self.update_banner, text="Update Available", font=ctk.CTkFont(size=12, weight="bold"), text_color="#86efac")
        self.update_banner_lbl.pack(side="left", padx=14, pady=6)
        self.banner_update_btn = ctk.CTkButton(self.update_banner, text="Update Now", width=100, height=26, corner_radius=6, fg_color="#16a34a", hover_color="#15803d", command=self._start_inapp_update)
        self.banner_update_btn.pack(side="right", padx=10, pady=6)

        # Views Container (Row 2)
        self.view_downloader = ctk.CTkFrame(self.main_canvas, fg_color="transparent")
        self.view_playlist_batch = ctk.CTkFrame(self.main_canvas, fg_color="transparent")
        self.view_queue = ctk.CTkFrame(self.main_canvas, fg_color="transparent")
        self.view_library = ctk.CTkFrame(self.main_canvas, fg_color="transparent")
        self.view_settings = ctk.CTkScrollableFrame(self.main_canvas, fg_color="transparent")
        self.view_about = ctk.CTkFrame(self.main_canvas, fg_color="transparent")

        self._build_downloader_view()
        self._build_playlist_batch_view()
        self._build_queue_view()
        self._build_library_view()
        self._build_settings_view()
        self._build_about_view()

    def _create_nav_item(self, parent: ctk.CTkFrame, key: str, title: str, right_tag: Optional[str] = None, pack_side: str = "top"):
        row = ctk.CTkFrame(parent, fg_color="transparent", height=40, corner_radius=8, cursor="hand2")
        row.pack(side=pack_side, fill="x", pady=2)
        row.pack_propagate(False)

        lbl = ctk.CTkLabel(row, text=title, font=ctk.CTkFont(size=13, weight="bold"), text_color=PALETTE["text_secondary"], anchor="w")
        lbl.pack(side="left", padx=14)

        if key == "queue":
            self.queue_badge_lbl = ctk.CTkLabel(
                row,
                text="0",
                width=24,
                height=20,
                corner_radius=6,
                fg_color=PALETTE["badge_blue"],
                text_color="#ffffff",
                font=ctk.CTkFont(size=11, weight="bold")
            )
            self.queue_badge_lbl.pack(side="right", padx=10)
            self.queue_badge_lbl.pack_forget()
        elif right_tag:
            tag_lbl = ctk.CTkLabel(row, text=right_tag, font=ctk.CTkFont(size=11), text_color=PALETTE["text_muted"])
            tag_lbl.pack(side="right", padx=12)
            tag_lbl.bind("<Button-1>", lambda e, k=key: self._show_tab(k))

        for w in (row, lbl):
            w.bind("<Button-1>", lambda e, k=key: self._show_tab(k))

        self.nav_frames[key] = row
        self.nav_labels[key] = lbl

    def _show_tab(self, tab_key: str):
        self.current_tab = tab_key
        for v in (self.view_downloader, self.view_playlist_batch, self.view_queue,
                  self.view_library, self.view_settings, self.view_about):
            v.grid_forget()

        for k, frame in self.nav_frames.items():
            if k == tab_key:
                frame.configure(fg_color=PALETTE["bg_surface_2"])
                self.nav_labels[k].configure(text_color=PALETTE["text_primary"])
            else:
                frame.configure(fg_color="transparent")
                self.nav_labels[k].configure(text_color=PALETTE["text_secondary"])

        if tab_key == "downloader":
            self.view_downloader.grid(row=2, column=0, sticky="nsew", padx=24, pady=24)
        elif tab_key == "playlist_batch":
            self.view_playlist_batch.grid(row=2, column=0, sticky="nsew", padx=24, pady=24)
        elif tab_key == "queue":
            self.view_queue.grid(row=2, column=0, sticky="nsew", padx=24, pady=24)
            self._render_queue_list()
        elif tab_key == "library":
            self.view_library.grid(row=2, column=0, sticky="nsew", padx=24, pady=24)
            self._refresh_library_ui()
        elif tab_key == "settings":
            self.view_settings.grid(row=2, column=0, sticky="nsew", padx=24, pady=24)
            self._refresh_ffmpeg_status_ui()
        elif tab_key == "about":
            self.view_about.grid(row=2, column=0, sticky="nsew", padx=24, pady=24)
            self._refresh_about_diagnostics()

        self._update_live_telemetry()

    def _make_switcher_pill(self, parent: ctk.CTkFrame, options: List[str], default: str, callback) -> Dict[str, ctk.CTkButton]:
        pill = ctk.CTkFrame(parent, fg_color=PALETTE["bg_card"], corner_radius=10, height=38, border_color=PALETTE["border"], border_width=1)
        pill.pack(side="right")
        btns = {}
        for opt in options:
            is_act = (opt == default)
            b = ctk.CTkButton(
                pill,
                text=opt,
                height=30,
                corner_radius=7,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=PALETTE["primary"] if is_act else "transparent",
                hover_color=PALETTE["primary_hover"] if is_act else PALETTE["bg_surface_2"],
                text_color="#ffffff" if is_act else PALETTE["text_secondary"],
                command=lambda o=opt: callback(o)
            )
            b.pack(side="left", padx=4, pady=3)
            btns[opt] = b
        return btns

    # ================= 1. DOWNLOADER VIEW (FIGMA EXACT) ================= #

    def _build_downloader_view(self):
        self.view_downloader.grid_columnconfigure(0, weight=1)

        # Header Bar (Inline on canvas #0b0f19)
        hdr = ctk.CTkFrame(self.view_downloader, fg_color="transparent", height=40)
        hdr.pack(fill="x", pady=(0, 16))
        ctk.CTkLabel(hdr, text="Media Downloader", font=ctk.CTkFont(size=20, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")

        self.dl_mode_btns = self._make_switcher_pill(
            hdr,
            ["Video Download", "Audio Extraction"],
            "Video Download",
            self._on_downloader_mode_changed
        )

        # Card 1: URL Input Card (#111827)
        url_card = ctk.CTkFrame(self.view_downloader, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        url_card.pack(fill="x", pady=(0, 16))

        lbl_row = ctk.CTkFrame(url_card, fg_color="transparent")
        lbl_row.pack(fill="x", padx=16, pady=(14, 8))
        ctk.CTkLabel(lbl_row, text="Media Source URL", font=ctk.CTkFont(size=13, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")
        self.platform_badge = ctk.CTkLabel(lbl_row, text="Ready", font=ctk.CTkFont(size=11, weight="bold"), fg_color=PALETTE["bg_surface_2"], text_color=PALETTE["text_secondary"], corner_radius=6, padx=10, pady=2)
        self.platform_badge.pack(side="right")

        inp_row = ctk.CTkFrame(url_card, fg_color="transparent")
        inp_row.pack(fill="x", padx=16, pady=(0, 16))

        self.url_entry = ctk.CTkEntry(
            inp_row,
            placeholder_text="https://www.youtube.com/watch?v=...",
            height=42,
            corner_radius=8,
            font=ctk.CTkFont(size=13),
            fg_color=PALETTE["bg_canvas"],
            border_color=PALETTE["border"],
            text_color=PALETTE["text_primary"]
        )
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.url_entry.bind("<KeyRelease>", lambda e: self._on_url_changed())
        self.url_entry.bind("<Return>", lambda e: self._trigger_auto_preview())

        ctk.CTkButton(
            inp_row,
            text="Paste",
            width=66,
            height=42,
            corner_radius=8,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color=PALETTE["bg_surface_2"],
            hover_color=PALETTE["bg_surface_2_hover"],
            text_color=PALETTE["text_primary"],
            command=self._paste_url
        ).pack(side="right")

        # Compact Auto-Preview Row (Shown automatically when a valid link is pasted)
        self.url_preview_row = ctk.CTkFrame(
            url_card,
            fg_color=PALETTE["bg_canvas"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=8
        )
        self.url_preview_row.grid_columnconfigure(1, weight=1)

        self.preview_thumb_lbl = ctk.CTkLabel(
            self.url_preview_row,
            text="",
            width=112,
            height=63,
            fg_color=PALETTE["bg_surface_2"],
            corner_radius=6
        )
        self.preview_thumb_lbl.grid(row=0, column=0, rowspan=2, padx=(10, 12), pady=10, sticky="w")

        self.preview_title_lbl = ctk.CTkLabel(
            self.url_preview_row,
            text="Fetching media preview...",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=PALETTE["text_primary"],
            anchor="w"
        )
        self.preview_title_lbl.grid(row=0, column=1, sticky="sw", padx=(0, 12), pady=(12, 2))

        self.preview_meta_lbl = ctk.CTkLabel(
            self.url_preview_row,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=PALETTE["text_secondary"],
            anchor="w"
        )
        self.preview_meta_lbl.grid(row=1, column=1, sticky="nw", padx=(0, 12), pady=(0, 12))

        # Card 2A: Video Options Card
        self.video_options_card = ctk.CTkFrame(self.view_downloader, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)

        ctk.CTkLabel(self.video_options_card, text="Video Resolution", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=16, pady=(14, 10))

        res_row = ctk.CTkFrame(self.video_options_card, fg_color="transparent")
        res_row.pack(fill="x", padx=16, pady=(0, 12))

        self.res_chips: Dict[str, ctk.CTkButton] = {}
        for lbl, val in [("4K", "best"), ("1440p", "1440"), ("1080p", "1080"), ("720p", "720")]:
            is_act = (val == self.selected_video_res)
            b = ctk.CTkButton(
                res_row,
                text=lbl,
                height=32,
                width=68,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=PALETTE["primary"] if is_act else PALETTE["bg_surface_2"],
                hover_color=PALETTE["primary_hover"] if is_act else PALETTE["bg_surface_2_hover"],
                text_color="#ffffff" if is_act else PALETTE["text_secondary"],
                command=lambda v=val: self._select_video_res(v)
            )
            b.pack(side="left", padx=(0, 8))
            self.res_chips[val] = b

        cs_row = ctk.CTkFrame(self.video_options_card, fg_color="transparent")
        cs_row.pack(fill="x", padx=16, pady=(0, 16))

        ctk.CTkLabel(cs_row, text="Container:", font=ctk.CTkFont(size=12, weight="bold"), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 8))
        self.container_btns: Dict[str, ctk.CTkButton] = {}
        for cont in ("MP4", "MKV"):
            is_act = (cont.lower() == self.selected_video_container)
            b = ctk.CTkButton(
                cs_row,
                text=cont,
                width=54,
                height=30,
                corner_radius=6,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=PALETTE["primary"] if is_act else PALETTE["bg_surface_2"],
                hover_color=PALETTE["primary_hover"] if is_act else PALETTE["bg_surface_2_hover"],
                text_color="#ffffff" if is_act else PALETTE["text_secondary"],
                command=lambda c=cont.lower(): self._select_video_container(c)
            )
            b.pack(side="left", padx=(0, 6))
            self.container_btns[cont.lower()] = b

        self.sub_switch = ctk.CTkCheckBox(cs_row, text="Embed Subtitles", font=ctk.CTkFont(size=12), text_color=PALETTE["text_primary"])
        self.sub_switch.pack(side="left", padx=(18, 10))
        self.sub_lang_combo = ctk.CTkComboBox(cs_row, values=["en", "es", "fr", "de", "all"], width=75, height=28)
        self.sub_lang_combo.set("en")
        self.sub_lang_combo.pack(side="left")

        # Card 2B: Audio Mode Cards (Audio Format + Metadata)
        self.audio_options_panel = ctk.CTkFrame(self.view_downloader, fg_color="transparent")

        a_fmt_card = ctk.CTkFrame(self.audio_options_panel, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        a_fmt_card.pack(fill="x", pady=(0, 16))
        ctk.CTkLabel(a_fmt_card, text="Audio Format & Bitrate", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=16, pady=(14, 10))

        a_row = ctk.CTkFrame(a_fmt_card, fg_color="transparent")
        a_row.pack(fill="x", padx=16, pady=(0, 16))
        self.audio_chips: Dict[str, ctk.CTkButton] = {}
        for preset in ["MP3 320 kbps", "MP3 256 kbps", "FLAC (Lossless)", "M4A (AAC)", "WAV"]:
            is_act = (preset == self.selected_audio_preset)
            b = ctk.CTkButton(
                a_row,
                text=preset,
                height=34,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=PALETTE["primary"] if is_act else PALETTE["bg_surface_2"],
                hover_color=PALETTE["primary_hover"] if is_act else PALETTE["bg_surface_2_hover"],
                text_color="#ffffff" if is_act else PALETTE["text_secondary"],
                command=lambda p=preset: self._select_audio_preset(p)
            )
            b.pack(side="left", padx=(0, 8))
            self.audio_chips[preset] = b

        meta_card = ctk.CTkFrame(self.audio_options_panel, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        meta_card.pack(fill="x")
        m_hdr = ctk.CTkFrame(meta_card, fg_color="transparent")
        m_hdr.pack(fill="x", padx=16, pady=(14, 10))
        ctk.CTkLabel(m_hdr, text="Metadata & Album Art", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")
        self.tag_id3_switch = ctk.CTkCheckBox(m_hdr, text="Embed Album Art & ID3 Tags", font=ctk.CTkFont(size=12), text_color=PALETTE["text_primary"])
        self.tag_id3_switch.select()
        self.tag_id3_switch.pack(side="right")

        m_inputs = ctk.CTkFrame(meta_card, fg_color="transparent")
        m_inputs.pack(fill="x", padx=16, pady=(0, 16))
        m_inputs.grid_columnconfigure((0, 1), weight=1)
        self.artist_override = ctk.CTkEntry(m_inputs, placeholder_text="Artist (auto-detected)", height=36, fg_color=PALETTE["bg_canvas"], border_color=PALETTE["border"])
        self.artist_override.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.album_override = ctk.CTkEntry(m_inputs, placeholder_text="Album (optional)", height=36, fg_color=PALETTE["bg_canvas"], border_color=PALETTE["border"])
        self.album_override.grid(row=0, column=1, sticky="ew", padx=(8, 0))

        # Show Video Options by default
        self.video_options_card.pack(fill="x", pady=(0, 16))

        # Card 3: Precision Trim Range (#111827)
        self.trim_card = ctk.CTkFrame(self.view_downloader, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        self.trim_card.pack(fill="x", pady=(0, 16))

        t_hdr = ctk.CTkFrame(self.trim_card, fg_color="transparent")
        t_hdr.pack(fill="x", padx=16, pady=(14, 8))
        self.clip_switch = ctk.CTkCheckBox(t_hdr, text="Precision Trim Range", font=ctk.CTkFont(size=13, weight="bold"), text_color=PALETTE["text_primary"])
        self.clip_switch.pack(side="left")
        ctk.CTkLabel(t_hdr, text="00:00:00 - 00:04:32", font=ctk.CTkFont(size=12), text_color=PALETTE["text_muted"]).pack(side="right")

        t_ctrl = ctk.CTkFrame(self.trim_card, fg_color="transparent")
        t_ctrl.pack(fill="x", padx=16, pady=(0, 16))
        ctk.CTkLabel(t_ctrl, text="Start", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 8))
        self.clip_start_entry = ctk.CTkEntry(t_ctrl, width=85, height=34, placeholder_text="00:00:00", fg_color=PALETTE["bg_canvas"], border_color=PALETTE["border"])
        self.clip_start_entry.pack(side="left", padx=(0, 16))
        ctk.CTkLabel(t_ctrl, text="End", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 8))
        self.clip_end_entry = ctk.CTkEntry(t_ctrl, width=85, height=34, placeholder_text="00:04:32", fg_color=PALETTE["bg_canvas"], border_color=PALETTE["border"])
        self.clip_end_entry.pack(side="left")

        # Primary Action Footer (#0b0f19)
        footer = ctk.CTkFrame(self.view_downloader, fg_color="transparent", height=48)
        footer.pack(side="bottom", fill="x", pady=(4, 0))

        dl_dir = self.config_data.get("download_dir", os.path.join(os.path.expanduser("~"), "Downloads"))
        self.output_dir_lbl = ctk.CTkLabel(footer, text=f"Output: {dl_dir}", font=ctk.CTkFont(size=12), text_color=PALETTE["text_muted"])
        self.output_dir_lbl.pack(side="left")

        self.primary_cta_btn = ctk.CTkButton(
            footer,
            text="Download Video",
            height=44,
            width=166,
            corner_radius=10,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=PALETTE["primary"],
            hover_color=PALETTE["primary_hover"],
            command=lambda: self._queue_current_media(jump_to_queue=True)
        )
        self.primary_cta_btn.pack(side="right")

    def _on_downloader_mode_changed(self, value: str):
        for opt, b in self.dl_mode_btns.items():
            act = (opt == value)
            b.configure(
                fg_color=PALETTE["primary"] if act else "transparent",
                hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2"],
                text_color="#ffffff" if act else PALETTE["text_secondary"]
            )
        self.video_options_card.pack_forget()
        self.audio_options_panel.pack_forget()

        if "Audio" in value:
            self.downloader_mode = "audio"
            self.audio_options_panel.pack(fill="x", pady=(0, 16), before=self.trim_card)
            self.primary_cta_btn.configure(text="Extract Audio")
        else:
            self.downloader_mode = "video"
            self.video_options_card.pack(fill="x", pady=(0, 16), before=self.trim_card)
            self.primary_cta_btn.configure(text="Download Video")

    def _select_video_res(self, res: str):
        self.selected_video_res = res
        for val, b in self.res_chips.items():
            act = (val == res)
            b.configure(
                fg_color=PALETTE["primary"] if act else PALETTE["bg_surface_2"],
                hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2_hover"],
                text_color="#ffffff" if act else PALETTE["text_secondary"]
            )

    def _select_video_container(self, cont: str):
        self.selected_video_container = cont
        for c, b in self.container_btns.items():
            act = (c == cont)
            b.configure(
                fg_color=PALETTE["primary"] if act else PALETTE["bg_surface_2"],
                hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2_hover"],
                text_color="#ffffff" if act else PALETTE["text_secondary"]
            )

    def _select_audio_preset(self, preset: str):
        self.selected_audio_preset = preset
        for p, b in self.audio_chips.items():
            act = (p == preset)
            b.configure(
                fg_color=PALETTE["primary"] if act else PALETTE["bg_surface_2"],
                hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2_hover"],
                text_color="#ffffff" if act else PALETTE["text_secondary"]
            )

    def _detect_platform_badge(self):
        u = self.url_entry.get().strip().lower()
        if not u:
            self.platform_badge.configure(text="Ready", text_color=PALETTE["text_secondary"])
            return
        if "youtube.com" in u or "youtu.be" in u:
            self.platform_badge.configure(text="YouTube", text_color="#ef4444")
        elif "vimeo.com" in u:
            self.platform_badge.configure(text="Vimeo", text_color="#38bdf8")
        elif "dailymotion.com" in u or "dai.ly" in u:
            self.platform_badge.configure(text="Dailymotion", text_color="#60a5fa")
        elif "soundcloud.com" in u:
            self.platform_badge.configure(text="SoundCloud", text_color="#f97316")
        elif is_valid_media_url(u):
            self.platform_badge.configure(text="Web Media", text_color="#10b981")
        else:
            self.platform_badge.configure(text="Invalid URL", text_color="#f59e0b")

    def _paste_url(self):
        try:
            clip = self.clipboard_get().strip()
            if clip:
                self.url_entry.delete(0, "end")
                self.url_entry.insert(0, clip)
                self._detect_platform_badge()
                self._trigger_auto_preview()
        except Exception:
            pass

    def _on_url_changed(self):
        self._detect_platform_badge()
        u = self.url_entry.get().strip()
        if not u:
            self.current_metadata = None
            self.url_preview_row.pack_forget()
        elif is_valid_media_url(u) and (not self.current_metadata or self.current_metadata.get("webpage_url") != u):
            if hasattr(self, "_url_debounce_id") and self._url_debounce_id:
                self.after_cancel(self._url_debounce_id)
            self._url_debounce_id = self.after(650, self._trigger_auto_preview)

    def _trigger_auto_preview(self):
        url = self.url_entry.get().strip()
        if not is_valid_media_url(url):
            self.url_preview_row.pack_forget()
            return

        self._preview_req_id += 1
        req_id = self._preview_req_id
        self.current_metadata = None
        self.preview_thumb_lbl.configure(image=None, text="...")
        self.preview_title_lbl.configure(text="Fetching media details...")
        self.preview_meta_lbl.configure(text="Inspecting stream...")
        self.url_preview_row.pack(fill="x", padx=16, pady=(0, 14))

        def _worker():
            b_val, c_file = self._get_auth_params()
            try:
                meta = self.engine.extract_metadata(url, browser_cookies=b_val, cookie_file=c_file)
                self.after(0, self._on_preview_loaded, req_id, url, meta, None)
            except Exception as e:
                self.after(0, self._on_preview_loaded, req_id, url, None, str(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_preview_loaded(self, req_id: int, url: str, meta: Optional[Dict[str, Any]], err: Optional[str]):
        if req_id != self._preview_req_id:
            return
        if err or not meta:
            self.preview_thumb_lbl.configure(text="!")
            self.preview_title_lbl.configure(text="Preview unavailable (you can still try downloading)")
            self.preview_meta_lbl.configure(text=self._truncate_title(err or "", 65))
            return

        meta["webpage_url"] = url
        self.current_metadata = meta
        self.preview_title_lbl.configure(text=self._truncate_title(meta.get("title", "Media"), 64))
        uploader = meta.get("uploader", "Unknown")
        dur = meta.get("duration_string", "-")
        views = meta.get("view_count_string", "-")
        self.preview_meta_lbl.configure(text=f"{uploader}  •  {dur}  •  {views}")

        thumb_url = meta.get("thumbnail")
        if thumb_url:
            def _load_thumb():
                try:
                    r = requests.get(thumb_url, timeout=6)
                    if r.status_code == 200 and req_id == self._preview_req_id:
                        img = Image.open(io.BytesIO(r.content)).convert("RGBA").resize((112, 63), Image.Resampling.LANCZOS)
                        ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=(112, 63))
                        self.after(0, lambda: self.preview_thumb_lbl.configure(text="", image=ctk_img))
                except Exception:
                    pass
            threading.Thread(target=_load_thumb, daemon=True).start()

    def _get_audio_settings(self):
        p = self.selected_audio_preset
        if "320" in p: return "mp3", "320"
        if "256" in p: return "mp3", "256"
        if "FLAC" in p: return "flac", "0"
        if "M4A" in p: return "m4a", "256"
        if "WAV" in p: return "wav", "0"
        return "mp3", "320"

    def _get_auth_params(self):
        mode = self.config_data.get("auth_mode", "None (Public Videos)")
        if mode.startswith("Browser:"):
            return mode.split(":", 1)[1].strip().lower(), None
        elif mode == "Custom cookies.txt File":
            return None, self.config_data.get("custom_cookie_path")
        return None, None

    def _get_rate_limit(self) -> Optional[int]:
        val = self.config_data.get("speed_limit", "Unlimited")
        if "MB/s" in val:
            return int(val.split()[0]) * 1024 * 1024
        return None

    def _queue_current_media(self, jump_to_queue: bool = False):
        url = self.url_entry.get().strip()
        if not is_valid_media_url(url):
            messagebox.showwarning("Invalid URL", "Please enter a valid http:// or https:// media URL.")
            return

        output_dir = self.config_data.get("download_dir", os.path.join(os.path.expanduser("~"), "Downloads"))
        b_val, c_file = self._get_auth_params()
        codec, a_qual = self._get_audio_settings()
        tag_meta = bool(self.tag_id3_switch.get())
        sub_enabled = bool(self.sub_switch.get()) and (self.downloader_mode == "video")
        sub_lang = self.sub_lang_combo.get()

        clip_start = self.clip_start_entry.get().strip() if self.clip_switch.get() else None
        clip_end = self.clip_end_entry.get().strip() if self.clip_switch.get() else None

        title = self.current_metadata.get("title", "Analyzing URL...") if self.current_metadata else "Analyzing URL..."
        thumb = self.current_metadata.get("thumbnail") if self.current_metadata else None
        task = DownloadTask(
            url=url,
            title=title,
            thumbnail=thumb,
            format_type=self.downloader_mode,
            quality=self.selected_video_res if self.downloader_mode == "video" else "best",
            audio_codec=codec,
            audio_quality=a_qual,
            embed_thumbnail=tag_meta,
            add_metadata=tag_meta,
            download_subtitles=sub_enabled,
            subtitles_lang=sub_lang,
            embed_subtitles=sub_enabled,
            start_time=clip_start,
            end_time=clip_end,
            rate_limit_bytes=self._get_rate_limit(),
            output_dir=output_dir,
            browser_cookies=b_val,
            cookie_file=c_file,
        )
        self.queue_mgr.add_task(task)
        self._update_live_telemetry()
        if jump_to_queue:
            self._show_tab("queue")

    # ================= 2. PLAYLIST & BATCH VIEW (FIGMA EXACT) ================= #

    def _build_playlist_batch_view(self):
        self.view_playlist_batch.grid_columnconfigure(0, weight=1)
        self.view_playlist_batch.grid_rowconfigure(1, weight=1)

        hdr = ctk.CTkFrame(self.view_playlist_batch, fg_color="transparent", height=40)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        ctk.CTkLabel(hdr, text="Playlist & Batch", font=ctk.CTkFont(size=20, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")

        self.pb_btns = self._make_switcher_pill(
            hdr,
            ["Playlist Inspector", "Batch URL Importer"],
            "Playlist Inspector",
            self._on_pb_subview_changed
        )

        # Sub-View A: Playlist Inspector
        self.subview_playlist = ctk.CTkFrame(self.view_playlist_batch, fg_color="transparent")
        self.subview_playlist.grid_columnconfigure(0, weight=1)
        self.subview_playlist.grid_rowconfigure(2, weight=1)

        # Playlist Header / Input Card
        pl_hdr_card = ctk.CTkFrame(self.subview_playlist, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        pl_hdr_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        pl_inp_row = ctk.CTkFrame(pl_hdr_card, fg_color="transparent")
        pl_inp_row.pack(fill="x", padx=16, pady=14)

        self.pl_url_entry = ctk.CTkEntry(pl_inp_row, placeholder_text="Paste playlist URL...", height=38, fg_color=PALETTE["bg_canvas"], border_color=PALETTE["border"])
        self.pl_url_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.pl_fetch_btn = ctk.CTkButton(pl_inp_row, text="Inspect Playlist", width=130, height=38, font=ctk.CTkFont(weight="bold"), fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"], command=self._fetch_playlist_inline)
        self.pl_fetch_btn.pack(side="right")

        # Batch Options Bar
        opts_bar = ctk.CTkFrame(self.subview_playlist, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=10, height=52)
        opts_bar.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        opts_in = ctk.CTkFrame(opts_bar, fg_color="transparent")
        opts_in.pack(fill="x", padx=14, pady=9)

        ctk.CTkButton(opts_in, text="Select All", width=82, height=32, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=lambda: self._toggle_all_playlist(True)).pack(side="left", padx=(0, 8))
        ctk.CTkButton(opts_in, text="Deselect All", width=92, height=32, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=lambda: self._toggle_all_playlist(False)).pack(side="left", padx=(0, 8))

        self.pl_format_combo = ctk.CTkComboBox(opts_in, values=["Audio 320K MP3", "Audio FLAC", "Video 1080p MP4"], width=160, height=32)
        self.pl_format_combo.set("Audio 320K MP3")
        self.pl_format_combo.pack(side="left", padx=(0, 12))

        self.pl_subfolder_chk = ctk.CTkCheckBox(opts_in, text="Save to subfolder", font=ctk.CTkFont(size=12), text_color=PALETTE["text_primary"])
        self.pl_subfolder_chk.select()
        self.pl_subfolder_chk.pack(side="right")

        # Track List Card
        self.pl_scroll = ctk.CTkScrollableFrame(self.subview_playlist, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        self.pl_scroll.grid(row=2, column=0, sticky="nsew", pady=(0, 12))
        ctk.CTkLabel(self.pl_scroll, text="Enter a playlist URL above and click 'Inspect Playlist'.", font=ctk.CTkFont(size=13), text_color=PALETTE["text_muted"]).pack(pady=40)

        # Playlist Footer
        pl_ftr = ctk.CTkFrame(self.subview_playlist, fg_color="transparent")
        pl_ftr.grid(row=3, column=0, sticky="ew")
        self.pl_count_lbl = ctk.CTkLabel(pl_ftr, text="0 tracks selected", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.pl_count_lbl.pack(side="left")
        self.pl_queue_btn = ctk.CTkButton(pl_ftr, text="Queue 0 Tracks", height=44, width=155, corner_radius=10, font=ctk.CTkFont(size=14, weight="bold"), fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"], command=self._queue_selected_playlist)
        self.pl_queue_btn.pack(side="right")

        # Sub-View B: Batch URL Importer
        self.subview_batch = ctk.CTkFrame(self.view_playlist_batch, fg_color="transparent")
        self.subview_batch.grid_columnconfigure(0, weight=1)
        self.subview_batch.grid_rowconfigure(0, weight=1)

        b_card = ctk.CTkFrame(self.subview_batch, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        b_card.grid(row=0, column=0, sticky="nsew", pady=(0, 14))

        b_hdr = ctk.CTkFrame(b_card, fg_color="transparent")
        b_hdr.pack(fill="x", padx=16, pady=(14, 10))
        ctk.CTkLabel(b_hdr, text="Batch URL List (One URL per line)", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")
        self.batch_parser_lbl = ctk.CTkLabel(b_hdr, text="0 valid URLs detected", font=ctk.CTkFont(size=11, weight="bold"), fg_color=PALETTE["bg_surface_2"], text_color=PALETTE["text_secondary"], corner_radius=6, padx=10, pady=2)
        self.batch_parser_lbl.pack(side="right")

        self.batch_textbox = ctk.CTkTextbox(b_card, fg_color=PALETTE["bg_canvas"], border_color=PALETTE["border"], border_width=1, corner_radius=8, font=ctk.CTkFont(size=12))
        self.batch_textbox.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self.batch_textbox.bind("<KeyRelease>", lambda e: self._update_batch_parser_count())

        b_acts = ctk.CTkFrame(b_card, fg_color="transparent")
        b_acts.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(b_acts, text="Paste from Clipboard", width=150, height=32, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=self._batch_paste).pack(side="left", padx=(0, 8))
        ctk.CTkButton(b_acts, text="Clear Invalid", width=100, height=32, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=self._batch_clear_invalid).pack(side="left", padx=(0, 8))
        ctk.CTkButton(b_acts, text="Deduplicate", width=98, height=32, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=self._batch_deduplicate).pack(side="left")

        # Universal Preset Card
        preset_card = ctk.CTkFrame(self.subview_batch, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        preset_card.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        ctk.CTkLabel(preset_card, text="Universal Preset (Applied to all queued URLs)", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=16, pady=(14, 10))
        p_row = ctk.CTkFrame(preset_card, fg_color="transparent")
        p_row.pack(fill="x", padx=16, pady=(0, 16))
        self.batch_preset_btns: Dict[str, ctk.CTkButton] = {}
        for pr in ["320 kbps MP3", "FLAC (Lossless)", "1080p MP4"]:
            act = (pr == self.batch_preset)
            b = ctk.CTkButton(
                p_row, text=pr, height=32, corner_radius=8, font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=PALETTE["primary"] if act else PALETTE["bg_surface_2"],
                hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2_hover"],
                text_color="#ffffff" if act else PALETTE["text_secondary"],
                command=lambda x=pr: self._select_batch_preset(x)
            )
            b.pack(side="left", padx=(0, 8))
            self.batch_preset_btns[pr] = b

        # Batch Footer
        b_ftr = ctk.CTkFrame(self.subview_batch, fg_color="transparent")
        b_ftr.grid(row=2, column=0, sticky="ew")
        self.batch_ready_lbl = ctk.CTkLabel(b_ftr, text="0 items ready", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.batch_ready_lbl.pack(side="left")
        self.batch_cta_btn = ctk.CTkButton(b_ftr, text="Queue 0 Downloads", height=44, width=168, corner_radius=10, font=ctk.CTkFont(size=14, weight="bold"), fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"], command=self._queue_batch_inline)
        self.batch_cta_btn.pack(side="right")

        self.subview_playlist.grid(row=1, column=0, sticky="nsew")

    def _on_pb_subview_changed(self, value: str):
        for opt, b in self.pb_btns.items():
            act = (opt == value)
            b.configure(fg_color=PALETTE["primary"] if act else "transparent", hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2"], text_color="#ffffff" if act else PALETTE["text_secondary"])
        self.subview_playlist.grid_forget()
        self.subview_batch.grid_forget()
        if "Batch" in value:
            self.playlist_batch_subview = "batch"
            self.subview_batch.grid(row=1, column=0, sticky="nsew")
        else:
            self.playlist_batch_subview = "playlist"
            self.subview_playlist.grid(row=1, column=0, sticky="nsew")

    def _select_batch_preset(self, pr: str):
        self.batch_preset = pr
        for k, b in self.batch_preset_btns.items():
            act = (k == pr)
            b.configure(fg_color=PALETTE["primary"] if act else PALETTE["bg_surface_2"], hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2_hover"], text_color="#ffffff" if act else PALETTE["text_secondary"])

    def _batch_paste(self):
        try:
            clip = self.clipboard_get().strip()
            if clip:
                cur = self.batch_textbox.get("0.0", "end").strip()
                new_txt = f"{cur}\n{clip}" if cur else clip
                self.batch_textbox.delete("0.0", "end")
                self.batch_textbox.insert("0.0", new_txt)
                self._update_batch_parser_count()
        except Exception:
            pass

    def _batch_clear_invalid(self):
        valid = [l.strip() for l in self.batch_textbox.get("0.0", "end").splitlines() if is_valid_media_url(l.strip())]
        self.batch_textbox.delete("0.0", "end")
        if valid:
            self.batch_textbox.insert("0.0", "\n".join(valid))
        self._update_batch_parser_count()

    def _batch_deduplicate(self):
        lines = [l.strip() for l in self.batch_textbox.get("0.0", "end").splitlines() if l.strip()]
        seen, out = set(), []
        for l in lines:
            if l not in seen:
                seen.add(l)
                out.append(l)
        self.batch_textbox.delete("0.0", "end")
        if out:
            self.batch_textbox.insert("0.0", "\n".join(out))
        self._update_batch_parser_count()

    def _update_batch_parser_count(self):
        raw = self.batch_textbox.get("0.0", "end")
        lines = [l.strip() for l in raw.splitlines() if l.strip()]
        valid, seen = [], set()
        for l in lines:
            if is_valid_media_url(l) and l not in seen:
                valid.append(l)
                seen.add(l)
        dups_inv = len(lines) - len(valid)
        self.batch_parser_lbl.configure(text=f"{len(valid)} valid URLs  •  {dups_inv} invalid/dup")
        self.batch_ready_lbl.configure(text=f"{len(valid)} items ready")
        self.batch_cta_btn.configure(text=f"Queue {len(valid)} Downloads")
        return valid

    def _queue_batch_inline(self):
        valid = self._update_batch_parser_count()
        if not valid:
            messagebox.showwarning("No Valid URLs", "Paste at least one valid http:// or https:// URL.")
            return
        f_type = "video" if "MP4" in self.batch_preset else "audio"
        codec = "flac" if "FLAC" in self.batch_preset else "mp3"
        a_qual = "0" if codec == "flac" else "320"
        out_dir = self.config_data.get("download_dir", os.path.join(os.path.expanduser("~"), "Downloads"))
        b_val, c_file = self._get_auth_params()

        self.queue_mgr.add_batch(urls=valid, format_type=f_type, quality="1080" if f_type == "video" else "best", audio_codec=codec, audio_quality=a_qual, output_dir=out_dir, browser_cookies=b_val, cookie_file=c_file)
        self.batch_textbox.delete("0.0", "end")
        self._update_batch_parser_count()
        self._update_live_telemetry()
        self._show_tab("queue")

    def _fetch_playlist_inline(self):
        url = self.pl_url_entry.get().strip()
        if not is_valid_media_url(url):
            messagebox.showwarning("Invalid URL", "Please enter a valid playlist URL.")
            return
        self.pl_fetch_btn.configure(state="disabled", text="Fetching...")
        for w in self.pl_scroll.winfo_children(): w.destroy()
        ctk.CTkLabel(self.pl_scroll, text="Fetching playlist entries...", text_color=PALETTE["text_muted"]).pack(pady=30)

        def _worker():
            b_val, c_file = self._get_auth_params()
            try:
                entries = self.engine.extract_playlist_entries(url, browser_cookies=b_val, cookie_file=c_file)
                self.after(0, self._on_playlist_loaded, entries, None)
            except Exception as e:
                self.after(0, self._on_playlist_loaded, [], str(e))
        threading.Thread(target=_worker, daemon=True).start()

    def _on_playlist_loaded(self, entries: List[Dict[str, Any]], err: Optional[str]):
        self.pl_fetch_btn.configure(state="normal", text="Inspect Playlist")
        for w in self.pl_scroll.winfo_children(): w.destroy()
        self.playlist_entries = entries
        self.playlist_checkboxes = {}

        if err or not entries:
            ctk.CTkLabel(self.pl_scroll, text=err or "No playable tracks found.", text_color="#ef4444").pack(pady=30)
            self._update_playlist_selected_count()
            return

        for e in entries:
            var = ctk.BooleanVar(value=True)
            idx = e.get("index", 1)
            t_str = e.get("title", "Track")
            dur = e.get("duration")
            d_str = f"{dur // 60:02d}:{dur % 60:02d}" if dur else "--:--"

            row = ctk.CTkFrame(self.pl_scroll, fg_color=PALETTE["bg_surface_2"], height=46, corner_radius=8)
            row.pack(fill="x", padx=8, pady=4)
            cb = ctk.CTkCheckBox(row, text=f"#{idx:02d}   {t_str}", variable=var, font=ctk.CTkFont(size=12), command=self._update_playlist_selected_count)
            cb.pack(side="left", padx=12, pady=10)
            ctk.CTkLabel(row, text=d_str, font=ctk.CTkFont(size=12), text_color=PALETTE["text_muted"]).pack(side="right", padx=14)
            self.playlist_checkboxes[e["url"]] = (var, f"{idx:02d} - {t_str}", e.get("playlist_title", "Playlist"))

        self._update_playlist_selected_count()

    def _toggle_all_playlist(self, state: bool):
        for var, _, _ in self.playlist_checkboxes.values():
            var.set(state)
        self._update_playlist_selected_count()

    def _update_playlist_selected_count(self):
        sel = sum(1 for v, _, _ in self.playlist_checkboxes.values() if v.get())
        tot = len(self.playlist_checkboxes)
        self.pl_count_lbl.configure(text=f"{sel} of {tot} tracks selected")
        self.pl_queue_btn.configure(text=f"Queue {sel} Tracks")

    def _queue_selected_playlist(self):
        if not self.playlist_entries: return
        fmt = self.pl_format_combo.get()
        f_type = "audio" if "Audio" in fmt else "video"
        codec = "flac" if "FLAC" in fmt else "mp3"
        a_qual = "0" if codec == "flac" else "320"
        base_dir = self.config_data.get("download_dir", os.path.join(os.path.expanduser("~"), "Downloads"))
        use_sub = bool(self.pl_subfolder_chk.get())
        b_val, c_file = self._get_auth_params()

        cnt = 0
        for e in self.playlist_entries:
            var, prefixed, pl_name = self.playlist_checkboxes.get(e["url"], (None, None, "Playlist"))
            if var and var.get():
                out_dir = os.path.join(base_dir, "".join(c for c in pl_name if c.isalnum() or c in " _-").strip() or "Playlist") if use_sub else base_dir
                os.makedirs(out_dir, exist_ok=True)
                self.queue_mgr.add_task(DownloadTask(
                    url=e["url"], title=prefixed, format_type=f_type, quality="1080" if f_type == "video" else "best",
                    audio_codec=codec, audio_quality=a_qual, embed_thumbnail=True, add_metadata=True,
                    output_dir=out_dir, browser_cookies=b_val, cookie_file=c_file
                ))
                cnt += 1
        if cnt > 0:
            self._update_live_telemetry()
            self._show_tab("queue")

    # ================= 3. LIVE QUEUE & TELEMETRY (FIGMA EXACT) ================= #

    def _build_queue_view(self):
        self.view_queue.grid_columnconfigure(0, weight=1)
        self.view_queue.grid_rowconfigure(2, weight=1)

        hdr = ctk.CTkFrame(self.view_queue, fg_color="transparent", height=40)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        ctk.CTkLabel(hdr, text="Download Queue", font=ctk.CTkFont(size=20, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")

        self.q_filter_btns = self._make_switcher_pill(
            hdr,
            ["Active", "Completed", "Failed"],
            "Active",
            self._on_queue_filter_changed
        )

        # Top Metrics Strip (#111827, 88px)
        metrics_card = ctk.CTkFrame(self.view_queue, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        metrics_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))

        m_row = ctk.CTkFrame(metrics_card, fg_color="transparent")
        m_row.pack(fill="x", padx=16, pady=(14, 10))

        self.q_active_lbl = ctk.CTkLabel(m_row, text="Active Downloads: 0", font=ctk.CTkFont(size=13, weight="bold"), text_color=PALETTE["text_primary"])
        self.q_active_lbl.pack(side="left", padx=(0, 20))
        self.q_speed_lbl = ctk.CTkLabel(m_row, text="0.0 MB/s", font=ctk.CTkFont(size=13, weight="bold"), text_color="#38bdf8")
        self.q_speed_lbl.pack(side="left", padx=(0, 20))
        self.q_prog_lbl = ctk.CTkLabel(m_row, text="Progress: 0%", font=ctk.CTkFont(size=13), text_color=PALETTE["text_secondary"])
        self.q_prog_lbl.pack(side="left")

        ctk.CTkButton(m_row, text="Clear Finished", width=110, height=30, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=self._clear_finished_queue).pack(side="right")

        self.total_pbar = ctk.CTkProgressBar(metrics_card, height=8, fg_color=PALETTE["track_bg"], progress_color=PALETTE["primary"])
        self.total_pbar.pack(fill="x", padx=16, pady=(0, 14))
        self.total_pbar.set(0.0)

        self.queue_scroll = ctk.CTkScrollableFrame(self.view_queue, fg_color="transparent")
        self.queue_scroll.grid(row=2, column=0, sticky="nsew")

    def _on_queue_filter_changed(self, value: str):
        for opt, b in self.q_filter_btns.items():
            act = (opt == value)
            b.configure(fg_color=PALETTE["primary"] if act else "transparent", hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2"], text_color="#ffffff" if act else PALETTE["text_secondary"])
        self.queue_filter = value.lower()
        self._render_queue_list()

    def _clear_finished_queue(self):
        self.queue_mgr.clear_completed()
        self._render_queue_list()
        self._update_live_telemetry()

    def _render_queue_list(self):
        for w in self.queue_scroll.winfo_children(): w.destroy()
        self.queue_widgets.clear()

        tasks = self.queue_mgr.get_all_tasks()
        if self.queue_filter == "active":
            tasks = [t for t in tasks if t.status in ("queued", "downloading", "paused")]
        elif self.queue_filter == "completed":
            tasks = [t for t in tasks if t.status == "completed"]
        elif self.queue_filter == "failed":
            tasks = [t for t in tasks if t.status in ("failed", "canceled")]

        if not tasks:
            ctk.CTkLabel(self.queue_scroll, text="No tasks in this category.", font=ctk.CTkFont(size=13), text_color=PALETTE["text_muted"]).pack(pady=40)
            return

        for t in reversed(tasks):
            self._create_task_card(t)

    def _create_task_card(self, task: DownloadTask):
        card = ctk.CTkFrame(self.queue_scroll, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        card.pack(fill="x", pady=6)

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 8))
        top.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(top, text=task.get_badge_text(), font=ctk.CTkFont(size=11, weight="bold"), fg_color=PALETTE["bg_surface_2"], text_color="#60a5fa", corner_radius=6, padx=8, pady=2).grid(row=0, column=0, padx=(0, 10), sticky="w")
        t_lbl = ctk.CTkLabel(top, text=self._truncate_title(task.title, 62), font=ctk.CTkFont(size=13, weight="bold"), text_color=PALETTE["text_primary"], anchor="w")
        t_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 12))
        s_lbl = ctk.CTkLabel(top, text=task.status.upper(), font=ctk.CTkFont(size=11, weight="bold"), text_color=self._get_status_color(task.status))
        s_lbl.grid(row=0, column=2, sticky="e")

        pbar = ctk.CTkProgressBar(card, height=6, fg_color=PALETTE["track_bg"], progress_color=PALETTE["primary"])
        pbar.pack(fill="x", padx=16, pady=6)
        pbar.set(max(0.0, min(1.0, float(task.progress or 0.0))))

        bot = ctk.CTkFrame(card, fg_color="transparent")
        bot.pack(fill="x", padx=16, pady=(4, 14))
        i_lbl = ctk.CTkLabel(bot, text=f"{task.speed}  •  {task.size_info}  •  {task.eta}", font=ctk.CTkFont(size=11), text_color=PALETTE["text_muted"])
        i_lbl.pack(side="left")

        act_box = ctk.CTkFrame(bot, fg_color="transparent")
        act_box.pack(side="right")

        self.queue_widgets[task.id] = {
            "title": t_lbl, "status": s_lbl, "pbar": pbar, "info": i_lbl,
            "action_container": act_box, "last_status": task.status
        }
        self._build_task_action_button(act_box, task)

    def _build_task_action_button(self, parent: ctk.CTkFrame, task: DownloadTask):
        for c in parent.winfo_children(): c.destroy()
        if task.status == "downloading":
            ctk.CTkButton(parent, text="Cancel", width=58, height=28, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=lambda tid=task.id: self._cancel_task(tid)).pack(side="right", padx=(6, 0))
            ctk.CTkButton(parent, text="Pause", width=58, height=28, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=lambda tid=task.id: self._pause_task(tid)).pack(side="right")
        elif task.status == "paused":
            ctk.CTkButton(parent, text="Cancel", width=58, height=28, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=lambda tid=task.id: self._cancel_task(tid)).pack(side="right", padx=(6, 0))
            ctk.CTkButton(parent, text="Resume", width=66, height=28, corner_radius=6, fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"], command=lambda tid=task.id: self._resume_task(tid)).pack(side="right")
        elif task.status == "queued":
            ctk.CTkButton(parent, text="Cancel", width=62, height=28, corner_radius=6, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=lambda tid=task.id: self._cancel_task(tid)).pack(side="right")
        elif task.status == "completed":
            ctk.CTkButton(parent, text="Play", width=62, height=28, corner_radius=6, fg_color=PALETTE["success"], hover_color=PALETTE["success_hover"], command=lambda p=task.saved_path: self._play_media(p)).pack(side="right")
        elif task.status in ("failed", "canceled"):
            ctk.CTkButton(parent, text="Retry", width=62, height=28, corner_radius=6, fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"], command=lambda tid=task.id: self._retry_task(tid)).pack(side="right")

    def _get_status_color(self, s: str) -> str:
        return {"downloading": "#38bdf8", "completed": "#10b981", "failed": "#ef4444", "paused": "#f59e0b", "canceled": "#64748b"}.get(s, "#f59e0b")

    def _pause_task(self, tid: str):
        self.queue_mgr.pause_task(tid)
        self._update_live_telemetry()

    def _resume_task(self, tid: str):
        self.queue_mgr.resume_task(tid)
        self._update_live_telemetry()

    def _cancel_task(self, tid: str):
        self.queue_mgr.cancel_task(tid)
        self._update_live_telemetry()

    def _retry_task(self, tid: str):
        self.queue_mgr.retry_task(tid)
        self._update_live_telemetry()

    def _on_queue_task_updated(self, task: DownloadTask):
        self.after(0, self._apply_task_update_to_ui, task)

    def _apply_task_update_to_ui(self, task: DownloadTask):
        w = self.queue_widgets.get(task.id)
        if w:
            prev = w.get("last_status")
            w["title"].configure(text=self._truncate_title(task.title, 62))
            w["status"].configure(text=task.status.upper(), text_color=self._get_status_color(task.status))
            w["pbar"].set(max(0.0, min(1.0, float(task.progress or 0.0))))
            w["info"].configure(text=f"{task.speed}  •  {task.size_info}  •  {task.eta}")
            if prev != task.status:
                w["last_status"] = task.status
                self._build_task_action_button(w["action_container"], task)
        elif self.view_queue.winfo_ismapped() and self.queue_filter == "active":
            self._create_task_card(task)
        self._update_live_telemetry()

    def _on_queue_task_completed(self, task: DownloadTask):
        self.after(0, self._record_completed_task_to_library, task)

    def _record_completed_task_to_library(self, task: DownloadTask):
        sz_str = "Completed"
        if task.saved_path and os.path.exists(task.saved_path):
            sz_str = f"{os.path.getsize(task.saved_path) / (1024 * 1024):.1f} MB"
        self.library_items.insert(0, {
            "title": task.title, "format": task.format_type.upper(), "quality": task.quality,
            "size": sz_str, "path": task.saved_path or self.config_data.get("download_dir", ""),
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M")
        })
        save_library(self.library_items)
        self._update_live_telemetry()
        if self.view_library.winfo_ismapped():
            self._refresh_library_ui()

    def _update_live_telemetry(self):
        tasks = self.queue_mgr.get_all_tasks()
        active = sum(1 for t in tasks if t.status in ("queued", "downloading"))
        total = len(tasks)

        if self.queue_badge_lbl:
            if active > 0:
                self.queue_badge_lbl.configure(text=str(active))
                self.queue_badge_lbl.pack(side="right", padx=10)
            else:
                self.queue_badge_lbl.pack_forget()

        if hasattr(self, "q_active_lbl"):
            self.q_active_lbl.configure(text=f"Active Downloads: {active}")
            speeds = [t.speed for t in tasks if t.status == "downloading" and t.speed not in ("0 B/s", "--", "Paused", "Queued")]
            self.q_speed_lbl.configure(text=speeds[0] if speeds else "0.0 MB/s")
            overall = (sum(float(t.progress or 0.0) for t in tasks) / total) if total > 0 else 0.0
            self.q_prog_lbl.configure(text=f"Progress: {int(overall * 100)}%")
            self.total_pbar.set(max(0.0, min(1.0, overall)))

    def _play_media(self, path: Optional[str]):
        if path and os.path.exists(path):
            if sys.platform == "win32": os.startfile(path)
            elif sys.platform == "darwin": subprocess.Popen(["open", path])
            else: subprocess.Popen(["xdg-open", path])
        else:
            messagebox.showwarning("File Not Found", "Media file could not be found on disk.")

    # ================= 4. LIBRARY VIEW (FIGMA EXACT) ================= #

    def _build_library_view(self):
        self.view_library.grid_columnconfigure(0, weight=1)
        self.view_library.grid_rowconfigure(2, weight=1)

        hdr = ctk.CTkFrame(self.view_library, fg_color="transparent", height=40)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        ctk.CTkLabel(hdr, text="Downloaded Library", font=ctk.CTkFont(size=20, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")

        self.lib_filter_btns = self._make_switcher_pill(hdr, ["All", "Audio", "Video"], "All", self._set_library_filter)

        # Library Summary Strip (#111827, 52px)
        sum_card = ctk.CTkFrame(self.view_library, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=10, height=52)
        sum_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        s_row = ctk.CTkFrame(sum_card, fg_color="transparent")
        s_row.pack(fill="x", padx=16, pady=10)

        self.lib_summary_lbl = ctk.CTkLabel(s_row, text="0 items", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.lib_summary_lbl.pack(side="left")
        ctk.CTkButton(
            s_row,
            text="Open Output Folder",
            width=142,
            height=32,
            corner_radius=6,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color=PALETTE["bg_surface_2"],
            hover_color=PALETTE["bg_surface_2_hover"],
            text_color=PALETTE["text_primary"],
            command=lambda: self._open_folder(self.config_data.get("download_dir", ""))
        ).pack(side="right")

        # Library List Card (#111827 container)
        self.lib_scroll = ctk.CTkScrollableFrame(self.view_library, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        self.lib_scroll.grid(row=2, column=0, sticky="nsew")

    def _set_library_filter(self, value: str):
        for opt, b in self.lib_filter_btns.items():
            act = (opt == value)
            b.configure(fg_color=PALETTE["primary"] if act else "transparent", hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2"], text_color="#ffffff" if act else PALETTE["text_secondary"])
        self.library_filter = value.lower()
        self._refresh_library_ui()

    def _refresh_library_ui(self):
        for w in self.lib_scroll.winfo_children(): w.destroy()
        items = self.library_items
        if self.library_filter != "all":
            items = [i for i in items if i.get("format", "").lower() == self.library_filter]

        dl_dir = self.config_data.get("download_dir", "")
        self.lib_summary_lbl.configure(text=f"{len(items)} items  •  {dl_dir}")

        if not items:
            ctk.CTkLabel(self.lib_scroll, text="No downloaded media found.", font=ctk.CTkFont(size=13), text_color=PALETTE["text_muted"]).pack(pady=40)
            return

        for item in items[:50]:
            row_card = ctk.CTkFrame(self.lib_scroll, fg_color=PALETTE["bg_surface_2"], corner_radius=10)
            row_card.pack(fill="x", padx=12, pady=5)
            row_card.grid_columnconfigure(0, weight=1)

            # Left Info Stack (Cleanly truncated title + metadata line)
            info_stack = ctk.CTkFrame(row_card, fg_color="transparent")
            info_stack.grid(row=0, column=0, sticky="ew", padx=14, pady=10)

            title_str = self._truncate_title(item.get("title", "Media"), max_len=56)
            ctk.CTkLabel(info_stack, text=title_str, font=ctk.CTkFont(size=13, weight="bold"), text_color=PALETTE["text_primary"], anchor="w").pack(anchor="w")

            fmt = item.get("format", "MEDIA")
            sz = item.get("size", "-")
            ts = item.get("timestamp", "")
            ctk.CTkLabel(info_stack, text=f"{fmt}  •  {sz}  •  {ts}", font=ctk.CTkFont(size=11), text_color=PALETTE["text_secondary"], anchor="w").pack(anchor="w", pady=(2, 0))

            # Right Action Buttons (Never overlapping text)
            btns_box = ctk.CTkFrame(row_card, fg_color="transparent")
            btns_box.grid(row=0, column=1, sticky="e", padx=14, pady=10)

            ctk.CTkButton(btns_box, text="Show in Folder", width=110, height=30, corner_radius=6, font=ctk.CTkFont(size=12, weight="bold"), fg_color=PALETTE["bg_card"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=lambda p=item.get("path"): self._open_folder(p)).pack(side="left", padx=(0, 8))
            ctk.CTkButton(btns_box, text="Play", width=68, height=30, corner_radius=6, font=ctk.CTkFont(size=12, weight="bold"), fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"], command=lambda p=item.get("path"): self._play_media(p)).pack(side="left")

    def _open_folder(self, path: Optional[str]):
        target = os.path.dirname(path) if (path and os.path.isfile(path)) else (path or self.config_data.get("download_dir", ""))
        if target and os.path.exists(target):
            if sys.platform == "win32": os.startfile(target)
            elif sys.platform == "darwin": subprocess.Popen(["open", target])
            else: subprocess.Popen(["xdg-open", target])

    # ================= 5. SETTINGS & PREFERENCES (FIGMA EXACT) ================= #

    def _build_settings_view(self):
        hdr = ctk.CTkFrame(self.view_settings, fg_color="transparent", height=40)
        hdr.pack(fill="x", pady=(0, 16))
        ctk.CTkLabel(hdr, text="Settings", font=ctk.CTkFont(size=20, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")
        ctk.CTkButton(hdr, text="Reset to Defaults", width=130, height=34, corner_radius=8, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=self._reset_settings).pack(side="right")

        # Card 1: Storage & Output Paths
        st_card = ctk.CTkFrame(self.view_settings, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        st_card.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(st_card, text="Storage & Output Paths", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=18, pady=(14, 10))
        d_row = ctk.CTkFrame(st_card, fg_color="transparent")
        d_row.pack(fill="x", padx=18, pady=(0, 16))
        self.dir_entry = ctk.CTkEntry(d_row, height=36, fg_color=PALETTE["bg_canvas"], border_color=PALETTE["border"])
        self.dir_entry.insert(0, self.config_data.get("download_dir", ""))
        self.dir_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(d_row, text="Change...", width=95, height=36, corner_radius=8, fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=self._browse_dir).pack(side="right")

        # Card 2: Engine & Network
        eng_card = ctk.CTkFrame(self.view_settings, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        eng_card.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(eng_card, text="Engine & Network", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=18, pady=(14, 10))

        e_row1 = ctk.CTkFrame(eng_card, fg_color="transparent")
        e_row1.pack(fill="x", padx=18, pady=(0, 10))
        ctk.CTkLabel(e_row1, text="Concurrent Downloads:", font=ctk.CTkFont(size=13), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 10))
        self.conc_combo = ctk.CTkComboBox(e_row1, values=["1", "2", "3", "4", "5"], width=70, height=30, command=self._change_concurrent)
        self.conc_combo.set(str(self.config_data.get("max_concurrent", 3)))
        self.conc_combo.pack(side="left", padx=(0, 24))

        ctk.CTkLabel(e_row1, text="Bandwidth Limit:", font=ctk.CTkFont(size=13), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 10))
        self.speed_combo = ctk.CTkComboBox(e_row1, values=["Unlimited", "1 MB/s", "2 MB/s", "5 MB/s", "10 MB/s"], width=115, height=30, command=self._change_speed_limit)
        self.speed_combo.set(self.config_data.get("speed_limit", "Unlimited"))
        self.speed_combo.pack(side="left")

        e_row2 = ctk.CTkFrame(eng_card, fg_color="transparent")
        e_row2.pack(fill="x", padx=18, pady=(0, 16))
        self.ffmpeg_status_lbl = ctk.CTkLabel(e_row2, text="FFmpeg: Checking...", font=ctk.CTkFont(size=12))
        self.ffmpeg_status_lbl.pack(side="left")
        self.ffmpeg_install_btn = ctk.CTkButton(e_row2, text="Install Portable FFmpeg", width=165, height=30, corner_radius=6, fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"], command=self._start_ffmpeg_install)
        self.ffmpeg_install_btn.pack(side="right")

        self.ffmpeg_pbar = ctk.CTkProgressBar(eng_card, height=6, progress_color="#10b981")
        self.ffmpeg_plbl = ctk.CTkLabel(eng_card, text="", font=ctk.CTkFont(size=11), text_color=PALETTE["text_muted"])

        # Card 3: Appearance & Theme (Exact Figma Placement)
        app_card = ctk.CTkFrame(self.view_settings, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        app_card.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(app_card, text="Appearance & Theme", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=18, pady=(14, 10))

        t_row = ctk.CTkFrame(app_card, fg_color="transparent")
        t_row.pack(fill="x", padx=18, pady=(0, 16))
        self.theme_btns: Dict[str, ctk.CTkButton] = {}
        cur_t = self.config_data.get("theme", "Dark").capitalize()
        for label, mode in [("Dark Slate", "Dark"), ("Light (High Contrast)", "Light"), ("System", "System")]:
            act = (mode == cur_t)
            b = ctk.CTkButton(
                t_row, text=label, height=34, corner_radius=8, font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=PALETTE["primary"] if act else PALETTE["bg_surface_2"],
                hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2_hover"],
                text_color="#ffffff" if act else PALETTE["text_secondary"],
                command=lambda m=mode: self._set_theme(m)
            )
            b.pack(side="left", padx=(0, 10))
            self.theme_btns[mode] = b

    def _set_theme(self, mode: str):
        ctk.set_appearance_mode(mode)
        self.config_data["theme"] = mode
        save_config(self.config_data)
        self.after(30, self._apply_windows_titlebar_theme)
        for m, b in self.theme_btns.items():
            act = (m == mode)
            b.configure(fg_color=PALETTE["primary"] if act else PALETTE["bg_surface_2"], hover_color=PALETTE["primary_hover"] if act else PALETTE["bg_surface_2_hover"], text_color="#ffffff" if act else PALETTE["text_secondary"])

    def _reset_settings(self):
        self._set_theme("Dark")
        self.conc_combo.set("3")
        self._change_concurrent("3")
        self.speed_combo.set("Unlimited")
        self._change_speed_limit("Unlimited")
        messagebox.showinfo("Settings Reset", "Preferences have been restored to defaults.")

    def _browse_dir(self):
        d = filedialog.askdirectory()
        if d:
            self.dir_entry.delete(0, "end")
            self.dir_entry.insert(0, d)
            self.config_data["download_dir"] = d
            save_config(self.config_data)
            self.output_dir_lbl.configure(text=f"Output: {d}")

    def _change_concurrent(self, val: str):
        num = int(val)
        self.config_data["max_concurrent"] = num
        self.queue_mgr.max_concurrent = num
        save_config(self.config_data)

    def _change_speed_limit(self, val: str):
        self.config_data["speed_limit"] = val
        save_config(self.config_data)

    def _refresh_ffmpeg_status_ui(self):
        loc = get_ffmpeg_location()
        if loc:
            self.ffmpeg_status_lbl.configure(text=f"FFmpeg: Active ({loc})", text_color="#10b981")
            self.ffmpeg_install_btn.configure(state="disabled", text="Bundled / Installed")
        else:
            self.ffmpeg_status_lbl.configure(text="FFmpeg: Not Found", text_color="#f59e0b")
            self.ffmpeg_install_btn.configure(state="normal", text="Install Portable FFmpeg")

    def _start_ffmpeg_install(self):
        self.ffmpeg_install_btn.configure(state="disabled", text="Installing...")
        self.ffmpeg_pbar.pack(fill="x", padx=18, pady=(0, 4))
        self.ffmpeg_plbl.pack(anchor="w", padx=18, pady=(0, 12))
        def _prog(txt: str, ratio: float):
            self.after(0, lambda: (self.ffmpeg_plbl.configure(text=txt), self.ffmpeg_pbar.set(ratio)))
        def _worker():
            ok = download_portable_ffmpeg(progress_callback=_prog)
            self.after(0, self._on_ffmpeg_installed, ok)
        threading.Thread(target=_worker, daemon=True).start()

    def _on_ffmpeg_installed(self, ok: bool):
        if ok:
            self.ffmpeg_banner.grid_forget()
            self._refresh_ffmpeg_status_ui()
            messagebox.showinfo("FFmpeg Configured", "Portable FFmpeg installed successfully.")
        else:
            self.ffmpeg_install_btn.configure(state="normal", text="Retry Install")

    # ================= 6. ABOUT & DIAGNOSTICS (FIGMA EXACT) ================= #

    def _build_about_view(self):
        # Brand Banner Card (#111827, 112px)
        b_card = ctk.CTkFrame(self.view_about, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        b_card.pack(fill="x", pady=(0, 16))
        b_row = ctk.CTkFrame(b_card, fg_color="transparent")
        b_row.pack(fill="x", padx=20, pady=22)

        about_lockup_wrap = ctk.CTkFrame(b_row, fg_color="transparent")
        about_lockup_wrap.pack(side="left")
        self._build_brand_lockup(about_lockup_wrap, icon_size=48, title_size=20, sub_size=10)

        ctk.CTkLabel(b_row, text=f"v{APP_VERSION} Stable", font=ctk.CTkFont(size=12, weight="bold"), fg_color=PALETTE["bg_surface_2"], text_color=PALETTE["text_primary"], corner_radius=6, padx=12, pady=4).pack(side="right")

        # System Diagnostics Card (#111827)
        d_card = ctk.CTkFrame(self.view_about, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        d_card.pack(fill="x", pady=(0, 16))
        ctk.CTkLabel(d_card, text="System Diagnostics", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=20, pady=(16, 10))
        self.diag_engine_lbl = ctk.CTkLabel(d_card, text="Downloader Engine:   yt-dlp (Active)", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.diag_engine_lbl.pack(anchor="w", padx=20, pady=3)
        self.diag_ffmpeg_lbl = ctk.CTkLabel(d_card, text="Media Transcoder:    Checking...", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.diag_ffmpeg_lbl.pack(anchor="w", padx=20, pady=3)
        self.diag_storage_lbl = ctk.CTkLabel(d_card, text=f"Storage Path:        {get_data_dir()}", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.diag_storage_lbl.pack(anchor="w", padx=20, pady=(3, 16))

        # Actions Row (#0b0f19)
        act_row = ctk.CTkFrame(self.view_about, fg_color="transparent")
        act_row.pack(fill="x", pady=(0, 16))

        self.check_update_btn = ctk.CTkButton(act_row, text="Check for Updates", width=155, height=40, corner_radius=8, font=ctk.CTkFont(size=13, weight="bold"), fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"], command=lambda: self._check_updates_async(show_popup_if_none=True))
        self.check_update_btn.pack(side="left", padx=(0, 12))

        self.apply_update_btn = ctk.CTkButton(act_row, text="Update Now", width=120, height=40, corner_radius=8, font=ctk.CTkFont(size=13, weight="bold"), fg_color=PALETTE["success"], hover_color=PALETTE["success_hover"], command=self._start_inapp_update)

        ctk.CTkButton(act_row, text="Open Storage Folder", width=160, height=40, corner_radius=8, font=ctk.CTkFont(size=13, weight="bold"), fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=lambda: self._open_folder(get_data_dir())).pack(side="left", padx=(0, 12))
        ctk.CTkButton(act_row, text="Open Runtime Log", width=151, height=40, corner_radius=8, font=ctk.CTkFont(size=13, weight="bold"), fg_color=PALETTE["bg_surface_2"], hover_color=PALETTE["bg_surface_2_hover"], text_color=PALETTE["text_primary"], command=self._open_log_file).pack(side="left")

        self.update_status_label = ctk.CTkLabel(self.view_about, text="", font=ctk.CTkFont(size=12))
        self.update_status_label.pack(anchor="w", pady=(0, 4))
        self.update_pbar = ctk.CTkProgressBar(self.view_about, height=6, progress_color=PALETTE["success"])
        self.update_plbl = ctk.CTkLabel(self.view_about, text="", font=ctk.CTkFont(size=11), text_color=PALETTE["text_muted"])

        # License & Credits Card (#111827)
        lic_card = ctk.CTkFrame(self.view_about, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        lic_card.pack(fill="x")
        ctk.CTkLabel(lic_card, text="MIT License  •  Copyright (c) 2026 Media Fetch Contributors", font=ctk.CTkFont(size=13, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=20, pady=(16, 4))
        ctk.CTkLabel(lic_card, text="Core engines: yt-dlp (Unlicense) and FFmpeg (LGPL/GPL). Built for fast, local media extraction.", font=ctk.CTkFont(size=12), text_color=PALETTE["text_muted"]).pack(anchor="w", padx=20, pady=(0, 16))

    def _refresh_about_diagnostics(self):
        loc = get_ffmpeg_location()
        ff_str = f"FFmpeg (Ready at {loc})" if loc else "FFmpeg Not Detected"
        self.diag_ffmpeg_lbl.configure(text=f"Media Transcoder:    {ff_str}")

    def _open_log_file(self):
        if os.path.exists(LOG_FILE):
            if sys.platform == "win32": os.startfile(LOG_FILE)
            elif sys.platform == "darwin": subprocess.Popen(["open", LOG_FILE])
            else: subprocess.Popen(["xdg-open", LOG_FILE])
        else:
            messagebox.showinfo("No Logs", "No runtime log file has been created yet.")

    # ================= UPDATER ================= #

    def _check_updates_async(self, show_popup_if_none: bool = False):
        if self._is_checking_updates or self._is_updating:
            return
        self._is_checking_updates = True
        self.check_update_btn.configure(state="disabled", text="Checking...")
        self.update_status_label.configure(text="Contacting GitHub Releases...", text_color=PALETTE["text_muted"])

        def _worker():
            mgr = UpdateManager(current_version=APP_VERSION, custom_endpoint=self.config_data.get("update_server") or None)
            info = mgr.check_for_updates(
                installed_asset_updated_at=self.config_data.get("installed_asset_updated_at"),
                installed_asset_version=self.config_data.get("installed_asset_version"),
            )
            self.after(0, self._on_update_check_result, info, show_popup_if_none)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_check_result(self, info: Dict[str, Any], show_popup_if_none: bool):
        self._is_checking_updates = False
        self.check_update_btn.configure(state="normal", text="Check for Updates")
        self.cached_update_info = info

        if info.get("update_available"):
            latest = info.get("latest_version")
            tag_label = f"v{latest} Patch" if info.get("is_hotfix") else f"v{latest}"
            self.update_status_label.configure(text=f"Update available ({tag_label})", text_color="#10b981")
            self.apply_update_btn.pack(side="left", padx=(0, 12))
            self.update_banner_lbl.configure(text=f"Update Available: Media Fetch {tag_label} is ready")
            self.update_banner.grid(row=1, column=0, sticky="ew", padx=24, pady=(12, 0))
            if show_popup_if_none:
                if messagebox.askyesno("Update Available", f"A new version (v{latest}) is available!\n\n{info.get('release_notes', '')}\n\nInstall update now?"):
                    self._start_inapp_update()
        else:
            err = info.get("error")
            if err:
                self.update_status_label.configure(text=f"Notice: {err}", text_color="#f59e0b")
                if show_popup_if_none: messagebox.showwarning("Update Check", err)
            else:
                self.update_status_label.configure(text=f"Running latest build (v{APP_VERSION})", text_color="#10b981")
                if show_popup_if_none: messagebox.showinfo("Up to Date", f"Media Fetch v{APP_VERSION} is up to date.")

    def _start_inapp_update(self):
        if self._is_updating:
            return
        if not self.cached_update_info or not self.cached_update_info.get("download_url"):
            return
        self._is_updating = True
        url = self.cached_update_info["download_url"]
        exp_sha = self.cached_update_info.get("expected_sha256")
        chk_url = self.cached_update_info.get("checksum_url")

        self.apply_update_btn.configure(state="disabled", text="Updating...")
        self.banner_update_btn.configure(state="disabled", text="Updating...")
        self.update_banner_lbl.configure(text="Downloading Media Fetch update in background...")
        self.update_pbar.pack(fill="x", pady=(4, 2))
        self.update_plbl.pack(anchor="w", pady=(0, 10))

        def _prog(txt: str, ratio: float):
            self.after(0, lambda t=txt, r=ratio: (self.update_plbl.configure(text=t), self.update_pbar.set(r)))

        def _on_fail(err: str):
            self._is_updating = False
            self.apply_update_btn.configure(state="normal", text="Update Now")
            self.banner_update_btn.configure(state="normal", text="Update Now")
            messagebox.showerror("Update Failed", err)

        def _worker():
            mgr = UpdateManager(current_version=APP_VERSION)
            try:
                staged = mgr.download_update(url, progress_callback=_prog, expected_sha256=exp_sha, checksum_url=chk_url)
                if self.cached_update_info.get("asset_updated_at"):
                    self.config_data["installed_asset_updated_at"] = self.cached_update_info.get("asset_updated_at")
                    self.config_data["installed_asset_version"] = self.cached_update_info.get("latest_version")
                    save_config(self.config_data)
                mgr.apply_update(staged)
                self.after(0, self.destroy)
            except Exception as e:
                self.after(0, _on_fail, str(e))

        threading.Thread(target=_worker, daemon=True).start()


# Backward compatibility alias
ArgusStudioApp = MediaFetchApp


def main():
    cfg = load_config()
    ctk.set_appearance_mode(cfg.get("theme", "Dark"))
    ctk.set_default_color_theme("blue")
    app = MediaFetchApp()
    app.mainloop()


if __name__ == "__main__":
    main()
