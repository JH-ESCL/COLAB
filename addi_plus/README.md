# ADDi+ — 사내 LLM 통합 도우미

제작: 송지훈 연구원

사내 LLM 서버(기본 `http://llm.add.ai`)의 모델을 한 프로그램에서 쓰는 데스크톱 앱입니다.

## 탭
- **대화**: 질문 내용에 맞춰 모델을 자동으로 고릅니다.
  - 같은 뜻의 다른 말도 알아듣습니다(“로고 디자인해줘”·“일러스트 뽑아줘” → 그림, “정산 도구 짜줘”·“시각화해줘” → 아티팩트, “버튼 키워줘” → 방금 만든 것 고치기, “파이썬 코드 짜줘” → 글 답변). 규칙으로 애매하면 대화 모델에게 짧게 물어 고르고, 입력창 아래에 어떤 기능으로 처리할지 미리 보여 줍니다.
  - 글 → Qwen36
  - 이미지 첨부 → Gemma
  - “…그려줘” → Z-Image
  - 파일(PDF·Word·Excel·PPT·한글·텍스트·이미지)을 첨부할 수 있습니다.
  - 답변이 끝나면 입력창에 다음에 물어볼 말을 흐리게 추천합니다. Tab(또는 →)을 누르면 채워집니다. 설정 → 연결·모델에서 끌 수 있습니다.
  - 생각 과정은 접어서 보여 줍니다.
  - 다시 생성, 질문 고치기, 대화 검색·고정·삭제를 지원합니다.
  - **🕶 시크릿 대화**: 목록·기록에 남지 않고, 나가면 첨부 파일까지 지워집니다.
  - **아티팩트**: “환율 계산기 만들어줘”, “매출 차트 그려줘”, “소개 페이지 만들어줘”처럼 요청하면 HTML로 만들어 대화 오른쪽 패널에서 바로 실행해 보여 줍니다(미리보기·코드·복사·저장).
    같은 대화에서 “버튼을 더 크게 해줘”처럼 말하면 새 버전으로 고치고, 마음에 들면 **＋ 탭에 추가**로 왼쪽 탭의 앱이 됩니다(탭에 넣은 뒤 고치면 앱도 함께 바뀜).
    일반 답변 속의 완전한 ```html·SVG 코드 블록에도 **▶ 미리보기** 단추가 붙습니다.
    같은 대화에서 “버튼을 더 크게 해줘”라고 하면 그 앱을 고칩니다.
  - **문서 파일 내보내기**: “이 내용 문서로 만들어줘”, “발표 자료로 만들어줘”, “예산표를 엑셀로 줘”, “PDF로 뽑아줘”처럼 말하면
    대화 내용과 첨부 파일을 바탕으로 파일을 만듭니다.
    - 슬라이드·PPT·발표 자료·프레젠테이션 → **.pptx** (16:9, 표지·장 구분·표·발표자 메모)
    - 워드·docx·“문서로” → **.docx** (A4, 제목·목록·표·쪽 번호)
    - 엑셀·스프레드시트 → **.xlsx** (시트별 표, 숫자 서식, `=SUM()` 수식, 막대·선·원 차트, 틀 고정·필터)
    - PDF → **.pdf** (A4, 맑은 고딕 글꼴 포함), 마크다운 → **.md**, CSV → **.csv** (엑셀에서 한글이 안 깨지게 저장)
    - 답변 아래 카드의 **저장**(저장 위치 고르는 창)·**열기**(PowerPoint·Word로 바로 열기)
    - 이어서 “3번 슬라이드에 표 넣어줘”라고 하면 그 문서를 고쳐 새 버전을 만들고, “워드로도·PDF로도 만들어줘”라고 하면 같은 내용을 다른 형식으로 만듭니다.
    - “HTML 슬라이드 만들어줘”처럼 화면용을 원하면 아티팩트로 만듭니다.
    - 자세한 사용법: [문서 내보내기 가이드](docs/문서_내보내기_가이드.md)
  - **/ 명령**: 입력창에 `/`를 치면 /앱, /그림, /슬라이드, /워드, /엑셀, /PDF, /요약, /번역과 플러그인 명령이 나옵니다.
- **코딩**: 작업 폴더를 고르면 AI가 그 폴더의 파일을 보고, 찾고, 고치고, 명령(PowerShell)을 실행해 요청을 끝까지 처리합니다.
  - 권한: *매번 묻기* / *파일 수정은 자동* / *모두 자동*
    - 파일을 고치기 전에는 바뀌는 부분(diff)을 보여 줍니다.
    - 명령은 실행하기 전에 승인을 받습니다.
  - 요청마다 바꾼 파일을 보여 주고, **되돌리기**로 원래대로 돌릴 수 있습니다.
  - 작업 폴더 밖의 파일은 읽거나 쓸 수 없습니다.
  - 작업 폴더에 `ADDI.md`나 `AGENTS.md`가 있으면 그 규칙을 따릅니다.
  - PC에 Python이 없으면 ADDi+ 안의 Python을 `python` 명령으로 씁니다. pip도 들어 있어 `pip install 이름`이 됩니다.
  - 외부 라이브러리: **설정 → Python 라이브러리**에서 이름을 넣고 설치(또는 코딩 탭에서 `pip install`).
    `%LOCALAPPDATA%\ADDi+\pylibs` 한 곳에 설치되고, 내장 Python·PC Python 모두 바로 `import`합니다.
    - 인터넷이 막힌 PC: `.whl` 파일을 모은 폴더(공유 폴더 가능)를 지정하면 그 폴더에서만 설치합니다.
      받는 법(인터넷 되는 PC): `pip download 이름 -d 폴더 --only-binary=:all: --platform win_amd64 --python-version 3.12`
    - 사내 PyPI 미러(Nexus 등) 주소도 지정할 수 있습니다. 내장 Python은 컴파일이 필요 없는 wheel만 설치합니다.
  - 서버가 도구 호출(function calling)을 지원하지 않으면 글 방식(`<tool_call>`)으로 자동 전환합니다.
  - “○○ 앱 만들어줘”라고 하면 HTML 파일을 만든 뒤 `add_app` 도구로 ADDi+ 탭에 추가합니다.
- **HTML 앱**: HTML 파일 하나로 된 도구를 탭으로 추가하거나 지울 수 있습니다(왼쪽 아래 ＋).
  - 기본으로 *메일 작성*, *문서 검색*, *동영상 편집*, *수식 변환기*, *논문 읽기 도우미* 앱이 들어 있습니다.
    - **수식 변환기**: 일반 텍스트·LaTeX 수식 → LaTeX·MathML(Word/PowerPoint)·한글(HWP) 수식, 단위 변환, 공학 계산기. 인터넷 없이 동작합니다.
    - **논문 읽기 도우미**: PDF 논문 보기 + 요약·질문하기·그림/표 설명·참고문헌 정리. LLM은 **ADDi+에 연결된 서버·모델**을 그대로 씁니다(⚙에서 모델·언어만 고름).
    - 두 앱은 단독 HTML 파일로도 쓸 수 있고, 단독 파일을 고친 뒤 `python tools/embed_standalone_apps.py <수식변환기.html> <논문_읽기_도우미.html>`로 다시 옮깁니다.
  - **앱 폴더·직접 고치기**: 앱마다 `%LOCALAPPDATA%\ADDi+\apps\<앱 ID>\` 폴더가 있습니다(예: `apps\eqconv`, `apps\app_1a2b3c4d`).
    앱 관리의 **✏️** 또는 탭 오른쪽 클릭 메뉴에서 열 수 있습니다.
    - **설정 파일**: 이 폴더에 `settings.json` 같은 파일을 넣으면 앱이 `addi.files`로 읽습니다. 앱을 보고 있을 때 파일을 바꾸면 앱에 바로 알려 줍니다(`addi.files.onChange`).
    - **앱 고치기**: `index.html`을 메모장·VS Code 등으로 고쳐 저장하면 그 탭이 저절로 다시 열립니다. **🧑‍💻 코딩 탭에서 AI로 고치기**를 누르면 앱 폴더를 작업 폴더로 열어 AI에게 고쳐 달라고 할 수 있습니다.
    - **새 앱**: `apps` 폴더에 `index.html`이 든 새 폴더(이름은 영문·숫자·`_`·`-`)를 넣으면 몇 초 안에 탭이 생깁니다. 이름·아이콘은 `<title>`과 `<meta name="addi-icon" content="🔧">`에서 가져옵니다.
    - **기본 제공 앱**: 고치지 않은 기본 앱은 ADDi+를 새 버전으로 바꿀 때 함께 새 버전이 됩니다. 직접 고친 앱은 그대로 두고 앱 목록에 ‘직접 고침’으로 표시하며, ✏️ → **원래 버전으로 되돌리기**로 돌릴 수 있습니다(폴더의 다른 파일은 그대로).

## 📚 문서 검색 앱 (v1.4.0)
등록한 폴더의 문서를 읽어 색인하고, 질문하면 **그 문서만 근거로** 출처 번호와 함께 답합니다(RAG).
- **＋ 폴더 추가**로 폴더를 고르면(앱 창: 폴더 선택 창, 브라우저: 경로 입력) 바로 색인을 시작합니다. 여러 폴더를 등록하고, 체크한 폴더에서만 찾을 수 있습니다.
- 읽는 형식: PDF, Word, PowerPoint, Excel, **한글(HWP·HWPX)**, 텍스트. DRM 파일·스캔 PDF·이미지는 **파일 이름으로만** 찾습니다.
- 검색: 한국어 2글자 단위 키워드 검색(BM25) + 서버의 **문서 검색(임베딩)** 모델(bge-m3 등)로 의미 검색을 함께 씁니다. 임베딩 모델이 없거나 실패하면 키워드 검색만 씁니다.
- 고른 폴더의 문서가 모델 컨텍스트에 다 들어가면 **전체를** 읽고, 넘치면 관련 부분만 골라 넣습니다. 서버가 너무 길다고 하면 줄여서 다시 묻습니다.
- 답변의 **[1]**이나 아래 출처 칩을 누르면 근거 문단을 보여 주고, 원본 파일·폴더를 열 수 있습니다.
- **바뀐 파일만** 다시 읽습니다(앱을 열 때 자동, **다시 색인** 버튼). 지운 파일은 색인에서 빠지고, 폴더를 찾을 수 없으면(네트워크 드라이브 끊김 등) 색인은 그대로 둡니다.
- 색인 설정: 제외할 이름(`node_modules, *.tmp` 등), 건너뛸 파일 크기(기본 50MB).
- 색인은 `%LOCALAPPDATA%\ADDi+\docsearch.db` 한 파일에 저장됩니다(SQLite + numpy, 별도 서버 없음). 문서 내용은 임베딩 계산을 위해 설정한 LLM 서버로만 보내집니다.
- 다른 HTML 앱에서도 `addi.docs.search()`·`addi.docs.ask()`로 등록된 폴더를 검색할 수 있습니다(폴더 추가·삭제는 문서 검색 앱에서만).

## 🎬 동영상 편집 앱 (v1.5.0)
동영상·사진·음악을 타임라인에 놓고 잘라 붙인 뒤 **MP4**로 내보냅니다. 별도 프로그램 설치 없이 ADDi+에 들어 있는 ffmpeg으로 만듭니다.
- **가져오기**: ＋ 파일 추가(파일 열기 창, 여러 개) 또는 끌어다 놓기. 동영상 MP4·MOV·MKV·AVI·WMV·MTS…, 음악 MP3·WAV·M4A·FLAC…, 사진 JPG·PNG…
  - 원본은 그 자리에서 읽습니다(복사하지 않음). 끌어다 놓은 파일만 `%LOCALAPPDATA%\ADDi+\video\uploads`에 사본을 둡니다.
  - 미리보기 창이 못 여는 형식(AVI·WMV·HEVC 등)은 미리보기용 작은 MP4를 자동으로 만들어 씁니다. 내보내기는 언제나 원본으로 합니다.
- **타임라인**: 🎞 영상 / 🔤 글자 / 🎵 음악 세 줄.
  - 조각 양 끝을 끌어 앞뒤 자르기, 가운데를 끌어 순서 바꾸기, ✂ 자르기(S)로 재생 위치에서 나누기, 복제·삭제, 되돌리기(Ctrl+Z).
  - 조각마다 속도(0.25×~4×), 소리 크기·끄기, 서서히 나타나기/사라지기, 화면 맞춤(전체 보이기/꽉 채우기).
  - ＋ 색 화면: 제목 카드용 단색 화면.
  - ＋ 글자(T): 자막·제목. 크기·색·굵게·배경 상자, 미리보기에서 끌어 위치 옮기기. 미리보기와 똑같은 그림으로 영상에 넣습니다.
  - 🎵 배경 음악: 시작 위치·쓸 구간·소리 크기·페이드, ‘영상 길이에 맞추기’. 영상 소리와 섞입니다.
- **내보내기**: **MP4 (H.264 + AAC, 권장)**, WebM(VP9 + Opus), GIF(소리 없음), MP3(소리만). 해상도(1080p/720p/480p, 16:9·9:16·1:1·4:3), 24~60fps, 화질 3단계.
  저장 위치를 고르면 진행률·남은 시간을 보여 주고, 끝나면 파일·폴더를 바로 엽니다. 도중에 취소할 수 있습니다.
- 작업 중인 프로젝트는 자동 저장되어 다음에 열어도 그대로입니다.
- 다른 HTML 앱에서도 `addi.video.*`로 같은 엔진을 쓸 수 있습니다(아래 ‘HTML 앱 만들기’).
- 자세한 사용법: [동영상 편집 가이드](docs/동영상_편집_가이드.md)

## MCP·플러그인 (설정 → MCP·플러그인)
- **MCP 서버**를 붙이면 대화·코딩 탭의 AI가 그 도구를 씁니다. 도구를 쓰기 전에 허용 여부를 묻고, 서버별로 ‘자동 허용’을 켤 수 있습니다.
  - **추천 MCP**: 파일 탐색·웹 페이지 읽기·Git·SQLite·기억·시간·단계별 생각·브라우저 조작·Jira/Confluence·Notion·MATLAB 카드를 눌러 폴더나 토큰만 넣으면 연결됩니다.
  - **붙여넣기 (아무 형식)**: MCP 안내 페이지의 설정을 그대로 붙여 넣으세요. Claude Desktop·VS Code·Cursor JSON, `npx …`/`uvx …` 명령줄, `claude mcp add …`, 서버 주소(URL)를 모두 알아보고 미리 보여 줍니다.
  - **시험 연결**: 저장하기 전에 서버를 한 번 켜 보고 도구 목록이나 오류·서버 로그를 보여 줍니다.
  - **설치 도우미**: `npx`형 서버는 Node.js, `uvx`형은 uv가 필요합니다. 없으면 버튼 하나로 winget 설치(Windows), 설치 직후 다시 시작하지 않아도 찾습니다.
  - 명령 실행형(stdio)과 URL형(Streamable HTTP)을 모두 지원합니다. npx·uvx 서버는 처음에 내려받느라 1~2분 걸릴 수 있습니다.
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
await addi.download(csvText, "결과.csv", "text/csv");   // 저장 위치를 고르는 창 (<a download> 링크도 자동으로 이 창으로 저장)
await addi.store.set("key", value); await addi.store.get("key");
addi.onTheme(t => ...);  // CSS 변수: --addi-bg, --addi-text, --addi-accent …

// MCP 도구 (설정 → MCP에 연결한 서버). 도구를 쓸 때마다 앱 탭 위에 승인 카드가 뜹니다.
const tools = await addi.tools();                              // [{name, server, tool, description, inputSchema}]
const text = await addi.callTool("filesystem/read_text_file", { path: "C:\\메모.txt" });   // 직접 호출
const ans = await addi.chat({ prompt: "이 폴더 문서 요약해줘", tools: true });                // AI가 도구를 골라 씀
await addi.chat({ prompt: "...", tools: ["matlab"], onTool: ev => console.log(ev.t, ev.summary) });  // 서버 고르기·진행 알림

// 문서 검색 (문서 검색 앱에 등록한 폴더)
const hits = await addi.docs.search("출장비 한도", { k: 5 });         // [{name, path, loc, text, score, id}]
const r = await addi.docs.ask("출장비 한도는?", {}, (tok, full) => out.textContent = full);
// r = {answer: "…[1]", sources: [{n, name, loc, text, path}], cited: [1]}

// 앱 폴더의 파일 (%LOCALAPPDATA%\ADDi+\apps\<앱 ID>\ — 자기 폴더만 보임)
const cfg = await addi.files.json("settings.json", { 단위: "mm" });   // 없으면 기본값. 메모장 UTF-8·ANSI 모두 읽음
const txt = await addi.files.read("conf/목록.txt");                     // 하위 폴더도 됨
const logo = await addi.files.dataUrl("logo.png");                      // <img src>에 바로
await addi.files.list();                                                 // [{name, size, mtime}]
await addi.files.write("state.json", { last: Date.now() });              // 문자열·객체·Blob. index.html·실행 파일(.exe·.js 등)은 못 씀
addi.files.onChange(list => location.reload());                          // 사용자가 폴더의 파일을 바꾸면

// 동영상 (동영상 편집 앱과 같은 ffmpeg 엔진)
const { added } = await addi.video.pick();                            // 파일 열기 창 → [{id, name, kind, duration, width, height, has_audio}]
const m = await addi.video.upload(file, (done, total) => …);         // File/Blob 올리기
const job = await addi.video.render({ format: "mp4", width: 1280, height: 720, fps: 30,
  clips: [{ media: m.id, in: 2, out: 8 }, { media: "color:#000000", out: 2 }] }, { name: "요약 영상" });   // 저장 위치를 묻고 시작
const st = await addi.video.job(job.id);                              // {state: "running"|"done"|"error"|"cancelled", progress, path}
```
- 대화에서 “○○ 앱 만들어줘”로 만들 때도, 연결된 MCP 도구 목록을 AI에게 알려 줘서 필요하면 앱이 그 도구를 쓰도록 만듭니다.
- 탭 이름은 `<title>`에서 가져옵니다.
- 탭 아이콘은 `<meta name="addi-icon" content="📊">`로 정합니다.

