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
  - **🕶 시크릿 대화**: 목록·기록에 남지 않고, 나가면 첨부 파일까지 지워집니다.
  - **앱 만들기**: “환율 계산기 만들어줘”처럼 요청하면 HTML 앱을 만들어 왼쪽 탭에 바로 추가합니다.
    같은 대화에서 “버튼을 더 크게 해줘”라고 하면 그 앱을 고칩니다.
  - **/ 명령**: 입력창에 `/`를 치면 /앱, /그림, /요약, /번역과 플러그인 명령이 나옵니다.
- **코딩**: 작업 폴더를 고르면 AI가 그 폴더의 파일을 보고, 찾고, 고치고, 명령(PowerShell)을 실행해 요청을 끝까지 처리합니다.
  - 권한: *매번 묻기* / *파일 수정은 자동* / *모두 자동*
    - 파일을 고치기 전에는 바뀌는 부분(diff)을 보여 줍니다.
    - 명령은 실행하기 전에 승인을 받습니다.
  - 요청마다 바꾼 파일을 보여 주고, **되돌리기**로 원래대로 돌릴 수 있습니다.
  - 작업 폴더 밖의 파일은 읽거나 쓸 수 없습니다.
  - 작업 폴더에 `ADDI.md`나 `AGENTS.md`가 있으면 그 규칙을 따릅니다.
  - PC에 Python이 없으면 ADDi+ 안의 Python을 `python` 명령으로 씁니다. 표준 라이브러리만 쓸 수 있고 pip는 안 됩니다.
  - 서버가 도구 호출(function calling)을 지원하지 않으면 글 방식(`<tool_call>`)으로 자동 전환합니다.
  - “○○ 앱 만들어줘”라고 하면 HTML 파일을 만든 뒤 `add_app` 도구로 ADDi+ 탭에 추가합니다.
- **HTML 앱**: HTML 파일 하나로 된 도구를 탭으로 추가하거나 지울 수 있습니다(왼쪽 아래 ＋).
  - 기본으로 *메일 작성* 앱이 들어 있습니다.

## MCP·플러그인 (설정 → MCP·플러그인)
- **MCP 서버**를 붙이면 대화·코딩 탭의 AI가 그 도구를 씁니다. 도구를 쓰기 전에 허용 여부를 묻고, 서버별로 ‘자동 허용’을 켤 수 있습니다.
  - Claude Desktop의 `mcpServers` JSON을 그대로 붙여 넣어 등록할 수 있습니다.
  - 명령 실행형(stdio: `npx`, `uvx`, `python`, exe)과 URL형(Streamable HTTP)을 모두 지원합니다.
  - `npx`형 서버는 Node.js, `uvx`형은 uv가 필요합니다. 없으면 설치 안내가 나옵니다.
- **플러그인(.zip)**: `plugin.json` 하나로 MCP 서버·HTML 앱·/명령·지침을 한 번에 설치하고 끄거나 지웁니다.
```json
{ "name": "사내 도구", "version": "1.0", "icon": "🧰",
  "mcpServers": { "db": { "command": "python", "args": ["${PLUGIN_DIR}/db_server.py"] } },
  "apps": [ { "file": "apps/report.html", "name": "보고서", "icon": "📊" } ],
  "commands": [ { "name": "요약", "description": "세 줄 요약", "prompt": "다음 글을 세 줄로 요약해 줘:\n{{input}}" } ],
  "instructions": "답변 끝에 출처를 붙인다." }
```

### MATLAB·Simulink 연결 (Simulink Agentic Toolkit)
1. MathWorks의 [Simulink Agentic Toolkit](https://github.com/matlab/simulink-agentic-toolkit) 설치 프로그램을 실행합니다.
   MATLAB R2023a 이상과 Simulink가 필요합니다.
   ```
   .\agentic-toolkit-installer.exe install --skip-configure --matlab-root "C:\Program Files\MATLAB\R2026a"
   ```
2. ADDi+ 설정 → MCP·플러그인 → ＋ MCP 서버 추가 → **MATLAB·Simulink**를 누릅니다.
   - `%APPDATA%\MathWorks\Agentic Toolkits`의 MATLAB MCP Server, Simulink 도구(`tools.json`), 스킬, 설치된 MATLAB 버전을 자동으로 찾습니다.
3. 방식을 고르고 **추가하고 연결**을 누릅니다.
   - **새 MATLAB을 띄워서 사용**: 버전, 시작 폴더, 창 표시 여부를 정합니다.
   - **이미 열린 MATLAB에 붙기**: MATLAB에서 `shareMATLABSession`을 먼저 실행합니다.
   - MATLAB 기본 도구 5개와 Simulink 도구 9개(`model_overview`, `model_read`, `model_edit`, `model_check` 등)가 연결됩니다.
4. 툴킷의 **스킬**(Simulink 작업 요령 문서)은 AI가 필요할 때 `read_skill` 도구로 읽습니다.
   - 내 스킬은 데이터 폴더의 `skills\<이름>\SKILL.md`에 두면 됩니다.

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
