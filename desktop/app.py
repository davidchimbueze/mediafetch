"""
MediaFetch - Native Windows/Cross-Platform Desktop Application (CustomTkinter).
Modern, clean interface following the Media Fetch Figma design system.
Supports Audio-First Extraction, Integrated Playlist & Batch views, Live Queue Telemetry,
Dedicated About & Diagnostics view, and System/Dark/Light themes.
"""

import io
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any, Dict, List, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw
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
    parse_time_to_seconds,
    is_ffmpeg_available,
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
            "MediaFetch - Runtime Error",
            f"An unexpected error occurred:\n\n{exc_value}\n\nDiagnostics have been logged to:\n{LOG_FILE}"
        )
    except Exception:
        pass

sys.excepthook = _global_exception_handler


def get_resource_path(relative_path: str) -> str:
    """Get absolute path to resource, works for dev and PyInstaller."""
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


# ================= THEME PALETTE SYSTEM (Light, Dark) ================= #

PALETTE = {
    # Backgrounds
    "bg_main": ("#f8fafc", "#0b0f19"),
    "bg_sidebar": ("#f1f5f9", "#111827"),
    "bg_sidebar_footer": ("#e2e8f0", "#0c0e14"),
    "bg_header": ("#ffffff", "#0f172a"),
    "bg_card": ("#ffffff", "#111827"),
    "bg_card_subtle": ("#f1f5f9", "#0b0f19"),
    "bg_hover": ("#e2e8f0", "#1e293b"),
    "border": ("#cbd5e1", "#1f2937"),

    # Text
    "text_primary": ("#0f172a", "#f8fafc"),
    "text_secondary": ("#475569", "#94a3b8"),
    "text_muted": ("#94a3b8", "#64748b"),

    # Buttons & Accents
    "btn_primary": ("#2563eb", "#2563eb"),
    "btn_primary_hover": ("#1d4ed8", "#1d4ed8"),
    "btn_secondary": ("#e2e8f0", "#1f2937"),
    "btn_secondary_hover": ("#cbd5e1", "#374151"),
    "btn_secondary_text": ("#1e293b", "#e2e8f0"),
    "btn_success": ("#10b981", "#10b981"),
    "btn_success_hover": ("#059669", "#059669"),
    "btn_accent": ("#4f46e5", "#4f46e5"),
    "btn_accent_hover": ("#4338ca", "#4338ca"),
    "btn_danger": ("#ef4444", "#dc2626"),
    "btn_danger_hover": ("#dc2626", "#b91c1c"),

    # Inputs
    "entry_bg": ("#ffffff", "#0b0f19"),
    "entry_border": ("#cbd5e1", "#1f2937"),
    "entry_text": ("#0f172a", "#f8fafc"),

    # Pills & Chips
    "pill_inactive": ("#e2e8f0", "#1f2937"),
    "pill_inactive_hover": ("#cbd5e1", "#374151"),
    "pill_text_inactive": ("#334155", "#94a3b8"),
    "pill_active": ("#2563eb", "#2563eb"),
    "pill_text_active": ("#ffffff", "#ffffff"),
}


class MediaFetchApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        # Config & Engine
        self.config_data = load_config()
        self.library_items = load_library()
        self.engine = DownloaderEngine()

        # Apply saved theme mode
        theme_setting = self.config_data.get("theme", "System")
        ctk.set_appearance_mode(theme_setting)
        ctk.set_default_color_theme("blue")

        # Window Config (Matches Figma 1120x720 baseline)
        self.title("Media Fetch")
        self.geometry("1120x740")
        self.minsize(1020, 680)
        self.configure(fg_color=PALETTE["bg_main"])

        # App Icon
        icon_path = get_resource_path("app_icon.ico")
        if os.path.exists(icon_path):
            try:
                self.iconbitmap(icon_path)
            except Exception:
                pass

        # Queue Manager
        max_conc = int(self.config_data.get("max_concurrent", 2))
        self.queue_mgr = QueueManager(max_concurrent=max_conc)
        self.queue_mgr.add_listener(self._on_queue_task_updated)
        self.queue_mgr.add_completion_listener(self._on_queue_task_completed)

        # App State
        self.current_tab = "downloader"
        self.downloader_mode = "video"  # "video" or "audio"
        self.selected_video_res = "best"
        self.selected_video_container = "mp4"
        self.selected_audio_preset = "MP3 320 kbps"
        self.playlist_batch_subview = "playlist"  # "playlist" or "batch"
        self.queue_filter = "all"  # "all", "active", "completed", "failed"
        self.library_filter = "all"

        self.current_metadata: Optional[Dict[str, Any]] = None
        self.playlist_entries: List[Dict[str, Any]] = []
        self.playlist_checkboxes: Dict[str, Any] = {}
        self.queue_widgets: Dict[str, Dict[str, Any]] = {}
        self.cached_update_info: Optional[Dict[str, Any]] = None

        # Build UI Layout
        self._build_layout()
        self._show_tab("downloader")

        # Silent startup update check
        if self.config_data.get("auto_check_updates", True):
            self.after(3500, lambda: self._check_updates_async(show_popup_if_none=False))

    # ================= LAYOUT BUILDER ================= #

    def _load_brand_banner(self, width: int, height: int) -> Optional[ctk.CTkImage]:
        banner_path = get_resource_path("brand_banner.png")
        if os.path.exists(banner_path):
            try:
                img = Image.open(banner_path).convert("RGBA")
                return ctk.CTkImage(light_image=img, dark_image=img, size=(width, height))
            except Exception:
                pass
        return None

    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # 1. Left Sidebar (220px fixed matching Figma)
        self.sidebar = ctk.CTkFrame(
            self,
            width=220,
            corner_radius=0,
            fg_color=PALETTE["bg_sidebar"]
        )
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        # Brand Lockup at Top
        self.brand_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        self.brand_frame.pack(fill="x", padx=16, pady=(20, 18))

        banner_img = self._load_brand_banner(184, 48)
        if banner_img:
            ctk.CTkLabel(self.brand_frame, text="", image=banner_img).pack(anchor="w")
        else:
            ctk.CTkLabel(
                self.brand_frame,
                text="Media Fetch",
                font=ctk.CTkFont(size=18, weight="bold"),
                text_color=PALETTE["text_primary"]
            ).pack(anchor="w")

        # Top Nav Group
        self.nav_btns = {}
        top_nav = [
            ("downloader", "📥  Downloader"),
            ("playlist_batch", "🎵  Playlist & Batch"),
            ("queue", "📋  Queue (0)"),
            ("library", "📁  Library"),
        ]

        for key, label in top_nav:
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                anchor="w",
                height=40,
                corner_radius=8,
                font=ctk.CTkFont(size=13, weight="bold"),
                fg_color="transparent",
                text_color=PALETTE["text_secondary"],
                hover_color=PALETTE["bg_hover"],
                command=lambda k=key: self._show_tab(k)
            )
            btn.pack(fill="x", padx=12, pady=2)
            self.nav_btns[key] = btn

        # Bottom Group: Theme Dock + Settings + About
        self.theme_dock = ctk.CTkFrame(
            self.sidebar,
            fg_color=PALETTE["bg_sidebar_footer"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=10,
            height=38
        )
        self.theme_dock.pack(side="bottom", fill="x", padx=14, pady=(8, 16))
        self.theme_dock.grid_columnconfigure((0, 1, 2), weight=1)

        self.theme_btns = {}
        cur_theme = self.config_data.get("theme", "System").capitalize()
        for mode, col in [("System", 0), ("Dark", 1), ("Light", 2)]:
            is_active = (mode == cur_theme)
            btn = ctk.CTkButton(
                self.theme_dock,
                text="",
                image=self._create_theme_icon(mode, is_active),
                width=36,
                height=30,
                corner_radius=7,
                fg_color="#2563eb" if is_active else "transparent",
                hover_color="#1d4ed8" if is_active else PALETTE["bg_hover"],
                command=lambda m=mode: self._set_theme(m)
            )
            btn.grid(row=0, column=col, padx=3, pady=3, sticky="nsew")
            self.theme_btns[mode] = btn

        bottom_nav = [
            ("about", "ℹ  About"),
            ("settings", "⚙  Settings"),
        ]
        for key, label in bottom_nav:
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                anchor="w",
                height=40,
                corner_radius=8,
                font=ctk.CTkFont(size=13, weight="bold"),
                fg_color="transparent",
                text_color=PALETTE["text_secondary"],
                hover_color=PALETTE["bg_hover"],
                command=lambda k=key: self._show_tab(k)
            )
            btn.pack(side="bottom", fill="x", padx=12, pady=2)
            self.nav_btns[key] = btn

        # 2. Main Workspace
        self.main_container = ctk.CTkFrame(self, fg_color=PALETTE["bg_main"], corner_radius=0)
        self.main_container.grid(row=0, column=1, sticky="nsew")
        self.main_container.grid_rowconfigure(3, weight=1)
        self.main_container.grid_columnconfigure(0, weight=1)

        # Top Header Bar
        self.header_frame = ctk.CTkFrame(
            self.main_container,
            height=58,
            fg_color=PALETTE["bg_header"],
            corner_radius=0
        )
        self.header_frame.grid(row=0, column=0, sticky="ew")

        self.header_title = ctk.CTkLabel(
            self.header_frame,
            text="Media Downloader",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=PALETTE["text_primary"]
        )
        self.header_title.pack(side="left", padx=24, pady=14)

        # Context Switcher Container on Header Right
        self.header_right = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        self.header_right.pack(side="right", padx=24, pady=10)

        self.header_telemetry = ctk.CTkLabel(
            self.header_right,
            text="",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#38bdf8"
        )
        self.header_telemetry.pack(side="left", padx=(0, 14))

        # Mode switcher pills for views
        self.mode_switcher = ctk.CTkSegmentedButton(
            self.header_right,
            values=["Video Download", "Audio Extraction"],
            height=34,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_downloader_mode_changed
        )
        self.mode_switcher.set("Video Download")

        self.pb_switcher = ctk.CTkSegmentedButton(
            self.header_right,
            values=["Playlist Inspector", "Batch URLs"],
            height=34,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_pb_subview_changed
        )
        self.pb_switcher.set("Playlist Inspector")

        self.queue_filter_seg = ctk.CTkSegmentedButton(
            self.header_right,
            values=["All", "Active", "Completed", "Failed"],
            height=34,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_queue_filter_changed
        )
        self.queue_filter_seg.set("All")

        # FFmpeg Alert Banner
        self.ffmpeg_banner = ctk.CTkFrame(self.main_container, fg_color="#7c2d12", corner_radius=8)
        ctk.CTkLabel(
            self.ffmpeg_banner,
            text="Notice: FFmpeg not detected. Required for 1080p+ merging and audio conversion.",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#fdba74"
        ).pack(side="left", padx=14, pady=6)
        ctk.CTkButton(
            self.ffmpeg_banner,
            text="Install Portable FFmpeg",
            width=150,
            height=26,
            corner_radius=6,
            fg_color="#ea580c",
            hover_color="#c2410c",
            command=self._start_ffmpeg_install
        ).pack(side="right", padx=10, pady=6)

        if not self.engine.is_ffmpeg_available():
            self.ffmpeg_banner.grid(row=1, column=0, sticky="ew", padx=20, pady=(6, 0))

        # In-App Update Alert Banner
        self.update_banner = ctk.CTkFrame(self.main_container, fg_color="#14532d", corner_radius=8)
        self.update_banner_lbl = ctk.CTkLabel(
            self.update_banner,
            text="Update Available: MediaFetch update is ready",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#86efac"
        )
        self.update_banner_lbl.pack(side="left", padx=14, pady=6)
        ctk.CTkButton(
            self.update_banner,
            text="Update Now",
            width=110,
            height=26,
            corner_radius=6,
            fg_color="#16a34a",
            hover_color="#15803d",
            command=self._start_inapp_update
        ).pack(side="right", padx=10, pady=6)

        # View Panels
        self.view_downloader = ctk.CTkScrollableFrame(self.main_container, fg_color="transparent")
        self.view_playlist_batch = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self.view_queue = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self.view_library = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self.view_settings = ctk.CTkScrollableFrame(self.main_container, fg_color="transparent")
        self.view_about = ctk.CTkScrollableFrame(self.main_container, fg_color="transparent")

        self._build_downloader_view()
        self._build_playlist_batch_view()
        self._build_queue_view()
        self._build_library_view()
        self._build_settings_view()
        self._build_about_view()

    def _show_tab(self, tab_key: str):
        self.current_tab = tab_key
        for v in (self.view_downloader, self.view_playlist_batch, self.view_queue,
                  self.view_library, self.view_settings, self.view_about):
            v.grid_forget()

        self.mode_switcher.pack_forget()
        self.pb_switcher.pack_forget()
        self.queue_filter_seg.pack_forget()

        for k, btn in self.nav_btns.items():
            if k == tab_key:
                btn.configure(
                    fg_color=PALETTE["btn_primary"],
                    text_color="#ffffff",
                    hover_color=PALETTE["btn_primary_hover"]
                )
            else:
                btn.configure(
                    fg_color="transparent",
                    text_color=PALETTE["text_secondary"],
                    hover_color=PALETTE["bg_hover"]
                )

        if tab_key == "downloader":
            self.header_title.configure(text="Media Downloader")
            self.mode_switcher.pack(side="right")
            self.view_downloader.grid(row=3, column=0, sticky="nsew", padx=20, pady=12)
        elif tab_key == "playlist_batch":
            self.header_title.configure(text="Playlist & Batch")
            self.pb_switcher.pack(side="right")
            self.view_playlist_batch.grid(row=3, column=0, sticky="nsew", padx=20, pady=12)
        elif tab_key == "queue":
            self.header_title.configure(text="Download Queue")
            self.queue_filter_seg.pack(side="right")
            self.view_queue.grid(row=3, column=0, sticky="nsew", padx=20, pady=12)
            self._render_queue_list()
        elif tab_key == "library":
            self.header_title.configure(text="Media Library")
            self.view_library.grid(row=3, column=0, sticky="nsew", padx=20, pady=12)
            self._refresh_library_ui()
        elif tab_key == "settings":
            self.header_title.configure(text="Settings")
            self.view_settings.grid(row=3, column=0, sticky="nsew", padx=20, pady=12)
            self._refresh_ffmpeg_status_ui()
        elif tab_key == "about":
            self.header_title.configure(text="About & Diagnostics")
            self.view_about.grid(row=3, column=0, sticky="nsew", padx=20, pady=12)
            self._refresh_about_diagnostics()

        self._update_live_telemetry()

    def _create_theme_icon(self, icon_type: str, is_active: bool) -> ctk.CTkImage:
        img = Image.new("RGBA", (36, 36), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        color = (255, 255, 255, 255) if is_active else (148, 163, 184, 255)

        if icon_type == "System":
            d.rounded_rectangle([4, 6, 31, 23], radius=3, outline=color, width=2)
            d.line([18, 23, 18, 29], fill=color, width=2)
            d.line([11, 29, 25, 29], fill=color, width=2)
        elif icon_type == "Dark":
            d.ellipse([7, 5, 29, 29], fill=color)
            d.ellipse([14, 2, 33, 25], fill=(0, 0, 0, 0))
        elif icon_type == "Light":
            d.ellipse([11, 11, 25, 25], outline=color, width=2)
            for pts in ([18, 4, 18, 8], [18, 28, 18, 32], [4, 18, 8, 18], [28, 18, 32, 18],
                        [8, 8, 11, 11], [25, 25, 28, 28], [28, 8, 25, 11], [11, 25, 8, 28]):
                d.line(pts, fill=color, width=2)

        return ctk.CTkImage(light_image=img, dark_image=img, size=(18, 18))

    def _set_theme(self, mode: str):
        mode_cap = mode.capitalize()
        ctk.set_appearance_mode(mode_cap)
        self.config_data["theme"] = mode_cap
        save_config(self.config_data)
        if hasattr(self, "theme_btns"):
            for m, btn in self.theme_btns.items():
                is_active = (m == mode_cap)
                btn.configure(
                    fg_color="#2563eb" if is_active else "transparent",
                    hover_color="#1d4ed8" if is_active else PALETTE["bg_hover"],
                    image=self._create_theme_icon(m, is_active)
                )

    # ================= 1. DOWNLOADER VIEW (VIDEO + AUDIO-FIRST) ================= #

    def _build_downloader_view(self):
        # A. URL Input Card
        url_card = ctk.CTkFrame(
            self.view_downloader,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        url_card.pack(fill="x", pady=(0, 12))

        url_head = ctk.CTkFrame(url_card, fg_color="transparent")
        url_head.pack(fill="x", padx=18, pady=(14, 4))

        ctk.CTkLabel(
            url_head,
            text="Media URL",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=PALETTE["text_primary"]
        ).pack(side="left")

        self.platform_badge = ctk.CTkLabel(
            url_head,
            text="Ready",
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=PALETTE["pill_inactive"],
            text_color=PALETTE["text_secondary"],
            corner_radius=6,
            padx=8,
            pady=2
        )
        self.platform_badge.pack(side="right")

        url_row = ctk.CTkFrame(url_card, fg_color="transparent")
        url_row.pack(fill="x", padx=18, pady=(4, 16))

        self.url_entry = ctk.CTkEntry(
            url_row,
            placeholder_text="Paste YouTube, Dailymotion, Vimeo, SoundCloud, or media link...",
            height=42,
            corner_radius=8,
            font=ctk.CTkFont(size=13),
            fg_color=PALETTE["entry_bg"],
            border_color=PALETTE["entry_border"],
            text_color=PALETTE["entry_text"]
        )
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.url_entry.bind("<KeyRelease>", lambda e: self._detect_platform_badge())

        ctk.CTkButton(
            url_row,
            text="Paste",
            width=68,
            height=42,
            corner_radius=8,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color=PALETTE["btn_secondary"],
            hover_color=PALETTE["btn_secondary_hover"],
            text_color=PALETTE["btn_secondary_text"],
            command=self._paste_url
        ).pack(side="left", padx=(0, 8))

        self.fetch_btn = ctk.CTkButton(
            url_row,
            text="Inspect",
            width=105,
            height=42,
            corner_radius=8,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=PALETTE["btn_primary"],
            hover_color=PALETTE["btn_primary_hover"],
            command=self._start_fetch_metadata
        )
        self.fetch_btn.pack(side="right")

        # B. Media Preview Card
        self.preview_card = ctk.CTkFrame(
            self.view_downloader,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        self.preview_card.pack(fill="x", pady=(0, 12))

        p_grid = ctk.CTkFrame(self.preview_card, fg_color="transparent")
        p_grid.pack(fill="x", padx=18, pady=14)
        p_grid.grid_columnconfigure(1, weight=1)

        self.thumb_container = ctk.CTkFrame(
            p_grid,
            width=192,
            height=108,
            fg_color=PALETTE["bg_card_subtle"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=8
        )
        self.thumb_container.grid(row=0, column=0, rowspan=3, padx=(0, 16), sticky="nw")
        self.thumb_container.pack_propagate(False)

        self.thumb_label = ctk.CTkLabel(
            self.thumb_container,
            text="Media Preview",
            font=ctk.CTkFont(size=11),
            text_color=PALETTE["text_muted"]
        )
        self.thumb_label.pack(expand=True)

        self.meta_title = ctk.CTkLabel(
            p_grid,
            text="Paste a media URL above to fetch details or download directly",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=PALETTE["text_primary"],
            wraplength=560,
            justify="left",
            anchor="w"
        )
        self.meta_title.grid(row=0, column=1, sticky="w", pady=(2, 4))

        self.meta_channel = ctk.CTkLabel(
            p_grid,
            text="Author / Channel: -",
            font=ctk.CTkFont(size=12),
            text_color=PALETTE["text_secondary"],
            anchor="w"
        )
        self.meta_channel.grid(row=1, column=1, sticky="w", pady=2)

        self.meta_stats = ctk.CTkLabel(
            p_grid,
            text="Duration: -  •  Views: -",
            font=ctk.CTkFont(size=12),
            text_color=PALETTE["text_muted"],
            anchor="w"
        )
        self.meta_stats.grid(row=2, column=1, sticky="w", pady=2)

        # C. Dynamic Mode Panels (Video vs Audio Extraction)
        # C1. Video Panel
        self.video_mode_panel = ctk.CTkFrame(
            self.view_downloader,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )

        ctk.CTkLabel(
            self.video_mode_panel,
            text="Video Resolution & Container",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=PALETTE["text_primary"]
        ).pack(anchor="w", padx=18, pady=(14, 8))

        res_row = ctk.CTkFrame(self.video_mode_panel, fg_color="transparent")
        res_row.pack(fill="x", padx=18, pady=(0, 10))

        self.res_chips: Dict[str, ctk.CTkButton] = {}
        for label, val in [("Best (4K)", "best"), ("1440p", "1440"), ("1080p", "1080"), ("720p", "720"), ("480p", "480")]:
            is_act = (val == self.selected_video_res)
            b = ctk.CTkButton(
                res_row,
                text=label,
                height=34,
                width=92,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=PALETTE["pill_active"] if is_act else PALETTE["pill_inactive"],
                hover_color=PALETTE["btn_primary_hover"] if is_act else PALETTE["pill_inactive_hover"],
                text_color=PALETTE["pill_text_active"] if is_act else PALETTE["pill_text_inactive"],
                command=lambda v=val: self._select_video_res(v)
            )
            b.pack(side="left", padx=(0, 8))
            self.res_chips[val] = b

        sub_row = ctk.CTkFrame(self.video_mode_panel, fg_color="transparent")
        sub_row.pack(fill="x", padx=18, pady=(4, 16))

        self.sub_switch = ctk.CTkCheckBox(
            sub_row,
            text="Download Subtitles",
            font=ctk.CTkFont(size=12),
            text_color=PALETTE["text_primary"]
        )
        self.sub_switch.pack(side="left", padx=(0, 10))

        self.sub_lang_combo = ctk.CTkComboBox(
            sub_row,
            values=["en (English)", "es (Spanish)", "fr (French)", "de (German)", "all (All Available)"],
            width=140,
            height=28
        )
        self.sub_lang_combo.set("en (English)")
        self.sub_lang_combo.pack(side="left", padx=(0, 14))

        self.sub_embed_switch = ctk.CTkCheckBox(
            sub_row,
            text="Embed into MP4",
            font=ctk.CTkFont(size=12),
            text_color=PALETTE["text_primary"]
        )
        self.sub_embed_switch.select()
        self.sub_embed_switch.pack(side="left")

        # C2. Audio Extraction Panel (Consolidated & Elevated per Figma)
        self.audio_mode_panel = ctk.CTkFrame(self.view_downloader, fg_color="transparent")

        # Audio Format Card
        a_fmt_card = ctk.CTkFrame(
            self.audio_mode_panel,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        a_fmt_card.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(
            a_fmt_card,
            text="Audio Format & Bitrate",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=PALETTE["text_primary"]
        ).pack(anchor="w", padx=18, pady=(14, 10))

        a_chips_row = ctk.CTkFrame(a_fmt_card, fg_color="transparent")
        a_chips_row.pack(fill="x", padx=18, pady=(0, 16))

        self.audio_chips: Dict[str, ctk.CTkButton] = {}
        audio_presets = [
            "MP3 320 kbps",
            "MP3 256 kbps",
            "FLAC (Lossless)",
            "M4A (AAC)",
            "WAV",
        ]
        for preset in audio_presets:
            is_act = (preset == self.selected_audio_preset)
            b = ctk.CTkButton(
                a_chips_row,
                text=preset,
                height=34,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=PALETTE["pill_active"] if is_act else PALETTE["pill_inactive"],
                hover_color=PALETTE["btn_primary_hover"] if is_act else PALETTE["pill_inactive_hover"],
                text_color=PALETTE["pill_text_active"] if is_act else PALETTE["pill_text_inactive"],
                command=lambda p=preset: self._select_audio_preset(p)
            )
            b.pack(side="left", padx=(0, 8))
            self.audio_chips[preset] = b

        # Metadata & Album Art Card
        meta_card = ctk.CTkFrame(
            self.audio_mode_panel,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        meta_card.pack(fill="x")

        meta_hdr = ctk.CTkFrame(meta_card, fg_color="transparent")
        meta_hdr.pack(fill="x", padx=18, pady=(14, 8))

        ctk.CTkLabel(
            meta_hdr,
            text="Metadata & Album Art",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=PALETTE["text_primary"]
        ).pack(side="left")

        self.tag_id3_switch = ctk.CTkCheckBox(
            meta_hdr,
            text="Auto-Embed Album Art & ID3 Tags",
            font=ctk.CTkFont(size=12),
            text_color=PALETTE["text_primary"]
        )
        self.tag_id3_switch.select()
        self.tag_id3_switch.pack(side="right")

        meta_inputs = ctk.CTkFrame(meta_card, fg_color="transparent")
        meta_inputs.pack(fill="x", padx=18, pady=(0, 16))
        meta_inputs.grid_columnconfigure((0, 1), weight=1)

        self.artist_override = ctk.CTkEntry(
            meta_inputs,
            placeholder_text="Artist override (optional — auto-detected by default)",
            height=34,
            fg_color=PALETTE["entry_bg"],
            border_color=PALETTE["entry_border"],
            text_color=PALETTE["entry_text"]
        )
        self.artist_override.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.album_override = ctk.CTkEntry(
            meta_inputs,
            placeholder_text="Album override (optional)",
            height=34,
            fg_color=PALETTE["entry_bg"],
            border_color=PALETTE["entry_border"],
            text_color=PALETTE["entry_text"]
        )
        self.album_override.grid(row=0, column=1, sticky="ew", padx=(8, 0))

        # Show initial mode panel
        self.video_mode_panel.pack(fill="x", pady=(0, 12))

        # D. Precision Trim Card
        trim_card = ctk.CTkFrame(
            self.view_downloader,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        trim_card.pack(fill="x", pady=(0, 12))

        trim_row = ctk.CTkFrame(trim_card, fg_color="transparent")
        trim_row.pack(fill="x", padx=18, pady=14)

        self.clip_switch = ctk.CTkCheckBox(
            trim_row,
            text="Precision Trim (Timestamps)",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=PALETTE["text_primary"]
        )
        self.clip_switch.pack(side="left", padx=(0, 16))

        ctk.CTkLabel(trim_row, text="Start:", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 6))
        self.clip_start_entry = ctk.CTkEntry(trim_row, width=85, height=32, placeholder_text="00:00:00", fg_color=PALETTE["entry_bg"], border_color=PALETTE["entry_border"])
        self.clip_start_entry.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(trim_row, text="End:", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 6))
        self.clip_end_entry = ctk.CTkEntry(trim_row, width=85, height=32, placeholder_text="00:05:00", fg_color=PALETTE["entry_bg"], border_color=PALETTE["entry_border"])
        self.clip_end_entry.pack(side="left")

        # E. Primary Action Footer
        footer = ctk.CTkFrame(self.view_downloader, fg_color="transparent")
        footer.pack(fill="x", pady=(4, 16))

        dl_dir = self.config_data.get("download_dir", os.path.join(os.path.expanduser("~"), "Downloads"))
        self.output_dir_lbl = ctk.CTkLabel(
            footer,
            text=f"Output: {dl_dir}",
            font=ctk.CTkFont(size=12),
            text_color=PALETTE["text_muted"]
        )
        self.output_dir_lbl.pack(side="left")

        self.primary_cta_btn = ctk.CTkButton(
            footer,
            text="Download Video",
            height=44,
            width=165,
            corner_radius=10,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=PALETTE["btn_primary"],
            hover_color=PALETTE["btn_primary_hover"],
            command=lambda: self._queue_current_media(jump_to_queue=True)
        )
        self.primary_cta_btn.pack(side="right")

        self.queue_stay_btn = ctk.CTkButton(
            footer,
            text="Add to Queue",
            height=44,
            width=125,
            corner_radius=10,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=PALETTE["btn_secondary"],
            hover_color=PALETTE["btn_secondary_hover"],
            text_color=PALETTE["btn_secondary_text"],
            command=lambda: self._queue_current_media(jump_to_queue=False)
        )
        self.queue_stay_btn.pack(side="right", padx=(0, 10))

        self.status_line = ctk.CTkLabel(
            self.view_downloader,
            text="",
            font=ctk.CTkFont(size=12),
            text_color="#10b981"
        )
        self.status_line.pack(anchor="w", pady=(0, 10))

    def _on_downloader_mode_changed(self, value: str):
        self.video_mode_panel.pack_forget()
        self.audio_mode_panel.pack_forget()

        children = self.view_downloader.winfo_children()
        # Repack in order before trim card
        if "Audio" in value:
            self.downloader_mode = "audio"
            self.audio_mode_panel.pack(fill="x", pady=(0, 12), after=self.preview_card)
            self.primary_cta_btn.configure(text="Extract Audio")
        else:
            self.downloader_mode = "video"
            self.video_mode_panel.pack(fill="x", pady=(0, 12), after=self.preview_card)
            self.primary_cta_btn.configure(text="Download Video")

    def _select_video_res(self, res: str):
        self.selected_video_res = res
        for val, btn in self.res_chips.items():
            is_act = (val == res)
            btn.configure(
                fg_color=PALETTE["pill_active"] if is_act else PALETTE["pill_inactive"],
                hover_color=PALETTE["btn_primary_hover"] if is_act else PALETTE["pill_inactive_hover"],
                text_color=PALETTE["pill_text_active"] if is_act else PALETTE["pill_text_inactive"]
            )

    def _select_audio_preset(self, preset: str):
        self.selected_audio_preset = preset
        for p, btn in self.audio_chips.items():
            is_act = (p == preset)
            btn.configure(
                fg_color=PALETTE["pill_active"] if is_act else PALETTE["pill_inactive"],
                hover_color=PALETTE["btn_primary_hover"] if is_act else PALETTE["pill_inactive_hover"],
                text_color=PALETTE["pill_text_active"] if is_act else PALETTE["pill_text_inactive"]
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
        except Exception:
            pass

    def _start_fetch_metadata(self):
        url = self.url_entry.get().strip()
        if not is_valid_media_url(url):
            messagebox.showwarning("Invalid URL", "Please enter a valid http:// or https:// media link.")
            return
        self.fetch_btn.configure(state="disabled", text="Inspecting...")
        self.meta_title.configure(text="Inspecting media stream...")

        def _worker():
            b_val, c_file = self._get_auth_params()
            try:
                meta = self.engine.extract_metadata(url, browser_cookies=b_val, cookie_file=c_file)
                self.after(0, self._on_metadata_fetched, meta, None)
            except Exception as e:
                self.after(0, self._on_metadata_fetched, None, str(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_metadata_fetched(self, meta: Optional[Dict[str, Any]], err: Optional[str]):
        self.fetch_btn.configure(state="normal", text="Inspect")
        if err or not meta:
            self.meta_title.configure(text="Could not inspect link (you can still try queueing directly)")
            if err:
                messagebox.showerror("Inspection Error", err)
            return

        self.current_metadata = meta
        self.meta_title.configure(text=meta.get("title", "Media"))
        self.meta_channel.configure(text=f"Author / Channel: {meta.get('uploader', 'Unknown')}")
        dur = meta.get("duration_string", "-")
        views = meta.get("view_count_string", "-")
        self.meta_stats.configure(text=f"Duration: {dur}  •  Views: {views}")

        thumb_url = meta.get("thumbnail")
        if thumb_url:
            threading.Thread(target=self._load_thumbnail, args=(thumb_url,), daemon=True).start()

    def _load_thumbnail(self, thumb_url: str):
        try:
            r = requests.get(thumb_url, timeout=6)
            if r.status_code == 200:
                img = Image.open(io.BytesIO(r.content)).resize((192, 108), Image.Resampling.LANCZOS)
                ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=(192, 108))
                self.after(0, lambda: self.thumb_label.configure(text="", image=ctk_img))
        except Exception:
            pass

    def _get_audio_settings(self):
        p = self.selected_audio_preset
        if "320" in p:
            return "mp3", "320"
        elif "256" in p:
            return "mp3", "256"
        elif "FLAC" in p:
            return "flac", "0"
        elif "M4A" in p:
            return "m4a", "256"
        elif "WAV" in p:
            return "wav", "0"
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
            mb = int(val.split()[0])
            return mb * 1024 * 1024
        return None

    def _queue_current_media(self, jump_to_queue: bool = False):
        url = self.url_entry.get().strip()
        if not is_valid_media_url(url):
            messagebox.showwarning("Invalid URL", "Please enter a valid http:// or https:// media URL.")
            return

        title = self.current_metadata.get("title", "Media Download") if self.current_metadata else "Media Download"
        thumb = self.current_metadata.get("thumbnail") if self.current_metadata else None
        output_dir = self.config_data.get("download_dir", os.path.join(os.path.expanduser("~"), "Downloads"))
        browser_val, cookie_file = self._get_auth_params()

        codec, a_qual = self._get_audio_settings()
        tag_meta = bool(self.tag_id3_switch.get())
        sub_enabled = bool(self.sub_switch.get()) and (self.downloader_mode == "video")
        sub_lang = self.sub_lang_combo.get().split()[0]
        sub_embed = bool(self.sub_embed_switch.get())
        rate_lim = self._get_rate_limit()

        clip_start = self.clip_start_entry.get().strip() if self.clip_switch.get() else None
        clip_end = self.clip_end_entry.get().strip() if self.clip_switch.get() else None

        task = DownloadTask(
            url=url,
            title=title,
            format_type=self.downloader_mode,
            quality=self.selected_video_res if self.downloader_mode == "video" else "best",
            audio_codec=codec,
            audio_quality=a_qual,
            embed_thumbnail=tag_meta,
            add_metadata=tag_meta,
            download_subtitles=sub_enabled,
            subtitles_lang=sub_lang,
            embed_subtitles=sub_embed,
            start_time=clip_start,
            end_time=clip_end,
            rate_limit_bytes=rate_lim,
            output_dir=output_dir,
            browser_cookies=browser_val,
            cookie_file=cookie_file,
            thumbnail=thumb
        )
        self.queue_mgr.add_task(task)
        self.status_line.configure(text=f"Queued: {title}")
        self._update_live_telemetry()

        if jump_to_queue:
            self._show_tab("queue")

    # ================= 2. INTEGRATED PLAYLIST & BATCH VIEW ================= #

    def _build_playlist_batch_view(self):
        self.view_playlist_batch.grid_columnconfigure(0, weight=1)
        self.view_playlist_batch.grid_rowconfigure(1, weight=1)

        # Sub-View A: Playlist Inspector
        self.subview_playlist = ctk.CTkFrame(self.view_playlist_batch, fg_color="transparent")
        self.subview_playlist.grid_columnconfigure(0, weight=1)
        self.subview_playlist.grid_rowconfigure(2, weight=1)

        pl_input_card = ctk.CTkFrame(
            self.subview_playlist,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        pl_input_card.grid(row=0, column=0, sticky="ew", pady=(0, 10))

        pl_row = ctk.CTkFrame(pl_input_card, fg_color="transparent")
        pl_row.pack(fill="x", padx=16, pady=12)

        self.pl_url_entry = ctk.CTkEntry(
            pl_row,
            placeholder_text="Paste YouTube Playlist or Channel URL...",
            height=40,
            fg_color=PALETTE["entry_bg"],
            border_color=PALETTE["entry_border"]
        )
        self.pl_url_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.pl_fetch_btn = ctk.CTkButton(
            pl_row,
            text="Inspect Playlist",
            width=130,
            height=40,
            font=ctk.CTkFont(weight="bold"),
            fg_color=PALETTE["btn_primary"],
            hover_color=PALETTE["btn_primary_hover"],
            command=self._fetch_playlist_inline
        )
        self.pl_fetch_btn.pack(side="right")

        # Options Bar
        pl_opts = ctk.CTkFrame(
            self.subview_playlist,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=10
        )
        pl_opts.grid(row=1, column=0, sticky="ew", pady=(0, 10))

        pl_opts_inner = ctk.CTkFrame(pl_opts, fg_color="transparent")
        pl_opts_inner.pack(fill="x", padx=14, pady=10)

        ctk.CTkButton(pl_opts_inner, text="Select All", width=85, height=28, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=lambda: self._toggle_all_playlist(True)).pack(side="left", padx=(0, 6))
        ctk.CTkButton(pl_opts_inner, text="Deselect All", width=90, height=28, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=lambda: self._toggle_all_playlist(False)).pack(side="left", padx=(0, 14))

        self.pl_format_combo = ctk.CTkComboBox(
            pl_opts_inner,
            values=["Video (MP4)", "Audio (MP3 320k)", "Audio (FLAC)"],
            width=155,
            height=28
        )
        self.pl_format_combo.set("Audio (MP3 320k)")
        self.pl_format_combo.pack(side="left", padx=(0, 14))

        self.pl_prefix_chk = ctk.CTkCheckBox(pl_opts_inner, text="Prefix Track #", font=ctk.CTkFont(size=12))
        self.pl_prefix_chk.select()
        self.pl_prefix_chk.pack(side="left", padx=(0, 12))

        self.pl_subfolder_chk = ctk.CTkCheckBox(pl_opts_inner, text="Save to Subfolder", font=ctk.CTkFont(size=12))
        self.pl_subfolder_chk.select()
        self.pl_subfolder_chk.pack(side="left")

        # Scrollable Track List
        self.pl_scroll = ctk.CTkScrollableFrame(
            self.subview_playlist,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        self.pl_scroll.grid(row=2, column=0, sticky="nsew", pady=(0, 10))

        self.pl_empty_lbl = ctk.CTkLabel(
            self.pl_scroll,
            text="Enter a playlist link above and click 'Inspect Playlist' to list tracks.",
            font=ctk.CTkFont(size=13),
            text_color=PALETTE["text_muted"]
        )
        self.pl_empty_lbl.pack(pady=40)

        # Playlist Footer
        pl_footer = ctk.CTkFrame(self.subview_playlist, fg_color="transparent")
        pl_footer.grid(row=3, column=0, sticky="ew")

        self.pl_count_lbl = ctk.CTkLabel(pl_footer, text="0 tracks selected", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.pl_count_lbl.pack(side="left")

        self.pl_queue_btn = ctk.CTkButton(
            pl_footer,
            text="Queue Selected Tracks",
            height=40,
            width=180,
            font=ctk.CTkFont(weight="bold"),
            fg_color=PALETTE["btn_success"],
            hover_color=PALETTE["btn_success_hover"],
            command=self._queue_selected_playlist
        )
        self.pl_queue_btn.pack(side="right")

        # Sub-View B: Batch URL Importer
        self.subview_batch = ctk.CTkFrame(self.view_playlist_batch, fg_color="transparent")
        self.subview_batch.grid_columnconfigure(0, weight=1)
        self.subview_batch.grid_rowconfigure(1, weight=1)

        batch_hdr = ctk.CTkFrame(self.subview_batch, fg_color="transparent")
        batch_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        ctk.CTkLabel(
            batch_hdr,
            text="Paste Multiple URLs (One link per line)",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=PALETTE["text_primary"]
        ).pack(side="left")

        self.batch_parser_lbl = ctk.CTkLabel(
            batch_hdr,
            text="0 valid URLs detected",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#38bdf8"
        )
        self.batch_parser_lbl.pack(side="right")

        self.batch_textbox = ctk.CTkTextbox(
            self.subview_batch,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12,
            font=ctk.CTkFont(size=13)
        )
        self.batch_textbox.grid(row=1, column=0, sticky="nsew", pady=(0, 12))
        self.batch_textbox.bind("<KeyRelease>", lambda e: self._update_batch_parser_count())

        batch_footer = ctk.CTkFrame(self.subview_batch, fg_color="transparent")
        batch_footer.grid(row=2, column=0, sticky="ew")

        ctk.CTkLabel(batch_footer, text="Preset:", font=ctk.CTkFont(size=12, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left", padx=(0, 8))
        self.batch_format_combo = ctk.CTkComboBox(
            batch_footer,
            values=["Video (MP4)", "Audio (MP3 320k)", "Audio (FLAC)"],
            width=165,
            height=36
        )
        self.batch_format_combo.set("Video (MP4)")
        self.batch_format_combo.pack(side="left")

        ctk.CTkButton(
            batch_footer,
            text="Queue All Valid URLs",
            height=40,
            width=180,
            font=ctk.CTkFont(weight="bold"),
            fg_color=PALETTE["btn_success"],
            hover_color=PALETTE["btn_success_hover"],
            command=self._queue_batch_inline
        ).pack(side="right")

        self.subview_playlist.grid(row=1, column=0, sticky="nsew")

    def _on_pb_subview_changed(self, value: str):
        self.subview_playlist.grid_forget()
        self.subview_batch.grid_forget()
        if "Batch" in value:
            self.playlist_batch_subview = "batch"
            self.subview_batch.grid(row=1, column=0, sticky="nsew")
        else:
            self.playlist_batch_subview = "playlist"
            self.subview_playlist.grid(row=1, column=0, sticky="nsew")

    def _fetch_playlist_inline(self):
        url = self.pl_url_entry.get().strip()
        if not is_valid_media_url(url):
            messagebox.showwarning("Invalid URL", "Please enter a valid playlist URL.")
            return
        self.pl_fetch_btn.configure(state="disabled", text="Fetching...")
        for w in self.pl_scroll.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.pl_scroll, text="Inspecting playlist entries...", text_color=PALETTE["text_muted"]).pack(pady=30)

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
        for w in self.pl_scroll.winfo_children():
            w.destroy()
        self.playlist_entries = entries
        self.playlist_checkboxes = {}

        if err or not entries:
            msg = err if err else "No playable tracks found in playlist."
            ctk.CTkLabel(self.pl_scroll, text=msg, text_color="#ef4444").pack(pady=30)
            self._update_playlist_selected_count()
            return

        for e in entries:
            var = ctk.BooleanVar(value=True)
            idx = e.get("index", 1)
            t_str = e.get("title", "Track")
            dur = e.get("duration")
            d_str = f" ({dur // 60}:{dur % 60:02d})" if dur else ""

            row = ctk.CTkFrame(self.pl_scroll, fg_color=PALETTE["bg_card_subtle"], corner_radius=6)
            row.pack(fill="x", padx=8, pady=3)
            cb = ctk.CTkCheckBox(
                row,
                text=f"#{idx:02d}  {t_str}{d_str}",
                variable=var,
                font=ctk.CTkFont(size=12),
                command=self._update_playlist_selected_count
            )
            cb.pack(anchor="w", padx=10, pady=6)
            self.playlist_checkboxes[e["url"]] = (var, f"{idx:02d} - {t_str}", e.get("playlist_title", "Playlist"))

        self._update_playlist_selected_count()

    def _toggle_all_playlist(self, state: bool):
        for var, _, _ in self.playlist_checkboxes.values():
            var.set(state)
        self._update_playlist_selected_count()

    def _update_playlist_selected_count(self):
        sel = sum(1 for var, _, _ in self.playlist_checkboxes.values() if var.get())
        tot = len(self.playlist_checkboxes)
        self.pl_count_lbl.configure(text=f"{sel} of {tot} tracks selected")

    def _queue_selected_playlist(self):
        if not self.playlist_entries:
            return
        fmt_choice = self.pl_format_combo.get()
        f_type = "audio" if "Audio" in fmt_choice else "video"
        codec = "flac" if "FLAC" in fmt_choice else "mp3"
        a_qual = "0" if codec == "flac" else "320"

        base_dir = self.config_data.get("download_dir", os.path.join(os.path.expanduser("~"), "Downloads"))
        use_prefix = bool(self.pl_prefix_chk.get())
        use_sub = bool(self.pl_subfolder_chk.get())
        b_val, c_file = self._get_auth_params()

        queued_cnt = 0
        for e in self.playlist_entries:
            var, prefixed_title, pl_name = self.playlist_checkboxes.get(e["url"], (None, None, "Playlist"))
            if var and var.get():
                out_dir = os.path.join(base_dir, "".join(c for c in pl_name if c.isalnum() or c in " _-").strip() or "Playlist") if use_sub else base_dir
                os.makedirs(out_dir, exist_ok=True)
                final_title = prefixed_title if use_prefix else e.get("title", "Track")
                t = DownloadTask(
                    url=e["url"],
                    title=final_title,
                    format_type=f_type,
                    quality="best",
                    audio_codec=codec,
                    audio_quality=a_qual,
                    embed_thumbnail=True,
                    add_metadata=True,
                    output_dir=out_dir,
                    browser_cookies=b_val,
                    cookie_file=c_file
                )
                self.queue_mgr.add_task(t)
                queued_cnt += 1

        if queued_cnt > 0:
            self._update_live_telemetry()
            self._show_tab("queue")

    def _update_batch_parser_count(self):
        raw = self.batch_textbox.get("0.0", "end")
        lines = [l.strip() for l in raw.splitlines() if l.strip()]
        valid = []
        seen = set()
        for l in lines:
            if is_valid_media_url(l) and l not in seen:
                valid.append(l)
                seen.add(l)
        ignored = len(lines) - len(valid)
        self.batch_parser_lbl.configure(text=f"{len(valid)} valid URLs detected • {ignored} invalid/duplicate")
        return valid

    def _queue_batch_inline(self):
        valid_urls = self._update_batch_parser_count()
        if not valid_urls:
            messagebox.showwarning("No Valid URLs", "Please paste at least one valid http/https media link.")
            return
        fmt_choice = self.batch_format_combo.get()
        f_type = "audio" if "Audio" in fmt_choice else "video"
        codec = "flac" if "FLAC" in fmt_choice else "mp3"
        a_qual = "0" if codec == "flac" else "320"
        out_dir = self.config_data.get("download_dir", os.path.join(os.path.expanduser("~"), "Downloads"))
        b_val, c_file = self._get_auth_params()

        self.queue_mgr.add_batch(
            urls=valid_urls,
            format_type=f_type,
            quality="best",
            audio_codec=codec,
            audio_quality=a_qual,
            output_dir=out_dir,
            browser_cookies=b_val,
            cookie_file=c_file
        )
        self.batch_textbox.delete("0.0", "end")
        self._update_batch_parser_count()
        self._update_live_telemetry()
        self._show_tab("queue")

    # ================= 3. QUEUE VIEW & LIVE TELEMETRY ================= #

    def _build_queue_view(self):
        self.view_queue.grid_columnconfigure(0, weight=1)
        self.view_queue.grid_rowconfigure(1, weight=1)

        # Top Metrics Strip (Matches Figma)
        metrics_card = ctk.CTkFrame(
            self.view_queue,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=10
        )
        metrics_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        m_row = ctk.CTkFrame(metrics_card, fg_color="transparent")
        m_row.pack(fill="x", padx=16, pady=(12, 8))

        self.queue_stats_label = ctk.CTkLabel(
            m_row,
            text="Active: 0  •  Finished: 0  •  Total: 0",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=PALETTE["text_primary"]
        )
        self.queue_stats_label.pack(side="left")

        ctk.CTkButton(
            m_row,
            text="Clear Finished",
            width=115,
            height=30,
            corner_radius=6,
            fg_color=PALETTE["btn_secondary"],
            hover_color=PALETTE["btn_secondary_hover"],
            text_color=PALETTE["btn_secondary_text"],
            command=self._clear_finished_queue
        ).pack(side="right")

        self.total_pbar = ctk.CTkProgressBar(metrics_card, height=6, progress_color="#2563eb")
        self.total_pbar.pack(fill="x", padx=16, pady=(0, 12))
        self.total_pbar.set(0.0)

        self.queue_scroll = ctk.CTkScrollableFrame(self.view_queue, fg_color="transparent")
        self.queue_scroll.grid(row=1, column=0, sticky="nsew")

    def _on_queue_filter_changed(self, value: str):
        self.queue_filter = value.lower()
        self._render_queue_list()

    def _clear_finished_queue(self):
        self.queue_mgr.clear_completed()
        self._render_queue_list()
        self._update_live_telemetry()

    def _render_queue_list(self):
        for widget in self.queue_scroll.winfo_children():
            widget.destroy()
        self.queue_widgets.clear()

        tasks = self.queue_mgr.get_all_tasks()
        if self.queue_filter == "active":
            tasks = [t for t in tasks if t.status in ("queued", "downloading", "paused")]
        elif self.queue_filter == "completed":
            tasks = [t for t in tasks if t.status == "completed"]
        elif self.queue_filter == "failed":
            tasks = [t for t in tasks if t.status in ("failed", "canceled")]

        if not tasks:
            ctk.CTkLabel(
                self.queue_scroll,
                text="No tasks in this view. Paste a link in Downloader or Playlist & Batch.",
                font=ctk.CTkFont(size=13),
                text_color=PALETTE["text_muted"]
            ).pack(pady=40)
            return

        for task in reversed(tasks):
            self._create_task_card(task)

    def _create_task_card(self, task: DownloadTask):
        card = ctk.CTkFrame(
            self.queue_scroll,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=10
        )
        card.pack(fill="x", pady=5)

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(12, 4))

        badge_lbl = ctk.CTkLabel(
            top,
            text=task.get_badge_text(),
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=PALETTE["pill_inactive"],
            text_color="#38bdf8",
            corner_radius=4,
            padx=6,
            pady=2
        )
        badge_lbl.pack(side="left", padx=(0, 8))

        title_lbl = ctk.CTkLabel(
            top,
            text=task.title,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=PALETTE["text_primary"],
            anchor="w"
        )
        title_lbl.pack(side="left", fill="x", expand=True)

        status_lbl = ctk.CTkLabel(
            top,
            text=task.status.upper(),
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=self._get_status_color(task.status)
        )
        status_lbl.pack(side="right")

        pbar = ctk.CTkProgressBar(card, height=8, progress_color="#2563eb")
        pbar.pack(fill="x", padx=14, pady=6)
        pbar.set(max(0.0, min(1.0, float(task.progress or 0.0))))

        bot = ctk.CTkFrame(card, fg_color="transparent")
        bot.pack(fill="x", padx=14, pady=(2, 12))

        info_lbl = ctk.CTkLabel(
            bot,
            text=f"{task.speed}  •  {task.size_info}  •  {task.eta}",
            font=ctk.CTkFont(size=11),
            text_color=PALETTE["text_muted"]
        )
        info_lbl.pack(side="left")

        action_container = ctk.CTkFrame(bot, fg_color="transparent")
        action_container.pack(side="right")

        self.queue_widgets[task.id] = {
            "card": card,
            "title": title_lbl,
            "status": status_lbl,
            "pbar": pbar,
            "info": info_lbl,
            "action_container": action_container,
            "last_status": task.status,
        }
        self._build_task_action_button(action_container, task)

    def _build_task_action_button(self, parent: ctk.CTkFrame, task: DownloadTask):
        for child in parent.winfo_children():
            child.destroy()

        if task.status == "downloading":
            c_btn = ctk.CTkButton(parent, text="Cancel", width=54, height=26, corner_radius=5, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=lambda tid=task.id: self._cancel_task(tid))
            c_btn.pack(side="right", padx=(4, 0))
            p_btn = ctk.CTkButton(parent, text="Pause", width=54, height=26, corner_radius=5, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=lambda tid=task.id: self._pause_task(tid))
            p_btn.pack(side="right")
        elif task.status == "paused":
            c_btn = ctk.CTkButton(parent, text="Cancel", width=54, height=26, corner_radius=5, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=lambda tid=task.id: self._cancel_task(tid))
            c_btn.pack(side="right", padx=(4, 0))
            r_btn = ctk.CTkButton(parent, text="Resume", width=60, height=26, corner_radius=5, fg_color=PALETTE["btn_primary"], hover_color=PALETTE["btn_primary_hover"], command=lambda tid=task.id: self._resume_task(tid))
            r_btn.pack(side="right")
        elif task.status == "queued":
            ctk.CTkButton(parent, text="Cancel", width=60, height=26, corner_radius=5, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=lambda tid=task.id: self._cancel_task(tid)).pack(side="right")
        elif task.status == "completed":
            ctk.CTkButton(parent, text="Play", width=60, height=26, corner_radius=5, fg_color=PALETTE["btn_success"], hover_color=PALETTE["btn_success_hover"], command=lambda p=task.saved_path: self._play_media(p)).pack(side="right")
        elif task.status in ("failed", "canceled"):
            ctk.CTkButton(parent, text="Retry", width=60, height=26, corner_radius=5, fg_color=PALETTE["btn_primary"], hover_color=PALETTE["btn_primary_hover"], command=lambda tid=task.id: self._retry_task(tid)).pack(side="right")

    def _get_status_color(self, status: str) -> str:
        return {
            "downloading": "#38bdf8",
            "completed": "#10b981",
            "failed": "#ef4444",
            "paused": "#f59e0b",
            "canceled": "#6b7280",
        }.get(status, "#f59e0b")

    def _pause_task(self, task_id: str):
        self.queue_mgr.pause_task(task_id)
        self._update_live_telemetry()

    def _resume_task(self, task_id: str):
        self.queue_mgr.resume_task(task_id)
        self._update_live_telemetry()

    def _cancel_task(self, task_id: str):
        self.queue_mgr.cancel_task(task_id)
        self._update_live_telemetry()

    def _retry_task(self, task_id: str):
        self.queue_mgr.retry_task(task_id)
        self._update_live_telemetry()

    def _on_queue_task_updated(self, task: DownloadTask):
        self.after(0, self._apply_task_update_to_ui, task)

    def _apply_task_update_to_ui(self, task: DownloadTask):
        w = self.queue_widgets.get(task.id)
        if w:
            prev_status = w.get("last_status")
            w["title"].configure(text=task.title)
            w["status"].configure(text=task.status.upper(), text_color=self._get_status_color(task.status))
            w["pbar"].set(max(0.0, min(1.0, float(task.progress or 0.0))))
            w["info"].configure(text=f"{task.speed}  •  {task.size_info}  •  {task.eta}")
            if prev_status != task.status:
                w["last_status"] = task.status
                self._build_task_action_button(w["action_container"], task)
        elif self.view_queue.winfo_ismapped():
            self._create_task_card(task)

        self._update_live_telemetry()

    def _on_queue_task_completed(self, task: DownloadTask):
        self.after(0, self._record_completed_task_to_library, task)

    def _record_completed_task_to_library(self, task: DownloadTask):
        file_size_str = "Completed"
        if task.saved_path and os.path.exists(task.saved_path):
            file_size_str = f"{os.path.getsize(task.saved_path) / (1024 * 1024):.1f} MB"
        entry = {
            "title": task.title,
            "format": task.format_type.upper(),
            "quality": task.quality,
            "size": file_size_str,
            "path": task.saved_path or self.config_data.get("download_dir", ""),
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M")
        }
        self.library_items.insert(0, entry)
        save_library(self.library_items)
        self._update_live_telemetry()
        if self.view_library.winfo_ismapped():
            self._refresh_library_ui()

    def _update_live_telemetry(self):
        tasks = self.queue_mgr.get_all_tasks()
        active = sum(1 for t in tasks if t.status in ("queued", "downloading"))
        finished = sum(1 for t in tasks if t.status in ("completed", "failed", "canceled"))
        completed = sum(1 for t in tasks if t.status == "completed")
        total = len(tasks)

        q_btn = self.nav_btns.get("queue")
        if q_btn:
            q_btn.configure(text=f"📋  Queue ({active})")

        if hasattr(self, "queue_stats_label"):
            self.queue_stats_label.configure(text=f"Active: {active}  •  Finished: {finished}  •  Total: {total}")

        if hasattr(self, "total_pbar"):
            overall = (sum(float(t.progress or 0.0) for t in tasks) / total) if total > 0 else 0.0
            self.total_pbar.set(max(0.0, min(1.0, overall)))

        if hasattr(self, "header_telemetry"):
            if active > 0:
                speeds = [t.speed for t in tasks if t.status == "downloading" and t.speed not in ("0 B/s", "--", "Paused", "Queued")]
                sp = speeds[0] if speeds else "Processing"
                self.header_telemetry.configure(text=f"● Downloading ({active}/{total}) • {sp}", text_color="#38bdf8")
            elif total > 0 and finished == total:
                self.header_telemetry.configure(text=f"✔ Complete ({completed}/{total})", text_color="#10b981")
            else:
                self.header_telemetry.configure(text="")

    def _play_media(self, path: Optional[str]):
        if path and os.path.exists(path):
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        else:
            messagebox.showwarning("File Not Found", "Media file could not be found on disk.")

    # ================= 4. LIBRARY VIEW ================= #

    def _build_library_view(self):
        self.view_library.grid_columnconfigure(0, weight=1)
        self.view_library.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(self.view_library, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        self.lib_search = ctk.CTkEntry(
            bar,
            placeholder_text="Search downloaded files...",
            height=36,
            fg_color=PALETTE["entry_bg"],
            border_color=PALETTE["entry_border"]
        )
        self.lib_search.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.lib_search.bind("<KeyRelease>", lambda e: self._refresh_library_ui())

        self.lib_filter_seg = ctk.CTkSegmentedButton(
            bar,
            values=["All", "Video", "Audio"],
            height=36,
            command=lambda v: self._set_library_filter(v.lower())
        )
        self.lib_filter_seg.set("All")
        self.lib_filter_seg.pack(side="right")

        self.lib_scroll = ctk.CTkScrollableFrame(self.view_library, fg_color="transparent")
        self.lib_scroll.grid(row=1, column=0, sticky="nsew")

    def _set_library_filter(self, flt: str):
        self.library_filter = flt
        self._refresh_library_ui()

    def _refresh_library_ui(self):
        for w in self.lib_scroll.winfo_children():
            w.destroy()
        q = self.lib_search.get().strip().lower() if hasattr(self, "lib_search") else ""
        items = self.library_items
        if self.library_filter != "all":
            items = [i for i in items if i.get("format", "").lower() == self.library_filter]
        if q:
            items = [i for i in items if q in i.get("title", "").lower()]

        if not items:
            ctk.CTkLabel(self.lib_scroll, text="No downloaded media found.", font=ctk.CTkFont(size=13), text_color=PALETTE["text_muted"]).pack(pady=40)
            return

        for item in items[:50]:
            card = ctk.CTkFrame(self.lib_scroll, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=10)
            card.pack(fill="x", pady=4)
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=10)

            ctk.CTkLabel(row, text=item.get("title", "Media"), font=ctk.CTkFont(size=13, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")
            ctk.CTkButton(row, text="Play", width=60, height=28, fg_color=PALETTE["btn_success"], command=lambda p=item.get("path"): self._play_media(p)).pack(side="right", padx=(6, 0))
            ctk.CTkButton(row, text="Open Folder", width=95, height=28, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=lambda p=item.get("path"): self._open_folder(p)).pack(side="right")
            ctk.CTkLabel(row, text=f"{item.get('format')} • {item.get('size')}", font=ctk.CTkFont(size=11), text_color=PALETTE["text_muted"]).pack(side="right", padx=14)

    def _open_folder(self, path: Optional[str]):
        target = os.path.dirname(path) if (path and os.path.isfile(path)) else (path or self.config_data.get("download_dir", ""))
        if target and os.path.exists(target):
            if sys.platform == "win32":
                os.startfile(target)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])

    # ================= 5. SETTINGS VIEW ================= #

    def _build_settings_view(self):
        # 1. Storage Location
        dir_card = ctk.CTkFrame(self.view_settings, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        dir_card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(dir_card, text="Download Storage Folder", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=18, pady=(14, 6))
        d_row = ctk.CTkFrame(dir_card, fg_color="transparent")
        d_row.pack(fill="x", padx=18, pady=(0, 14))
        self.dir_entry = ctk.CTkEntry(d_row, height=34, fg_color=PALETTE["entry_bg"], border_color=PALETTE["entry_border"])
        self.dir_entry.insert(0, self.config_data.get("download_dir", ""))
        self.dir_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(d_row, text="Browse", width=85, height=34, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=self._browse_dir).pack(side="right")

        # 2. Performance & Concurrency
        perf_card = ctk.CTkFrame(self.view_settings, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        perf_card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(perf_card, text="Performance & Limits", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=18, pady=(14, 8))
        p_row = ctk.CTkFrame(perf_card, fg_color="transparent")
        p_row.pack(fill="x", padx=18, pady=(0, 14))

        ctk.CTkLabel(p_row, text="Concurrent Downloads:", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 8))
        self.conc_combo = ctk.CTkComboBox(p_row, values=["1", "2", "3", "4", "5"], width=70, height=30, command=self._change_concurrent)
        self.conc_combo.set(str(self.config_data.get("max_concurrent", 2)))
        self.conc_combo.pack(side="left", padx=(0, 20))

        ctk.CTkLabel(p_row, text="Speed Limit:", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"]).pack(side="left", padx=(0, 8))
        self.speed_combo = ctk.CTkComboBox(p_row, values=["Unlimited", "1 MB/s", "2 MB/s", "5 MB/s", "10 MB/s"], width=110, height=30, command=self._change_speed_limit)
        self.speed_combo.set(self.config_data.get("speed_limit", "Unlimited"))
        self.speed_combo.pack(side="left")

        # 3. Authentication / Cookies
        auth_card = ctk.CTkFrame(self.view_settings, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        auth_card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(auth_card, text="Session Authentication (Optional)", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=18, pady=(14, 8))
        a_row = ctk.CTkFrame(auth_card, fg_color="transparent")
        a_row.pack(fill="x", padx=18, pady=(0, 14))

        self.cookie_selector = ctk.CTkComboBox(
            a_row,
            values=["None (Public Videos)", "Browser: Chrome", "Browser: Edge", "Browser: Brave", "Browser: Firefox", "Custom cookies.txt File"],
            width=210,
            height=30,
            command=self._on_auth_selection_changed
        )
        self.cookie_selector.set(self.config_data.get("auth_mode", "None (Public Videos)"))
        self.cookie_selector.pack(side="left")

        self.cookie_file_btn = ctk.CTkButton(a_row, text="Select cookies.txt", width=130, height=30, fg_color=PALETTE["btn_secondary"], text_color=PALETTE["btn_secondary_text"], command=self._browse_cookie_file)
        if self.config_data.get("auth_mode") == "Custom cookies.txt File":
            self.cookie_file_btn.pack(side="left", padx=10)

        # 4. FFmpeg Engine Status
        self.ffmpeg_card = ctk.CTkFrame(self.view_settings, fg_color=PALETTE["bg_card"], border_color=PALETTE["border"], border_width=1, corner_radius=12)
        self.ffmpeg_card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(self.ffmpeg_card, text="Media Transcoding Engine (FFmpeg)", font=ctk.CTkFont(size=14, weight="bold"), text_color=PALETTE["text_primary"]).pack(anchor="w", padx=18, pady=(14, 6))
        f_row = ctk.CTkFrame(self.ffmpeg_card, fg_color="transparent")
        f_row.pack(fill="x", padx=18, pady=(0, 14))
        self.ffmpeg_status_lbl = ctk.CTkLabel(f_row, text="Checking...", font=ctk.CTkFont(size=12))
        self.ffmpeg_status_lbl.pack(side="left")
        self.ffmpeg_install_btn = ctk.CTkButton(f_row, text="Install Portable FFmpeg", width=165, height=30, fg_color=PALETTE["btn_primary"], command=self._start_ffmpeg_install)
        self.ffmpeg_install_btn.pack(side="right")

        self.ffmpeg_pbar = ctk.CTkProgressBar(self.ffmpeg_card, height=6, progress_color="#10b981")
        self.ffmpeg_plbl = ctk.CTkLabel(self.ffmpeg_card, text="", font=ctk.CTkFont(size=11), text_color=PALETTE["text_muted"])

    def _browse_dir(self):
        d = filedialog.askdirectory()
        if d:
            self.dir_entry.delete(0, "end")
            self.dir_entry.insert(0, d)
            self.config_data["download_dir"] = d
            save_config(self.config_data)
            if hasattr(self, "output_dir_lbl"):
                self.output_dir_lbl.configure(text=f"Output: {d}")

    def _change_concurrent(self, val: str):
        num = int(val)
        self.config_data["max_concurrent"] = num
        self.queue_mgr.max_concurrent = num
        save_config(self.config_data)

    def _change_speed_limit(self, val: str):
        self.config_data["speed_limit"] = val
        save_config(self.config_data)

    def _on_auth_selection_changed(self, val: str):
        self.config_data["auth_mode"] = val
        save_config(self.config_data)
        if val == "Custom cookies.txt File":
            self.cookie_file_btn.pack(side="left", padx=10)
        else:
            self.cookie_file_btn.pack_forget()

    def _browse_cookie_file(self):
        f = filedialog.askopenfilename(filetypes=[("Text files", "*.txt")])
        if f:
            self.config_data["custom_cookie_path"] = f
            save_config(self.config_data)

    def _refresh_ffmpeg_status_ui(self):
        loc = get_ffmpeg_location()
        if loc:
            self.ffmpeg_status_lbl.configure(text=f"● Active ({loc})", text_color="#10b981")
            self.ffmpeg_install_btn.configure(state="disabled", text="Bundled / Installed")
        else:
            self.ffmpeg_status_lbl.configure(text="● Not Found (Required for 1080p+ & MP3)", text_color="#f59e0b")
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
            messagebox.showinfo("FFmpeg Configured", "Portable FFmpeg has been successfully installed and linked to MediaFetch!")
        else:
            self.ffmpeg_install_btn.configure(state="normal", text="Retry Install")
            messagebox.showerror("FFmpeg Error", "Failed to download portable FFmpeg. Check internet connection.")

    # ================= 6. DEDICATED ABOUT & DIAGNOSTICS VIEW ================= #

    def _build_about_view(self):
        # 1. Brand Lockup & Version Banner
        banner_card = ctk.CTkFrame(
            self.view_about,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        banner_card.pack(fill="x", pady=(0, 12))

        b_row = ctk.CTkFrame(banner_card, fg_color="transparent")
        b_row.pack(fill="x", padx=20, pady=20)

        banner_img = self._load_brand_banner(240, 62)
        if banner_img:
            ctk.CTkLabel(b_row, text="", image=banner_img).pack(side="left")
        else:
            ctk.CTkLabel(b_row, text="Media Fetch", font=ctk.CTkFont(size=22, weight="bold"), text_color=PALETTE["text_primary"]).pack(side="left")

        ctk.CTkLabel(
            b_row,
            text=f"v{APP_VERSION} Stable",
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color=PALETTE["pill_active"],
            text_color="#ffffff",
            corner_radius=8,
            padx=12,
            pady=4
        ).pack(side="right")

        # 2. System Diagnostics Card
        diag_card = ctk.CTkFrame(
            self.view_about,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        diag_card.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(
            diag_card,
            text="System Diagnostics",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=PALETTE["text_primary"]
        ).pack(anchor="w", padx=20, pady=(16, 10))

        self.diag_engine_lbl = ctk.CTkLabel(diag_card, text="Downloader Engine:  yt-dlp (Active)", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.diag_engine_lbl.pack(anchor="w", padx=20, pady=3)

        self.diag_ffmpeg_lbl = ctk.CTkLabel(diag_card, text="Media Transcoder:   Checking...", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.diag_ffmpeg_lbl.pack(anchor="w", padx=20, pady=3)

        self.diag_storage_lbl = ctk.CTkLabel(diag_card, text=f"App Storage Path:   {get_data_dir()}", font=ctk.CTkFont(size=12), text_color=PALETTE["text_secondary"])
        self.diag_storage_lbl.pack(anchor="w", padx=20, pady=(3, 16))

        # 3. Actions Row
        act_row = ctk.CTkFrame(self.view_about, fg_color="transparent")
        act_row.pack(fill="x", pady=(0, 12))

        self.check_update_btn = ctk.CTkButton(
            act_row,
            text="Check for Updates",
            width=155,
            height=38,
            font=ctk.CTkFont(weight="bold"),
            fg_color=PALETTE["btn_primary"],
            hover_color=PALETTE["btn_primary_hover"],
            command=lambda: self._check_updates_async(show_popup_if_none=True)
        )
        self.check_update_btn.pack(side="left", padx=(0, 10))

        self.apply_update_btn = ctk.CTkButton(
            act_row,
            text="Update Now",
            width=125,
            height=38,
            font=ctk.CTkFont(weight="bold"),
            fg_color=PALETTE["btn_success"],
            hover_color=PALETTE["btn_success_hover"],
            command=self._start_inapp_update
        )

        ctk.CTkButton(
            act_row,
            text="Open Runtime Log",
            width=150,
            height=38,
            fg_color=PALETTE["btn_secondary"],
            hover_color=PALETTE["btn_secondary_hover"],
            text_color=PALETTE["btn_secondary_text"],
            command=self._open_log_file
        ).pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            act_row,
            text="Open App Data Folder",
            width=165,
            height=38,
            fg_color=PALETTE["btn_secondary"],
            hover_color=PALETTE["btn_secondary_hover"],
            text_color=PALETTE["btn_secondary_text"],
            command=lambda: self._open_folder(get_data_dir())
        ).pack(side="left")

        self.update_status_label = ctk.CTkLabel(self.view_about, text="", font=ctk.CTkFont(size=12))
        self.update_status_label.pack(anchor="w", pady=(0, 6))

        self.update_pbar = ctk.CTkProgressBar(self.view_about, height=6, progress_color="#16a34a")
        self.update_plbl = ctk.CTkLabel(self.view_about, text="", font=ctk.CTkFont(size=11), text_color=PALETTE["text_muted"])

        # 4. License & Credits Card
        lic_card = ctk.CTkFrame(
            self.view_about,
            fg_color=PALETTE["bg_card"],
            border_color=PALETTE["border"],
            border_width=1,
            corner_radius=12
        )
        lic_card.pack(fill="x", pady=(6, 0))

        ctk.CTkLabel(
            lic_card,
            text="MIT License  •  Copyright (c) 2026 Media Fetch Contributors",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=PALETTE["text_primary"]
        ).pack(anchor="w", padx=20, pady=(16, 4))

        ctk.CTkLabel(
            lic_card,
            text="Core engines: yt-dlp (Unlicense) and FFmpeg (LGPL/GPL). Built for fast, local media extraction.",
            font=ctk.CTkFont(size=12),
            text_color=PALETTE["text_muted"]
        ).pack(anchor="w", padx=20, pady=(0, 16))

    def _refresh_about_diagnostics(self):
        loc = get_ffmpeg_location()
        ff_str = f"FFmpeg (Ready at {loc})" if loc else "FFmpeg Not Detected"
        self.diag_ffmpeg_lbl.configure(text=f"Media Transcoder:   {ff_str}")

    def _open_log_file(self):
        if os.path.exists(LOG_FILE):
            if sys.platform == "win32":
                os.startfile(LOG_FILE)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", LOG_FILE])
            else:
                subprocess.Popen(["xdg-open", LOG_FILE])
        else:
            messagebox.showinfo("No Logs", "No runtime log file has been created yet.")

    # ================= UPDATER WITH SHA-256 VERIFICATION ================= #

    def _check_updates_async(self, show_popup_if_none: bool = False):
        if hasattr(self, "check_update_btn"):
            self.check_update_btn.configure(state="disabled", text="Checking...")
        if hasattr(self, "update_status_label"):
            self.update_status_label.configure(text="Contacting GitHub Releases...", text_color=PALETTE["text_muted"])

        def _worker():
            custom_endpoint = self.config_data.get("update_server") or None
            mgr = UpdateManager(current_version=APP_VERSION, custom_endpoint=custom_endpoint)
            info = mgr.check_for_updates()
            self.after(0, self._on_update_check_result, info, show_popup_if_none)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_check_result(self, info: Dict[str, Any], show_popup_if_none: bool):
        if hasattr(self, "check_update_btn"):
            self.check_update_btn.configure(state="normal", text="Check for Updates")
        self.cached_update_info = info

        if info.get("update_available"):
            latest = info.get("latest_version")
            if hasattr(self, "update_status_label"):
                self.update_status_label.configure(text=f"Version v{latest} available", text_color="#10b981")
            if hasattr(self, "apply_update_btn"):
                self.apply_update_btn.pack(side="left", padx=(0, 10))

            self.update_banner_lbl.configure(text=f"Update Available: MediaFetch v{latest} is ready")
            self.update_banner.grid(row=2, column=0, sticky="ew", padx=20, pady=(6, 0))

            if show_popup_if_none:
                notes = info.get("release_notes", "")
                if messagebox.askyesno(
                    "Update Available",
                    f"A new version of MediaFetch (v{latest}) is available!\n\nRelease Notes:\n{notes}\n\nWould you like to install the update now?"
                ):
                    self._start_inapp_update()
        else:
            err = info.get("error")
            if err:
                if hasattr(self, "update_status_label"):
                    self.update_status_label.configure(text=f"Notice: {err}", text_color="#f59e0b")
                if show_popup_if_none:
                    messagebox.showwarning("Update Check", f"Could not check for updates:\n{err}")
            else:
                if hasattr(self, "update_status_label"):
                    self.update_status_label.configure(text=f"● You are running the latest version (v{APP_VERSION})", text_color="#10b981")
                if show_popup_if_none:
                    messagebox.showinfo("Up to Date", f"MediaFetch v{APP_VERSION} is the latest available version.")

    def _start_inapp_update(self):
        if not self.cached_update_info or not self.cached_update_info.get("download_url"):
            messagebox.showinfo("Update", "No installer asset found in the latest release.")
            return

        url = self.cached_update_info["download_url"]
        expected_sha = self.cached_update_info.get("expected_sha256")
        checksum_url = self.cached_update_info.get("checksum_url")

        if hasattr(self, "apply_update_btn"):
            self.apply_update_btn.configure(state="disabled", text="Updating...")
        self.update_pbar.pack(fill="x", pady=(4, 2))
        self.update_plbl.pack(anchor="w", pady=(0, 10))

        def _prog(txt: str, ratio: float):
            self.after(0, lambda: (self.update_plbl.configure(text=txt), self.update_pbar.set(ratio)))

        def _worker():
            mgr = UpdateManager(current_version=APP_VERSION)
            try:
                staged = mgr.download_update(
                    url,
                    progress_callback=_prog,
                    expected_sha256=expected_sha,
                    checksum_url=checksum_url
                )
                mgr.apply_update(staged)
                self.after(0, self.destroy)
            except Exception as e:
                self.after(0, lambda err=str(e): messagebox.showerror("Update Failed", err))

        threading.Thread(target=_worker, daemon=True).start()


# Backward compatibility alias
ArgusStudioApp = MediaFetchApp


def main():
    cfg = load_config()
    ctk.set_appearance_mode(cfg.get("theme", "System"))
    ctk.set_default_color_theme("blue")
    app = MediaFetchApp()
    app.mainloop()


if __name__ == "__main__":
    main()