## 앱 배포 (설정 → 앱 관리)
- **내보내기**: 앱 목록의 📤에서 고릅니다. 다운로드 폴더에 저장됩니다.
  - `.html`: 앱 파일 하나. 버전·만든 사람·필요한 MCP 서버가 메타 태그로 들어갑니다.
  - `.zip`: 앱 + 앱이 쓰는 MCP 서버 설정. 토큰·비밀번호 같은 값은 비워서 내보냅니다.
- **가져오기**: ＋ 앱 추가에 `.html`이나 `.zip`을 끌어다 놓습니다.
  - 같은 공유 앱이면 새 탭을 만들지 않고 새 버전으로 바꿉니다.
  - 필요한 MCP 서버가 이 PC에 없으면 알려 줍니다.
- **공유 앱 모음**: 팀이 함께 쓰는 폴더(예: `\\파일서버\공유\ADDi-apps`)를 정합니다.
  - 📤 → ‘공유 폴더에 올리기’로 게시합니다. 설명을 쓰고, 버전은 비워 두면 1.0 → 1.1처럼 자동으로 올라갑니다.
  - 팀원은 목록에서 **설치**, 새 버전이 나오면 **업데이트**를 누릅니다. ADDi+를 켤 때 업데이트가 있으면 알려 줍니다.
  - 남이 올린 앱은 확인을 한 번 더 받고서야 덮어쓸 수 있고, 공유 폴더에서 내리는 것은 올린 사람만 할 수 있습니다.
  - 누가 보고 누가 올릴지는 그 폴더의 파일 서버 권한으로 관리합니다.

