# 메일 다듬기 (Local LLM Email Writer)

대충 적은 메모를 입력하면 **로컬 LLM**을 이용해 제목과 본문을 갖춘 논리적인 이메일로 바꿔 주는 GUI 프로그램입니다.

![screenshot](docs/screenshot.png)

## 특징
- Python 표준 라이브러리만 사용합니다(Tkinter, urllib). `pip install`이 필요 없습니다.
- **OpenAI 호환 API**를 쓰는 로컬 서버와 연동됩니다: Ollama, LM Studio, vLLM, llama.cpp server, LocalAI 등
- 입력 항목: **서버 주소**, **API Key**, **모델** (필요하면 "모델 목록 불러오기"로 서버에서 가져올 수 있음)
- 어조(격식/공손/친근/간결), 작성 언어(한국어/English/日本語), 받는 사람과 보내는 사람, 추가 요청을 설정할 수 있습니다
- 결과는 스트리밍으로 실시간 표시되며, 생성 도중 중지할 수 있습니다
- 추론 모델이 출력하는 `<think>` 블록은 자동으로 제거하고, 제목과 본문을 나눠서 보여 줍니다
- 결과를 "전체 복사" 또는 "본문만 복사"로 복사할 수 있습니다

## 실행
```bash
python app.py
```
(Linux에서 `No module named tkinter` 오류가 나면 `sudo apt install python3-tk`로 설치하세요.)

## 기본값
- 서버 주소: `http://llm.add.ai` (사내 서버)
- 모델: "모델 목록 불러오기"를 누르면 **Qwen36-35B-A3B**를 기본으로 고르고, 없으면 Gemma를 고릅니다.
  임베딩(BGE-M3, E5)·OCR(GLM-OCR)·이미지 생성(Z-Image) 모델은 이메일 작성에 쓰지 않으므로 건너뜁니다.

## 서버 주소 예시
| 서버 | 주소 | API Key |
|---|---|---|
| 사내 서버 | `http://llm.add.ai` | 발급받은 키 |
| Ollama | `http://localhost:11434/v1` | 비워도 됨 |
| LM Studio | `http://localhost:1234/v1` | 비워도 됨 |
| vLLM / llama.cpp | `http://localhost:8000/v1` | 서버 설정에 따름 |

`/v1`를 붙이지 않아도 주소가 자동으로 정규화됩니다.

## 설정 저장
설정은 `~/.email_writer.json`에 저장됩니다. **API Key는 "API Key 저장"에 체크한 경우에만** 저장됩니다(파일 권한 600).

## 테스트
가짜 OpenAI 호환 서버를 띄워서 클라이언트와 GUI 동작을 실제로 실행해 확인합니다.
```bash
python -m unittest tests.test_core -v
xvfb-run -a python -m unittest tests.test_gui -v   # 디스플레이가 없는 환경
```

## Windows 실행 파일(exe)
**바로 받기:** https://github.com/JH-ESCL/COLAB/releases/download/email-writer-latest/EmailWriter.exe (로그인 불필요)

GitHub Actions의 **Build EmailWriter.exe** 워크플로가 Windows에서 PyInstaller로 `EmailWriter.exe`를 빌드하고, 위 Release(`email-writer-latest`)에 올립니다. Actions 결과물로 받는 방법은 아래와 같습니다(로그인 필요):
1. 저장소의 **Actions** 탭에서 *Build EmailWriter.exe* 워크플로의 최근 실행을 엽니다(**Run workflow**로 직접 실행할 수도 있습니다).
2. 페이지 아래쪽 **Artifacts**에서 `EmailWriter-windows`를 내려받아 압축을 풉니다.
3. `EmailWriter.exe`를 실행합니다. Python을 설치하지 않아도 됩니다.

> 서명되지 않은 exe라서 처음 실행할 때 Windows SmartScreen 경고가 나올 수 있습니다. 그럴 때는 "추가 정보 → 실행"을 누르세요.

직접 빌드하려면 Windows에서 다음 명령을 실행합니다:
```bash
pip install pyinstaller && pyinstaller --onefile --windowed --name EmailWriter app.py
```

---
제작: SJH
