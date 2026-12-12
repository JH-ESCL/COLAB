# 구조-동역학-공력 연동 해석 (multiphysics)

STEP 형상을 공력 해석 → 다물체 동역학 → 구조 FEM 으로 **단방향 또는 양방향 연동**해, 돌풍·기동 같은 시간에 따라 변하는
공력 하중이 기구(힌지·스프링)를 거쳐 지지 구조에 만드는 **최대 응력**을 한 번에 계산합니다.

```
 STEP (날개 등)                    STEP (부품 질량특성)                STEP (지지 구조)
      │                                  │                                  │
 ┌────▼─────────────┐  F, M (작용점)  ┌────▼──────────────────┐  조인트 반력  ┌────▼─────────────────┐
 │ 1. 공력           │ ─────────────► │ 2. 다물체 동역학       │ ───────────► │ 3. 구조 FEM          │
 │ aero_analysis    │  × (V(t)/V0)²  │ dynfem mbd            │  + 연결 스프링 │ step_fea (정적)      │
 │ 패널법 + 표면마찰  │   돌풍 이력     │ 강체·조인트·스프링      │  임계 시각     │ Tet10, von Mises     │
 └──────────────────┘                └───────────────────────┘              └──────────────────────┘
```

솔버는 이 저장소의 `aero_analysis/`, `dynamics_fem/`, `structural_fea/` (step_fea) 를 그대로 쓰고, 이 폴더는 단계 사이의
**하중 전달(단위·좌표·작용점·부호)** 과 결과 정리만 담당합니다.

## 단방향 / 양방향

| `coupling.mode` | 흐름 | 언제 |
|---|---|---|
| `one_way` (기본) | 공력 → MBD → 구조. 공력 하중은 동압 배율로만 변함 | 변형·자세 변화가 작아 공력에 영향이 없을 때. 빠름 |
| `two_way` | 공력 ⇄ MBD ⇄ 구조를 **매 시간 단계 함께 적분** | 날개 자세·구조 변형이 받음각을 바꾸는 경우 (정적 공탄성 비틀림, 공력 감쇠, 돌풍 응답 증폭) |

양방향에서 주고받는 것:

```
            α_eff = α0 + 피치 − v_z(¾c)/V          피치·피치 속도·지지점 운동
 공력 표 F(α), M(α) ◄──────────────────────── 날개 (MBD 강체) ◄──── 힌지·스프링 ────┐
 (패널법 받음각 스윕)  ────────────────────────►                                     │
            F, M × (V/V0)², 날개와 함께 회전                                         ▼
                                                                  유연 지지점 (step_fea 6×6 축약 강성 + 집중 질량)
                                                                           │ 임계 시각 연결 하중
                                                                           ▼
                                                                  step_fea 전체 모델로 응력 복원
```

- **공력 ↔ MBD**: 공력 해석을 받음각 스윕(`alpha_table`)으로 돌려 표를 만들고, 매 단계 날개의 현재 피치와
  ¾ 시위점 수직 속도로 유효 받음각을 구해 표에서 하중을 찾습니다 (준정상, C(k) = 1).
  비순환 피치 감쇠 −πρb³V(½ − a)α̇ 를 함께 넣습니다 (없으면 힌지가 ¼ 시위 뒤일 때 가짜 피치 플러터가 생김).
- **구조 ↔ MBD**: step_fea 구조 모델에 연결 면 단위 하중 6개를 걸어(강성 행렬 1회 분해) 6×6 유연도를 만들고,
  그 역행렬을 강성으로 하는 '유연 지지점' 부품을 MBD 에 넣습니다. 힌지·스프링은 지면 대신 이 부품에 붙습니다.
  구조 변형(기둥 끝 처짐·회전)이 날개 위치·자세를 바꾸고 다시 공력에 반영됩니다.
- 실행: `python run_coupled.py examples/wing_pylon/wing_pylon.yaml --mode two_way --out examples/wing_pylon/results_two_way`
- 비교: `python examples/wing_pylon/compare_modes.py` → `results_compare/comparison.md`
- 시각화: `python examples/wing_pylon/visualize.py` → `results_visual/01_data_flow.png` (해석별 데이터 흐름도), `02_results_overview.png` (단계별 결과 종합)

