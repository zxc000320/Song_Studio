"""AI 노래 작업실 - 데스크톱 클라이언트.  실행: python song_client.py"""

from __future__ import annotations

import os
import queue
import random
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from lyric_partner import GREETING, LyricPartner, extract_block
from song_engine import AceStepClient, Project, SongError, generate_take

ROOT = Path(__file__).resolve().parent / "songs"
DEFAULT_STYLE = (
    "Korean rock ballad, warm male vocal, mid-low range, intimate verse, "
    "emotional chorus, piano, clean electric guitar, live drums"
)


def open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AI 노래 작업실")
        self.geometry("1360x760")
        self.minsize(1120, 600)
        ROOT.mkdir(exist_ok=True)

        self.client = AceStepClient(os.environ.get("ACESTEP_URL", "http://127.0.0.1:8001"))
        self.partner = LyricPartner()
        self.project: Project | None = None
        self.chat: list[dict] = []
        self.events: queue.Queue = queue.Queue()  # 작업 스레드 -> 화면
        self.stop = threading.Event()
        self.busy = False  # 곡 생성 중이거나 LLM이 답하는 중

        self._build()
        self._refresh_songs()
        names = Project.names(ROOT)
        if names:
            self._open(names[0])
        else:
            self._show_project()
        self.protocol("WM_DELETE_WINDOW", self._close)
        threading.Thread(target=self._watch_server, daemon=True).start()
        self.after(100, self._pump)

    # ------------------------------------------------------------ 화면 구성
    def _build(self):
        self.columnconfigure(1, weight=3)
        self.columnconfigure(2, weight=2)
        self.rowconfigure(0, weight=1)

        left = ttk.Frame(self, padding=10)
        left.grid(row=0, column=0, sticky="ns")
        left.rowconfigure(1, weight=1)
        ttk.Label(left, text="내 곡").grid(row=0, column=0, sticky="w")
        self.songs = tk.Listbox(left, width=22, exportselection=False)
        self.songs.grid(row=1, column=0, sticky="ns", pady=6)
        self.songs.bind("<<ListboxSelect>>", self._on_song)
        self.new_btn = ttk.Button(left, text="새 곡", command=self._new)
        self.new_btn.grid(row=2, column=0, sticky="ew")

        main = ttk.Frame(self, padding=10)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=3)
        main.rowconfigure(6, weight=2)

        ttk.Label(main, text="스타일 (영어로 쓰는 편이 안정적)").grid(row=0, column=0, sticky="w")
        self.style_box = tk.Text(main, height=3, wrap="word", undo=True)
        self.style_box.grid(row=1, column=0, sticky="ew", pady=(2, 8))
        ttk.Label(main, text="가사 ([Verse], [Chorus] 같은 구간 표시 사용)").grid(row=2, column=0, sticky="w")
        self.lyrics_box = tk.Text(main, height=10, wrap="word", undo=True)
        self.lyrics_box.grid(row=3, column=0, sticky="nsew", pady=(2, 8))

        opts = ttk.Frame(main)
        opts.grid(row=4, column=0, sticky="ew")
        self.duration, self.bpm, self.count = tk.StringVar(), tk.StringVar(), tk.StringVar(value="3")
        for text, var, lo, hi in (
            ("길이(초)", self.duration, 10, 600),
            ("BPM", self.bpm, 30, 300),
            ("버전 수", self.count, 1, 20),
        ):
            ttk.Label(opts, text=text).pack(side="left")
            ttk.Spinbox(opts, from_=lo, to=hi, textvariable=var, width=6).pack(side="left", padx=(4, 14))
        self.stop_btn = ttk.Button(opts, text="중단", command=self.stop.set)
        self.stop_btn.pack(side="right")
        self.gen_btn = ttk.Button(opts, text="곡 만들기", command=self._generate)
        self.gen_btn.pack(side="right", padx=6)
        self.save_btn = ttk.Button(opts, text="저장", command=self._save_clicked)
        self.save_btn.pack(side="right")

        ttk.Label(main, text="만든 버전 (더블클릭하면 재생)").grid(row=5, column=0, sticky="w", pady=(10, 2))
        self.takes = ttk.Treeview(main, columns=("fav", "file", "bpm", "seed", "created"), show="headings", height=6)
        for col, text, width in (
            ("fav", "선택", 50), ("file", "파일", 160), ("bpm", "BPM", 60),
            ("seed", "시드", 110), ("created", "만든 시각", 170),
        ):
            self.takes.heading(col, text=text)
            self.takes.column(col, width=width, anchor="w")
        self.takes.grid(row=6, column=0, sticky="nsew")
        self.takes.bind("<Double-1>", lambda e: self._play())

        actions = ttk.Frame(main)
        actions.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(actions, text="재생", command=self._play).pack(side="left")
        ttk.Button(actions, text="★ 선택/해제", command=self._favorite).pack(side="left", padx=6)
        ttk.Button(actions, text="폴더 열기", command=self._open_folder).pack(side="left")

        self._build_chat()

        bar = ttk.Frame(self, padding=(10, 4))
        bar.grid(row=1, column=0, columnspan=3, sticky="ew")
        bar.columnconfigure(1, weight=1)
        self.server_label = ttk.Label(bar, text="서버 확인 중")
        self.server_label.grid(row=0, column=0, padx=(0, 16))
        self.status = ttk.Label(bar, text="")
        self.status.grid(row=0, column=1, sticky="w")
        self.progress = ttk.Progressbar(bar, length=200, maximum=1.0)
        self.progress.grid(row=0, column=2)

    def _build_chat(self):
        side = ttk.Frame(self, padding=10)
        side.grid(row=0, column=2, sticky="nsew")
        side.columnconfigure(0, weight=1)
        side.rowconfigure(1, weight=1)

        ttk.Label(side, text="작사 파트너").grid(row=0, column=0, sticky="w")
        self.chat_view = tk.Text(side, width=44, wrap="word", state="disabled", padx=8, pady=6, spacing3=3)
        self.chat_view.grid(row=1, column=0, sticky="nsew", pady=(2, 6))
        scroll = ttk.Scrollbar(side, command=self.chat_view.yview)
        scroll.grid(row=1, column=1, sticky="ns", pady=(2, 6))
        self.chat_view["yscrollcommand"] = scroll.set
        self.chat_view.tag_configure("me", foreground="#175cd3", spacing1=8)
        self.chat_view.tag_configure("ai", foreground="#1a7f37", spacing1=8)

        apply_row = ttk.Frame(side)
        apply_row.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.use_lyrics_btn = ttk.Button(apply_row, text="← 가사에 넣기", command=lambda: self._apply("가사"))
        self.use_lyrics_btn.pack(side="left")
        self.use_style_btn = ttk.Button(apply_row, text="← 스타일에 넣기", command=lambda: self._apply("스타일"))
        self.use_style_btn.pack(side="left", padx=6)

        self.chat_input = tk.Text(side, width=44, height=4, wrap="word", undo=True)
        self.chat_input.grid(row=3, column=0, sticky="ew")
        self.chat_input.bind("<Control-Return>", self._on_send_key)
        self.send_btn = ttk.Button(side, text="보내기 (Ctrl+Enter)", command=self._send)
        self.send_btn.grid(row=4, column=0, sticky="e", pady=(6, 0))

    # ------------------------------------------------------------ 곡 관리
    def _refresh_songs(self):
        self.songs.delete(0, "end")
        for name in Project.names(ROOT):
            self.songs.insert("end", name)

    def _open(self, name: str):
        try:
            self.project = Project.load(ROOT / name)
        except SongError as e:
            messagebox.showerror("열기 실패", str(e))
        self._show_project()

    def _show_project(self):
        """현재 곡의 내용을 화면에 채웁니다. 곡이 없으면 빈 상태로 둡니다."""
        data = self.project.data if self.project else {}
        for box, text in ((self.style_box, data.get("style") or DEFAULT_STYLE),
                          (self.lyrics_box, data.get("lyrics", ""))):
            box.delete("1.0", "end")
            box.insert("1.0", text)
            box.edit_reset()
        self.duration.set(str(data.get("duration", 180)))
        self.bpm.set(str(data.get("bpm") or ""))
        self.songs.selection_clear(0, "end")
        if self.project:
            names = list(self.songs.get(0, "end"))
            if self.project.folder.name in names:
                self.songs.selection_set(names.index(self.project.folder.name))
        self._show_takes()
        self._show_chat()
        self._set_busy(self.busy)
        if not self.project:
            self.status["text"] = "'새 곡'을 눌러 시작하세요."

    def _show_takes(self):
        self.takes.delete(*self.takes.get_children())
        for i, t in enumerate(self.project.data["takes"] if self.project else []):
            self.takes.insert("", "end", iid=str(i), values=(
                "★" if t["favorite"] else "", t["file"], t["metas"].get("bpm") or "",
                t["seed"], t["created"].replace("T", " "),
            ))

    def _on_song(self, _event):
        picked = self.songs.curselection()
        if not picked:
            return
        name = self.songs.get(picked[0])
        if self.project and name == self.project.folder.name:
            return
        if self._save():
            self._open(name)
            self.status["text"] = ""
        else:  # 저장하지 못했으면 원래 곡에 머무릅니다.
            self.songs.selection_clear(0, "end")
            self.songs.selection_set(list(self.songs.get(0, "end")).index(self.project.folder.name))

    def _new(self):
        if not self._save():
            return
        title = simpledialog.askstring("새 곡", "제목", parent=self)
        if title is None:
            return
        try:
            self.project = Project.create(ROOT, title)
        except (SongError, OSError) as e:
            messagebox.showerror("새 곡", str(e))
            return
        self._refresh_songs()
        self._show_project()
        self.status["text"] = "오른쪽에서 주제와 감정을 얘기하거나, 가사를 직접 써보세요."

    # ------------------------------------------------------------ 저장과 생성
    def _read_form(self) -> dict:
        def number(var, label, lo, hi, optional=False):
            text = var.get().strip()
            if optional and not text:
                return None
            if not text.isdecimal() or not lo <= int(text) <= hi:
                raise SongError(f"{label}은(는) {lo}~{hi} 사이 숫자로 입력하세요.")
            return int(text)

        return {
            "style": self.style_box.get("1.0", "end-1c").strip(),
            "lyrics": self.lyrics_box.get("1.0", "end-1c").strip(),
            "duration": number(self.duration, "길이", 10, 600),
            "bpm": number(self.bpm, "BPM", 30, 300, optional=True),
            "count": number(self.count, "버전 수", 1, 20),
        }

    def _save(self, source: str = "me") -> bool:
        if not self.project:
            return True
        try:
            f = self._read_form()
            self.project.update(f["style"], f["lyrics"], f["duration"], f["bpm"], source)
            return True
        except (SongError, OSError) as e:
            messagebox.showerror("저장 실패", str(e))
            return False

    def _save_clicked(self):
        if self._save():
            self.status["text"] = "저장했습니다."

    def _generate(self):
        if self.busy or not self.project or not self._save():
            return
        form = self._read_form()
        if not form["lyrics"] or not form["style"]:
            messagebox.showinfo("곡 만들기", "스타일과 가사를 모두 입력하세요.")
            return
        self.stop.clear()
        self._set_busy(True)
        threading.Thread(target=self._work, args=(self.project, form), daemon=True).start()

    def _work(self, project: Project, form: dict):
        """작업 스레드. 화면은 직접 건드리지 않고 events로만 알립니다."""
        count = form["count"]
        done = 0
        message = ""
        try:
            self.partner.unload()  # LLM이 쓰던 VRAM을 비우고 시작
            for i in range(count):
                if self.stop.is_set():
                    break
                self.events.put(("progress", 0.0, f"{i + 1}/{count} 요청 중"))
                generate_take(
                    self.client, project, {**form, "seed": random.randrange(2**31)},
                    on_progress=lambda p, stage, n=i + 1: self.events.put(
                        ("progress", p, f"{n}/{count} 생성 중 ({stage})")),
                    should_stop=self.stop.is_set,
                )
                done += 1
                self.events.put(("take",))
        except Exception as e:  # 어떤 오류든 화면이 '생성 중'에 멈추지 않게 합니다.
            if not self.stop.is_set():
                message = str(e) or type(e).__name__
        self.events.put(("done", done, count, message))

    def _set_busy(self, busy: bool):
        self.busy = busy
        self.gen_btn["state"] = "normal" if self.project and not busy else "disabled"
        self.save_btn["state"] = "normal" if self.project and not busy else "disabled"
        self.stop_btn["state"] = "normal" if busy else "disabled"
        self.send_btn["state"] = "normal" if self.project and not busy else "disabled"
        for btn, name in ((self.use_lyrics_btn, "가사"), (self.use_style_btn, "스타일")):
            btn["state"] = "normal" if not busy and self._latest_block(name) else "disabled"
        self.new_btn["state"] = "disabled" if busy else "normal"
        self.songs["state"] = "disabled" if busy else "normal"

    # ------------------------------------------------------------ 작사 대화
    def _show_chat(self):
        self.chat = []
        if self.project:
            try:
                self.chat = self.project.load_chat()
            except SongError as e:
                messagebox.showerror("작사 파트너", str(e))
        self.chat_view["state"] = "normal"
        self.chat_view.delete("1.0", "end")
        self.chat_view["state"] = "disabled"
        self._chat_write("파트너\n", "ai")
        self._chat_write(GREETING + "\n")
        for m in self.chat:
            mine = m["role"] == "user"
            self._chat_write("나\n" if mine else "파트너\n", "me" if mine else "ai")
            self._chat_write(m["content"] + "\n")

    def _chat_write(self, text: str, tag: str = ""):
        at_end = self.chat_view.yview()[1] > 0.99  # 위로 올려 읽는 중이면 끌어내리지 않음
        self.chat_view["state"] = "normal"
        self.chat_view.insert("end", text, tag)
        self.chat_view["state"] = "disabled"
        if at_end or tag == "me":
            self.chat_view.see("end")

    def _latest_block(self, name: str) -> str | None:
        """가장 최근에 제안받은 가사나 스타일."""
        for m in reversed(self.chat):
            if m["role"] == "assistant" and (found := extract_block(m["content"], name)):
                return found
        return None

    def _on_send_key(self, _event):
        self._send()
        return "break"  # 줄바꿈이 들어가지 않게 함

    def _send(self):
        text = self.chat_input.get("1.0", "end-1c").strip()
        if self.busy or not self.project or not text or not self._save():
            return
        self.chat_input.delete("1.0", "end")
        self._chat_write("나\n", "me")
        self._chat_write(text + "\n")
        self._chat_write("파트너\n", "ai")
        self.stop.clear()
        self._set_busy(True)
        self.status["text"] = "파트너가 생각하는 중 (처음엔 모델을 불러오느라 오래 걸려요)"
        data = self.project.data
        message = {"role": "user", "content": text, "time": datetime.now().isoformat(timespec="seconds")}
        threading.Thread(
            target=self._chat_work, args=(self.chat + [message], data["lyrics"], data["style"]), daemon=True
        ).start()

    def _chat_work(self, history: list[dict], lyrics: str, style: str):
        answer, error = "", ""
        try:
            answer = self.partner.reply(
                history, lyrics, style,
                on_text=lambda t: self.events.put(("chat", t)), should_stop=self.stop.is_set)
        except Exception as e:
            error = str(e) or type(e).__name__
        self.events.put(("chat_done", history, answer, error))

    def _chat_finished(self, history: list[dict], answer: str, error: str):
        if answer:
            now = datetime.now().isoformat(timespec="seconds")
            history = history + [{"role": "assistant", "content": answer, "time": now, "model": self.partner.model}]
            try:
                self.project.save_chat(history)
            except OSError as e:
                error = f"대화를 저장하지 못했습니다: {e}"
            self.chat = history
            self._chat_write("\n")
        else:  # 답을 못 받았으면 보낸 글을 입력칸에 되돌려 다시 보낼 수 있게 합니다.
            self._show_chat()
            self.chat_input.insert("1.0", history[-1]["content"])
        self.status["text"] = ""
        self._set_busy(False)
        if error:
            messagebox.showerror("작사 파트너", error)

    def _apply(self, name: str):
        text = self._latest_block(name)
        if not text or not self._save():  # 지금 가사를 먼저 이력에 남깁니다.
            return
        box = self.lyrics_box if name == "가사" else self.style_box
        box.edit_separator()
        box.replace("1.0", "end-1c", text)
        box.edit_separator()
        self._save(source="ai")
        self.status["text"] = f"{name}에 넣었습니다. 직접 고쳐보세요. (Ctrl+Z로 되돌리기)"

    # ------------------------------------------------------------ 스레드 -> 화면
    def _watch_server(self):
        while True:
            self.events.put(("server", self.client.is_alive()))
            threading.Event().wait(5)

    def _pump(self):
        while True:
            try:
                kind, *args = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "server":
                self.server_label["text"] = "● 서버 연결됨" if args[0] else "○ 서버 꺼짐"
                self.server_label["foreground"] = "#1a7f37" if args[0] else "#b42318"
            elif kind == "progress":
                self.progress["value"], self.status["text"] = args
            elif kind == "chat":
                self._chat_write(args[0])
            elif kind == "chat_done":
                self._chat_finished(*args)
            elif kind == "take":
                self._show_takes()
            elif kind == "done":
                done, count, error = args
                self.progress["value"] = 0
                self._set_busy(False)
                self.status["text"] = f"{count}개 중 {done}개 완료"
                if error:
                    messagebox.showerror("곡 만들기", error)
        self.after(100, self._pump)

    # ------------------------------------------------------------ 버전 다루기
    def _picked(self) -> int | None:
        picked = self.takes.selection()
        return int(picked[0]) if picked else None

    def _play(self):
        i = self._picked()
        if i is None:
            return
        path = self.project.folder / "takes" / self.project.data["takes"][i]["file"]
        if path.exists():
            open_path(path)
        else:
            messagebox.showerror("재생", f"파일이 없습니다: {path.name}")

    def _favorite(self):
        i = self._picked()
        if i is not None:
            self.project.toggle_favorite(i)
            self._show_takes()
            self.takes.selection_set(str(i))

    def _open_folder(self):
        open_path(self.project.folder if self.project else ROOT)

    def _close(self):
        if self.busy and not messagebox.askyesno("종료", "아직 작업 중입니다. 종료할까요?"):
            return
        if not self.busy and not self._save():
            if not messagebox.askyesno("종료", "저장하지 못했습니다. 그래도 종료할까요?"):
                return
        self.stop.set()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