## 보안
- 화면 서버는 이 PC의 `127.0.0.1`에서만 열립니다. 첫 화면은 실행할 때 만든 **1회용 주소**로만 열리고(그 뒤로는 HttpOnly 쿠키),
  같은 PC의 다른 프로그램·다른 사용자가 주소만 알아서는 열 수 없습니다. 주소를 다시 쓰려면 ADDi+를 다시 실행하세요.
- HTML 앱·아티팩트는 격리된 창에서 돌고, `fetch`·XHR로 바깥 서버에 직접 접속할 수 없습니다(LLM·문서 검색·동영상은 `addi.*`로).
  - 다른 앱이 **문서 검색** 색인을 처음 읽을 때 허락을 묻습니다.
  - 앱의 파일 저장(`addi.saveFile`·`addi.download`·동영상 내보내기)은 언제나 저장 위치를 묻습니다. 창을 못 띄워 다운로드 폴더에 둘 때 실행 파일 형식(.exe·.bat·.lnk 등)은 `.txt`를 붙입니다.
- 플러그인은 MCP 도구 **자동 승인**을 스스로 켤 수 없습니다(설정에서 사용자가 켬).
- exe 옆 `WebView2` 폴더의 런타임은 Microsoft 서명이 유효할 때만 씁니다. exe와 이 폴더는 다른 사람이 쓸 수 없는 폴더에 두세요.
- 공식 exe(Releases)는 main 브랜치에서만 만들고, 같은 곳의 `ADDiPlus.exe.sha256`으로 받은 파일을 확인할 수 있습니다
  (PowerShell: `Get-FileHash ADDiPlus.exe`).

