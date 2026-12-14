# 🎬 WebM → MP4 변환기

WebM 동영상을 어디서나 재생되는 MP4(H.264 + AAC)로 바꿔 주는 Windows 프로그램이에요.
설치나 인터넷 연결 없이 exe 하나로 동작해요(변환 도구 ffmpeg 가 안에 들어 있어요).

## 내려받기
[WebMConverter.exe](https://github.com/jh-escl/colab/releases/download/webm-converter-latest/WebMConverter.exe)

> 처음 실행할 때 Windows SmartScreen 이 "알 수 없는 게시자"라고 막으면 **추가 정보 → 실행** 을 누르세요.
> 첫 실행은 압축을 푸느라 몇 초 걸려요.

## 사용법
1. 파일을 창으로 끌어다 놓거나 **＋ 파일 추가** 로 고르기 (여러 개 가능, 폴더를 놓으면 안의 WebM 전부)
2. 화질과 저장 위치 고르기
3. **▶ 변환 시작** — 끝나면 저장 폴더가 열려요

- exe 아이콘 위로 WebM 파일을 끌어다 놓아도 바로 목록에 들어가요.
- 완료된 줄을 두 번 누르면 파일 위치가, 실패한 줄을 두 번 누르면 이유가 보여요.
- 같은 이름의 MP4 가 있으면 `이름 (1).mp4` 로 저장해요(덮어쓰지 않음).

| 화질 | 설명 |
|---|---|
| 보통 | 용량 작게 (CRF 26) |
| 높음 (추천) | 눈으로 차이 거의 없음 (CRF 21) |
| 최고 | 원본에 가장 가깝게, 용량 큼 (CRF 17) |

이미 H.264/AAC 로 된 영상(MKV 등)은 다시 인코딩하지 않고 그대로 옮겨서 빠르고 화질 손실이 없어요.

## 직접 실행 (개발용)
```
pip install -r requirements.txt
python app.py
python -m unittest tests.test_core -v
```
