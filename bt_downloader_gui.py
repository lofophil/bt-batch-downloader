#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BT 批量下载器 (GUI 版)
======================
* 添加 .torrent 文件 / 磁力链接 -> 点击开始下载
* 最多 30 个种子同时下载
* 下载不限速，上传限额可调（默认 500 KB/s），完成后立即停止做种
* 实时显示：进度 / 已下载 / 剩余大小 / 速度 / 剩余时间 / 已用时

依赖: pip install libtorrent
可选: pip install tkinterdnd2     (装了才能拖拽文件到窗口)
打包: 见同目录 build.bat
"""

import os
import sys
import time
import queue
import shutil
import threading
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import libtorrent as lt

# 可选：拖拽支持
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    HAS_DND = True
except Exception:
    HAS_DND = False

APP_NAME = "BT 批量下载器"
MAX_CONCURRENT = 30                  # 并发上限（界面里可调 1~30）


# ============================ 工具函数 ============================

def app_dir() -> Path:
    """程序所在目录。打包成 exe 后取 exe 的位置，而不是临时解压目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def human(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def human_mb(n: float) -> str:
    """统一按 MB 显示，超过 1024MB 转 GB。"""
    mb = n / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.1f} MB"


def fmt_time(sec) -> str:
    if sec is None or sec < 0 or sec == float("inf"):
        return "--:--"
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 99:
        return "> 99h"
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def bar(progress: float, width: int = 12) -> str:
    filled = int(progress * width)
    return "█" * filled + "░" * (width - filled)


STATE_NAME = {
    lt.torrent_status.states.checking_files:       "校验文件",
    lt.torrent_status.states.downloading_metadata: "获取元数据",
    lt.torrent_status.states.downloading:          "下载中",
    lt.torrent_status.states.finished:             "已完成",
    lt.torrent_status.states.seeding:              "做种中",
    lt.torrent_status.states.checking_resume_data: "校验续传",
}

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".ts", ".mov", ".wmv", ".flv",
             ".m4v", ".rmvb", ".mpg", ".mpeg", ".webm"}


# ============================ 下载引擎 ============================

