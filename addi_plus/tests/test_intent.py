"""요청 의도 파악: 비슷한 말도 알맞은 기능(그림·아티팩트·고치기·대화)으로 보낸다."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import roles as R  # noqa: E402

CASES = [
    # (말, 직전 아티팩트 있음, 기대)
    ("간단한 계산기 만들어줘", False, "app"),
    ("우리 팀 출장비 정산하는 도구 하나 짜줘", False, "app"),
    ("할 일 목록 만들어 줄래?", False, "app"),
    ("가계부 만들어봐", False, "app"),
    ("로그인 화면 UI 만들어줘", False, "app"),
    ("소개 페이지 만들어줘", False, "app"),
    ("make a landing page", False, "app"),
    ("매출 차트 그려줘", False, "app"),
    ("이 데이터를 그래프로 보여줘", False, "app"),
    ("월별 매출을 시각화해줘", False, "app"),
    ("결재 흐름을 다이어그램으로 정리해줘", False, "app"),
    ("순서도 그려줘", False, "app"),
    ("고양이 그림 그려줘", False, "image"),
    ("귀여운 로봇 마스코트 그려줘", False, "image"),
    ("회사 로고 디자인해줘", False, "image"),
    ("고양이 일러스트 하나 뽑아줘", False, "image"),
    ("바다 풍경 이미지 생성해줘", False, "image"),
    ("우주에서 본 지구를 그림으로 그려줘", False, "image"),
    ("draw a cat", False, "image"),
    ("버튼을 더 크게 해줘", True, "app_edit"),
    ("색깔 파란색으로 바꿔줘", True, "app_edit"),
    ("다크 모드 기능도 넣어줘", True, "app_edit"),
    ("앱 만드는 법 알려줘", False, "chat"),
    ("그래프 그리는 법 알려줘", False, "chat"),
    ("주간 보고서 잘 쓰는 요령 알려줘", False, "chat"),
    ("보고서 작성해줘", False, "chat"),
    ("이거 번역해줘", False, "chat"),
    ("파이썬 코드 보여줘", False, "chat"),
    ("파이썬으로 엑셀 정리하는 프로그램 짜줘", False, "chat"),
    ("SQL 쿼리 만들어줘", False, "chat"),
]


class TestIntent(unittest.TestCase):
    def test_cases(self):
        for text, prev, want in CASES:
            with self.subTest(text=text):
                self.assertEqual(R.intent(text, prev)[0], want)

    def test_image_attached_is_chat(self):
        self.assertEqual(R.intent("이 사진 같은 그림 그려줘", False, True), ("chat", True))

    def test_unsure_goes_to_model(self):
        kind, sure = R.intent("한눈에 보이게 정리해서 화면으로 보여줘")
        self.assertFalse(sure)

    def test_parse(self):
        self.assertEqual(R.parse_intent("ARTIFACT", False), "app")
        self.assertEqual(R.parse_intent("<b>EDIT</b>", True), "app_edit")
        self.assertEqual(R.parse_intent("EDIT", False), "app")
        self.assertEqual(R.parse_intent("image.", False), "image")
        self.assertIsNone(R.parse_intent("모르겠음", False))


if __name__ == "__main__":
    unittest.main()
