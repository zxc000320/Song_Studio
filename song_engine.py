"""노래 생성 엔진: ACE-Step API 호출과 프로젝트 저장을 담당합니다.

화면(tkinter) 코드는 여기에 넣지 않습니다. 나중에 디스코드 봇이나 웹에서도
이 파일을 그대로 import 해서 쓰기 위해서입니다. 표준 라이브러리만 사용합니다.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

DEFAULT_SERVER = "http://127.0.0.1:8001"
# 로컬 서버 요청이 시스템 프록시(VPN 등)로 새지 않게 합니다.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class SongError(Exception):
    """사용자에게 그대로 보여줘도 되는 오류."""


# ---------------------------------------------------------------- ACE-Step API
class AceStepClient:
    def __init__(self, server: str = DEFAULT_SERVER):
        self.server = server.rstrip("/")

    def _request(self, path: str, body: dict | None = None, timeout: float = 30) -> bytes:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.server + path, data=data, headers={"Content-Type": "application/json"}
        )
        try:
            with _opener.open(req, timeout=timeout) as res:
                return res.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise SongError(f"서버 오류 {e.code}: {detail}") from e
        except OSError as e:  # 연결 거부, 시간 초과 포함
            raise SongError(
                "ACE-Step 서버에 연결할 수 없습니다. start_api_server.bat이 켜져 있는지 확인하세요."
            ) from e

    def _json(self, path: str, body: dict | None = None, timeout: float = 30):
        try:
            payload = json.loads(self._request(path, body, timeout))
        except ValueError as e:
            raise SongError("서버 응답을 읽을 수 없습니다. 주소가 맞는지 확인하세요.") from e
        if payload.get("error"):
            raise SongError(str(payload["error"]))
        return payload.get("data")

    def is_alive(self) -> bool:
        try:
            return (self._json("/health", timeout=3) or {}).get("status") == "ok"
        except (SongError, AttributeError):
            return False

    def submit(self, style: str, lyrics: str, duration: int, bpm: int | None, seed: int | None) -> str:
        body = {
            "prompt": style,
            "lyrics": lyrics,
            "vocal_language": "ko",
            "use_cot_language": False,  # 언어 자동 판별을 끄고 한국어로 고정
            "thinking": True,
            "audio_duration": duration,
            "audio_format": "wav",  # RVC 변환에 쓰기 좋게 무손실로 저장
            "batch_size": 1,
            "use_random_seed": seed is None,
        }
        if bpm:
            body["bpm"] = bpm
        if seed is not None:
            body["seed"] = seed
        data = self._json("/release_task", body, timeout=120)
        return data["task_id"]

    def wait(self, task_id: str, on_progress=None, should_stop=None, interval: float = 2.0) -> dict:
        """끝날 때까지 기다린 뒤 결과 한 건을 돌려줍니다."""
        missing = 0
        while True:
            if should_stop and should_stop():
                raise SongError("중단했습니다.")
            rows = self._json("/query_result", {"task_id_list": [task_id]}) or [{}]
            row = rows[0]
            try:
                items = json.loads(row.get("result") or "[]")
            except ValueError:
                items = []
            item = items[0] if isinstance(items, list) and items else {}

            if row.get("status") == 1:
                if not item.get("file"):
                    raise SongError("생성은 끝났지만 오디오 파일이 없습니다. 서버 창의 로그를 확인하세요.")
                return item
            if row.get("status") == 2:
                raise SongError(f"생성 실패: {item.get('error') or '서버 창의 로그를 확인하세요.'}")

            # 서버가 재시작되면 작업을 잊어버려 빈 결과만 계속 돌아옵니다.
            missing = 0 if item else missing + 1
            if missing >= 15:
                raise SongError("서버에서 작업을 찾을 수 없습니다. 서버가 재시작된 것 같습니다.")
            if on_progress:
                on_progress(float(item.get("progress") or 0), item.get("stage") or "대기 중")
            time.sleep(interval)

    def download(self, file_url: str, dest: Path) -> None:
        if not file_url.startswith("/v1/audio"):
            file_url = "/v1/audio?path=" + urllib.parse.quote(file_url, safe="")
        data = self._request(file_url, timeout=300)
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(dest)


# --------------------------------------------------------------- 프로젝트 저장
def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class Project:
    """노래 한 곡 = 폴더 하나.

    songs/<제목>/project.json       현재 가사, 스타일, 만든 버전 목록
    songs/<제목>/takes/*.wav        생성된 버전들
    songs/<제목>/chat.json          작사 파트너와 나눈 대화
    songs/<제목>/lyrics_history/    가사가 바뀔 때마다 남는 수정 이력
                                    (_ai: LLM 초안을 넣은 것, _me: 직접 쓰거나 고친 것)
    """

    def __init__(self, folder: Path, data: dict):
        self.folder = folder
        self.data = data
        self._lock = threading.RLock()  # 생성 스레드와 화면이 동시에 저장할 수 있음

    @classmethod
    def create(cls, root: Path, title: str) -> "Project":
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title).strip(" .")[:60]
        if not name:
            raise SongError("제목을 입력하세요.")
        if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
            name = "_" + name
        folder = root / name
        if folder.exists():
            raise SongError(f"'{name}' 곡이 이미 있습니다.")
        (folder / "takes").mkdir(parents=True)
        (folder / "lyrics_history").mkdir()
        project = cls(folder, {
            "title": title.strip(), "style": "", "lyrics": "",
            "duration": 180, "bpm": 76, "takes": [],
        })
        project.save()
        return project

    @classmethod
    def load(cls, folder: Path) -> "Project":
        try:
            data = json.loads((folder / "project.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SongError(f"'{folder.name}' 곡을 열 수 없습니다: {e}") from e
        return cls(folder, data)

    @staticmethod
    def names(root: Path) -> list[str]:
        return sorted(p.parent.name for p in root.glob("*/project.json"))

    def save(self) -> None:
        with self._lock:
            _write_json(self.folder / "project.json", self.data)

    def load_chat(self) -> list[dict]:
        path = self.folder / "chat.json"
        if not path.exists():
            return []
        try:
            return json.loads(path.read_text(encoding="utf-8"))["messages"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise SongError(f"대화 기록을 읽을 수 없습니다: {path}") from e

    def save_chat(self, messages: list[dict]) -> None:
        _write_json(self.folder / "chat.json", {"messages": messages})

    def update(self, style: str, lyrics: str, duration: int, bpm: int | None, source: str = "me") -> None:
        """입력값을 저장하고, 가사가 달라졌으면 수정 이력을 남깁니다."""
        if lyrics.strip() and lyrics != self.data["lyrics"]:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            (self.folder / "lyrics_history" / f"{stamp}_{source}.txt").write_text(lyrics, encoding="utf-8")
        self.data.update(style=style, lyrics=lyrics, duration=duration, bpm=bpm)
        self.save()

    def next_take_path(self) -> Path:
        used = [int(m[1]) for t in self.data["takes"] if (m := re.match(r"take_(\d+)", t["file"]))]
        return self.folder / "takes" / f"take_{max(used, default=0) + 1:03d}.wav"

    def add_take(self, path: Path, settings: dict, result: dict) -> dict:
        take = {
            "file": path.name,
            "created": datetime.now().isoformat(timespec="seconds"),
            "favorite": False,
            "seed": settings["seed"],
            "tool": "ACE-Step 1.5",
            "style": settings["style"],
            "lyrics": settings["lyrics"],
            "metas": result.get("metas") or {},
        }
        with self._lock:
            self.data["takes"].append(take)
            self.save()
        return take

    def toggle_favorite(self, index: int) -> None:
        with self._lock:
            take = self.data["takes"][index]
            take["favorite"] = not take["favorite"]
            self.save()


def generate_take(client: AceStepClient, project: Project, settings: dict,
                  on_progress=None, should_stop=None) -> dict:
    """곡 한 버전을 만들어 저장합니다. GUI와 봇이 함께 쓰는 진입점입니다."""
    task_id = client.submit(
        settings["style"], settings["lyrics"], settings["duration"], settings["bpm"], settings["seed"]
    )
    result = client.wait(task_id, on_progress, should_stop)
    path = project.next_take_path()
    client.download(result["file"], path)
    return project.add_take(path, settings, result)