## 실행

```bash
pip install -r requirements.txt
cd examples/wing_pylon
python make_geometry.py                     # wing.step, pylon.step 생성 (저장소에 이미 있음)
python ../../run_coupled.py wing_pylon.yaml # 약 1~2 분 → results/report.md
python -m pytest ../../tests -q             # 검증 (약 3 분)
```

Python 에서:

```python
from coupled import run_coupled
S = run_coupled("examples/wing_pylon/wing_pylon.yaml")
S["structure"]["cases"][0]["max_von_mises_MPa"]
```

## 예제: 피치 힌지 날개 + H형강 기둥, 1-cosine 돌풍

| 단계 | 모델 |
|---|---|
| 공력 | NACA 0012 직사각형 날개 (시위 800 mm, 스팬 3200 mm), V0 = 30 m/s, α = 6°, 패널 약 2900개 |
| 동역학 | 날개 (STEP 에서 질량특성, 약 20 kg) — 힌지(40 % 시위, y축 회전) + 비틀림 스프링(피치 8 Hz) — 지면. 돌풍 30 → 40 → 30 m/s (0.1~0.25 s) |
| 구조 | H-100×100×6×8 기둥 (높이 950 mm, SS275), 바닥 고정, 꼭대기 면에 힌지 하중. step_fea Tet10 (절점 약 6.5만) |

결과 (`examples/wing_pylon/results/report.md`):

| 항목 | 값 |
|---|---|
| CL / Cm(힌지) | 0.396 / +0.070 |
| 정상 상태 → 돌풍 최대 동압 배율 | 1.78 |
| 구조가 받는 최대 힘 (양력 − 무게) | 794 N |
| 연결 면 최대 모멘트, 동적 증폭 | 122 N·m, 1.07 |
| 기둥 최대 von Mises / 안전계수 (step_fea) | 3.55 MPa / 77.5 |
| 기둥 끝단 변위: step_fea vs 외팔보 이론 | 0.0920 vs 0.0911 mm (+1.0 %) |
| 같은 하중을 dynfem 으로 풀었을 때 | 3.66 MPa, 끝단 변위 +0.8 % (E 210 GPa) |

### 단방향 vs 양방향 (`examples/wing_pylon/results_compare/comparison.md`)

| 항목 | 단방향 | 양방향 | 비 (양/단) |
|---|---|---|---|
| 날개 최대 피치 [deg] | 5.759 | 12.2 | 2.12 |
| 유효 받음각 최대 [deg] | 6 | 18.39 | 3.06 |
| 기둥 최대 힘 [N] | 794 | 2493 | 3.14 |
| 기둥 꼭대기 최대 모멘트 [N·m] | 122 | 509.5 | 4.18 |
| 최대 von Mises [MPa] | 3.546 | 13.8 | 3.89 |
| 안전율 | 77.55 | 19.93 | 0.257 |
| 최대 변위 [mm] | 0.09284 | 0.3746 | 4.04 |

![](examples/wing_pylon/results_compare/compare_time_history.png)

양방향에서는 공력 모멘트가 받음각과 함께 커지는 '공력 음강성' 때문에 정상 상태 피치가 2.6° → 4.2° 로 커지고,
돌풍 때 피치·하중이 크게 증폭됩니다 (이 예제의 비틀림 발산 속도 ≈ 50 m/s, 돌풍 최대 40 m/s).
대신 공력 감쇠로 돌풍 후 진동은 빨리 줄어듭니다. 유효 받음각이 실속 경고 각(12°)을 넘으므로
패널법(실속 없음)의 양방향 하중은 상한값으로 보세요.

### 단방향 결과 그림

| 공력 하중 이력 | 구조로 넘기는 하중과 임계 시각 |
|---|---|
| ![](examples/wing_pylon/results/01_aero_load_history.png) | ![](examples/wing_pylon/results/03_interface_loads.png) |

| 표면 Cp | 날개 피치 응답 | 기둥 von Mises |
|---|---|---|
| ![](examples/wing_pylon/results/aero/01_surface_cp.png) | ![](examples/wing_pylon/results/02_joint_angle.png) | ![](examples/wing_pylon/results/structure/max_moment/02_von_Mises_응력.png) |

