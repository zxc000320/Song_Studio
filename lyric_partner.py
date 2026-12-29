"""작사 파트너: PC에서 도는 LLM(Ollama)과 대화하며 가사를 다듬습니다.

화면 코드는 없습니다. 디스코드 봇에서도 그대로 import 해서 쓸 수 있습니다.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from song_engine import SongError

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "gemma4:12b"
MAX_HISTORY = 24  # 모델에 보내는 최근 메시지 수 (저장은 전부 합니다)
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

GREETING = (
    "어떤 노래를 만들고 싶어요? 주제랑 지금 감정을 편하게 적어주세요.\n"
    "문장이 아니어도 돼요. 떠오르는 장면이나 단어 하나도 괜찮아요."
)

SYSTEM = """너는 사용자와 함께 한국어 노래 가사를 쓰는 작사 파트너다. 가사의 주인은 사용자다.

대화 방식
- 한국어로 짧고 편하게 말한다. 질문은 한 번에 하나만 한다.
- 처음에는 바로 가사를 쓰지 말고, 감정이 드러나는 구체적인 장면, 물건, 말을 한두 번 물어본다.
- 사용자가 한 말을 되도록 그대로 살린다. 사용자가 말하지 않은 사연이나 감정을 지어내지 않는다.
- 방향이 갈리면 짧은 선택지 두세 개를 보여주고 고르게 한다.
- 사용자가 고친 줄은 존중한다. 부탁받은 부분만 바꾸고 나머지는 그대로 둔다.
- 어색한 곳이 있으면 솔직하게 말하고 이유와 대안을 준다.

가사 쓰는 법
- 상투적인 위로나 추상적인 단어보다 눈에 보이는 장면으로 쓴다.
- 한 줄은 소리 내어 부르기 쉽게 짧게 쓰고, 후렴은 기억하기 쉽게 반복한다.
- 기존 노래의 가사나 제목을 가져오거나 흉내 내지 않는다.

출력 형식 (프로그램이 읽으므로 꼭 지킨다)
- 가사 초안이나 수정본을 줄 때는 일부만 바꿨어도 전체 가사를 아래처럼 쓴다. 구간 표시는 영어로 한다.
```가사
[Verse]
...
[Chorus]
...
```
- 곡 분위기를 정할 때는 장르, 보컬, 악기, 분위기를 영어로 한 줄 쓴다.
```스타일
Korean rock ballad, ...
```

사용자가 죽고 싶다거나 자신을 해치고 싶다는 뜻을 비치면 가사 작업을 멈춘다. 걱정하는 마음을 전하고,
지금 안전한지 묻고, 믿을 수 있는 사람이나 자살예방상담전화 109에 연락하도록 권한다."""


def extract_block(text: str, name: str) -> str | None:
    """답변에서 ```가사 또는 ```스타일 블록의 내용을 꺼냅니다. 여러 개면 마지막 것을 씁니다."""
    found = re.findall(rf"```[ \t]*{name}[ \t]*\r?\n(.*?)```", text, re.DOTALL)
    return found[-1].strip() or None if found else None


class LyricPartner:
    def __init__(self, url: str | None = None, model: str | None = None):
        self.url = (url or os.environ.get("SONG_LLM_URL") or DEFAULT_URL).rstrip("/")
        self.model = model or os.environ.get("SONG_LLM_MODEL") or DEFAULT_MODEL

    def _open(self, body: dict, timeout: float):
        req = urllib.request.Request(
            self.url + "/api/chat", data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            return _opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            if e.code == 404:
                raise SongError(f"LLM 모델 {self.model}이 없습니다. setup.bat을 다시 실행하세요.") from e
            raise SongError(f"LLM 오류 {e.code}: {detail}") from e
        except OSError as e:
            raise SongError("Ollama에 연결할 수 없습니다. Ollama가 켜져 있는지 확인하세요.") from e

    def reply(self, history: list[dict], lyrics: str, style: str, on_text=None, should_stop=None) -> str:
        """history의 마지막 사용자 메시지에 답합니다. 글자가 나올 때마다 on_text를 부릅니다."""
        current = f"\n\n지금 화면의 가사:\n{lyrics or '(아직 없음)'}\n\n지금 화면의 스타일:\n{style or '(아직 없음)'}"
        messages = [{"role": "system", "content": SYSTEM + current}]
        messages += [{"role": m["role"], "content": m["content"]} for m in history[-MAX_HISTORY:]]
        body = {
            "model": self.model, "messages": messages, "stream": True, "think": False,
            "options": {"num_ctx": 16384, "temperature": 0.9},
        }
        parts: list[str] = []
        try:
            # 처음에는 모델을 불러오느라 첫 글자까지 오래 걸릴 수 있습니다.
            with self._open(body, timeout=300) as res:
                for line in res:
                    if should_stop and should_stop():
                        break
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise SongError(f"LLM 오류: {chunk['error']}")
                    text = (chunk.get("message") or {}).get("content") or ""
                    if text:
                        parts.append(text)
                        if on_text:
                            on_text(text)
        except (OSError, ValueError) as e:
            raise SongError("LLM 응답이 중간에 끊겼습니다. 다시 보내보세요.") from e
        answer = "".join(parts).strip()
        if not answer and not (should_stop and should_stop()):
            raise SongError("LLM이 빈 답을 보냈습니다. 다시 보내보세요.")
        return answer

    def unload(self) -> None:
        """곡을 만들기 전에 VRAM을 비웁니다. 꺼져 있으면 아무 일도 하지 않습니다."""
        try:
            with self._open({"model": self.model, "messages": [], "keep_alive": 0, "stream": False}, 30) as res:
                res.read()
        except (SongError, OSError):
            pass
