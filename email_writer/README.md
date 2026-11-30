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

## 서버 주소 예시
| 서버 | 주소 | API Key |
|---|---|---|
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
