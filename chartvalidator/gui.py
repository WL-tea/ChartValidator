from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from tkinterdnd2 import DND_FILES, TkinterDnD

from .catalog import Catalog, aliases, labels, normalized
from .metadata import Field, FieldPath, field_name
from .pipeline import Result, process_song


INK = "#16283D"
MUTED = "#52657C"
GROUND = "#EAF0F7"
PAPER = "#FFFFFF"
ACCENT = "#007166"
ERROR = "#A82043"
WARNING = "#815000"
BODY = ("Microsoft YaHei UI", 10)
CAPTION = ("Microsoft YaHei UI", 9)
STATUSES = {
    "queued": "待处理", "busy": "处理中", "success": "成功", "warning": "成功，有报警",
    "choose": "待选曲目", "pending": "待补信息", "failed": "失败",
}


def settings_path() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / "ChartValidator" / "settings.json"


def load_destination() -> str:
    try:
        settings = json.loads(settings_path().read_text(encoding="utf-8"))
        value = settings.get("destination") if isinstance(settings, dict) else None
        if isinstance(value, str) and Path(value).is_absolute() and Path(value).is_dir():
            return value
    except (OSError, ValueError):
        pass
    return ""


def save_destination(destination: Path):
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"destination": str(destination.absolute())}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@dataclass
class Job:
    source: Path
    status: str = "queued"
    result: Result | None = None
    destination: Path | None = None
    format: str = "folder"
    edits: dict = field(default_factory=dict)
    catalog: Catalog | None = None
    catalog_index: int | None = None
    default_taps: bool = False


def form_value(field: Field, text: str):
    match field.kind:
        case "text":
            return text
        case "int":
            return int(text)
        case "number":
            return float(text)
        case "bool":
            if text in ("true", "false"):
                return text == "true"
            raise ValueError("请选择 true 或 false。")
        case _:
            return json.loads(text)


class FieldEditor(tk.Toplevel):
    def __init__(self, parent, result: Result, save):
        super().__init__(parent)
        self.title(f"补充曲目信息 · {result.title}")
        self.transient(parent)
        self.geometry("650x470")
        self.minsize(510, 330)
        self.configure(background=PAPER)
        self.values: dict[FieldPath, tk.StringVar] = {}
        self.result = result
        self.save = save

        heading = ttk.Frame(self, style="Paper.TFrame", padding=(24, 20, 24, 10))
        heading.pack(fill="x")
        ttk.Label(heading, text=result.title, style="Section.TLabel").pack(anchor="w")
        ttk.Label(heading, text="补齐下列字段后重新整理这首曲目。", style="PaperMuted.TLabel").pack(anchor="w", pady=(4, 0))
        footer = ttk.Frame(self, style="Paper.TFrame", padding=(24, 12))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="取消", command=self.destroy).pack(side="right")
        self.save_button = ttk.Button(footer, text="保存并重新整理", style="Accent.TButton", command=self.submit)
        self.save_button.pack(side="right", padx=(0, 8))

        body = ttk.Frame(self, style="Paper.TFrame", padding=(24, 0, 20, 0))
        body.pack(fill="both", expand=True)
        canvas = tk.Canvas(body, background=PAPER, highlightthickness=0)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        form = ttk.Frame(canvas, style="Paper.TFrame", padding=(0, 2, 12, 8))
        canvas_form = canvas.create_window(0, 0, anchor="nw", window=form)
        form.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(canvas_form, width=event.width))
        self.bind("<MouseWheel>", lambda event: canvas.yview_scroll(-int(event.delta / 120), "units"))
        first = None
        for field in result.fields:
            ttk.Label(form, text=field_name(field.path), style="Field.TLabel").pack(anchor="w", pady=(7, 1))
            ttk.Label(form, text=field.reason, style="PaperMuted.TLabel", wraplength=460).pack(anchor="w", pady=(0, 4))
            initial = field.value if isinstance(field.value, str) else ""
            if field.value is not None and not isinstance(field.value, str):
                initial = json.dumps(field.value, ensure_ascii=False)
            if field.kind == "json" and isinstance(field.value, str):
                initial = json.dumps(field.value, ensure_ascii=False)
            value = tk.StringVar(self, value=initial)
            self.values[field.path] = value
            if field.kind == "bool":
                entry = ttk.Combobox(form, state="readonly", values=("true", "false"), textvariable=value)
            else:
                entry = ttk.Entry(form, textvariable=value)
            entry.pack(fill="x", pady=(0, 7), ipady=3)
            first = first or entry
        if first:
            first.focus_set()
        self.bind("<Escape>", lambda _: self.destroy())
        self.grab_set()

    def submit(self):
        edits = {}
        for field in self.result.fields:
            try:
                edits[field.path] = form_value(field, self.values[field.path].get())
            except (ValueError, OverflowError):
                messagebox.showerror("请检查字段", f"{field_name(field.path)}\n{field.reason}", parent=self)
                return
        self.save(edits)
        self.destroy()


