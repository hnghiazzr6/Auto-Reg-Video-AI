"""Video AI Studio - a small desktop video helper by hnghiazzr6."""
from __future__ import annotations

import json
import base64
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

APP_NAME = "Video AI Studio"
APP_VERSION = "1.0.0"
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
DB_PATH = BASE_DIR / "video_studio.db"
DEFAULT_CONFIG = {
    "api_base_url": "", "api_key": "", "api_key_style": "Bearer", "provider": "Custom",
    "generate_endpoint": "", "poll_endpoint": "", "test_method": "GET",
    "test_endpoint": "", "extra_headers": {}, "request_timeout": 60,
    "poll_interval": 8, "max_poll_attempts": 45, "output_dir": str(BASE_DIR / "output"),
}


def load_config() -> dict:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return {**DEFAULT_CONFIG, **raw}
    except (OSError, json.JSONDecodeError):
        return DEFAULT_CONFIG.copy()


def save_config(config: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_database() -> None:
    with sqlite3.connect(DB_PATH) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, prompt TEXT DEFAULT '',
            source TEXT DEFAULT '', result TEXT DEFAULT '', status TEXT NOT NULL,
            details TEXT DEFAULT '', created_at TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC)")


def record_job(kind: str, *, prompt: str = "", source: str = "", result: str = "",
               status: str = "done", details: str = "") -> None:
    with sqlite3.connect(DB_PATH) as db:
        db.execute("INSERT INTO jobs(kind,prompt,source,result,status,details,created_at) VALUES(?,?,?,?,?,?,?)",
                   (kind, prompt, source, result, status, details, datetime.now().isoformat(timespec="seconds")))


def get_ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def http_request(url: str, method: str, headers: dict, payload: dict | None, timeout: int):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, body.decode("utf-8", errors="replace"), dict(resp.headers)
    except Exception as exc:
        # Preserve HTTP error bodies so the UI can show provider diagnostics.
        if hasattr(exc, "code"):
            body = exc.read().decode("utf-8", errors="replace")
            return exc.code, body, dict(getattr(exc, "headers", {}) or {})
        raise


def app_headers(config: dict) -> dict:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    key = str(config.get("api_key", "")).strip()
    if key:
        if config.get("api_key_style", "Bearer") == "X-API-Key": headers["X-API-Key"] = key
        elif config.get("api_key_style") == "Gemini API Key": headers["x-goog-api-key"] = key
        else: headers["Authorization"] = f"Bearer {key}"
    custom = config.get("extra_headers", {})
    if isinstance(custom, dict):
        headers.update({str(k): str(v) for k, v in custom.items()})
    return headers


def full_url(base: str, endpoint: str) -> str:
    endpoint = endpoint.strip()
    if endpoint.startswith(("http://", "https://")):
        return endpoint
    return urllib.parse.urljoin(base.rstrip("/") + "/", endpoint.lstrip("/"))


def ffmpeg_run(args: list[str]) -> None:
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout or "FFmpeg 실행에 실패했습니다.")[-3000:])


