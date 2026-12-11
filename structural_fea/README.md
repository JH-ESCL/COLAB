# STEP 3D 구조해석 (Python + matplotlib)

STEP 파일을 읽어 2차 사면체(10절점) 요소로 나누고, 하중·지지 조건으로 선형 정적 해석을 한 뒤
3D 결과(von Mises 응력, 변위)를 보여 줍니다. **GUI 프로그램**(`fea_gui.py`)과 **명령줄**(`step_fea.py`) 두 가지로 쓸 수 있습니다.

## 설치

```bash
pip install -r requirements.txt
```

- Windows·Mac 공식 Python에는 GUI용 Tkinter가 들어 있습니다.
- Linux에서는 `sudo apt-get install python3-tk libglu1-mesa libxcursor1 libxinerama1 libxft2`가 필요할 수 있습니다.
- `pypardiso`(Intel MKL 직접해법)는 x86-64 PC에서만 설치되며, 있으면 큰 모델을 훨씬 빨리 풉니다. Apple Silicon Mac 에서는 자동으로 건너뛰고 pyamg 로 풉니다.

## GUI로 쓰기 (추천)

- **Windows:** `실행_윈도우.bat` 더블클릭
- **Mac/Linux:** `./실행_맥_리눅스.sh`
- **직접 실행:** `python fea_gui.py [모델.step]`

| 순서 | 할 일 |
|---|---|
| 1 | **STEP 열기…** (또는 **예제 열기**: 브래킷과 예제 조건이 바로 채워짐) |
| 2 | 왼쪽 위 **면 목록**에서 면을 클릭 (Ctrl·Shift로 여러 개). 3D 화면에 노란색으로 표시되고, 화면의 번호와 목록 번호가 같습니다 |
| 3 | **③ 지지조건** 탭: 고정 방향(X/Y/Z)을 고르고 [선택한 면을 지지로 추가] |
| 4 | **④ 하중** 탭: 힘(N) 또는 압력(MPa)을 넣고 [선택한 면에 하중 추가]. 자중은 체크 한 번 |
| 5 | **② 재료** 탭: 재료 목록에서 고르거나 값 직접 입력 |
| 6 | **▶ 해석 실행** → **⑤ 결과** 탭에 안전율 판정(초록·주황·빨강), 최대값, 평형 검산 |
| 7 | 위쪽에서 **표시**(모델/von Mises/변위)와 **시점**을 바꾸고, 마우스로 돌려 봅니다 |
| 8 | **결과 저장…**: 그림 3장, 절점결과 CSV, 결과요약 JSON, 하중조건 JSON을 한 폴더에 저장 |

- **조건 저장/불러오기:** 하중조건을 JSON으로 저장합니다. 이 파일은 명령줄 도구에서도 그대로 쓸 수 있습니다.
- **요소 크기:** 기본은 "자동"입니다. 숫자(mm)를 넣고 [다시 분할]을 누르면 지정한 크기로 다시 나눕니다. 지지·하중 조건은 유지됩니다.
- **입력 확인:** 지지가 없거나, 숫자 입력이 잘못됐거나, 지지가 부족해 물체가 움직이면 해석 전에 안내창이 뜹니다.
- **작업 중 화면:** 해석은 별도 스레드에서 돌아서 창이 멈추지 않습니다. 진행 상황은 아래 기록창에 나옵니다.

![모델과 면 선택](화면/1_모델_면선택.png)
![해석 결과](화면/2_해석결과.png)

## 명령줄로 쓰기

```bash
python make_example_step.py            # 예제 bracket.step 생성 (내 STEP 파일이 있으면 생략)
python step_fea.py bracket.step --faces            # 면 번호 목록 + 00_면번호.png
python step_fea.py bracket.step -c example_loads.json        # 해석 + 그림
python step_fea.py bracket.step -c example_loads.json --show # 그림 창을 띄워 마우스로 회전
python validate.py                      # 외팔보로 보 이론과 비교 (검증)
```

결과는 `<파일이름>_결과/` 폴더에 저장됩니다.

| 파일 | 내용 |
|---|---|
| 00_면번호.png | STEP 면 번호 (`--faces`) |
| 01_모델_경계조건.png | 지지면(파랑), 하중면(주황), 하중 화살표 |
| 02_von_Mises_응력.png | 변형 형상 위 von Mises 응력 스펙트럼, 최대 위치 표시, 안전율 |
| 03_변위.png | 변위 크기 스펙트럼 |
| 결과요약.json | 최대값과 위치, 하중·반력 합계, 안전율 |
| 절점결과.csv | 절점별 좌표, 변위, 응력 6성분, von Mises |

