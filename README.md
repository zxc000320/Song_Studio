# Song Studio

주제와 감정을 LLM과 이야기하며 가사를 다듬고, 그 가사로 노래를 만드는 윈도우용 데스크톱 프로그램입니다. 모든 AI 모델이 내 PC에서 돌아가므로 API 요금이 들지 않습니다.

## 기능

- **작사 파트너:** 로컬 LLM과 대화하며 가사와 곡 스타일을 조율
- **곡 생성:** 같은 가사로 여러 버전을 만들고 비교해서 선택
- **작업 기록:** 가사 수정 이력을 AI 초안(`_ai`)과 직접 수정(`_me`)으로 나눠 저장
- **음색 변환:** RVC를 함께 설치 (아직 프로그램 화면과 연결되지 않음)

## 실행

필요한 것: Windows 10/11, NVIDIA GPU(VRAM 16GB 기준으로 구성), Git, 디스크 여유 공간 50GB

1. `setup.bat` 실행 (처음 한 번)
2. `start.bat` 실행

## 구조

| 파일 | 역할 |
|---|---|
| `song_client.py` | 화면(tkinter) |
| `song_engine.py` | ACE-Step API 호출, 곡 프로젝트 저장 |
| `lyric_partner.py` | Ollama LLM과의 작사 대화 |
| `bots_setup.py` | 외부 프로그램과 모델 설치 |

화면과 기능을 분리해, 나중에 디스코드 봇 같은 다른 화면에서도 같은 코드를 쓸 수 있습니다.

## 사용한 프로젝트

- [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5): 음악 생성
- [RVC](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI): 음색 변환
- [Ollama](https://ollama.com): 로컬 LLM 실행