class Engine(threading.Thread):
    """后台线程：独占 libtorrent session，通过队列和界面通信。"""

    def __init__(self, save_dir: Path, state_dir: Path):
        super().__init__(daemon=True)
        self.save_dir = save_dir
        self.state_dir = state_dir
        self.cmds = queue.Queue()
        self.logs = queue.Queue()
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()

        self.ses = None
        self.handles = {}            # ih -> torrent_handle
        self.records = {}            # ih -> dict (界面显示的数据源)
        self.order = []              # ih 顺序，保证表格不乱跳
        self._pending_stop = set()

        # 运行参数
        self.max_active = 5
        self.upload_limit = 500 * 1024
        self.video_only = False

    # ---------- 对外接口（界面线程调用） ----------
    def submit(self, *cmd):
        self.cmds.put(cmd)

    def snapshot(self):
        with self._lock:
            return [dict(self.records[ih]) for ih in self.order if ih in self.records]

    def stop(self):
        self._stop_evt.set()

    def log(self, msg):
        self.logs.put(f"{time.strftime('%H:%M:%S')}  {msg}")

    # ---------- session ----------
    def _build_session(self):
        settings = {
            "user_agent": f"python-libtorrent/{lt.__version__}",
            "listen_interfaces": "0.0.0.0:6881,[::]:6881",
            "alert_mask": (lt.alert_category.error | lt.alert_category.status
                           | lt.alert_category.storage | lt.alert_category.tracker),
            # 扩大 peer 来源，提高下载速度
            "enable_dht": True,
            "enable_lsd": True,
            "enable_upnp": True,
            "enable_natpmp": True,
            "announce_to_all_trackers": True,
            "announce_to_all_tiers": True,
            # 速度
            "download_rate_limit": 0,            # 0 = 不限速
            "upload_rate_limit": self.upload_limit,
            "connections_limit": 2000,
            "active_downloads": self.max_active,
            "active_limit": self.max_active + 5,
            "active_seeds": 0,                   # 不给做种任务名额
            "seed_time_limit": 0,
            "share_ratio_limit": 0,
            "aio_threads": 12,
        }
        ses = lt.session(settings)
        for node in [("router.bittorrent.com", 6881),
                     ("dht.transmissionbt.com", 6881),
                     ("router.utorrent.com", 6881),
                     ("dht.libtorrent.org", 25401)]:
            ses.add_dht_node(node)
        return ses

    def _apply_settings(self, max_active, upload_limit, video_only):
        self.max_active = max_active
        self.upload_limit = upload_limit
        self.video_only = video_only
        if self.ses:
            self.ses.apply_settings({
                "active_downloads": max_active,
                "active_limit": max_active + 5,
                "upload_rate_limit": upload_limit,
            })
            for h in self.handles.values():
                if h.is_valid():
                    h.set_upload_limit(upload_limit)
        self.log(f"设置已应用：并发 {max_active}，上传上限 {human(upload_limit)}/s")

    # ---------- 添加任务 ----------
    def _add(self, source: str):
        src = str(source).strip()
        try:
            if src.lower().startswith("magnet:"):
                atp = lt.parse_magnet_uri(src)
                display = src[:60] + "..."
            else:
                p = Path(src)
                ti = lt.torrent_info(str(p))
                ih = str(ti.info_hashes().get_best())
                rf = self.state_dir / f"{ih}.resume"
                if rf.exists():
                    atp = lt.read_resume_data(rf.read_bytes())
                    self.log(f"恢复断点：{p.name}")
                else:
                    atp = lt.add_torrent_params()
                atp.ti = ti
                display = p.name

            atp.save_path = str(self.save_dir)
            atp.flags |= lt.torrent_flags.auto_managed
            atp.flags &= ~lt.torrent_flags.paused
            atp.flags &= ~lt.torrent_flags.share_mode
            atp.flags &= ~lt.torrent_flags.super_seeding

            h = self.ses.add_torrent(atp)
            h.set_upload_limit(self.upload_limit)
            h.set_download_limit(0)

            st = h.status()
            ih = str(st.info_hashes.get_best())
            if ih in self.records:
                self.log(f"已存在，跳过：{display}")
                return

            self.handles[ih] = h
            with self._lock:
                self.order.append(ih)
                self.records[ih] = {
                    "ih": ih, "name": st.name or display, "size": 0, "done": 0,
                    "remain": 0, "progress": 0.0, "dl": 0, "ul": 0, "peers": 0,
                    "eta": None, "added": time.time(), "elapsed": 0,
                    "state": "排队中", "done_flag": False,
                }
            if h.torrent_file():
                self._filter_files(h)
            self.log(f"已添加：{st.name or display}")
        except Exception as e:
            self.log(f"添加失败 {os.path.basename(src)}：{e}")

    def _filter_files(self, h):
        if not self.video_only or not h.torrent_file():
            return
        fs = h.torrent_file().files()
        prios = [4 if Path(fs.file_path(i)).suffix.lower() in VIDEO_EXT else 0
                 for i in range(fs.num_files())]
        if any(prios):
            h.prioritize_files(prios)
            self.log(f"仅下载视频文件：保留 {sum(1 for p in prios if p)}/{len(prios)} 个")

    # ---------- 任务控制 ----------
    def _pause(self, ih):
        h = self.handles.get(ih)
        if h and h.is_valid():
            h.unset_flags(lt.torrent_flags.auto_managed)
            h.pause()
            with self._lock:
                if ih in self.records:
                    self.records[ih]["state"] = "已暂停"

    def _resume(self, ih):
        h = self.handles.get(ih)
        if h and h.is_valid():
            h.set_flags(lt.torrent_flags.auto_managed)
            h.resume()

    def _remove(self, ih, delete_files=False):
        h = self.handles.pop(ih, None)
        if h and h.is_valid():
            flag = lt.session.delete_files if delete_files else 0
            self.ses.remove_torrent(h, flag)
        with self._lock:
            self.records.pop(ih, None)
            if ih in self.order:
                self.order.remove(ih)
        rf = self.state_dir / f"{ih}.resume"
        if rf.exists():
            try:
                rf.unlink()
            except OSError:
                pass

    def _stop_seeding(self, h):
        """真正的"不上传"：完成后把任务移出 session，文件保留在磁盘。"""
        if not h.is_valid():
            return
        ih = str(h.status().info_hashes.get_best())
        self.ses.remove_torrent(h)          # 不传 delete_files
        self.handles.pop(ih, None)
        with self._lock:
            if ih in self.records:
                r = self.records[ih]
                r.update(state="已完成 (已停止做种)", dl=0, ul=0, peers=0,
                         progress=1.0, remain=0, done=r["size"], eta=0,
                         done_flag=True)

    # ---------- 主循环 ----------
    def run(self):
        self.ses = self._build_session()
        self.log(f"引擎已启动 (libtorrent {lt.__version__})")
        while not self._stop_evt.is_set():
            self._drain_cmds()
            try:
                self.ses.post_torrent_updates()
            except Exception:
                pass
            self._handle_alerts()
            self._tick_elapsed()
            time.sleep(0.6)
        self._shutdown()

    def _drain_cmds(self):
        while True:
            try:
                cmd = self.cmds.get_nowait()
            except queue.Empty:
                return
            op, args = cmd[0], cmd[1:]
            try:
                {"add": self._add, "pause": self._pause, "resume": self._resume,
                 "remove": self._remove, "settings": self._apply_settings}[op](*args)
            except Exception as e:
                self.log(f"命令 {op} 出错：{e}")

    def _handle_alerts(self):
        for a in self.ses.pop_alerts():
            if isinstance(a, lt.state_update_alert):
                self._update(a.status)
            elif isinstance(a, lt.torrent_finished_alert):
                h = a.handle
                name = h.status().name
                self.log(f"下载完成：{name}")
                self._pending_stop.add(str(h.status().info_hashes.get_best()))
                h.save_resume_data(lt.save_resume_flags_t.only_if_modified)
            elif isinstance(a, lt.metadata_received_alert):
                self._filter_files(a.handle)
            elif isinstance(a, lt.save_resume_data_alert):
                self._save_resume(a)
            elif isinstance(a, lt.save_resume_data_failed_alert):
                ih = str(a.handle.status().info_hashes.get_best())
                if ih in self._pending_stop:
                    self._pending_stop.discard(ih)
                    self._stop_seeding(a.handle)
            elif isinstance(a, (lt.torrent_error_alert, lt.file_error_alert)):
                self.log(f"错误：{a.message()}")

    def _save_resume(self, a):
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            ih = str(a.handle.status().info_hashes.get_best())
            (self.state_dir / f"{ih}.resume").write_bytes(
                lt.write_resume_data_buf(a.params))
            if ih in self._pending_stop:
                self._pending_stop.discard(ih)
                self._stop_seeding(a.handle)
        except Exception as e:
            self.log(f"保存续传数据失败：{e}")

    def _update(self, statuses):
        now = time.time()
        with self._lock:
            for s in statuses:
                ih = str(s.info_hashes.get_best())
                r = self.records.get(ih)
                if r is None or r["done_flag"]:
                    continue
                size = s.total_wanted or 0
                done = s.total_wanted_done or 0
                remain = max(size - done, 0)
                rate = s.download_payload_rate
                r.update(
                    name=s.name or r["name"],
                    size=size, done=done, remain=remain,
                    progress=s.progress,
                    dl=rate, ul=s.upload_payload_rate,
                    peers=s.num_peers,
                    eta=(remain / rate) if rate > 0 else None,
                    elapsed=now - r["added"],
                    state=("已暂停" if r["state"] == "已暂停"
                           else STATE_NAME.get(s.state, str(s.state))),
                )

    def _tick_elapsed(self):
        now = time.time()
        with self._lock:
            for r in self.records.values():
                if not r["done_flag"]:
                    r["elapsed"] = now - r["added"]

    def _shutdown(self):
        self.log("正在保存进度…")
        for h in list(self.handles.values()):
            if h.is_valid() and h.status().has_metadata:
                try:
                    h.save_resume_data(lt.save_resume_flags_t.only_if_modified)
                except Exception:
                    pass
        deadline = time.time() + 8
        while time.time() < deadline:
            alerts = self.ses.pop_alerts()
            if not alerts:
                time.sleep(0.2)
                continue
            for a in alerts:
                if isinstance(a, lt.save_resume_data_alert):
                    try:
                        ih = str(a.handle.status().info_hashes.get_best())
                        self.state_dir.mkdir(parents=True, exist_ok=True)
                        (self.state_dir / f"{ih}.resume").write_bytes(
                            lt.write_resume_data_buf(a.params))
                    except Exception:
                        pass