## 하중 조건 JSON

단위: 좌표 mm, 힘 N, 압력·E·응력 MPa, 밀도 t/mm³ (강재 7.85e-9), 중력 mm/s² (−9810).

```json
{
  "material": {"E": 205000, "nu": 0.3, "density": 7.85e-9, "yield": 275},
  "mesh": {"size": 4.0},
  "supports": [
    {"name": "벽 고정면", "select": {"plane": ["x", 0]}, "fix": ["x", "y", "z"]}
  ],
  "loads": [
    {"name": "끝단 하중", "select": {"plane": ["x", 140]}, "force": [0, 0, -2000]},
    {"name": "윗면 압력", "select": {"faces": [8]}, "pressure": 1.5}
  ],
  "gravity": [0, 0, -9810],
  "plot": {"views": [[25, -55], [-20, -125]], "deform_scale": "auto", "vmax_stress": null}
}
```

- **선택자 `select`** (경계면 삼각형을 고름)
  - `{"faces": [번호, ...]}`: `--faces`로 확인한 STEP 면 번호
  - `{"plane": ["x", 값]}`: 그 평면 위에 있는 면
  - `{"box": [x0, y0, z0, x1, y1, z1]}`: 상자 안에 완전히 들어가는 면
- **지지 `fix`**: 막을 방향. 생략하면 x, y, z 모두 고정. 롤러는 `["z"]`처럼 일부만.
- **하중**
  - `force`: 총 힘 [Fx, Fy, Fz] (N)을 선택 면적에 고르게 분포
  - `moment`: 모멘트 [Mx, My, Mz] (N·mm). 선택 면의 도심을 기준으로 선형 분포 표면력으로 겁니다 (합력 0). `"about": [x, y, z]`를 주면 그 점 기준 모멘트로 보고 `force`와 함께 도심으로 옮깁니다. `force`와 함께 쓸 수 있습니다.
  - `pressure`: 면에 수직인 압력 (MPa), +는 면을 누르는 방향
- **`gravity`**: 자중 (material.density 필요). 빼려면 줄을 지웁니다.
- **`mesh.size`**: 요소 크기 (mm). 작을수록 정확하지만 느립니다. 생략하면 모델 대각선 길이의 1/30.
- **`plot.views`**: [고도, 방위] 각도 두 개. **`vmax_stress`**: 색 범위 상한을 고정할 때 (예: 허용응력).

## 파이썬에서 부르기 (연동 해석용)

저장소 루트에서 `structural_fea` 패키지로 불러 씁니다. 그림은 그리지 않고 결과 값만 돌려줍니다.

```python
from structural_fea.api import StructuralModel, solve_step

m = StructuralModel("structural_fea/bracket.step", mesh_size=4)   # 메시는 한 번만 만듦
print(m.faces())                                                     # 면 번호 → 면적, 도심, 법선
r = m.solve(
    supports=[{"name": "벽", "select": {"plane": ["x", 0]}}],
    loads=[{"name": "연결부", "select": {"plane": ["x", 140]},
            "force": [0, 0, -2000], "moment": [0, 5.0e4, 0]}],
    material={"E": 205000, "nu": 0.3, "yield": 275},
)
r["max_von_mises"], r["max_displacement"], r["safety_factor"]
r["load_displacements"]["연결부"]     # 그 면의 평균 변위 [ux, uy, uz] (mm)
```

- `solve_step(step, supports, loads, material, mesh_size, gravity)`는 메시 생성과 풀이를 한 번에 합니다.
- 반환값: `max_von_mises`, `max_von_mises_at`, `max_displacement`, `max_displacement_at`, `safety_factor`, `equilibrium_error`, `load_displacements`, `summary`, 그리고 절점 배열 `nodes`, `displacement`, `von_mises`, `stress`.
- 잘못된 입력(지지 없음, 선택 결과 없음 등)은 `step_fea.FEAError`로 알려 줍니다.
- 테스트: 저장소 루트에서 `python -m pytest structural_fea/tests -q` (외팔보 끝단 힘·모멘트를 보 이론과 비교, 브래킷 예제 회귀).

## 해석 방법과 검증