## 실행
- `ADDiPlus.exe`: 앱 창으로 실행합니다(Edge WebView2). 창을 띄울 수 없으면 **Edge(없으면 Chrome)의 앱 창**으로 엽니다. 기본 브라우저(IE일 수 있음)는 둘 다 없을 때만 씁니다.
- WebView2가 설치되지 않은 PC(폐쇄망 등): 관리자 권한 없이도 앱 창을 쓰려면 Microsoft에서 받은 **WebView2 Fixed Version 런타임**(.cab)을 풀어 `ADDiPlus.exe` 옆 `WebView2` 폴더에 둡니다.
  ```
  ADDiPlus.exe
  WebView2\
    Microsoft.WebView2.FixedVersionRuntime.<버전>.x64\   ← 이 폴더 안에 msedgewebview2.exe
  ```
  공유 폴더 등 다른 곳에 둘 때는 환경 변수 `ADDI_WEBVIEW2`에 그 경로를 넣습니다. 이 런타임은 자동 업데이트되지 않으므로 주기적으로 새 버전으로 바꿔 줍니다.
  어떤 방식으로 열렸는지는 `%LOCALAPPDATA%\ADDi+\logs\startup.log`에서 볼 수 있습니다.
- `ADDiPlus.exe --run-python script.py`: PC에 파이썬이 없어도 ADDi+에 들어 있는 파이썬으로 실행합니다.
- 개발할 때: `pip install -r requirements.txt` 후 `python main.py`
- 테스트:
  - `python -m unittest discover -s tests`
  - 화면 점검: `python tests/ui_check.py`
  - 가이드북 캡처: `python tests/guide_shots.py . docs/guide` (빨간 테두리·번호가 들어간 화면 38장)
  - 만든 파일 모습: `python tests/guide_doc_files.py docs/guide` (LibreOffice 필요, g35e)
  - 문서 내보내기 가이드: [docs/문서_내보내기_가이드.md](docs/문서_내보내기_가이드.md)
  - 동영상 편집 화면 캡처: `python tests/guide_video_shots.py . docs/guide` (g36*), 가이드: [docs/동영상_편집_가이드.md](docs/동영상_편집_가이드.md)
  - 기본 앱(수식 변환기·논문 도우미) 점검: `python tests/builtin_apps_check.py <PDF 파일> [폴더]`
  - 가이드북 PDF: `python tests/guidebook_pdf.py 가이드북.pdf` (README + 문서 내보내기 + 동영상 편집)
- 데이터 위치: `%LOCALAPPDATA%\ADDi+`
