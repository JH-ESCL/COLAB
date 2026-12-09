# ADDi+ — 사내 LLM 통합 도우미

제작: SJH

사내 LLM 서버(기본 `http://llm.add.ai`)의 모델을 한 프로그램에서 쓰는 데스크톱 앱입니다.

## 탭
- **대화**: 질문 내용에 맞춰 모델을 자동으로 고릅니다.
  - 글 → Qwen36
  - 이미지 첨부 → Gemma
  - “…그려줘” → Z-Image
  - 파일(PDF·Word·Excel·PPT·한글·텍스트·이미지)을 첨부할 수 있습니다.
  - 생각 과정은 접어서 보여 줍니다.
  - 다시 생성, 질문 고치기, 대화 검색·고정·삭제를 지원합니다.
- **코딩**: 작업 폴더를 고르면 AI가 그 폴더의 파일을 보고, 찾고, 고치고, 명령(PowerShell)을 실행해 요청을 끝까지 처리합니다.
  - 권한: *매번 묻기* / *파일 수정은 자동* / *모두 자동*
    - 파일을 고치기 전에는 바뀌는 부분(diff)을 보여 줍니다.
    - 명령은 실행하기 전에 승인을 받습니다.
  - 요청마다 바꾼 파일을 보여 주고, **되돌리기**로 원래대로 돌릴 수 있습니다.
  - 작업 폴더 밖의 파일은 읽거나 쓸 수 없습니다.
  - 작업 폴더에 `ADDI.md`나 `AGENTS.md`가 있으면 그 규칙을 따릅니다.
  - PC에 Python이 없으면 ADDi+ 안의 Python을 `python` 명령으로 씁니다. 표준 라이브러리만 쓸 수 있고 pip는 안 됩니다.
  - 서버가 도구 호출(function calling)을 지원하지 않으면 글 방식(`<tool_call>`)으로 자동 전환합니다.
- **HTML 앱**: HTML 파일 하나로 된 도구를 탭으로 추가하거나 지울 수 있습니다(왼쪽 아래 ＋).
  - 기본으로 *메일 작성* 앱이 들어 있습니다.

## 서버 자동 인식
- 연결하면 서버 종류를 알아냅니다: Ollama, vLLM, llama.cpp, 그 밖의 OpenAI 호환 서버.
- 역할(대화, 비전, OCR, 그림, 임베딩)마다 쓸 모델을 자동으로 정합니다.
- 주소가 틀리면 흔히 쓰는 포트(80/443/8000/11434/8080…)를 차례로 시도합니다.
- 설정 → **서버 진단**에서 대화, 도구 호출, 비전, 임베딩, OCR, 그림 그리기가 되는지 한 번에 확인합니다.

## HTML 앱 만들기
앱 HTML 안에서는 `addi` 객체를 바로 쓸 수 있습니다. 앱은 격리된 iframe 안에서 실행됩니다.
```js
const answer = await addi.chat("이 문장을 요약해 줘: ...");
const job = addi.chatStream({ system: "번역가", prompt: "Hello" }, (tok, full) => out.textContent = full);
const img = await addi.image("a cute robot");          // {b64, mime}
addi.copy(text); addi.toast("완료"); await addi.saveFile("결과.txt", text);
await addi.store.set("key", value); await addi.store.get("key");
addi.onTheme(t => ...);  // CSS 변수: --addi-bg, --addi-text, --addi-accent …
```
- 탭 이름은 `<title>`에서 가져옵니다.
- 탭 아이콘은 `<meta name="addi-icon" content="📊">`로 정합니다.

## 실행
- `ADDiPlus.exe`: 앱 창으로 실행합니다(Edge WebView2). 창을 띄울 수 없으면 브라우저로 엽니다.
- `ADDiPlus.exe --run-python script.py`: PC에 파이썬이 없어도 ADDi+에 들어 있는 파이썬으로 실행합니다.
- 개발할 때: `pip install -r requirements.txt` 후 `python main.py`
- 테스트:
  - `python -m unittest discover -s tests`
  - 화면 점검: `python tests/ui_check.py`
- 데이터 위치: `%LOCALAPPDATA%\ADDi+`