class SongPicker(tk.Toplevel):
    def __init__(self, parent, job: Job, save):
        super().__init__(parent)
        self.title(f"从曲包选择曲目 · {job.catalog.name}")
        self.transient(parent)
        self.geometry("800x540")
        self.minsize(560, 350)
        self.job = job
        self.save = save
        body = ttk.Frame(self, style="Paper.TFrame", padding=18)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=job.source.name, style="Section.TLabel").pack(anchor="w")
        ttk.Label(body, text="按名称相似度排序。可搜索曲目 ID、各语言曲名或作曲，选中后确认。",
                  style="PaperMuted.TLabel").pack(anchor="w", pady=(4, 10))
        self.search = tk.StringVar(self)
        entry = ttk.Entry(body, textvariable=self.search)
        entry.pack(fill="x", ipady=3, pady=(0, 10))
        actions = ttk.Frame(body, style="Paper.TFrame")
        actions.pack(side="bottom", fill="x", pady=(12, 0))
        self.count = ttk.Label(actions, style="PaperMuted.TLabel")
        self.count.pack(side="left")
        ttk.Button(actions, text="取消", command=self.destroy).pack(side="right")
        self.confirm = ttk.Button(actions, text="确认并整理", style="Accent.TButton", command=self.submit)
        self.confirm.pack(side="right", padx=8)
        self.preview = ttk.Label(body, style="PaperMuted.TLabel", wraplength=720, justify="left")
        self.preview.pack(side="bottom", fill="x", pady=(8, 0))
        self.preview.bind("<Configure>", lambda event: self.preview.configure(wraplength=max(300, event.width)))
        self.tree = ttk.Treeview(body, columns=("number", "id", "title", "artist", "bpm"),
                                 show="headings", selectmode="browse")
        for column, label, width in (("number", "序号", 54), ("id", "曲目 ID", 145), ("title", "曲名", 220),
                                     ("artist", "作曲", 170), ("bpm", "BPM", 76)):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, minwidth=45, stretch=column not in ("number", "bpm"))
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.show_preview)
        self.tree.bind("<Double-1>", lambda event: self.submit() if self.tree.identify_row(event.y) else None)
        self.tree.bind("<Return>", lambda _: self.submit())
        self.search.trace_add("write", self.refresh)
        self.bind("<Escape>", lambda _: self.destroy())
        self.refresh()
        entry.focus_set()
        self.grab_set()

    def refresh(self, *_):
        self.tree.delete(*self.tree.get_children())
        self.show_preview()
        query = normalized(self.search.get())
        for index in self.job.result.candidates:
            song = self.job.catalog.songs[index]
            artist = str(song.get("artist", ""))
            searchable = [*labels(song), artist, *aliases(song, "search_artist")]
            if query and not any(query in normalized(value) for value in searchable):
                continue
            titles = song.get("title_localized", "")
            if isinstance(titles, dict):
                titles = " / ".join(dict.fromkeys(v for v in titles.values() if isinstance(v, str)))
            self.tree.insert("", "end", iid=str(index),
                             values=(index + 1, song.get("id", ""), str(titles), artist, song.get("bpm", "")))
        self.count.configure(text=f"共 {len(self.tree.get_children())} 首")

    def show_preview(self, _event=None):
        selected = self.tree.selection()
        self.confirm.state(["!disabled"] if selected else ["disabled"])
        if not selected:
            self.preview.configure(text="选中一首歌，查看完整曲名和难度信息。")
            return
        index = int(selected[0])
        song = self.job.catalog.songs[index]
        levels = {0: "PST", 1: "PRS", 2: "FTR", 3: "BYD", 4: "ETR"}
        ratings = []
        entries = song.get("difficulties")
        for item in entries if isinstance(entries, list) else []:
            if not isinstance(item, dict) or type(item.get("ratingClass")) is not int:
                continue
            level = levels.get(item["ratingClass"], "?")
            plus = "+" if item.get("ratingPlus", item.get("rating_plus")) else ""
            ratings.append(f"{level} {item.get('rating', '?')}{plus}")
        _, identifier, title, artist, _ = self.tree.item(selected[0], "values")
        self.preview.configure(text=f"{identifier}  ·  {title}  ·  {artist}\n{'    '.join(ratings)}")

    def submit(self):
        if selected := self.tree.selection():
            self.save(int(selected[0]))
            self.destroy()