- gmsh(OpenCASCADE)로 STEP을 읽고 10절점 사면체로 분할합니다. 여러 솔리드는 맞닿은 면을 공유하도록 합칩니다 (접착 가정).
- 강성행렬은 4점 가우스 적분으로 만듭니다. 풀이는 pypardiso 가 있으면 PARDISO 직접해법, 없으면 자유도 2만 개 초과 시 블록 AMG 전처리 CG(pyamg), 그 이하는 scipy 직접해법입니다. (H빔 53만 자유도: PARDISO 10초, AMG 약 2분)
- 응력은 요소 꼭짓점에서 구해 절점마다 평균합니다.
- `validate.py`: 20×20×200 mm 외팔보 끝 처짐 FE 0.978 mm, 티모셴코 보 이론 0.983 mm (−0.5%). 고정단 굽힘응력 FE 149.6 MPa, 보 이론 150.0 MPa.
- 모든 해석은 하중 합계 + 반력 합계 = 0 을 출력해 평형을 확인합니다.

## 예제 2: H형강 (얇고 긴 형상)

브래킷 외에 다른 형상도 그대로 됩니다. `make_hbeam_step.py` 가 KS 규격 H-200×100×5.5×8 (루트 필렛 r8), 길이 1.2 m 보를 STEP 으로 만들고, 단면 성질(A, Iy)을 CAD 단면에서 계산해 `hbeam_단면.json` 에 저장합니다. 하부 플랜지 양 끝 받침 패치(폭 20 mm)와 상부 플랜지 중앙 하중 패치(폭 60 mm)를 별도 면으로 나눠 두어 GUI 에서 바로 고를 수 있습니다.

```bash
python make_hbeam_step.py
```
```bash
python step_fea.py hbeam.step -c hbeam_캔틸레버.json -o hbeam_캔틸레버_결과
```
```bash
python step_fea.py hbeam.step -c hbeam_단순보.json -o hbeam_단순보_결과
```
```bash
python hbeam_검증.py
```

| 경우 | 항목 | 보 이론 | FE | 차이 |
|---|---|---|---|---|
| 캔틸레버 (끝단 20 kN) | 끝단 처짐 | 3.400 mm | 3.370 mm | −0.9% |
| | x=300 플랜지 σx | ±99.7 MPa | +99.7 / −99.6 MPa | 0.1% 이내 |
| 단순보 (중앙 50 kN) | 중앙 처짐 | 0.640 mm | 0.626 mm | −2.1% |
| | x=300 플랜지 σx | ±40.2 MPa | −37.4 / +38.3 MPa | 5~7% |

보 이론 처짐에는 웨브 전단변형(PL/GA)을 포함했습니다. 단순보 응력이 조금 작은 것은 받침 패치가 면으로 고정돼 보 끝 회전을 약간 막기 때문입니다 (패치를 좁힐수록 이론에 가까워짐, `--bearing` 옵션).

결과를 읽을 때 주의할 점:
- 캔틸레버 최대 von Mises 179 MPa 는 고정단 플랜지 모서리(완전 고정 + 포아송 구속)의 국부값이고, 보 이론 고정단 응력은 133 MPa 입니다.
- 단순보 최대 358 MPa (안전율 0.77) 는 얇은 웨브(5.5 mm) 바로 위 하중 패치 가장자리의 국부 집중입니다. 보 굽힘응력은 79 MPa 수준이지만, 실제로도 보강재(스티프너)나 지압판 없이 50 kN 을 좁은 면에 거는 것은 피해야 하는 상세입니다.
- 얇은 판(플랜지 8 mm)은 두께 방향으로 요소가 1~2개뿐이므로 요소 크기를 판 두께 근처(여기서는 10 mm)로 두는 것이 좋습니다. 더 줄이면 자유도가 빠르게 늘어납니다.

![H빔 처짐 비교](hbeam_이론비교.png)

## 한계

- 선형 탄성, 미소변위, 정적 해석입니다. 접촉, 볼트 예압, 소성, 좌굴, 진동은 다루지 않습니다.
- 날카로운 안쪽 모서리와 지지면 가장자리는 이론상 응력이 무한대라, 요소를 줄일수록 최대값이 커집니다. 그런 곳의 값은 설계 판단에 그대로 쓰지 마세요.
- 면 전체를 완전 고정하는 것은 실제 볼트 체결보다 단단한 가정입니다.
- STEP 단위는 mm로 변환해 읽습니다.
- 솔리드(체적)가 있는 STEP 만 됩니다. 면(서피스)만 있는 모델, 쉘·빔 요소 해석은 지원하지 않습니다. 얇고 긴 부재는 요소 수가 많아져 시간이 더 걸립니다.