## 입력 파일

전체 예시는 `examples/wing_pylon/wing_pylon.yaml`. 각 솔버 입력은 그 솔버의 형식 그대로 넣거나(`input: {...}`)
파일 경로로 줍니다(`input: aero.yaml`, 상대 경로는 그 파일 기준).

| 구역 | 항목 | 설명 |
|---|---|---|
| `aero` | `input` | `aero_analysis` 입력 (`run_aero.py` 와 같은 형식). `reference.moment_center` 는 작용점으로 자동 설정 |
| | `roi` | 합력을 넘길 영역 이름 (기본 `total`) |
| `mbd` | `input` | `dynfem mbd` 입력. 공력 하중 `aero_force`·`aero_moment` 가 자동 추가됨. `analysis.dynamic` 필수, `analysis.static: true` 권장 (정상 하중에서 평형 후 시작) |
| `structure` | `solver` | `step_fea` (기본, `structural_fea/`) 또는 `dynfem` (`dynamics_fem/` 의 `dynfem run`) |
| | `input` | step_fea: `{step_file, mesh_size (mm), material: {E (MPa), nu, yield}, supports: [{name, select, fix}], loads, gravity}`. dynfem: `dynfem run` 입력 (예: `examples/wing_pylon/structure_dynfem.yaml`). 연결 면 하중과 정적 해석은 자동 추가 |
| | `flexible` | (양방향) `{part_name, mass_fraction (기본 0.25), damping_ratio (기본 0.02)}` 축약 구조의 집중 질량·감쇠 |
| | `beam_check` | (선택) 외팔보 이론 비교: `A, I, c, length` (구조 단위), `axis`(기둥 축), `bending`(모멘트 축) |
| `coupling` | `mode` | `one_way` (기본) / `two_way` (명령행 `--mode` 로도 지정) |
| `coupling.aero_to_mbd` | `part`, `point` | 공력 하중을 받을 MBD 부품과 작용점 [MBD 길이 단위] |
| | `rate_point` | (양방향) 유효 받음각 속도 보정점, 보통 ¾ 시위점 [MBD 단위] |
| | `alpha_table` | (양방향) 공력 표 받음각 범위 `{min, max, step}` [deg] (기본 −6 ~ 20, 2) |
| | `alpha_stall` | (양방향) 실속 경고 각 [deg] (기본 12) |
| | `noncirculatory` | (양방향) 비순환 피치 감쇠 (기본 true) |
| | `frame` | `ground` (하중 방향 고정, 기본 권장) / `part` (부품 자세를 따라 회전) |
| | `rotation` | (선택) MBD 축 → 공력 해석 축 3×3 회전행렬 (기본 단위행렬: 두 해석 모두 x 하류, z 위) |
| | `history` | 동압 배율 `(V(t)/V0)²`: `{type: constant}` / `{type: gust_1cos, t0, duration, dV}` / `{type: table, time, velocity 또는 factor}` |
| `coupling.mbd_to_structure` | `joint` | 반력을 구조로 넘길 조인트 |
| | `structure_side` | 구조가 조인트의 `j` (기본) 인지 `i` 인지 |
| | `include_forces` | 같은 연결부의 힘 요소도 전달 (`auto`: 조인트와 같은 두 부품을 잇는 스프링·비틀림 스프링·부싱 모두) |
| | `where` | 구조 모델의 연결 면 선택. step_fea: `{plane: [z, -50]}` / `{faces: [..]}` / `{box: [x0,y0,z0,x1,y1,z1]}`, dynfem: `{plane: {axis, value}}` / `box` / `near` / `surfaces` |
| | `translate` | (선택) MBD 좌표 → 구조 좌표 평행이동 [구조 길이 단위] |
| | `instants` | 정적 해석할 임계 시각: `max_force`, `max_moment` (연결 면 중심 기준), 또는 시각 숫자 |
| `output` | `dir`, `dpi`, `plots` | 결과 폴더 등 |

## 하중 전달 규칙

1. **공력 → MBD**: ROI 의 압력+마찰 합력 `F` 와, 작용점 기준 모멘트 `M` (공력 해석의 모멘트 기준점을 작용점으로 둠).
   MBD 에는 `F·s(t)`, `M·s(t)` 를 `force`/`torque` 요소로 넣습니다 (`s(t)` 는 `INTERP` 표 식). 토크 단위 N·m → N·(모델 길이).