# ============================ 图形界面 ============================

COLUMNS = [
    ("name",     "种子名称",   260, "w"),
    ("size",     "总大小",      90, "e"),
    ("bar",      "进度",       130, "w"),
    ("pct",      "百分比",      70, "e"),
    ("done",     "已下载",      90, "e"),
    ("remain",   "剩余",        90, "e"),
    ("dl",       "下载速度",    95, "e"),
    ("ul",       "上传",        85, "e"),
    ("peers",    "连接",        50, "e"),
    ("eta",      "剩余时间",    85, "e"),
    ("elapsed",  "已用时",      85, "e"),
    ("state",    "状态",       150, "w"),
]


class App:
    def __init__(self, root):
        self.root = root
        self.base = app_dir()
        self.save_dir = tk.StringVar(value=str(self.base))
        self.max_active = tk.IntVar(value=5)
        self.up_limit_kb = tk.IntVar(value=500)
        self.video_only = tk.BooleanVar(value=False)
        self.pending = []                 # 待添加列表

        root.title(APP_NAME)
        root.geometry("1280x760")
        root.minsize(1000, 600)

        self._build_ui()

        self.engine = Engine(Path(self.save_dir.get()),
                             Path(self.save_dir.get()) / ".resume")
        self.engine.start()
        self._apply_settings(silent=True)

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(700, self._refresh)

    # ---------------- 布局 ----------------
    def _build_ui(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Treeview", rowheight=26, font=("Microsoft YaHei UI", 9))
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))

        # ---- 顶部：设置 ----
        top = ttk.LabelFrame(self.root, text=" 下载设置 ", padding=8)
        top.pack(fill="x", padx=10, pady=(10, 6))

        ttk.Label(top, text="保存目录：").grid(row=0, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.save_dir, width=62).grid(row=0, column=1, padx=4)
        ttk.Button(top, text="浏览…", command=self._pick_dir, width=8)\
            .grid(row=0, column=2, padx=(0, 16))

        ttk.Label(top, text="同时下载：").grid(row=0, column=3, sticky="e")
        ttk.Spinbox(top, from_=1, to=MAX_CONCURRENT, textvariable=self.max_active,
                    width=5).grid(row=0, column=4)
        ttk.Label(top, text=f"个 (上限{MAX_CONCURRENT})").grid(row=0, column=5, padx=(2, 16))

        ttk.Label(top, text="上传上限：").grid(row=0, column=6, sticky="e")
        ttk.Spinbox(top, from_=0, to=100000, increment=50,
                    textvariable=self.up_limit_kb, width=7).grid(row=0, column=7)
        ttk.Label(top, text="KB/s").grid(row=0, column=8, padx=(2, 16))

        ttk.Checkbutton(top, text="只下载视频文件", variable=self.video_only)\
            .grid(row=0, column=9, padx=(0, 12))
        ttk.Button(top, text="应用设置", command=self._apply_settings)\
            .grid(row=0, column=10)

        # ---- 中部：添加区 ----
        mid = ttk.LabelFrame(self.root, text=" 添加种子 ", padding=8)
        mid.pack(fill="x", padx=10, pady=6)

        drop_txt = ("把 .torrent 文件拖到这里\n（或点右侧按钮选择）"
                    if HAS_DND else
                    "点击右侧「选择种子文件」添加\n（安装 tkinterdnd2 可支持拖拽）")
        self.drop = tk.Label(mid, text=drop_txt, height=4, relief="ridge", bd=2,
                             bg="#f4f6f8", fg="#5a6570",
                             font=("Microsoft YaHei UI", 10))
        self.drop.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        mid.columnconfigure(0, weight=3)

        self.pend_list = tk.Listbox(mid, height=4, font=("Microsoft YaHei UI", 9))
        self.pend_list.grid(row=0, column=1, sticky="nsew", padx=(0, 8))
        mid.columnconfigure(1, weight=4)

        btns = ttk.Frame(mid)
        btns.grid(row=0, column=2, sticky="ns")
        ttk.Button(btns, text="选择种子文件", width=16, command=self._pick_torrents)\
            .pack(pady=2)
        ttk.Button(btns, text="粘贴磁力链接", width=16, command=self._add_magnet)\
            .pack(pady=2)
        ttk.Button(btns, text="清空待添加", width=16, command=self._clear_pending)\
            .pack(pady=2)
        ttk.Button(btns, text="▶  开始下载", width=16, command=self._start)\
            .pack(pady=(6, 2))

        if HAS_DND:
            self.drop.drop_target_register(DND_FILES)
            self.drop.dnd_bind("<<Drop>>", self._on_drop)

        # ---- 表格 ----
        frame = ttk.Frame(self.root)
        frame.pack(fill="both", expand=True, padx=10, pady=6)

        self.tree = ttk.Treeview(frame, columns=[c[0] for c in COLUMNS],
                                 show="headings", selectmode="extended")
        for key, label, width, anchor in COLUMNS:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, anchor=anchor,
                             stretch=(key == "name"))
        vs = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.tree.tag_configure("done", background="#e8f6ec")
        self.tree.tag_configure("paused", background="#fdf3e3")

        # ---- 底部：操作 + 日志 ----
        bot = ttk.Frame(self.root)
        bot.pack(fill="x", padx=10, pady=(0, 6))
        ttk.Button(bot, text="暂停", width=10, command=lambda: self._act("pause")).pack(side="left", padx=2)
        ttk.Button(bot, text="继续", width=10, command=lambda: self._act("resume")).pack(side="left", padx=2)
        ttk.Button(bot, text="移除任务", width=12, command=lambda: self._act("remove")).pack(side="left", padx=2)
        ttk.Button(bot, text="移除并删文件", width=14, command=lambda: self._act("remove_del")).pack(side="left", padx=2)
        ttk.Button(bot, text="打开下载目录", width=14, command=self._open_dir).pack(side="left", padx=12)

        self.status = ttk.Label(bot, text="就绪", anchor="e")
        self.status.pack(side="right")

        logf = ttk.LabelFrame(self.root, text=" 运行日志 ", padding=4)
        logf.pack(fill="x", padx=10, pady=(0, 10))
        self.logbox = tk.Text(logf, height=5, font=("Consolas", 9),
                              bg="#1e1e1e", fg="#d4d4d4", state="disabled")
        self.logbox.pack(fill="x")

    # ---------------- 交互 ----------------
    def _pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.save_dir.get(), title="选择保存目录")
        if d:
            self.save_dir.set(os.path.normpath(d))
            self._apply_settings()

    def _pick_torrents(self):
        files = filedialog.askopenfilenames(
            title="选择种子文件", filetypes=[("种子文件", "*.torrent"), ("所有文件", "*.*")])
        self._queue_files(files)

    def _on_drop(self, event):
        self._queue_files(self.root.tk.splitlist(event.data))

    def _queue_files(self, files):
        added = 0
        for f in files:
            f = os.path.normpath(str(f).strip("{}"))
            if f.lower().endswith(".torrent") and f not in self.pending:
                self.pending.append(f)
                self.pend_list.insert("end", os.path.basename(f))
                added += 1
        if added:
            self._log(f"待添加 {added} 个种子，点击「开始下载」")

    def _add_magnet(self):
        win = tk.Toplevel(self.root)
        win.title("粘贴磁力链接（每行一个）")
        win.geometry("640x260")
        win.transient(self.root)
        txt = tk.Text(win, font=("Consolas", 9))
        txt.pack(fill="both", expand=True, padx=8, pady=8)

        def ok():
            for line in txt.get("1.0", "end").splitlines():
                line = line.strip()
                if line.lower().startswith("magnet:") and line not in self.pending:
                    self.pending.append(line)
                    self.pend_list.insert("end", line[:70] + "…")
            win.destroy()

        ttk.Button(win, text="确定", command=ok, width=12).pack(pady=(0, 8))

    def _clear_pending(self):
        self.pending.clear()
        self.pend_list.delete(0, "end")

    def _start(self):
        if not self.pending:
            messagebox.showinfo(APP_NAME, "待添加列表是空的，请先选择种子文件或磁力链接。")
            return
        self._apply_settings(silent=True)
        for src in self.pending:
            self.engine.submit("add", src)
        self._log(f"已提交 {len(self.pending)} 个任务")
        self._clear_pending()

    def _apply_settings(self, silent=False):
        d = Path(self.save_dir.get())
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            messagebox.showerror(APP_NAME, f"保存目录不可用：{e}")
            return
        n = max(1, min(MAX_CONCURRENT, int(self.max_active.get() or 5)))
        self.max_active.set(n)
        kb = max(0, int(self.up_limit_kb.get() or 0))
        self.engine.save_dir = d
        self.engine.state_dir = d / ".resume"
        self.engine.submit("settings", n, kb * 1024, bool(self.video_only.get()))

    def _selected_ihs(self):
        return [self.tree.item(i, "tags")[-1] for i in self.tree.selection()
                if self.tree.item(i, "tags")]

    def _act(self, what):
        ihs = self._selected_ihs()
        if not ihs:
            messagebox.showinfo(APP_NAME, "请先在列表中选中任务。")
            return
        if what == "remove_del":
            if not messagebox.askyesno(APP_NAME, f"确定移除 {len(ihs)} 个任务并删除已下载的文件？"):
                return
        for ih in ihs:
            if what == "pause":
                self.engine.submit("pause", ih)
            elif what == "resume":
                self.engine.submit("resume", ih)
            elif what == "remove":
                self.engine.submit("remove", ih, False)
            elif what == "remove_del":
                self.engine.submit("remove", ih, True)

    def _open_dir(self):
        d = self.save_dir.get()
        try:
            if sys.platform == "win32":
                os.startfile(d)
            elif sys.platform == "darwin":
                os.system(f'open "{d}"')
            else:
                os.system(f'xdg-open "{d}"')
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e))

    # ---------------- 刷新 ----------------
    def _refresh(self):
        rows = self.engine.snapshot()
        existing = set(self.tree.get_children(""))
        seen = set()
        tot_dl = tot_ul = 0
        active = 0

        for r in rows:
            iid = r["ih"]
            seen.add(iid)
            tot_dl += r["dl"]
            tot_ul += r["ul"]
            if not r["done_flag"] and r["state"] not in ("已暂停", "排队中"):
                active += 1
            vals = (
                r["name"][:70],
                human_mb(r["size"]) if r["size"] else "—",
                bar(r["progress"]),
                f'{r["progress"] * 100:.1f}%',
                human_mb(r["done"]) if r["size"] else "—",
                human_mb(r["remain"]) if r["size"] else "—",
                f'{human(r["dl"])}/s' if r["dl"] else "—",
                f'{human(r["ul"])}/s' if r["ul"] else "—",
                r["peers"] or "—",
                "完成" if r["done_flag"] else fmt_time(r["eta"]),
                fmt_time(r["elapsed"]),
                r["state"],
            )
            tag = "done" if r["done_flag"] else ("paused" if r["state"] == "已暂停" else "")
            tags = (tag, iid) if tag else ("", iid)
            if iid in existing:
                self.tree.item(iid, values=vals, tags=tags)
            else:
                self.tree.insert("", "end", iid=iid, values=vals, tags=tags)

        for iid in existing - seen:
            self.tree.delete(iid)

        self.status.config(
            text=f"任务 {len(rows)} 个 ｜ 活跃 {active} ｜ "
                 f"总下载 {human(tot_dl)}/s ｜ 总上传 {human(tot_ul)}/s")

        while True:
            try:
                self._log(self.engine.logs.get_nowait(), raw=True)
            except queue.Empty:
                break

        self.root.after(700, self._refresh)

    def _log(self, msg, raw=False):
        line = msg if raw else f"{time.strftime('%H:%M:%S')}  {msg}"
        self.logbox.config(state="normal")
        self.logbox.insert("end", line + "\n")
        if int(self.logbox.index("end-1c").split(".")[0]) > 400:
            self.logbox.delete("1.0", "100.0")
        self.logbox.see("end")
        self.logbox.config(state="disabled")

    def on_close(self):
        if not messagebox.askokcancel(APP_NAME, "确定退出？未完成的任务进度会被保存。"):
            return
        self.status.config(text="正在保存进度，请稍候…")
        self.root.update_idletasks()
        self.engine.stop()
        self.engine.join(timeout=12)
        self.root.destroy()


def main():
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