class VideoStudio(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} — made by hnghiazzr6")
        self.geometry("1000x740")
        self.minsize(850, 630)
        self.config_data = load_config()
        self.language = "vi"
        self.theme_mode = self.config_data.get("theme", "light")
        self.config_data.setdefault("profiles", [])
        # Migrate the original single-key config into the new profile list.
        if not self.config_data["profiles"] and (self.config_data.get("api_base_url") or self.config_data.get("api_key")):
            self.config_data["profiles"] = [{key: self.config_data.get(key, DEFAULT_CONFIG.get(key, "")) for key in
                ("name", "provider", "api_base_url", "api_key", "api_key_style", "generate_endpoint", "poll_endpoint", "test_method", "test_endpoint", "request_timeout")}]
            self.config_data["profiles"][0]["name"] = "현재 API"
        self.ui_queue: queue.Queue = queue.Queue()
        self._style()
        self._build()
        self.after(120, self._poll_ui)

    def _style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("vista" if os.name == "nt" else "clam")
        except tk.TclError:
            pass
        style.configure("Title.TLabel", font=("Segoe UI", 19, "bold"), foreground="#14253d")
        style.configure("Sub.TLabel", font=("Segoe UI", 9), foreground="#607086")
        style.configure("Action.TButton", padding=(12, 8), font=("Segoe UI", 10, "bold"))
        style.configure("TNotebook.Tab", padding=(16, 9), font=("Segoe UI", 10))
        self.style = style

    def _build(self):
        top = ttk.Frame(self, padding=(18, 14, 18, 8))
        top.pack(fill="x")
        ttk.Label(top, text=APP_NAME, style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="made by hnghiazzr6", style="Sub.TLabel").pack(side="left", padx=15, anchor="s", pady=4)
        self.theme_choice = tk.StringVar(value=self.theme_mode)
        ttk.Combobox(top, textvariable=self.theme_choice, values=("light", "dark"), width=7, state="readonly").pack(side="right")
        ttk.Label(top, text="Giao diện").pack(side="right", padx=(10, 3))
        self.theme_choice.trace_add("write", self._on_theme_changed)
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self.gen_tab, self.edit_tab, self.settings_tab = ttk.Frame(self.tabs, padding=18), ttk.Frame(self.tabs, padding=18), ttk.Frame(self.tabs, padding=18)
        self.help_tab = ttk.Frame(self.tabs, padding=18)
        self.tabs.add(self.gen_tab, text="1 · AI 동영상 생성")
        self.tabs.add(self.edit_tab, text="2 · 자르기 및 더빙")
        self.tabs.add(self.settings_tab, text="3 · API 설정")
        self.tabs.add(self.help_tab, text="4 · 사용 안내")
        self._build_generate()
        self._build_edit()
        self._build_settings()
        self._build_help()
        self.status = tk.StringVar(value="Sẵn sàng" if self.language == "vi" else "Ready")
        ttk.Label(self, textvariable=self.status, anchor="w", relief="sunken", padding=(10, 4)).pack(fill="x", side="bottom")
        self._apply_language()
        self._apply_theme()

    def _build_generate(self):
        frame = self.gen_tab
        api_row = ttk.Frame(frame); api_row.pack(fill="x", pady=(0, 10))
        ttk.Label(api_row, text="사용할 API:").pack(side="left")
        self.gen_profile_choice = tk.StringVar()
        self.gen_profile_combo = ttk.Combobox(api_row, textvariable=self.gen_profile_choice, state="readonly", width=28)
        self.gen_profile_combo.pack(side="left", padx=8)
        self.gen_profile_combo.bind("<<ComboboxSelected>>", self._on_generation_profile_selected)
        ttk.Button(api_row, text="API 관리…", command=lambda: self.tabs.select(self.settings_tab)).pack(side="left")
        ttk.Label(frame, text="생성할 동영상 설명", font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(frame, text="장면, 스타일, 카메라 움직임, 조명 및 화면 비율을 입력하세요.", style="Sub.TLabel").pack(anchor="w", pady=(3, 10))
        self.prompt = tk.Text(frame, height=9, wrap="word", font=("Segoe UI", 11), relief="solid", borderwidth=1)
        self.prompt.pack(fill="x")
        options = ttk.Frame(frame); options.pack(fill="x", pady=12)
        ttk.Label(options, text="화면 비율:").pack(side="left")
        self.aspect = tk.StringVar(value="16:9")
        ttk.Combobox(options, textvariable=self.aspect, values=("16:9", "9:16", "1:1"), width=8, state="readonly").pack(side="left", padx=(6, 18))
        ttk.Label(options, text="길이 (초):").pack(side="left")
        self.duration = tk.StringVar(value="8")
        ttk.Spinbox(options, from_=1, to=300, textvariable=self.duration, width=7).pack(side="left", padx=6)
        self.gen_button = ttk.Button(options, text="동영상 생성", style="Action.TButton", command=self.start_generation)
        self.gen_button.pack(side="right")
        ttk.Label(frame, text="결과 / 작업 정보", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(5, 6))
        self.gen_output = tk.Text(frame, height=11, wrap="word", state="disabled", font=("Consolas", 9), relief="solid", borderwidth=1)
        self.gen_output.pack(fill="both", expand=True)
        self._output_dir_row(frame)

    def _output_dir_row(self, parent):
        row = ttk.Frame(parent); row.pack(fill="x", pady=(10, 0))
        ttk.Label(row, text="저장 폴더:").pack(side="left")
        if not hasattr(self, "output_dir"):
            self.output_dir = tk.StringVar(value=self.config_data.get("output_dir", str(BASE_DIR / "output")))
        ttk.Entry(row, textvariable=self.output_dir).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(row, text="찾아보기…", command=self.choose_output).pack(side="right")

    def _build_edit(self):
        f = self.edit_tab
        ttk.Label(f, text="동영상을 여러 클립으로 자르기", font=("Segoe UI", 13, "bold")).pack(anchor="w")
        self.source_video = tk.StringVar(); self.voice_file = tk.StringVar()
        self._file_row(f, "원본 동영상", self.source_video, self.choose_video)
        pick_row = ttk.Frame(f); pick_row.pack(fill="x", pady=(2, 8))
        ttk.Label(pick_row, text="잘라낸 클립", width=18).pack(side="left")
        self.segment_pick = tk.StringVar()
        self.segment_combo = ttk.Combobox(pick_row, textvariable=self.segment_pick, state="readonly")
        self.segment_combo.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(pick_row, text="이 클립 선택", command=self.use_selected_segment).pack(side="right")
        row = ttk.Frame(f); row.pack(fill="x", pady=8)
        ttk.Label(row, text="클립 길이 (초):", width=18).pack(side="left")
        self.chunk_seconds = tk.StringVar(value="30")
        ttk.Spinbox(row, from_=1, to=3600, textvariable=self.chunk_seconds, width=10).pack(side="left")
        ttk.Button(row, text="클립으로 자르기", style="Action.TButton", command=self.start_split).pack(side="right")
        ttk.Separator(f).pack(fill="x", pady=18)
        ttk.Label(f, text="더빙 / 오디오 조정", font=("Segoe UI", 13, "bold")).pack(anchor="w")
        self._file_row(f, "음성 파일", self.voice_file, self.choose_voice)
        sliders = ttk.Frame(f); sliders.pack(fill="x", pady=(8, 2))
        self.original_vol = tk.DoubleVar(value=25); self.voice_vol = tk.DoubleVar(value=100); self.pitch = tk.DoubleVar(value=0)
        self._slider(sliders, "원본 오디오 볼륨", self.original_vol, 0, 150, "%")
        self._slider(sliders, "더빙 오디오 볼륨", self.voice_vol, 0, 200, "%")
        self._slider(sliders, "음성 피치 변경", self.pitch, -6, 6, " nửa cung")
        ttk.Label(f, text="FFmpeg 피치 효과로 음높이를 변경합니다. 새 음성을 만들려면 TTS 서비스에서 생성한 더빙 파일을 선택하세요.", style="Sub.TLabel", wraplength=870).pack(anchor="w", pady=(4, 8))
        ttk.Button(f, text="더빙 동영상 내보내기", style="Action.TButton", command=self.start_dub).pack(anchor="e", pady=(0, 12))
        ttk.Label(f, text="작업 로그", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.edit_log = tk.Text(f, height=9, wrap="word", state="disabled", font=("Consolas", 9), relief="solid", borderwidth=1)
        self.edit_log.pack(fill="both", expand=True)
        self._output_dir_row(f)

    def _build_help(self):
        ttk.Label(self.help_tab, text="사용 안내", font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(0, 10))
        self.help_text = tk.Text(self.help_tab, wrap="word", font=("Segoe UI", 10), relief="solid", borderwidth=1)
        self.help_text.pack(fill="both", expand=True)
        self._update_help_text()

    def _update_help_text(self):
        content = ("1. Vào Cấu hình API, thêm hồ sơ, nhập API key rồi nhấn Kiểm tra API. Hồ sơ chỉ được lưu khi nhận HTTP 200.\n\n"
                       "2. Ở tab Tạo video AI, chọn hồ sơ API, nhập câu lệnh, chọn thời lượng và tỉ lệ rồi nhấn Tạo video. Gemini hỗ trợ video 5–15 giây.\n\n"
                       "3. Ở tab Cắt & lồng tiếng, chọn video nguồn và thời lượng mỗi đoạn, nhấn Cắt thành đoạn. Chọn một đoạn vừa tạo trong danh sách clip.\n\n"
                       "4. Chọn file giọng đọc, chỉnh âm lượng tiếng gốc/giọng đọc hoặc tông giọng, rồi nhấn Xuất video đã lồng tiếng. Tool sẽ xuất riêng đoạn đang chọn.\n\n"
                       "Cần cài FFmpeg để cắt video và chỉnh âm thanh. API key được lưu trong config.json trên máy tính này.")
        self.help_text.configure(state="normal")
        self.help_text.delete("1.0", "end")
        self.help_text.insert("1.0", content)
        self.help_text.configure(state="disabled")

    def _on_theme_changed(self, *_):
        self.theme_mode = self.theme_choice.get()
        cfg = load_config(); cfg["theme"] = self.theme_mode; save_config(cfg)
        self._apply_theme()

    def _apply_theme(self):
        dark = getattr(self, "theme_mode", "light") == "dark"
        bg, fg = ("#18212f", "#e7edf5") if dark else ("#f4f7fb", "#18212f")
        panel, entry_bg = ("#222e40", "#111a27") if dark else ("#ffffff", "#ffffff")
        self.configure(background=bg)
        if not hasattr(self, "style"): return
        self.style.configure(".", background=bg, foreground=fg)
        self.style.configure("TFrame", background=bg)
        self.style.configure("TLabel", background=bg, foreground=fg)
        self.style.configure("Title.TLabel", background=bg, foreground=fg)
        self.style.configure("Sub.TLabel", background=bg, foreground="#aab7c8" if dark else "#607086")
        self.style.configure("TNotebook", background=bg)
        self.style.configure("TNotebook.Tab", background=panel, foreground=fg)
        self.style.map("TNotebook.Tab", background=[("selected", "#355b87" if dark else "#dce9f8")], foreground=[("selected", fg)])
        self.style.configure("TButton", background=panel, foreground=fg)
        self.style.configure("TEntry", fieldbackground=entry_bg, foreground=fg)
        self.style.configure("TCombobox", fieldbackground=entry_bg, foreground=fg)
        self.style.configure("TSpinbox", fieldbackground=entry_bg, foreground=fg)
        self._color_tk_widgets(self, bg, fg, panel)

    def _color_tk_widgets(self, parent, bg, fg, panel):
        for child in parent.winfo_children():
            if isinstance(child, tk.Text):
                child.configure(background=panel, foreground=fg, insertbackground=fg)
            elif isinstance(child, (tk.Frame, tk.LabelFrame)):
                child.configure(background=bg)
            self._color_tk_widgets(child, bg, fg, panel)

    def _apply_language(self):
        translations = {
            "AI 동영상 생성": ("Tạo video AI", "Create AI Video"), "자르기 및 더빙": ("Cắt & lồng tiếng", "Split & Dub"),
            "API 설정": ("Cấu hình API", "API Settings"), "사용 안내": ("Hướng dẫn sử dụng", "User Guide"),
            "사용할 API:": ("Dùng API:", "API profile:"), "API 관리…": ("Quản lý API…", "Manage APIs…"),
            "생성할 동영상 설명": ("Mô tả video cần tạo", "Describe the video to create"),
            "장면, 스타일, 카메라 움직임, 조명 및 화면 비율을 입력하세요.": ("Nhập cảnh quay, phong cách, chuyển động camera, ánh sáng và tỉ lệ khung hình.", "Describe the scene, style, camera motion, lighting, and aspect ratio."),
            "화면 비율:": ("Tỉ lệ:", "Aspect ratio:"), "길이 (초):": ("Thời lượng (giây):", "Duration (seconds):"),
            "동영상 생성": ("Tạo video", "Generate Video"), "결과 / 작업 정보": ("Kết quả / thông tin tác vụ", "Result / job details"),
            "저장 폴더:": ("Thư mục lưu:", "Output folder:"), "찾아보기…": ("Chọn…", "Browse…"),
            "동영상을 여러 클립으로 자르기": ("Cắt video thành nhiều đoạn", "Split video into clips"),
            "원본 동영상": ("Video nguồn", "Source video"), "클립 길이 (초):": ("Mỗi đoạn (giây):", "Clip length (seconds):"),
            "클립으로 자르기": ("Cắt thành đoạn", "Split into clips"), "잘라낸 클립": ("Đoạn video đã cắt", "Created clips"),
            "이 클립 선택": ("Chọn đoạn này", "Use selected clip"), "더빙 / 오디오 조정": ("Lồng tiếng / chỉnh âm thanh", "Dubbing / audio controls"),
            "음성 파일": ("File giọng đọc", "Voice file"), "파일 선택…": ("Chọn file…", "Choose file…"),
            "원본 오디오 볼륨": ("Âm lượng tiếng video", "Original audio volume"), "더빙 오디오 볼륨": ("Âm lượng lồng tiếng", "Dubbing volume"),
            "음성 피치 변경": ("Đổi tông giọng", "Voice pitch"), " 반음": (" nửa cung", " semitones"),
            "더빙 동영상 내보내기": ("Xuất video đã lồng tiếng", "Export dubbed video"), "작업 로그": ("Nhật ký", "Activity log"),
            "동영상 생성 서비스 연결": ("Kết nối dịch vụ tạo video", "Connect video generation service"), "선택한 API": ("API đang chọn", "Selected API"),
            "새 공급자": ("Nhà cung cấp mới", "New provider"), "+ API 추가": ("+ Thêm API", "+ Add API"), "프로필 삭제": ("Xóa hồ sơ", "Delete profile"),
            "API 기본 URL": ("API Base URL", "API Base URL"), "API 키": ("API Key", "API Key"), "API 키 입력": ("Nhập API key", "Enter API key"),
            "인증 방식": ("Kiểu xác thực", "Authentication"), "동영상 생성 엔드포인트": ("Endpoint tạo video", "Video endpoint"),
            "작업 상태 엔드포인트": ("Endpoint trạng thái tác vụ", "Job status endpoint"), "연결 확인 엔드포인트": ("Endpoint kiểm tra", "Test endpoint"),
            "확인 HTTP 메서드": ("HTTP method kiểm tra", "Test HTTP method"), "제한 시간 (초)": ("Timeout (giây)", "Timeout (seconds)"),
            "API 확인": ("Kiểm tra API", "Check API"), "데이터 폴더 열기": ("Mở thư mục dữ liệu", "Open data folder"),
            "설정 안내": ("Lưu ý cấu hình", "Configuration notes"),
            "Giao diện": ("Giao diện", "Theme"), "Ngôn ngữ": ("Ngôn ngữ", "Language"),
            "새 공급자": ("Nhà cung cấp mới", "New provider"),
            "FFmpeg 피치 효과로 음높이를 변경합니다. 새 음성을 만들려면 TTS 서비스에서 생성한 더빙 파일을 선택하세요.": ("Đổi tông bằng hiệu ứng pitch của FFmpeg. Muốn tạo giọng đọc mới, hãy chọn file TTS đã tạo.", "Pitch is changed with FFmpeg. To use a new voice, select an audio file generated by a TTS service."),
            "videos/{task_id} (API가 task_id를 반환하는 경우)": ("videos/{task_id} (nếu API trả task_id)", "videos/{task_id} (if the API returns a task_id)"),
            "models 또는 health (비워 두면 기본 URL 사용)": ("models hoặc health (để trống = Base URL)", "models or health (leave blank to use Base URL)"),
            "API 프로필은 최대 5개까지 저장할 수 있습니다. Gemini는 Gemini Omni 동영상 API에 사용하고, ChatGPT/OpenAI는 OpenAI 키 저장 및 확인에 사용합니다. 다른 서비스에는 사용자 지정을 선택하세요. API 확인 결과가 HTTP 200인 경우에만 프로필과 키가 config.json에 저장됩니다.": ("Tối đa 5 hồ sơ API. Dùng Gemini để tạo video, ChatGPT/OpenAI để lưu và kiểm tra khóa, hoặc Tùy chỉnh cho dịch vụ khác. Hồ sơ và khóa chỉ lưu vào config.json khi API trả HTTP 200.", "Save up to five API profiles. Use Gemini for video generation, ChatGPT/OpenAI to store and check a key, or Custom for another service. Profiles and keys are saved to config.json only after HTTP 200."),
        }
        for tab_id in self.tabs.tabs():
            source = getattr(self, "_tab_source_" + str(tab_id), self.tabs.tab(tab_id, "text"))
            setattr(self, "_tab_source_" + str(tab_id), source)
            key = source.split(" · ", 1)[-1]
            translated = translations.get(key)
            if translated: self.tabs.tab(tab_id, text=f"{source.split(' · ',1)[0]} · {translated[0 if self.language == 'vi' else 1]}")
        def walk(widget):
            for child in widget.winfo_children():
                try:
                    text = getattr(child, "_source_text", child.cget("text"))
                    child._source_text = text
                    if text in translations: child.configure(text=translations[text][0 if self.language == "vi" else 1])
                except (tk.TclError, KeyError): pass
                walk(child)
        walk(self)

    def use_selected_segment(self):
        selected = self.segment_pick.get()
        if selected:
            self.source_video.set(selected)


    def _file_row(self, parent, label, variable, command):
        row = ttk.Frame(parent); row.pack(fill="x", pady=(10, 2))
        ttk.Label(row, text=label, width=18).pack(side="left")
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(row, text="파일 선택…", command=command).pack(side="right")

    def _slider(self, parent, label, var, lo, hi, suffix):
        row = ttk.Frame(parent); row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=23).pack(side="left")
        ttk.Scale(row, variable=var, from_=lo, to=hi, orient="horizontal").pack(side="left", fill="x", expand=True, padx=6)
        value = ttk.Label(row, width=13); value.pack(side="right")
        def update(*_): value.configure(text=f"{var.get():.0f}{suffix}")
        var.trace_add("write", update); update()

    def _build_settings(self):
        f = self.settings_tab
        ttk.Label(f, text="동영상 생성 서비스 연결", font=("Segoe UI", 13, "bold")).pack(anchor="w", pady=(0, 12))
        profile_row = ttk.Frame(f); profile_row.pack(fill="x", pady=(0, 8))
        ttk.Label(profile_row, text="선택한 API", width=22).pack(side="left")
        self.profile_choice = tk.StringVar()
        self.profile_combo = ttk.Combobox(profile_row, textvariable=self.profile_choice, state="readonly", width=24)
        self.profile_combo.pack(side="left", padx=(0, 12))
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)
        ttk.Label(profile_row, text="새 공급자").pack(side="left", padx=(0, 6))
        self.new_provider = tk.StringVar(value="Gemini")
        ttk.Combobox(profile_row, textvariable=self.new_provider, values=("Gemini", "ChatGPT / OpenAI", "Custom"), state="readonly", width=19).pack(side="left")
        ttk.Button(profile_row, text="+ API 추가", command=self._add_profile).pack(side="right")
        ttk.Button(profile_row, text="프로필 삭제", command=self._remove_profile).pack(side="right", padx=6)
        self.api_base = tk.StringVar(value=self.config_data.get("api_base_url", ""))
        self.api_key = tk.StringVar(value=self.config_data.get("api_key", ""))
        self.api_key_style = tk.StringVar(value=self.config_data.get("api_key_style", "Bearer"))
        self.provider = tk.StringVar(value=self.config_data.get("provider", "Custom"))
        self.generate_endpoint = tk.StringVar(value=self.config_data.get("generate_endpoint", ""))
        self.poll_endpoint = tk.StringVar(value=self.config_data.get("poll_endpoint", ""))
        self.test_method = tk.StringVar(value=self.config_data.get("test_method", "GET"))
        self.test_endpoint = tk.StringVar(value=self.config_data.get("test_endpoint", ""))
        self.timeout = tk.StringVar(value=str(self.config_data.get("request_timeout", 60)))
        self._setting_row(f, "API 기본 URL", self.api_base, "https://api.example.com/v1")
        self._setting_row(f, "API 키", self.api_key, "API 키 입력", show="•")
        auth_row = ttk.Frame(f); auth_row.pack(fill="x", pady=5)
        ttk.Label(auth_row, text="인증 방식", width=22).pack(side="left")
        ttk.Combobox(auth_row, textvariable=self.api_key_style, values=("Bearer", "X-API-Key", "Gemini API Key"), width=18, state="readonly").pack(side="left")
        self._setting_row(f, "동영상 생성 엔드포인트", self.generate_endpoint, "videos/generations")
        self._setting_row(f, "작업 상태 엔드포인트", self.poll_endpoint, "videos/{task_id} (API가 task_id를 반환하는 경우)")
        self._setting_row(f, "연결 확인 엔드포인트", self.test_endpoint, "models 또는 health (비워 두면 기본 URL 사용)")
        row = ttk.Frame(f); row.pack(fill="x", pady=7)
        ttk.Label(row, text="확인 HTTP 메서드", width=22).pack(side="left")
        ttk.Combobox(row, textvariable=self.test_method, values=("GET", "POST"), width=12, state="readonly").pack(side="left")
        ttk.Label(row, text="제한 시간 (초)").pack(side="left", padx=(28, 8))
        ttk.Spinbox(row, from_=5, to=600, textvariable=self.timeout, width=10).pack(side="left")
        row = ttk.Frame(f); row.pack(fill="x", pady=(16, 5))
        self.check_button = ttk.Button(row, text="API 확인", style="Action.TButton", command=self.start_check_api); self.check_button.pack(side="left")
        ttk.Button(row, text="데이터 폴더 열기", command=self.open_data_folder).pack(side="right")
        self.api_result = tk.StringVar(value="Chưa kiểm tra")
        ttk.Label(f, textvariable=self.api_result, wraplength=850).pack(anchor="w", pady=10)
        ttk.Separator(f).pack(fill="x", pady=10)
        ttk.Label(f, text="설정 안내", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(f, text="API 프로필은 최대 5개까지 저장할 수 있습니다. Gemini는 Gemini Omni 동영상 API에 사용하고, ChatGPT/OpenAI는 OpenAI 키 저장 및 확인에 사용합니다. 다른 서비스에는 사용자 지정을 선택하세요. API 확인 결과가 HTTP 200인 경우에만 프로필과 키가 config.json에 저장됩니다.", wraplength=850, justify="left").pack(anchor="w", pady=8)
        self._output_dir_row(f)
        self._refresh_profiles()
        if self.config_data.get("active_profile") in [p.get("name") for p in self.config_data["profiles"]]:
            self.profile_choice.set(self.config_data["active_profile"])
        elif self.config_data["profiles"]:
            self.profile_choice.set(self.config_data["profiles"][0]["name"])
        if self.profile_choice.get(): self._load_profile(self.profile_choice.get())
        else: self._apply_provider_preset("Gemini", name="")

    def _refresh_profiles(self):
        names = [str(p.get("name", "")) for p in self.config_data.get("profiles", []) if p.get("name")]
        self.profile_combo["values"] = names
        self.gen_profile_combo["values"] = names

    def _apply_provider_preset(self, provider: str, name: str):
        if provider == "Gemini":
            values = {"provider": "Gemini", "api_base_url": "https://generativelanguage.googleapis.com/v1beta",
                      "api_key_style": "Gemini API Key", "generate_endpoint": "interactions",
                      "poll_endpoint": "", "test_method": "GET", "test_endpoint": "models"}
        elif provider == "ChatGPT / OpenAI":
            values = {"provider": "ChatGPT / OpenAI", "api_base_url": "https://api.openai.com/v1",
                      "api_key_style": "Bearer", "generate_endpoint": "", "poll_endpoint": "",
                      "test_method": "GET", "test_endpoint": "models"}
        else:
            values = {"provider": "Custom", "api_base_url": "", "api_key_style": "Bearer",
                      "generate_endpoint": "", "poll_endpoint": "", "test_method": "GET", "test_endpoint": ""}
        field_vars = {"api_base_url": "api_base"}
        for key, value in values.items(): getattr(self, field_vars.get(key, key)).set(value)
        if name: self.profile_choice.set(name)

    def _load_profile(self, name: str):
        profile = next((p for p in self.config_data.get("profiles", []) if p.get("name") == name), None)
        if not profile: return
        self.profile_choice.set(name)
        self.gen_profile_choice.set(name)
        field_vars = {"api_base_url": "api_base"}
        for key in ("provider", "api_base_url", "api_key", "api_key_style", "generate_endpoint", "poll_endpoint", "test_method", "test_endpoint"):
            getattr(self, field_vars.get(key, key)).set(profile.get(key, DEFAULT_CONFIG.get(key, "")))
        self.timeout.set(str(profile.get("request_timeout", self.config_data.get("request_timeout", 60))))
        self.loaded_profile_name = name
        self.api_result.set(f"Đang chọn hồ sơ: {name} ({self._provider_label(profile.get('provider', 'Custom'))})")

    def _provider_label(self, provider):
        custom = "Tùy chỉnh" if self.language == "vi" else "Custom"
        return {"Custom": custom, "Gemini": "Gemini", "ChatGPT / OpenAI": "ChatGPT / OpenAI"}.get(provider, provider)

    def _save_active_profile_to_memory(self, name=None):
        name = (name or self.profile_choice.get()).strip()
        if not name: return
        profile = {"name": name, "provider": self.provider.get(), "api_base_url": self.api_base.get().strip(),
                   "api_key": self.api_key.get().strip(), "api_key_style": self.api_key_style.get(),
                   "generate_endpoint": self.generate_endpoint.get().strip(), "poll_endpoint": self.poll_endpoint.get().strip(),
                   "test_method": self.test_method.get(), "test_endpoint": self.test_endpoint.get().strip(),
                   "request_timeout": max(5, int(self.timeout.get()))}
        profiles = self.config_data.setdefault("profiles", [])
        for i, old in enumerate(profiles):
            if old.get("name") == name: profiles[i] = profile; break
        else: profiles.append(profile)
        self.config_data.update(profile)
        self.config_data["active_profile"] = name

    def _on_profile_selected(self, _event=None):
        selected = self.profile_choice.get()
        prior = getattr(self, "loaded_profile_name", "")
        if selected and selected != prior:
            if prior: self._save_active_profile_to_memory(prior)
            self._load_profile(selected)

    def _on_generation_profile_selected(self, _event=None):
        selected = self.gen_profile_choice.get()
        prior = getattr(self, "loaded_profile_name", "")
        if selected and selected != prior:
            if prior: self._save_active_profile_to_memory(prior)
            self._load_profile(selected)

    def _add_profile(self):
        self._save_active_profile_to_memory()
        profiles = self.config_data.setdefault("profiles", [])
        if len(profiles) >= 5:
            messagebox.showwarning("Đã đủ hồ sơ", "Tool hỗ trợ tối đa 5 hồ sơ API."); return
        provider = self.new_provider.get()
        default_name = {"Gemini": "Gemini", "ChatGPT / OpenAI": "ChatGPT", "Custom": "Custom API"}[provider]
        name = simpledialog.askstring("Thêm API", "Nhập tên hồ sơ API:", initialvalue=default_name, parent=self)
        if not name: return
        name = name.strip()
        if not name: return
        if any(p.get("name", "").casefold() == name.casefold() for p in profiles):
            messagebox.showerror("Tên đã tồn tại", "Hãy nhập tên khác cho hồ sơ API."); return
        self._apply_provider_preset(provider, name)
        self.api_key.set("")
        self.timeout.set("600" if provider == "Gemini" else "60")
        profile = {"name": name, "provider": self.provider.get(), "api_base_url": self.api_base.get(), "api_key": "",
                   "api_key_style": self.api_key_style.get(), "generate_endpoint": self.generate_endpoint.get(),
                   "poll_endpoint": self.poll_endpoint.get(), "test_method": self.test_method.get(),
                   "test_endpoint": self.test_endpoint.get(), "request_timeout": int(self.timeout.get())}
        profiles.append(profile)
        self._refresh_profiles(); self.profile_choice.set(name)
        self.api_result.set(f"Đã thêm hồ sơ {name}. Nhập API key rồi nhấn Kiểm tra API để lưu.")

    def _remove_profile(self):
        name = self.profile_choice.get()
        if not name: return
        self.config_data["profiles"] = [p for p in self.config_data.get("profiles", []) if p.get("name") != name]
        self._refresh_profiles()
        if self.config_data["profiles"]:
            self._load_profile(self.config_data["profiles"][0]["name"])
        else:
            self.profile_choice.set(""); self.gen_profile_choice.set(""); self._apply_provider_preset("Custom", name="")
            self.api_key.set(""); self.api_result.set("Đã xóa hồ sơ khỏi bộ nhớ. Nhấn Kiểm tra API để lưu thay đổi.")

    def _setting_row(self, parent, label, var, placeholder, show=None):
        row = ttk.Frame(parent); row.pack(fill="x", pady=5)
        ttk.Label(row, text=label, width=22).pack(side="left")
        entry = ttk.Entry(row, textvariable=var, show=show)
        entry.pack(side="left", fill="x", expand=True)

    def choose_output(self):
        chosen = filedialog.askdirectory(initialdir=self.output_dir.get() or str(BASE_DIR))
        if chosen:
            self.output_dir.set(chosen)

    def choose_video(self):
        p = filedialog.askopenfilename(filetypes=[("동영상", "*.mp4 *.mov *.mkv *.webm *.avi"), ("모든 파일", "*.*")])
        if p: self.source_video.set(p)

    def choose_voice(self):
        p = filedialog.askopenfilename(filetypes=[("오디오", "*.wav *.mp3 *.m4a *.aac *.flac *.ogg"), ("모든 파일", "*.*")])
        if p: self.voice_file.set(p)

    def open_data_folder(self):
        os.startfile(str(BASE_DIR)) if os.name == "nt" else subprocess.Popen(["xdg-open", str(BASE_DIR)])

    def _config_from_fields(self):
        self._save_active_profile_to_memory()
        cfg = self.config_data.copy()
        cfg.update(api_base_url=self.api_base.get().strip(), api_key=self.api_key.get().strip(), api_key_style=self.api_key_style.get(),
                   provider=self.provider.get(),
                   generate_endpoint=self.generate_endpoint.get().strip(), poll_endpoint=self.poll_endpoint.get().strip(), test_method=self.test_method.get(),
                   test_endpoint=self.test_endpoint.get().strip(), request_timeout=max(5, int(self.timeout.get())),
                   output_dir=self.output_dir.get().strip() or str(BASE_DIR / "output"))
        return cfg

    def start_check_api(self):
        try:
            cfg = self._config_from_fields()
            if not cfg.get("active_profile"):
                raise ValueError("Nhấn + Thêm API, đặt tên hồ sơ rồi nhập khóa.")
            if not cfg["api_base_url"]: raise ValueError("Vui lòng nhập API Base URL.")
            if not cfg["api_key"]: raise ValueError("Vui lòng nhập API key cho hồ sơ đang chọn.")
        except Exception as exc:
            messagebox.showerror("Thiếu cấu hình", str(exc)); return
        self.check_button.configure(state="disabled"); self.api_result.set("Đang kiểm tra kết nối…")
        threading.Thread(target=self._check_api, args=(cfg,), daemon=True).start()

    def _check_api(self, cfg):
        try:
            url = full_url(cfg["api_base_url"], cfg["test_endpoint"] or "")
            code, body, _ = http_request(url, cfg["test_method"], app_headers(cfg), {} if cfg["test_method"] == "POST" else None, cfg["request_timeout"])
            if code == 200:
                save_config(cfg); self.config_data = cfg
                msg = f"✅ HTTP 200 — kết nối thành công. Đã lưu cấu hình vào {CONFIG_PATH.name}."
                self.ui_queue.put(("api", msg, True))
            else:
                extra = "\nGemini báo hạn mức miễn phí bằng 0 lượt/ngày. Hãy nâng cấp gói hoặc dùng khóa có hạn mức." if code == 429 and cfg.get("provider") == "Gemini" else ""
                self.ui_queue.put(("api", f"❌ Máy chủ trả HTTP {code}. Chưa lưu config.json.{extra}\n{body[:1000]}", False))
        except Exception as exc:
            self.ui_queue.put(("api", f"❌ Không kết nối được. Chưa lưu config.json.\n{exc}", False))

    def start_generation(self):
        prompt = self.prompt.get("1.0", "end").strip()
        if not prompt:
            messagebox.showwarning("Thiếu prompt", "Hãy nhập mô tả video trước."); return
        try:
            cfg = self._config_from_fields()
            duration = int(self.duration.get())
        except Exception as exc:
            messagebox.showerror("Thiếu cấu hình", str(exc)); self.tabs.select(self.settings_tab); return
        if not cfg.get("api_base_url") or not cfg.get("api_key"):
            messagebox.showwarning("Chưa chọn API", "Chọn hồ sơ API, nhập khóa rồi kiểm tra ở tab Cấu hình API."); self.tabs.select(self.settings_tab); return
        if cfg.get("provider") == "ChatGPT / OpenAI":
            messagebox.showinfo("OpenAI API", "Có thể lưu và kiểm tra khóa OpenAI. Để tạo video, hãy chọn Gemini hoặc API tùy chỉnh có endpoint tạo video."); self.tabs.select(self.settings_tab); return
        if cfg.get("provider") == "Gemini" and not 5 <= duration <= 15:
            messagebox.showwarning("Thời lượng Gemini", "Gemini Omni nhận video dài 5–15 giây."); return
        if not cfg.get("generate_endpoint"):
            messagebox.showwarning("Thiếu endpoint", "Nhập endpoint tạo video trong tab Cấu hình API."); self.tabs.select(self.settings_tab); return
        self.gen_button.configure(state="disabled"); self._set_text(self.gen_output, "API에 요청을 보내는 중…\n")
        payload = {"prompt": prompt, "duration": duration, "aspect_ratio": self.aspect.get()}
        threading.Thread(target=self._generate, args=(cfg, payload), daemon=True).start()

    def _generate(self, cfg, payload):
        try:
            if cfg.get("provider") == "Gemini":
                body_data = {"model": "gemini-omni-1.2-flash", "input": [{"type": "text", "text": payload["prompt"]}],
                             "response_format": {"type": "video", "duration": f"{payload['duration']}s",
                                                 "resolution": "720p", "aspect_ratio": payload["aspect_ratio"]}}
                url = full_url(cfg["api_base_url"], cfg.get("generate_endpoint") or "interactions")
                code, body, _ = http_request(url, "POST", app_headers(cfg), body_data, max(600, cfg["request_timeout"]))
                if code == 429 and "limit: 0 requests per day" in body:
                    raise RuntimeError("Gemini hiện cấp 0 lượt tạo video mỗi ngày cho gói miễn phí. Hãy nâng cấp hạn mức hoặc chọn API có lượt sử dụng.\n" + body[:1200])
                if code not in (200, 201, 202): raise RuntimeError(f"Gemini HTTP {code}: {body[:2000]}")
                try: data = json.loads(body)
                except json.JSONDecodeError: data = {"response": body}
                video_b64 = self._find_gemini_video(data)
                if video_b64:
                    outdir = Path(cfg.get("output_dir") or BASE_DIR / "output"); outdir.mkdir(parents=True, exist_ok=True)
                    target = outdir / f"gemini_{datetime.now():%Y%m%d_%H%M%S}.mp4"
                    target.write_bytes(base64.b64decode(video_b64))
                    note = f"✅ Gemini 동영상 생성 완료. 저장 위치: {target}\n"
                    result = str(target)
                else:
                    note = "Gemini 응답을 받았지만 포함된 동영상을 찾지 못했습니다. 전체 응답은 아래에 표시됩니다.\n"
                    result = str(self._find_value(data, {"id", "interaction_id"}) or "")
                record_job("generate", prompt=payload["prompt"], result=result, status="done", details=body[:4000])
                self.ui_queue.put(("gen", note + "Gemini 응답:\n" + json.dumps(data, ensure_ascii=False, indent=2)[:7000], True))
                return
            url = full_url(cfg["api_base_url"], cfg["generate_endpoint"])
            code, body, _ = http_request(url, "POST", app_headers(cfg), payload, cfg["request_timeout"])
            if code not in (200, 201, 202): raise RuntimeError(f"HTTP {code}: {body[:2000]}")
            try: data = json.loads(body)
            except json.JSONDecodeError: data = {"response": body}
            video_url = self._find_value(data, {"video_url", "output_url", "url", "download_url"})
            task_id = self._find_value(data, {"task_id", "job_id", "id"})
            note = ""
            status_url = self._find_value(data, {"status_url", "poll_url"})
            poll_tpl = cfg.get("poll_endpoint", "").strip()
            if not video_url and task_id and (status_url or poll_tpl):
                poll_url = status_url or full_url(cfg["api_base_url"], poll_tpl.replace("{task_id}", urllib.parse.quote(task_id)))
                for attempt in range(int(cfg.get("max_poll_attempts", 45))):
                    time.sleep(max(1, int(cfg.get("poll_interval", 8))))
                    pcode, pbody, _ = http_request(poll_url, "GET", app_headers(cfg), None, cfg["request_timeout"])
                    if pcode != 200: raise RuntimeError(f"작업 상태 확인 HTTP {pcode}: {pbody[:1500]}")
                    try: pdata = json.loads(pbody)
                    except json.JSONDecodeError: pdata = {"response": pbody}
                    video_url = self._find_value(pdata, {"video_url", "output_url", "url", "download_url"})
                    state = self._find_value(pdata, {"status", "state"}).lower()
                    if video_url: data = pdata; break
                    if state in {"failed", "error", "cancelled", "canceled"}: raise RuntimeError(f"동영상 생성 {state}: {pbody[:1500]}")
                    self.ui_queue.put(("gen_progress", f"동영상 생성 대기 중… {attempt + 1}/{cfg.get('max_poll_attempts', 45)} — 상태: {state or '처리 중'}", True))
                else: raise RuntimeError("대기 시간이 초과되었습니다. 서비스 대시보드에서 작업을 확인하세요.")
            if not video_url and task_id:
                note = f"API가 작업을 접수했습니다: {task_id}. 공급자 대시보드에서 결과를 확인하세요.\n"
            elif video_url:
                outdir = Path(cfg.get("output_dir") or BASE_DIR / "output"); outdir.mkdir(parents=True, exist_ok=True)
                target = outdir / f"video_{datetime.now():%Y%m%d_%H%M%S}.mp4"
                if video_url.startswith(("http://", "https://")):
                    req = urllib.request.Request(video_url, headers=app_headers(cfg))
                    with urllib.request.urlopen(req, timeout=cfg["request_timeout"]) as r: target.write_bytes(r.read())
                    note = f"동영상을 다운로드했습니다: {target}\n"
                elif Path(video_url).exists():
                    shutil.copy2(video_url, target); note = f"동영상을 복사했습니다: {target}\n"
                else: note = f"동영상 URL: {video_url}\n"
            record_job("generate", prompt=payload["prompt"], result=str(video_url or task_id or ""), status="done", details=body[:4000])
            self.ui_queue.put(("gen", note + "API 응답:\n" + json.dumps(data, ensure_ascii=False, indent=2)[:7000], True))
        except Exception as exc:
            record_job("generate", prompt=payload["prompt"], status="error", details=str(exc))
            self.ui_queue.put(("gen", f"Tạo video thất bại:\n{exc}", False))

    @staticmethod
    def _find_value(value, keys):
        if isinstance(value, dict):
            for key, item in value.items():
                if key.lower() in keys and isinstance(item, (str, int)): return str(item)
            for item in value.values():
                found = VideoStudio._find_value(item, keys)
                if found: return found
        elif isinstance(value, list):
            for item in value:
                found = VideoStudio._find_value(item, keys)
                if found: return found
        return ""

    @staticmethod
    def _find_gemini_video(value):
        if isinstance(value, dict):
            output_video = value.get("output_video")
            if isinstance(output_video, dict) and isinstance(output_video.get("data"), str):
                return output_video["data"]
            if value.get("type") == "video" and isinstance(value.get("data"), str):
                return value["data"]
            for item in value.values():
                found = VideoStudio._find_gemini_video(item)
                if found: return found
        elif isinstance(value, list):
            for item in value:
                found = VideoStudio._find_gemini_video(item)
                if found: return found
        return ""

    def start_split(self):
        source = Path(self.source_video.get())
        ffmpeg = get_ffmpeg()
        if not source.is_file(): messagebox.showwarning("동영상 선택", "원본 동영상을 선택하세요."); return
        if not ffmpeg: messagebox.showerror("FFmpeg 누락", "동영상을 자르려면 FFmpeg를 설치하고 PATH에 추가하세요."); return
        try: seconds = max(1, int(self.chunk_seconds.get()))
        except ValueError: messagebox.showerror("잘못된 값", "클립 길이는 정수여야 합니다."); return
        outdir = Path(self.output_dir.get() or BASE_DIR / "output") / f"{source.stem}_segments"; outdir.mkdir(parents=True, exist_ok=True)
        self._set_text(self.edit_log, f"동영상을 자르는 중… 저장 위치: {outdir}\n")
        threading.Thread(target=self._split_worker, args=(str(source), seconds, str(outdir), ffmpeg), daemon=True).start()

    def _split_worker(self, source, seconds, outdir, ffmpeg):
        try:
            pattern = str(Path(outdir) / "segment_%03d.mp4")
            ffmpeg_run([ffmpeg, "-y", "-i", source, "-map", "0", "-c", "copy", "-f", "segment", "-segment_time", str(seconds), "-reset_timestamps", "1", pattern])
            files = sorted(Path(outdir).glob("segment_*.mp4"))
            record_job("split", source=source, result=outdir, details=f"{len(files)}개 클립, 클립당 {seconds}초")
            self.ui_queue.put(("segments", [str(x) for x in files], True))
            self.ui_queue.put(("edit", f"✅ 동영상 클립 {len(files)}개를 만들었습니다:\n{outdir}\n" + "\n".join(x.name for x in files), True))
        except Exception as exc:
            record_job("split", source=source, status="error", details=str(exc)); self.ui_queue.put(("edit", f"❌ 동영상 자르기 실패:\n{exc}", False))

    def start_dub(self):
        source, voice = Path(self.source_video.get()), Path(self.voice_file.get())
        ffmpeg = get_ffmpeg()
        if not source.is_file() or not voice.is_file(): messagebox.showwarning("파일 누락", "원본 동영상과 음성 파일을 선택하세요."); return
        if not ffmpeg: messagebox.showerror("FFmpeg 누락", "오디오를 처리하려면 FFmpeg를 설치하고 PATH에 추가하세요."); return
        outdir = Path(self.output_dir.get() or BASE_DIR / "output"); outdir.mkdir(parents=True, exist_ok=True)
        target = outdir / f"{source.stem}_dubbed_{datetime.now():%Y%m%d_%H%M%S}.mp4"
        self._set_text(self.edit_log, f"더빙 중… 출력 파일: {target}\n")
        threading.Thread(target=self._dub_worker, args=(str(source), str(voice), str(target), ffmpeg, self.original_vol.get()/100, self.voice_vol.get()/100, self.pitch.get()), daemon=True).start()

    def _dub_worker(self, source, voice, target, ffmpeg, orig, vocal, semitones):
        try:
            rate = 2 ** (semitones / 12)
            pitch_filter = f",asetrate=44100*{rate:.6f},aresample=44100,atempo={1/rate:.6f}" if abs(semitones) > .05 else ""
            probe = shutil.which("ffprobe")
            has_original_audio = False
            if probe:
                p = subprocess.run([probe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", source], capture_output=True, text=True)
                has_original_audio = bool(p.stdout.strip())
            voice_filter = f"[1:a]volume={vocal:.3f}{pitch_filter},apad[voice]"
            if has_original_audio:
                filt = f"[0:a]volume={orig:.3f}[original];{voice_filter};[original][voice]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            else:
                filt = f"{voice_filter};[voice]anull[aout]"
            ffmpeg_run([ffmpeg, "-y", "-i", source, "-i", voice, "-filter_complex", filt, "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-shortest", target])
            record_job("dub", source=source, result=target, details=f"원본 볼륨 {orig:.2f}, 더빙 볼륨 {vocal:.2f}, 피치 {semitones:.1f}")
            self.ui_queue.put(("edit", f"✅ 더빙 동영상을 내보냈습니다:\n{target}", True))
        except Exception as exc:
            record_job("dub", source=source, result=target, status="error", details=str(exc)); self.ui_queue.put(("edit", f"❌ 더빙 실패:\n{exc}", False))

    def _poll_ui(self):
        try:
            while True:
                kind, message, ok = self.ui_queue.get_nowait()
                if kind == "api":
                    self.api_result.set(message); self.check_button.configure(state="normal")
                elif kind == "gen":
                    self._set_text(self.gen_output, message); self.gen_button.configure(state="normal")
                elif kind == "gen_progress":
                    self._set_text(self.gen_output, message)
                elif kind == "segments":
                    self.segment_combo["values"] = message
                    if message: self.segment_pick.set(message[0])
                else: self._set_text(self.edit_log, message)
                self.status.set("완료" if ok else "오류 — 탭에서 자세한 내용을 확인하세요")
        except queue.Empty: pass
        self.after(120, self._poll_ui)

    @staticmethod
    def _set_text(widget, value):
        widget.configure(state="normal"); widget.delete("1.0", "end"); widget.insert("1.0", value); widget.configure(state="disabled")


if __name__ == "__main__":
    ensure_database()
    VideoStudio().mainloop()
