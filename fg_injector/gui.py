"""Tkinter window: pick a game, see what it supports, install or remove."""
from __future__ import annotations

import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__, detect, ini, installer, library, release

HELP = (
    "В игре: Insert — меню OptiScaler, End — включить/выключить FG, "
    "Page Up — счётчик FPS.\nИгру лучше запускать в окне без рамки (borderless)."
)


def gpu_name() -> str:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return "не определена (nvidia-smi не найден)"
    try:
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        out = subprocess.run([exe, "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=5, creationflags=flags)
        return out.stdout.strip().splitlines()[0] if out.stdout.strip() else "не определена"
    except Exception:
        return "не определена"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"FG Injector {__version__} — Frame Generation для RTX 20/30")
        self.geometry("1180x700")
        self.minsize(980, 560)
        self.q: queue.Queue = queue.Queue()
        self.scan: detect.GameScan | None = None
        self.busy = False
        self.cfg = library.load_config()
        self.games: dict[str, library.Game] = {}
        self.scans: dict[str, detect.GameScan] = {}
        self.list_gen = 0

        self.game_var = tk.StringVar()
        self.target_var = tk.StringVar()
        self.proxy_var = tk.StringVar(value=detect.PROXY_NAMES[0])
        self.mode_var = tk.StringVar(value="dlssg")
        self.only_compat = tk.BooleanVar(value=False)

        pad = {"padx": 8, "pady": 4}
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Label(top, text=f"Видеокарта: {gpu_name()}").pack(side="left")
        self.status = ttk.Label(top, text="", foreground="#666")
        self.status.pack(side="right")

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True)

        # ---- left: game list
        left = ttk.Frame(panes)
        panes.add(left, weight=3)
        bar = ttk.Frame(left)
        bar.pack(fill="x", **pad)
        ttk.Button(bar, text="Обновить", command=self.refresh_games).pack(side="left")
        ttk.Button(bar, text="Добавить игру…", command=self.add_game).pack(side="left", padx=4)
        ttk.Button(bar, text="Добавить папку с играми…", command=self.add_folder).pack(side="left")
        bar2 = ttk.Frame(left)
        bar2.pack(fill="x", padx=8)
        ttk.Checkbutton(bar2, text="Показывать только совместимые", variable=self.only_compat,
                        command=self.redraw_list).pack(side="left")
        cols = ("name", "source", "compat", "mod")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        for c, title, w in (("name", "Игра", 210), ("source", "Где", 90),
                            ("compat", "Совместимость", 150), ("mod", "Мод", 90)):
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, stretch=(c == "name"))
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=4)
        sb.pack(side="left", fill="y", pady=4)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        # ---- right: selected game
        right = ttk.Frame(panes)
        panes.add(right, weight=4)
        parent = right

        row = ttk.Frame(parent)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Папка игры:").pack(side="left")
        ttk.Entry(row, textvariable=self.game_var).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="Выбрать…", command=self.pick_game).pack(side="left")

        row = ttk.Frame(parent)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Куда ставить:").pack(side="left")
        ttk.Entry(row, textvariable=self.target_var).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="Изменить…", command=self.pick_target).pack(side="left")

        self.info = tk.Text(parent, height=7, wrap="word", state="disabled")
        self.info.pack(fill="x", **pad)

        opts = ttk.LabelFrame(parent, text="Режим")
        opts.pack(fill="x", **pad)
        for key, label in ini.MODE_LABELS.items():
            ttk.Radiobutton(opts, text=label, value=key, variable=self.mode_var).pack(anchor="w", padx=6)
        row = ttk.Frame(opts)
        row.pack(fill="x", padx=6, pady=4)
        ttk.Label(row, text="Имя DLL OptiScaler:").pack(side="left")
        ttk.Combobox(row, textvariable=self.proxy_var, values=detect.PROXY_NAMES,
                     state="readonly", width=14).pack(side="left", padx=4)
        ttk.Label(row, text="если игра падает — попробуй winmm/version",
                  foreground="#666").pack(side="left")

        row = ttk.Frame(parent)
        row.pack(fill="x", **pad)
        self.btn_install = ttk.Button(row, text="Установить", command=self.do_install)
        self.btn_install.pack(side="left")
        self.btn_remove = ttk.Button(row, text="Удалить / откатить", command=self.do_uninstall)
        self.btn_remove.pack(side="left", padx=6)
        ttk.Button(row, text="Открыть OptiScaler.ini", command=self.open_ini).pack(side="left")
        ttk.Button(row, text="OptiScaler на GitHub",
                   command=lambda: webbrowser.open(f"https://github.com/{release.REPO}")).pack(side="right")

        self.progress = ttk.Progressbar(parent, mode="determinate")
        self.progress.pack(fill="x", **pad)
        ttk.Label(parent, text=HELP, foreground="#444", justify="left", wraplength=560).pack(anchor="w", **pad)
        self.log_box = tk.Text(parent, height=8, wrap="word", state="disabled")
        self.log_box.pack(fill="both", expand=True, **pad)

        self.after(100, self.poll)
        self.after(50, lambda: panes.sashpos(0, 580))
        self.refresh_games()

    # ---- helpers -------------------------------------------------------
    def log(self, msg: str):
        self.q.put(("log", msg))

    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.log_box.configure(state="normal")
                    self.log_box.insert("end", val + "\n")
                    self.log_box.see("end")
                    self.log_box.configure(state="disabled")
                elif kind == "progress":
                    done, total = val
                    self.progress.configure(maximum=max(total, 1), value=done)
                elif kind == "games":
                    gen, games = val
                    if gen == self.list_gen:
                        self.games = {g.key: g for g in games}
                        self.scans = {}
                        self.redraw_list()
                        self.status.configure(text=f"Найдено игр: {len(games)}, проверяю совместимость…")
                elif kind == "gamescan":
                    gen, key, sc = val
                    if gen == self.list_gen:
                        self.scans[key] = sc
                        self.update_row(key)
                elif kind == "games_done":
                    if val == self.list_gen:
                        ok = sum(1 for sc in self.scans.values() if sc.has_upscaler or sc.has_dlss_fg)
                        self.status.configure(text=f"Игр: {len(self.games)}, совместимых: {ok}")
                        self.redraw_list()
                elif kind == "done":
                    self.busy = False
                    self.rescan()
                elif kind == "error":
                    self.busy = False
                    messagebox.showerror("Ошибка", val)
                    self.rescan()
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def set_info(self, text: str):
        self.info.configure(state="normal")
        self.info.delete("1.0", "end")
        self.info.insert("end", text)
        self.info.configure(state="disabled")


    # ---- game list -----------------------------------------------------
    def refresh_games(self):
        self.list_gen += 1
        gen = self.list_gen
        self.status.configure(text="Ищу игры…")
        extra_f, extra_g = list(self.cfg.get("extra_folders", [])), list(self.cfg.get("extra_games", []))

        def work():
            games = library.find_all(extra_f, extra_g)
            self.q.put(("games", (gen, games)))
            for g in games:
                if gen != self.list_gen:
                    return
                try:
                    sc = detect.scan(g.path)
                except Exception:
                    continue
                self.q.put(("gamescan", (gen, g.key, sc)))
            self.q.put(("games_done", gen))

        threading.Thread(target=work, daemon=True).start()

    def row_values(self, key: str):
        g, sc = self.games[key], self.scans.get(key)
        compat = sc.compat if sc else "проверяю…"
        mod = "установлен" if sc and sc.installed_by_us else ("OptiScaler вручную" if sc and sc.optiscaler_present else "")
        return (g.name, g.source, compat, mod)

    def visible(self, key: str) -> bool:
        if not self.only_compat.get():
            return True
        sc = self.scans.get(key)
        return sc is None or sc.has_upscaler or sc.has_dlss_fg

    def redraw_list(self):
        sel = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        def order(k):
            sc = self.scans.get(k)
            rank = 0 if sc and sc.has_dlss_fg else 1 if sc and sc.has_upscaler else 2
            return (rank, self.games[k].name.lower())
        for key in sorted(self.games, key=order):
            if self.visible(key):
                self.tree.insert("", "end", iid=key, values=self.row_values(key))
        if sel and self.tree.exists(sel[0]):
            self.tree.selection_set(sel[0])

    def update_row(self, key: str):
        if self.tree.exists(key):
            if self.visible(key):
                self.tree.item(key, values=self.row_values(key))
            else:
                self.tree.delete(key)

    def on_select(self, _event=None):
        sel = self.tree.selection()
        if not sel or sel[0] not in self.games:
            return
        self.game_var.set(str(self.games[sel[0]].path))
        self.target_var.set("")
        self.rescan(auto=True)

    def add_game(self):
        d = filedialog.askdirectory(title="Папка игры")
        if d and d not in self.cfg.setdefault("extra_games", []):
            self.cfg["extra_games"].append(d)
            library.save_config(self.cfg)
            self.refresh_games()

    def add_folder(self):
        d = filedialog.askdirectory(title="Папка, в которой лежат игры (каждая в своей подпапке)")
        if d and d not in self.cfg.setdefault("extra_folders", []):
            self.cfg["extra_folders"].append(d)
            library.save_config(self.cfg)
            self.refresh_games()

    # ---- actions -------------------------------------------------------
    def pick_game(self):
        d = filedialog.askdirectory(title="Выбери корневую папку игры")
        if d:
            self.game_var.set(d)
            self.target_var.set("")
            self.rescan(auto=True)

    def pick_target(self):
        d = filedialog.askdirectory(title="Папка с главным .exe игры",
                                    initialdir=self.target_var.get() or self.game_var.get() or None)
        if d:
            self.target_var.set(d)
            self.rescan()

    def rescan(self, auto: bool = False):
        game = self.game_var.get().strip()
        if not game:
            return
        try:
            s = detect.scan(game, None if auto or not self.target_var.get() else self.target_var.get())
        except Exception as e:
            self.set_info(str(e))
            return
        self.scan = s
        self.target_var.set(str(s.target_dir))
        key = os.path.normcase(str(Path(game)))
        if key in self.games:
            self.scans[key] = s
            self.update_row(key)
        lines = [f"Движок: {s.engine}    Графика: {'/'.join(s.apis) or 'не определена'}",
                 f"EXE в папке установки: {', '.join(s.exes) or 'не найдено (проверь путь!)'}"]
        if s.tech:
            lines.append("Найдено: " + ", ".join(detect.TECH_FILES[k] for k in s.tech))
        else:
            lines.append("Библиотек DLSS/FSR/XeSS не найдено: FG может не заработать.")
        if s.has_dlss_fg:
            lines.append("✔ Игра поддерживает DLSS Frame Generation — лучший случай.")
        elif s.has_upscaler:
            lines.append("Игра без родного DLSS FG — будет OptiFG поверх апскейлера.")
        if s.apis and "DX12" not in s.apis:
            lines.append("⚠ Игра не на DX12: Frame Generation OptiScaler работает в основном на DX12.")
        if s.installed_by_us:
            m = installer.read_manifest(s.target_dir)
            lines.append(f"Уже установлено: OptiScaler {m.get('optiscaler_version')} как {m.get('proxy_name')}.")
        elif s.optiscaler_present:
            lines.append("⚠ Тут уже лежит OptiScaler, поставленный вручную. Его файлы уйдут в бэкап.")
        if s.existing_proxies:
            lines.append("В папке уже есть: " + ", ".join(s.existing_proxies)
                         + " (может быть ReShade/другой мод).")
        self.set_info("\n".join(lines))
        if auto:
            self.mode_var.set(s.recommended_mode())
            self.proxy_var.set(s.free_proxy_name())
        self.btn_install.configure(state="disabled" if s.installed_by_us or self.busy else "normal")
        self.btn_remove.configure(state="normal" if s.installed_by_us and not self.busy else "disabled")

    def do_install(self):
        if not self.scan or self.busy:
            messagebox.showinfo("FG Injector", "Сначала выбери папку игры.")
            return
        s = self.scan
        if not s.exes and not messagebox.askyesno(
                "Точно сюда?", f"В {s.target_dir} нет .exe. Всё равно ставить?"):
            return
        proxy, mode, target = self.proxy_var.get(), self.mode_var.get(), s.target_dir
        if proxy in s.existing_proxies and not messagebox.askyesno(
                "Конфликт", f"{proxy} уже есть в папке. Он уйдёт в бэкап и будет заменён. Продолжить?"):
            return
        self.busy = True
        self.btn_install.configure(state="disabled")

        def work():
            try:
                self.log("Ищу последний релиз OptiScaler…")
                rel = release.fetch_latest()
                self.log(f"Релиз {rel.tag}: {rel.asset_name}")
                arc = release.download(rel, lambda d, t: self.q.put(("progress", (d, t))))
                self.log("Распаковываю…")
                payload = release.extract(arc, release.cache_dir() / rel.tag / "unpacked", log=self.log)
                installer.install(payload, target, proxy, mode, rel.tag, log=self.log)
                self.log("Готово! Запускай игру, включи DLSS / Frame Generation в настройках.")
                self.q.put(("done", None))
            except Exception as e:
                self.log(f"Ошибка: {e}")
                self.q.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def do_uninstall(self):
        if not self.scan:
            return
        try:
            installer.uninstall(self.scan.target_dir, log=self.log)
        except Exception as e:
            messagebox.showerror("Ошибка", str(e))
        self.rescan()

    def open_ini(self):
        p = Path(self.target_var.get()) / "OptiScaler.ini"
        if not p.exists():
            messagebox.showinfo("FG Injector", "OptiScaler.ini не найден — мод не установлен.")
            return
        if sys.platform == "win32":
            os.startfile(p)  # noqa: S606
        else:
            webbrowser.open(p.as_uri())


def main():
    App().mainloop()
