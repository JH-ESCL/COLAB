# webm_converter 작업 규칙

WebM → MP4 변환 Windows 프로그램 (Python tkinter + 번들 ffmpeg, PyInstaller 로 exe).
- `core.py`: 변환 로직(GUI 없음, 테스트 대상) · `app.py`: 화면 · `theme.py`: email_writer 와 같은 테마(복사본)
- 빌드: `.github/workflows/build-webm-converter-exe.yml` (Windows, 단위 테스트 → exe → `--smoke-test` 로 실제 변환 확인 → `webm-converter-latest` 릴리스)

## 버전 기록 (변경할 때마다 반드시)
코드를 바꾸는 커밋마다 버전을 올리고 아래를 함께 고친다.
1. `core.py` 의 `APP_VERSION`
2. `version_info.txt` 의 filevers/prodvers/FileVersion/ProductVersion
3. `CHANGELOG.md` 맨 위에 새 항목
4. 커밋 메시지 첫 줄에 버전 표기: `WebM 변환기 v1.0.1: ...`

- 번호 규칙: 새 기능 → 부 버전(1.0.0 → 1.1.0), 버그 수정·품질 개선만 → 수 버전(1.0.0 → 1.0.1), 사용 방법이 크게 바뀌면 주 버전
- 기록 문구는 사용자가 읽는 말로 짧게, 날짜는 작업한 날 (YYYY-MM-DD)
