"""Local desktop interface for the X keyword crawler."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import tkinter as tk
import webbrowser
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import httpx
from PIL import Image, ImageOps, ImageTk

PROJECT = Path(__file__).resolve().parents[1]
if __name__ == '__main__' and not __package__:
    # Support running this file directly from PyCharm or python.exe.
    sys.path.insert(0, str(PROJECT))

from twikit import Forbidden, TooManyRequests, TwitterException, Unauthorized

from examples.crawl_tweets import DEFAULT_INTERVAL, rate_limit_retry_at, run, search_query


BACKGROUND = '#edf2f8'
SURFACE = '#ffffff'
INK = '#16263e'
MUTED = '#576b85'
BORDER = '#d5deeb'
BLUE = '#205acd'
FONT = ('Microsoft YaHei UI', 10)


def local_date(value: str) -> str:
    try:
        return datetime.fromisoformat(value).astimezone().strftime('%Y-%m-%d %H:%M')
    except ValueError:
        return value


def explain_error(error: Exception) -> str:
    if isinstance(error, TooManyRequests):
        retry_at = rate_limit_retry_at(error)
        if retry_at:
            return f'X 已限流（HTTP 429），请在 {retry_at.astimezone():%H:%M:%S} 之后重试。'
        return 'X 已限流（HTTP 429），未提供恢复时间，程序将暂停搜索 15 分钟。'
    if isinstance(error, Unauthorized):
        return 'X 登录会话已失效，请更新项目中的 cookies.json。'
    if isinstance(error, Forbidden):
        return 'X 拒绝了这次搜索（HTTP 403），请检查浏览器中的登录会话。'
    if isinstance(error, httpx.HTTPStatusError):
        return f'请求失败（HTTP {error.response.status_code}）。'
    if isinstance(error, httpx.RequestError):
        return f'连接 X 失败（{type(error).__name__}），请检查网络。'
    if isinstance(error, json.JSONDecodeError):
        return 'cookies.json 格式有误，请检查引号和逗号后重试。'
    if isinstance(error, TwitterException):
        return f'X 搜索失败（{type(error).__name__}）。'
    return str(error) or type(error).__name__


class CrawlerWindow:
    def __init__(self, root: tk.Tk, project: Path = PROJECT) -> None:
        self.root = root
        self.output = project / 'downloads'
        self.cookies = project / 'cookies.json'
        self.posts: dict[str, dict] = {}
        self.previews: list[ImageTk.PhotoImage] = []
        self.events: SimpleQueue[tuple[str, dict | str]] = SimpleQueue()
        self.stop_event: Event | None = None
        self.closing = False

        root.title('X 推文采集')
        root.geometry('1120x760')
        root.minsize(880, 610)
        root.configure(background=BACKGROUND)
        root.option_add('*Font', FONT)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)
        root.protocol('WM_DELETE_WINDOW', self.close)

        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('Treeview', background=SURFACE, fieldbackground=SURFACE, foreground=INK,
                        borderwidth=0, rowheight=34, font=FONT)
        style.configure('Treeview.Heading', background='#f2f5fa', foreground=MUTED,
                        borderwidth=0, font=('Microsoft YaHei UI', 9))
        style.map('Treeview', background=[('selected', '#dce9ff')], foreground=[('selected', INK)])
        style.configure('TButton', padding=(11, 7), background='#e9eff9', foreground=INK,
                        borderwidth=0, font=FONT)
        style.configure('Search.TCheckbutton', background=SURFACE, foreground=INK, font=FONT)
        style.configure('Primary.TButton', background=BLUE, foreground=SURFACE,
                        font=('Microsoft YaHei UI', 10, 'bold'))
        style.map('Primary.TButton', background=[('disabled', '#a9b7cc'), ('active', '#1747a9')],
                  foreground=[('disabled', SURFACE)])
        style.configure('Horizontal.TProgressbar', background=BLUE, troughcolor='#dce5f0',
                        borderwidth=0, thickness=6)

        header = tk.Frame(root, background=INK, padx=24, pady=16)
        header.grid(row=0, column=0, sticky='ew')
        tk.Label(header, text='X 推文采集', background=INK, foreground=SURFACE,
                 font=('Microsoft YaHei UI', 19, 'bold')).pack(side='left')
        ttk.Button(header, text='打开下载目录', command=self.open_downloads).pack(side='right')

        controls = tk.Frame(root, background=SURFACE, padx=17, pady=13,
                            highlightbackground=BORDER, highlightthickness=1)
        controls.grid(row=1, column=0, padx=20, pady=(17, 12), sticky='ew')
        controls.columnconfigure(0, weight=1)
        tk.Label(controls, text='关键词（用逗号或换行分隔）', background=SURFACE,
                 foreground=INK).grid(row=0, column=0, sticky='w')
        self.keywords = tk.Text(controls, height=2, width=28, wrap='word', padx=8, pady=5,
                                relief='flat', highlightthickness=1, highlightbackground=BORDER,
                                highlightcolor=BLUE, foreground=INK, undo=True)
        self.keywords.grid(row=1, column=0, sticky='ew', pady=(5, 0))
        tk.Label(controls, text='最多条数', background=SURFACE,
                 foreground=INK).grid(row=0, column=1, padx=(16, 10), sticky='w')
        self.limit = tk.StringVar(value='20')
        ttk.Spinbox(controls, from_=1, to=10000, textvariable=self.limit, width=8).grid(
            row=1, column=1, padx=(16, 10), sticky='n', pady=(6, 0))
        actions = tk.Frame(controls, background=SURFACE)
        actions.grid(row=1, column=2, sticky='n', pady=(4, 0))
        self.start_button = ttk.Button(actions, text='开始采集', style='Primary.TButton',
                                       command=self.start)
        self.start_button.pack(side='left', padx=(0, 6))
        self.stop_button = ttk.Button(actions, text='停止', command=self.stop, state='disabled')
        self.stop_button.pack(side='left')
        self.media_only = tk.BooleanVar(value=False)
        options = tk.Frame(controls, background=SURFACE)
        options.grid(row=2, column=0, columnspan=3, pady=(8, 0), sticky='w')
        self.media_checkbox = ttk.Checkbutton(options, text='仅图片和视频', variable=self.media_only,
                                             style='Search.TCheckbutton')
        self.media_checkbox.pack(side='left')
        self.filter_zh_adult = tk.BooleanVar(value=False)
        self.adult_checkbox = ttk.Checkbutton(options, text='过滤纯链接、色情和赌博推文',
                                              variable=self.filter_zh_adult, style='Search.TCheckbutton')
        self.adult_checkbox.pack(side='left', padx=(20, 0))
        tk.Label(options, text='搜索间隔（秒）', background=SURFACE, foreground=INK).pack(
            side='left', padx=(24, 4))
        self.interval = tk.StringVar(value=str(DEFAULT_INTERVAL))
        self.interval_box = ttk.Spinbox(options, from_=1, to=3600, textvariable=self.interval, width=7)
        self.interval_box.pack(side='left')

        results = tk.PanedWindow(root, orient='horizontal', background=BACKGROUND, borderwidth=0,
                                sashwidth=12, showhandle=False)
        results.grid(row=2, column=0, padx=20, sticky='nsew')
        listing = tk.Frame(results, background=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        detail = tk.Frame(results, background=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        results.add(listing, width=410, minsize=285)
        results.add(detail, minsize=430, stretch='always')

        self.result_count = tk.StringVar(value='推文 · 0')
        tk.Label(listing, textvariable=self.result_count, background=SURFACE, foreground=INK,
                 font=('Microsoft YaHei UI', 12, 'bold'), padx=14, pady=10).pack(anchor='w')
        list_body = tk.Frame(listing, background=SURFACE)
        list_body.pack(fill='both', expand=True, padx=8, pady=(0, 8))
        self.table = ttk.Treeview(list_body, columns=('author', 'text', 'media'),
                                  show='headings', selectmode='browse')
        for name, label, width in (('author', '作者', 112), ('text', '内容', 219), ('media', '媒体', 48)):
            self.table.heading(name, text=label, anchor='w')
            self.table.column(name, width=width, stretch=name == 'text')
        scroll = ttk.Scrollbar(list_body, orient='vertical', command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.table.pack(side='left', fill='both', expand=True)
        self.table.bind('<<TreeviewSelect>>', self.show_post)

        detail_header = tk.Frame(detail, background=SURFACE, padx=15, pady=10)
        detail_header.pack(fill='x')
        self.author = tk.StringVar(value='推文详情')
        self.date = tk.StringVar()
        meta = tk.Frame(detail_header, background=SURFACE)
        meta.pack(side='left')
        tk.Label(meta, textvariable=self.author, background=SURFACE, foreground=INK,
                 font=('Microsoft YaHei UI', 13, 'bold')).pack(anchor='w')
        tk.Label(meta, textvariable=self.date, background=SURFACE, foreground=MUTED).pack(anchor='w')
        self.source_button = ttk.Button(detail_header, text='查看原帖', command=self.open_source,
                                        state='disabled')
        self.source_button.pack(side='right')
        self.body = ScrolledText(detail, background=SURFACE, foreground=INK, wrap='word',
                                 relief='flat', padx=8, pady=8, spacing1=3, spacing3=4)
        self.body.pack(fill='both', expand=True, padx=(8, 10), pady=(0, 9))
        self.body.tag_configure('hint', foreground=MUTED)
        self.body.tag_configure('media', font=('Microsoft YaHei UI', 11, 'bold'))
        self.body.tag_configure('error', foreground='#963f24')
        self.show_post()

        footer = tk.Frame(root, background=BACKGROUND)
        footer.grid(row=3, column=0, padx=20, pady=(9, 11), sticky='ew')
        self.status = tk.StringVar(value='准备就绪')
        tk.Label(footer, textvariable=self.status, background=BACKGROUND, foreground=MUTED,
                 anchor='w', justify='left', wraplength=650).pack(side='left')
        self.progress = ttk.Progressbar(footer, length=160, mode='determinate', maximum=20)
        self.progress.pack(side='right', padx=(12, 0))

        self.load_saved_posts()
        self.keywords.focus_set()
        root.after(75, self.read_events)

    def load_saved_posts(self) -> None:
        saved = [*self.output.glob('*/tweet.json'), *self.output.glob('*/media.json')]
        for path in sorted(saved, key=lambda record: (record.parent.name, record.name), reverse=True):
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get('id') == path.parent.name:
                self.add_post(data)
        if self.posts:
            self.status.set(f'已加载本地保存的 {len(self.posts)} 条推文')

    def add_post(self, record: dict) -> None:
        post_id = record['id']
        if post_id in self.posts:
            return
        self.posts[post_id] = record
        author = f"@{record['author']}" if record.get('author') else '作者未知'
        excerpt = ' '.join((record.get('text') or '').split()) if 'text' in record else '图片和视频'
        self.table.insert('', 'end', iid=post_id,
                          values=(author, excerpt, len(record.get('media') or [])))
        self.result_count.set(f'推文 · {len(self.posts)}')
        if len(self.posts) == 1:
            self.table.selection_set(post_id)

    def selected_post(self) -> dict | None:
        selected = self.table.selection()
        return self.posts.get(selected[0]) if selected else None

    def show_post(self, event=None) -> None:
        record = self.selected_post()
        self.body.configure(state='normal')
        self.body.delete('1.0', 'end')
        self.previews.clear()
        if record is None:
            self.author.set('推文详情')
            self.date.set('')
            self.source_button.configure(state='disabled')
            self.body.insert('end', '从左侧选择一条推文。', 'hint')
        else:
            handle = record.get('author')
            self.author.set(f'@{handle}' if handle else '作者未知')
            self.date.set(local_date(record.get('created_at') or ''))
            self.source_button.configure(state='normal')
            if 'text' in record:
                self.body.insert('end', record['text'] or '这条推文没有正文。')
            media = record.get('media') or []
            if media:
                if 'text' in record:
                    self.body.insert('end', '\n\n')
                self.body.insert('end', '媒体\n', 'media')
                for item in media:
                    self.show_media(record['id'], item)
        self.body.configure(state='disabled')
        self.body.yview_moveto(0)

    def show_media(self, post_id: str, item: dict) -> None:
        filename = item.get('file')
        if not filename or Path(filename).name != filename:
            self.body.insert('end', '下载失败 · ' + (item.get('error') or '媒体文件缺失') + '\n', 'error')
            return

        path = self.output / post_id / filename
        if item.get('type') == 'photo':
            try:
                with Image.open(path) as source:
                    preview = ImageOps.exif_transpose(source)
                    preview.thumbnail((420, 240), Image.Resampling.LANCZOS)
                    image = ImageTk.PhotoImage(preview, master=self.root)
                self.previews.append(image)
                self.body.image_create('end', image=image)
                self.body.insert('end', '\n')
            except (OSError, ValueError, Image.DecompressionBombError):
                self.body.insert('end', '无法预览图片。\n', 'hint')
        label = '打开图片' if item.get('type') == 'photo' else '播放视频'
        button = ttk.Button(self.body, text=label, command=lambda: self.open_path(path))
        self.body.window_create('end', window=button)
        self.body.insert('end', f'  {filename}\n\n', 'hint')

    def open_path(self, path: Path) -> None:
        try:
            if sys.platform == 'win32':
                os.startfile(path)
            else:
                opener = 'open' if sys.platform == 'darwin' else 'xdg-open'
                subprocess.Popen([opener, str(path)])
        except OSError as error:
            self.status.set(f'无法打开文件 · {error}')

    def open_downloads(self) -> None:
        try:
            self.output.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.status.set(f'无法创建下载目录 · {error}')
            return
        self.open_path(self.output)

    def open_source(self) -> None:
        record = self.selected_post()
        if record and re.fullmatch(r'[0-9]+', record['id']):
            webbrowser.open(f"https://x.com/i/web/status/{record['id']}")

    def start(self) -> None:
        if self.stop_event is not None:
            return
        terms = [term.strip() for term in re.split(r'[,，、\n]+', self.keywords.get('1.0', 'end-1c'))
                 if term.strip()]
        if not terms:
            self.status.set('请输入至少一个关键词。')
            self.keywords.focus_set()
            return
        try:
            limit = int(self.limit.get())
            if limit < 1:
                raise ValueError
        except ValueError:
            self.status.set('最多条数须为正整数。')
            return
        try:
            interval = int(self.interval.get())
            if not 1 <= interval <= 3600:
                raise ValueError
        except ValueError:
            self.status.set('搜索间隔须为 1 到 3600 秒之间的整数。')
            return
        if not self.cookies.is_file():
            self.status.set('项目目录中找不到 cookies.json。')
            return

        self.table.delete(*self.table.get_children())
        self.posts.clear()
        self.result_count.set('推文 · 0')
        self.show_post()
        self.progress.configure(maximum=limit, value=0)
        self.status.set('正在搜索 X…')
        self.start_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        self.media_checkbox.configure(state='disabled')
        self.adult_checkbox.configure(state='disabled')
        self.interval_box.configure(state='disabled')
        self.stop_event = Event()
        args = Namespace(query=search_query(terms), limit=limit, output=self.output, interval=interval,
                         cookies=self.cookies, login=False, media_only=self.media_only.get(),
                         filter_zh_adult=self.filter_zh_adult.get())
        Thread(target=self.collect, args=(args, self.stop_event)).start()

    def collect(self, args: Namespace, stop_event: Event) -> None:
        async def collect_until_stopped() -> int:
            task = asyncio.create_task(run(
                args, on_post=lambda record: self.events.put(('post', record)),
                on_status=lambda message: self.events.put(('status', message)),
            ))
            while not task.done() and not stop_event.is_set():
                await asyncio.wait((task,), timeout=0.1)
            if not task.done():
                task.cancel()
            return await task

        try:
            result = asyncio.run(collect_until_stopped())
        except asyncio.CancelledError:
            status = '已停止'
        except Exception as error:
            status = explain_error(error)
        else:
            status = '采集完成，部分媒体下载失败' if result else '采集完成'
        self.events.put(('done', status))

    def read_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == 'status':
                    if not self.stop_event.is_set():
                        self.status.set(payload)
                elif kind == 'post':
                    self.add_post(payload)
                    self.progress.configure(value=len(self.posts))
                    if not self.stop_event.is_set():
                        self.status.set(f'正在采集 · 已保存 {len(self.posts)} 条')
                else:
                    self.stop_event = None
                    if self.closing:
                        self.root.destroy()
                        return
                    self.start_button.configure(state='normal')
                    self.stop_button.configure(state='disabled')
                    self.media_checkbox.configure(state='normal')
                    self.adult_checkbox.configure(state='normal')
                    self.interval_box.configure(state='normal')
                    self.status.set(f'{payload} · 本次保存 {len(self.posts)} 条')
        except Empty:
            self.root.after(75, self.read_events)

    def stop(self) -> None:
        if self.stop_event is not None:
            self.stop_event.set()
            self.stop_button.configure(state='disabled')
            self.status.set('正在停止…')

    def close(self) -> None:
        if self.stop_event is None:
            self.root.destroy()
        else:
            self.closing = True
            self.stop()


def create_root() -> tk.Tk:
    if sys.platform != 'win32' or tk.TkVersion < 9:
        return tk.Tk()

    # Tk 9 probes PATH for ICU during initialization. Anaconda's ICU 78
    # with an older system MSVCP140 can crash on cursor movement.
    # Restore PATH before starting any workers or external tools (FFmpeg).
    original_path = os.environ.get('PATH')
    try:
        os.environ['PATH'] = str(Path(os.environ['SystemRoot']) / 'System32')
        return tk.Tk()
    finally:
        if original_path is None:
            os.environ.pop('PATH', None)
        else:
            os.environ['PATH'] = original_path


def main() -> None:
    root = create_root()
    CrawlerWindow(root)
    root.mainloop()


if __name__ == '__main__':
    main()