class ChartValidatorWindow:
    def __init__(self, root: TkinterDnD.Tk):
        self.root = root
        self.jobs: dict[str, Job] = {}
        self.requests = Queue()
        self.results = Queue()
        self.closing = False
        self.last_destination = load_destination()
        self.destination = tk.StringVar(root, value=self.last_destination)
        self.output_format = tk.StringVar(root, value="folder")
        self.catalog: Catalog | None = None
        self.use_catalog = tk.BooleanVar(root, value=False)
        self.default_taps = tk.BooleanVar(root, value=False)
        self.catalog_label = tk.StringVar(root, value="仅在单曲缺少可用 songlist 时补充")
        self.summary = tk.StringVar(root)
        self.detail_title = tk.StringVar(root, value="曲目详情")
        self.root.title("ChartValidator · 谱面整理")
        self.root.geometry("1050x730")
        self.root.minsize(790, 560)
        self.root.configure(background=GROUND)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.style()
        self.layout()
        self.update_summary()
        Thread(target=self.worker, daemon=True).start()
        self.root.after(40, self.receive)

    def style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=BODY, foreground=INK)
        style.configure("Ground.TFrame", background=GROUND)
        style.configure("Paper.TFrame", background=PAPER)
        style.configure("Title.TLabel", background=GROUND, foreground=INK, font=("Segoe UI", 25, "bold"))
        style.configure("GroundMuted.TLabel", background=GROUND, foreground=MUTED, font=CAPTION)
        style.configure("PaperMuted.TLabel", background=PAPER, foreground=MUTED, font=CAPTION)
        style.configure("Paper.TLabel", background=PAPER)
        style.configure("Section.TLabel", background=PAPER, foreground=INK, font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("Field.TLabel", background=PAPER, foreground=INK, font=("Consolas", 10, "bold"))
        style.configure("Paper.TRadiobutton", background=PAPER, padding=(1, 3))
        style.configure("Paper.TCheckbutton", background=PAPER, padding=(1, 3))
        style.configure("TButton", padding=(12, 6), background="#E3EAF2", bordercolor="#C7D4E3")
        style.map("TButton", background=[("active", "#D1DEEC")])
        style.configure("Accent.TButton", padding=(12, 6), background=ACCENT, foreground=PAPER, bordercolor=ACCENT)
        style.map("Accent.TButton", background=[("disabled", "#CCD9DE"), ("active", "#005B53")],
                  foreground=[("disabled", "#52657C")])
        style.configure("Treeview", background=PAPER, fieldbackground=PAPER, rowheight=36, borderwidth=0, font=BODY)
        style.configure("Treeview.Heading", font=BODY, background="#E3EAF2", foreground=INK, padding=(8, 7))
        style.map("Treeview", background=[("selected", "#176B68")], foreground=[("selected", PAPER)])

    def layout(self):
        page = ttk.Frame(self.root, style="Ground.TFrame", padding=(24, 18))
        page.pack(fill="both", expand=True)
        masthead = ttk.Frame(page, style="Ground.TFrame")
        masthead.pack(fill="x", pady=(0, 12))
        ttk.Label(masthead, text="ChartValidator", style="Title.TLabel").pack(side="left")
        ttk.Label(masthead, text="Arcaea 官壳 · 单曲整理", style="GroundMuted.TLabel").pack(side="left", padx=(15, 0), pady=(11, 0))

        settings = ttk.Frame(page, style="Paper.TFrame", padding=(14, 10))
        settings.pack(fill="x", pady=(0, 10))
        settings.columnconfigure(1, weight=1)
        ttk.Label(settings, text="输出到", style="Paper.TLabel").grid(row=0, column=0, padx=(0, 9))
        destination = ttk.Entry(settings, textvariable=self.destination)
        destination.grid(row=0, column=1, sticky="ew", ipady=4)
        destination.bind("<Return>", lambda _: self.start_waiting())
        ttk.Button(settings, text="选择目录", command=self.choose_destination).grid(row=0, column=2, padx=(7, 18))
        ttk.Radiobutton(settings, text="文件夹", variable=self.output_format, value="folder", style="Paper.TRadiobutton").grid(row=0, column=3)
        ttk.Radiobutton(settings, text="ZIP", variable=self.output_format, value="zip", style="Paper.TRadiobutton").grid(row=0, column=4, padx=(10, 0))
        pack = ttk.Frame(settings, style="Paper.TFrame")
        pack.grid(row=1, column=0, columnspan=5, sticky="ew", pady=(9, 0))
        ttk.Checkbutton(pack, text="从曲包 songlist 补全单曲", variable=self.use_catalog,
                        command=self.toggle_catalog, style="Paper.TCheckbutton").pack(side="left")
        ttk.Button(pack, text="选择曲包 songlist", command=self.choose_catalog).pack(side="right")
        ttk.Label(pack, textvariable=self.catalog_label, style="PaperMuted.TLabel", width=1).pack(
            side="left", fill="x", expand=True, padx=12)
        compatibility = ttk.Frame(settings, style="Paper.TFrame")
        compatibility.grid(row=2, column=0, columnspan=5, sticky="ew", pady=(7, 0))
        ttk.Checkbutton(compatibility, text="特殊音效天键转普通天键", variable=self.default_taps,
                        style="Paper.TCheckbutton").pack(side="left")
        ttk.Label(compatibility, text="加载谱面闪退时可尝试。仅移除天键的自定义 WAV 音效。",
                  style="PaperMuted.TLabel").pack(side="left", padx=12)

        drop = tk.Frame(page, bg="#DBF1EE", highlightbackground="#A3CDC7", highlightthickness=1, padx=15, pady=13)
        drop.pack(fill="x", pady=(0, 12))
        cue = tk.Frame(drop, bg=ACCENT, width=4, height=38)
        cue.pack(side="left", padx=(0, 13))
        prompt = tk.Label(drop, text="拖入 ZIP 或曲目文件夹", background="#DBF1EE", foreground="#075950",
                          font=("Microsoft YaHei UI", 13, "bold"), pady=4)
        prompt.pack(side="left")
        for widget in (drop, cue, prompt):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", self.on_drop)
        ttk.Button(drop, text="添加文件夹", command=self.choose_folder).pack(side="right")
        ttk.Button(drop, text="添加文件", command=self.choose_files).pack(side="right", padx=8)

        ttk.Label(page, textvariable=self.summary, style="GroundMuted.TLabel").pack(side="bottom", anchor="w", pady=(10, 0))
        panels = ttk.Panedwindow(page, orient="horizontal")
        panels.pack(fill="both", expand=True)
        listing = ttk.Frame(panels, style="Paper.TFrame", padding=(12, 10, 12, 12))
        detail = ttk.Frame(panels, style="Paper.TFrame", padding=(16, 10, 16, 12))
        panels.add(listing, weight=3)
        panels.add(detail, weight=2)
        ttk.Label(listing, text="整理结果", style="Section.TLabel").pack(anchor="w", pady=(0, 7))
        self.tree = ttk.Treeview(listing, columns=("title", "status"), show="headings", selectmode="browse")
        self.tree.heading("title", text="曲目")
        self.tree.heading("status", text="状态")
        self.tree.column("title", width=220, minwidth=130)
        self.tree.column("status", width=120, minwidth=105, stretch=False)
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        for status, color in {"success": ACCENT, "warning": WARNING, "choose": WARNING,
                              "pending": WARNING, "failed": ERROR}.items():
            self.tree.tag_configure(status, foreground=color)
        self.tree.bind("<<TreeviewSelect>>", self.show_selection)
        self.tree.bind("<Double-1>", lambda _: self.activate_selection())
        self.tree.drop_target_register(DND_FILES)
        self.tree.dnd_bind("<<Drop>>", self.on_drop)

        ttk.Label(detail, textvariable=self.detail_title, style="Section.TLabel").pack(anchor="w", pady=(0, 7))
        detail_body = ttk.Frame(detail, style="Paper.TFrame")
        detail_body.pack(fill="both", expand=True)
        self.detail = tk.Text(detail_body, wrap="word", height=5, width=32, borderwidth=0, highlightthickness=0,
                              background=PAPER, foreground=INK, font=BODY, padx=0, pady=4)
        detail_scroll = ttk.Scrollbar(detail_body, orient="vertical", command=self.detail.yview)
        self.detail.configure(yscrollcommand=detail_scroll.set)
        detail_scroll.pack(side="right", fill="y")
        self.detail.pack(fill="both", expand=True)
        actions = ttk.Frame(detail, style="Paper.TFrame")
        actions.pack(fill="x", pady=(6, 0))
        self.fix_button = ttk.Button(actions, text="补充信息", command=self.edit_selection, style="Accent.TButton")
        self.fix_button.pack(side="left")
        self.open_button = ttk.Button(actions, text="查看输出", command=self.open_selection)
        self.open_button.pack(side="left", padx=(8, 0))
        self.show_selection()

    def toggle_catalog(self):
        if self.use_catalog.get() and self.catalog is None:
            self.choose_catalog()

    def choose_catalog(self):
        path = filedialog.askopenfilename(parent=self.root, title="选择曲包 songlist",
                                          filetypes=[("所有文件", "*.*"), ("曲目信息", "*.txt *.json")])
        if path:
            try:
                catalog = Catalog.load(Path(path))
            except (OSError, ValueError) as exc:
                self.catalog = None
                self.catalog_label.set("加载失败，请重新选择曲包 songlist")
                messagebox.showerror("无法读取曲包 songlist", f"{Path(path).name}\n{exc}", parent=self.root)
            else:
                self.catalog = catalog
                self.catalog_label.set(f"{len(catalog.songs)} 首  ·  {catalog.name}  ·  单曲自带信息优先")
                self.use_catalog.set(True)
        if self.catalog is None:
            self.use_catalog.set(False)

    def choose_destination(self):
        current = self.destination.get().strip()
        initial = current if current and Path(current).is_dir() else str(Path.home())
        folder = filedialog.askdirectory(parent=self.root, initialdir=initial, mustexist=True, title="请选择输出目录")
        if folder:
            self.destination.set(folder)
            self.start_waiting()

    def remember_destination(self, destination: Path):
        if self.last_destination and destination == Path(self.last_destination):
            return
        self.last_destination = str(destination.absolute())
        try:
            save_destination(destination)
        except OSError:
            messagebox.showwarning("无法保存设置", "本次仍可整理，下次启动时请重新选择输出目录。", parent=self.root)

    def choose_files(self):
        self.add_inputs(filedialog.askopenfilenames(parent=self.root, filetypes=[("ZIP", "*.zip"), ("所有文件", "*.*")]))

    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self.root)
        if folder:
            self.add_inputs([folder])

    def on_drop(self, event):
        self.add_inputs(self.root.tk.splitlist(event.data))
        return "copy"

    def add_inputs(self, inputs):
        if self.closing:
            return
        first = None
        for item in inputs:
            row = str(len(self.jobs))
            job = Job(Path(item), catalog=self.catalog if self.use_catalog.get() else None,
                      default_taps=self.default_taps.get())
            self.jobs[row] = job
            self.tree.insert("", "end", iid=row, values=(job.source.name, STATUSES[job.status]))
            if first is None:
                first = row
        if first is not None:
            self.tree.selection_set(first)
            self.tree.see(first)
            if self.destination.get().strip():
                self.start_waiting()
            else:
                self.choose_destination()
        self.update_summary()
        self.show_selection()

    def start_waiting(self):
        value = self.destination.get().strip()
        if not value or self.closing:
            return
        destination = Path(value).expanduser()
        if destination.is_dir():
            self.remember_destination(destination)
            self.update_summary()
        elif self.last_destination and destination == Path(self.last_destination):
            self.destination.set("")
            self.update_summary()
            self.choose_destination()
            return
        for row, job in self.jobs.items():
            if job.status == "queued":
                job.destination = destination
                job.format = self.output_format.get()
                self.schedule(row)

    def schedule(self, row):
        job = self.jobs[row]
        job.status = "busy"
        self.tree.set(row, "status", STATUSES[job.status])
        self.requests.put((row, replace(job, edits=job.edits.copy(), result=None)))
        self.update_summary()
        self.show_selection()

    def worker(self):
        while True:
            request = self.requests.get()
            if request is None:
                return
            row, job = request
            try:
                result = process_song(job.source, job.destination, job.format, job.edits, catalog=job.catalog,
                                      catalog_index=job.catalog_index, default_taps=job.default_taps)
            except Exception as exc:
                result = Result("failed", job.source.name, [f"无法整理这首曲目：{exc}"])
            self.results.put((row, result))

    def receive(self):
        while True:
            try:
                row, result = self.results.get_nowait()
            except Empty:
                break
            job = self.jobs[row]
            job.result = result
            job.status = result.status
            job.catalog_index = result.catalog_index
            if result.output and job.destination == Path(self.destination.get().strip()):
                self.remember_destination(job.destination)
            self.tree.item(row, values=(result.title, STATUSES[result.status]), tags=(result.status,))
            self.update_summary()
            if row in self.tree.selection():
                self.show_selection()
        if self.closing and all(job.status != "busy" for job in self.jobs.values()):
            self.root.destroy()
        else:
            self.root.after(40, self.receive)

    def update_summary(self):
        if self.closing:
            self.summary.set("正在完成已开始的整理，完成后关闭窗口。")
            return
        counts = {}
        for job in self.jobs.values():
            counts[job.status] = counts.get(job.status, 0) + 1
        if not counts:
            text = "等待添加曲目" if self.destination.get().strip() else "请选择输出目录，再添加曲目。"
        else:
            text = "  ·  ".join(f"{STATUSES[status]} {counts[status]}" for status in STATUSES if status in counts)
            if "queued" in counts:
                text += "   选择输出目录后开始整理"
        self.summary.set(text)

    def selected_row(self):
        return next(iter(self.tree.selection()), None)

    def show_selection(self, _event=None):
        job = self.jobs.get(self.selected_row())
        result = job.result if job and job.status != "busy" else None
        self.detail_title.set(result.title if result else "曲目详情")
        self.fix_button.configure(text="选择曲目" if result and result.status == "choose" else "补充信息")
        self.fix_button.state(["!disabled"] if result and result.status in ("pending", "choose") else ["disabled"])
        self.open_button.state(["!disabled"] if result and result.output else ["disabled"])
        texts = []
        if job:
            texts.extend([STATUSES[job.status], f"输入  {job.source}"])
        if result:
            if job.catalog and result.catalog_index is not None:
                texts.append(f"从 {job.catalog.name} 第 {result.catalog_index + 1} 项生成单曲 songlist，"
                             "已将 set 设为 base、purchase 设为空字符串。")
            elif job.catalog and result.status == "choose":
                texts.append(f"曲包  {job.catalog.name}  ·  {len(job.catalog.songs)} 首")
            elif job.catalog and result.metadata:
                texts.append("已使用单曲自带的 songlist。")
            if result.output:
                texts.append(f"输出  {result.output}")
                for level, count in sorted(result.converted_taps.items()):
                    texts.append(f"{level}.aff  已将 {count} 个特殊音效天键转为普通天键。")
                if job.default_taps and not result.converted_taps:
                    texts.append("未发现使用自定义 WAV 音效的天键，谱面保持原样。")
            if result.metadata:
                labels = {"id": "曲目 ID", "artist": "作曲", "bpm": "BPM", "version": "版本"}
                texts.extend(
                    f"{label}  {result.metadata[key]}" for key, label in labels.items() if key in result.metadata
                )
            texts.extend(f"• {message}" for message in result.messages)
            texts.extend(f"• {field_name(field.path)}  {field.reason}" for field in result.fields)
            if result.sources:
                texts.append("字段来源")
                for path, source in sorted(result.sources.items(), key=lambda item: field_name(item[0])):
                    value = result.metadata
                    try:
                        for part in path:
                            value = value[part]
                    except (KeyError, IndexError, TypeError):
                        continue
                    texts.append(f"{field_name(path)}  {value!r}  ·  {source}")
        if not texts:
            texts.append("选中整理结果，查看文件路径、报警或待补信息。")
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", "\n\n".join(texts))
        self.detail.configure(state="disabled")

    def open_editor(self, row):
        job = self.jobs[row]
        if self.closing:
            return None
        if job.status == "choose":
            def choose(index):
                job.catalog_index = index
                self.schedule(row)

            return SongPicker(self.root, job, choose)
        if job.status != "pending":
            return None

        def save(edits):
            job.edits.update(edits)
            self.schedule(row)

        return FieldEditor(self.root, job.result, save)

    def edit_selection(self):
        if (row := self.selected_row()) is not None:
            self.open_editor(row)

    def activate_selection(self):
        row = self.selected_row()
        if row is not None and self.jobs[row].status in ("choose", "pending"):
            self.open_editor(row)
        else:
            self.open_selection()

    def open_selection(self):
        job = self.jobs.get(self.selected_row())
        if not job or job.status == "busy" or not job.result or not job.result.output:
            return
        path = job.result.output
        try:
            if path.is_dir():
                os.startfile(path)
            else:
                subprocess.Popen(["explorer.exe", f"/select,{path}"])
        except OSError as exc:
            messagebox.showerror("无法打开输出", str(exc), parent=self.root)

    def close(self):
        if not self.closing:
            self.closing = True
            self.requests.put(None)
            self.update_summary()


def main():
    root = TkinterDnD.Tk()
    ChartValidatorWindow(root)
    root.mainloop()
