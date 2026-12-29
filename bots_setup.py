"""노래 작업실 설치: ACE-Step(곡 생성)과 RVC(음색 변환)는 bots 폴더에,
작사 파트너용 LLM은 Ollama에 설치합니다.

직접 실행하지 말고 setup.bat을 실행하세요. 중간에 끊겨도 다시 실행하면 이어서 합니다.
"""

import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from lyric_partner import DEFAULT_MODEL

ROOT = Path(__file__).resolve().parent
BOTS = ROOT / "bots"
ACE = BOTS / "ACE-Step"
RVC = BOTS / "RVC"
UV = os.environ.get("UV") or shutil.which("uv") or "uv"

# 업데이트로 갑자기 깨지지 않도록, 확인한 시점의 버전으로 고정합니다.
ACE_REPO = ("https://github.com/ace-step/ACE-Step-1.5.git", "2e59c9d00d62c86ddb3d3b779203a20663f001f7")
RVC_REPO = ("https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI.git",
            "18fe9fc8e820b9845cdfdb3b20409f5f4b17113c")
RVC_HF = "https://huggingface.co/lj1995/VoiceConversionWebUI/resolve/main/"
ASTRAF0 = ("https://raw.githubusercontent.com/KdaiP/AstraF0/"
           "f1b4d62dc9e71cae825133b83aad1dfa58d81478/astraf0/astraf0.pt")
NEED_GB = 50


class SetupError(Exception):
    pass


def run(*args, cwd=ROOT):
    args = [str(a) for a in args]
    print("  >", " ".join(args), flush=True)
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env["PYTHONUTF8"] = "1"
    try:
        code = subprocess.run(args, cwd=cwd, env=env).returncode
    except OSError as e:
        raise SetupError(f"실행할 수 없습니다: {args[0]} ({e})") from e
    if code:
        raise SetupError(f"명령이 실패했습니다 (코드 {code}): {' '.join(args)}")


def venv_python(folder: Path) -> Path:
    win = os.name == "nt"
    return folder / ".venv" / ("Scripts/python.exe" if win else "bin/python")


def checkout(repo, dest: Path):
    url, commit = repo
    if not (dest / ".git").exists():
        dest.mkdir(parents=True, exist_ok=True)
        run("git", "init", "-q", cwd=dest)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=dest, capture_output=True, text=True)
    if head.stdout.strip() == commit:
        print("  이미 받았습니다.")
        return
    run("git", "fetch", "--depth", "1", url, commit, cwd=dest)
    run("git", "checkout", "-q", "--detach", "FETCH_HEAD", cwd=dest)


def make_venv(folder: Path):
    if not venv_python(folder).exists():
        run(UV, "venv", "--python", "3.12", folder / ".venv", cwd=folder)


def download(url: str, dest: Path):
    if dest.exists():
        return
    print("  받는 중:", dest.name, flush=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as res, open(tmp, "wb") as f:
            shutil.copyfileobj(res, f, 1 << 20)
            size = res.headers.get("Content-Length")
        if size and tmp.stat().st_size != int(size):
            raise OSError("파일이 중간에 끊겼습니다")
    except OSError as e:
        raise SetupError(f"다운로드 실패: {dest.name} ({e})") from e
    tmp.replace(dest)


def setup_client():
    make_venv(ROOT)
    run(venv_python(ROOT), "-c", "import tkinter; tkinter.Tcl(); print('  OK')")


def setup_ace():
    checkout(ACE_REPO, ACE)
    run(UV, "sync", "--frozen", "--python", "3.12", cwd=ACE)
    print("  모델을 받습니다 (약 10GB).")
    run(UV, "run", "--no-sync", "acestep-download", cwd=ACE)


def find_ollama():
    default = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return shutil.which("ollama") or (default if default.exists() else None)


def setup_ollama():
    if not find_ollama():
        # 약관 동의를 물으면 직접 확인하고 답하면 됩니다.
        run("winget", "install", "--id", "Ollama.Ollama", "-e")
    ollama = find_ollama()
    if not ollama:
        raise SetupError("Ollama를 찾을 수 없습니다. https://ollama.com 에서 설치한 뒤 다시 실행하세요.")
    run(ollama, "pull", DEFAULT_MODEL)


def setup_rvc():
    checkout(RVC_REPO, RVC)
    make_venv(RVC)
    py = venv_python(RVC)
    # RTX 40 시리즈는 공식 문서에서 CUDA 11.8 조합을 쓰라고 안내합니다.
    run(UV, "pip", "install", "--python", py, "torch==2.7.1+cu118", "torchaudio==2.7.1+cu118",
        "--index-url", "https://download.pytorch.org/whl/cu118",
        "--extra-index-url", "https://pypi.org/simple", "--index-strategy", "unsafe-best-match", cwd=RVC)
    # 원본 목록은 중국 미러를 쓰므로, 그 줄만 빼고 공식 PyPI에서 받습니다.
    src = (RVC / "requirments_cu118_py312.txt").read_text(encoding="utf-8")
    req = RVC / ".venv" / "requirements_pypi.txt"
    req.write_text("\n".join(l for l in src.splitlines() if not l.startswith("--")), encoding="utf-8")
    run(UV, "pip", "install", "--python", py, "-r", req, "--index-url", "https://pypi.org/simple", cwd=RVC)

    download(ASTRAF0, RVC / "assets" / "astraf0.pt")
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        download(RVC_HF + name, RVC / name)
    # 저장소의 폴더째로 받습니다: 인식 모델, 학습용 기본 모델, 보컬 분리 모델.
    run(UV, "tool", "run", "--python", "3.12", "--from", "huggingface_hub", "hf", "download",
        "lj1995/VoiceConversionWebUI", "--include", "hubert_base/*", "--include", "pretrained_v2/*",
        "--include", "pymss_weights/*", "--local-dir", RVC / "assets", cwd=RVC)
    if not (RVC / "logs" / "mute").exists():
        zip_path = RVC / "mute.zip"
        download(RVC_HF + "mute.zip", zip_path)
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(RVC / "logs")
        zip_path.unlink()
    run(py, "-c", "import torch; assert torch.cuda.is_available(), 'CUDA not available'; "
                  "print('  GPU:', torch.cuda.get_device_name(0))", cwd=RVC)


def main() -> int:
    if not shutil.which("git"):
        print("[오류] Git이 없습니다. https://git-scm.com 에서 설치한 뒤 다시 실행하세요.")
        return 1
    free = shutil.disk_usage(ROOT).free / 1e9
    if free < NEED_GB and not RVC.exists():
        print(f"[오류] 남은 공간이 {free:.0f}GB입니다. {NEED_GB}GB 이상 비운 뒤 다시 실행하세요.")
        return 1

    failed = []
    steps = (("클라이언트", setup_client), ("Ollama (작사 파트너)", setup_ollama),
             ("ACE-Step (곡 생성)", setup_ace), ("RVC (음색 변환)", setup_rvc))
    for i, (name, step) in enumerate(steps, 1):
        print(f"\n[{i}/{len(steps)}] {name}", flush=True)
        try:
            step()
        except (SetupError, OSError, zipfile.BadZipFile) as e:
            print(f"[오류] {e}")
            failed.append(name)

    if failed:
        print("\n설치하지 못한 항목:", ", ".join(failed))
        print("위의 [오류] 부분을 캡처해 두고, setup.bat을 다시 실행하면 이어서 설치합니다.")
        return 1
    print("\n설치가 끝났습니다. start.bat을 실행하세요.")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