2. **MBD → 구조**: 조인트 반력 (I 부품이 받는 값) 의 부호를 바꿔 구조 쪽 하중으로 하고,
   같은 연결부의 힘 요소가 구조 쪽에 주는 힘·토크를 더합니다 (예: 피치 스프링 토크 — 힌지만으로는 피치 모멘트가 전달되지 않음).
3. **구조**: 연결 면의 면적 중심 `c` 기준으로 `M_c = T + (P − c) × F` 를 계산해, 힘은 면에 균일 분포,
   모멘트는 강체 회전 형태 분포 하중으로 넣고 임계 시각마다 정적 해석합니다.

## 검증 (`tests/test_coupled.py`)

| 항목 | 기준 | 결과 |
|---|---|---|
| 돌풍 배율 이력 | 해석식 (V0+dV)²/V0², MBD 식과 파이썬 함수 | 일치 (2e-4) |
| t = 0 구조 전달 하중 (정적 평형) | 날개 자유물체도: 공력 + 중력, 힌지 기준 모멘트 | 1e-3 이내 |
| 공력 양력 | 양력선 이론 AR = 4 | CL 0.33~0.46 범위 |
| 구조 끝단 변위 (step_fea, dynfem 각각) | 외팔보 Euler–Bernoulli | 5 % 이내 (예제 1 %) |
| FE 바닥 반력 (step_fea, dynfem 각각) | 가한 연결 하중과 평형 | 1e-3 이내 |
| 6×6 축약 유연도 (step_fea 외팔보) | 보 이론 L³/3EI(+전단), L/EI, L²/2EI, L/EA | 4 % 이내 |
| 양방향 t = 0 정적 공탄성 평형 | 힌지 축 모멘트 합 = 0, 비틀림각 = (M0 + Mg)/(kt − dM/dα) | 1e-3 / 3 % |
| 양방향 t = 0 구조 전달 힘 | 공력(α_eff) + (날개 + 집중 질량) 무게 | 2e-3 |

각 솔버 자체의 검증은 `aero_analysis/tests`, `dynamics_fem/tests`, `structural_fea/tests` 에 있습니다.

## 가정과 한계

- **단방향**: 날개 피치·구조 변형이 공력에 되먹임되지 않습니다. 피치각이 크면(수 도 이상) `two_way` 를 쓰세요.
- **준정상 공력**: 하중은 동압과 (양방향이면) 유효 받음각으로만 변합니다. 비정상 후류 지연(Wagner/Küssner)과 **실속은 포함하지 않습니다** (패널법은 선형 양력).
- **양방향 구조**: 1점 6×6 정적 축약 + 집중 질량이라 구조 1차 모드 근처까지 표현합니다. 구조 고차 모드·국부 변형의 되먹임은 없습니다.
- **구조는 준정적**: 임계 시각의 하중으로 정적 해석. 구조 고유진동수가 하중 변화보다 충분히 높을 때 타당합니다 (예제: 기둥 1차 ≫ 8 Hz).
- 연결 면 하중 분포는 균일(힘)·선형(모멘트) 가정이므로 연결부 바로 근처의 국부 응력은 상세 모델로 따로 봐야 합니다. 바닥 고정부의 von Mises 최대값은 구속에 의한 응력 집중을 포함합니다.

## 구성

```
multiphysics/
├─ run_coupled.py            명령행 실행기
├─ coupled/
│  ├─ config.py              입력 읽기·검증, 단위, 동압 배율 이력 (LoadHistory)
│  ├─ stages.py              공력 / MBD / 구조(step_fea·dynfem 백엔드) 단계, 하중 전달, 임계 시각, 보 이론 비교
│  ├─ two_way.py             양방향: 공력 표 요소, 구조 6×6 축약·유연 지지점, 동시 적분
│  ├─ pipeline.py            실행 순서, summary.json, report.md
│  └─ plots.py               그림
├─ examples/wing_pylon/      예제 (형상 생성 스크립트, STEP, 입력, 결과)
└─ tests/test_coupled.py     검증
```
