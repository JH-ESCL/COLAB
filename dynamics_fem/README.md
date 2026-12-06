# dynfem — STEP 형상 기반 3D 동역학 해석기

3D **STEP 파일**과 **하중 조건(YAML 입력 파일)** 을 받아 동역학 해석을 수행하고
결과(수치·그래프·3D 형상 그림·애니메이션·ParaView 파일·보고서)를 출력하는 Python 프로그램입니다.
두 가지 해석기가 들어 있습니다.

| 명령 | 해석 | 메시 |
|---|---|---|
| `dynfem mbd` | **다물체 강체 동역학 (MBD, Adams 기본 기능 방식)** — 부품·조인트·모션·스프링/부싱/접촉, 기구 운동·반력·구동토크 | 불필요 (STEP 에서 질량특성 직접 계산) |
| `dynfem run` | 유한요소 구조 동역학 — 탄성체의 진동·응력 (정적/모달/과도/조화) | gmsh 사면체 자동 생성 |

MBD 는 아래 [다물체 동역학 (MBD)](#다물체-동역학-mbd--dynfem-mbd) 절을, 유한요소 해석은 그 다음 절들을 보세요.

```
STEP ──► gmsh(OpenCASCADE) 사면체 메시 ──► 강성 K / 질량 M 조립 ──► 경계조건·하중
                                                        │
              ┌──────────────┬──────────────┬──────────┴──────────┐
           정적해석       고유진동(모달)     과도응답(시간이력)    조화(주파수)응답
              └──────────────┴──────┬───────┴─────────────────────┘
                     report.md · summary.json · CSV · PNG · GIF · VTU/PVD(ParaView)
```

## 기능

| 구분 | 내용 |
|---|---|
| 형상 | STEP(.step/.stp) 솔리드. 단위는 파일에서 자동 환산. 여러 솔리드는 접촉면을 공유(접합)하도록 자동 병합 |
| 요소 | 10절점 2차 사면체(Tet10, 기본) / 4절점 사면체(Tet4). 곡면 위에 중간절점 배치 |
| 재료 | 선형 탄성 등방성 (E, ν, ρ), 볼륨별 다른 재료, 항복강도 입력 시 안전계수. 재료 라이브러리 내장 |
| 구속 | 완전고정 `fixed`, 방향별 구속 `displacement`(롤러), 대칭면 `symmetry` |
| 하중 | 면 합력 `force`, 압력 `pressure`, 순수 모멘트/토크 `moment`, 중력·관성 `acceleration`, 지반가진 `base_acceleration`, 절점 집중하중 `point_force` |
| 시간함수 | constant, step, ramp, pulse, half_sine, triangle, sine/cosine, sweep(처프), table, csv |
| 감쇠 | 모드 감쇠비 `modal`(계산된 모든 모드에 정확히 적용), 레일리 `rayleigh`(α M + β K), 없음 |
| 해석 | 정적 · 모달(고유진동수, 유효질량) · 과도응답(Newmark 직접적분 또는 모드중첩) · 조화응답(모드중첩 또는 직접) |
| 결과 | 변위·속도·가속도·von Mises/주응력·반력 시간이력, 최대값과 발생 시각·위치, 동적증폭계수, 응력 엔벨로프, FRF |

## 다물체 동역학 (MBD) — `dynfem mbd`

Adams 의 기본 기능과 같은 방식의 **강체 다물체 동역학** 해석기입니다. 메시를 만들지 않고,
STEP 솔리드의 부피 적분으로 부품의 **질량·무게중심·관성텐서**를 바로 계산한 뒤
조인트로 연결된 기구의 운동방정식(뉴턴-오일러 + 구속식, 인덱스-1 DAE)을 시간적분합니다.

```
STEP 조립품 ──► 부품별 질량·CM·관성 ──► 조인트/모션/힘 요소 ──► 모델 점검(자유도·중복구속)
                                                             │
                        초기 조립(위치·속도) ──► 정적평형(선택) ──► 동역학 시간적분
                                                             │
      report.md · summary.json · results.csv · 그래프 PNG · animation.gif · vtk/mbd.pvd(ParaView)
```

### 사용법

```bash
# 1) STEP 의 솔리드(볼륨) 번호와 강재 기준 질량 확인 (MBD 모드는 솔리드를 병합하지 않음)
dynfem inspect assembly.step --mbd --png parts.png

# 2) 주석이 달린 MBD 입력 템플릿 생성 후 편집
dynfem mbd-template mechanism.yaml

# 3) 해석
dynfem mbd mechanism.yaml
```

### 입력 예 (슬라이더-크랭크, `examples/mbd_slider_crank`)

```yaml
model:
  name: slider_crank
  units: {length: mm, angle: deg}       # Adams 기본 단위계: mm, kg, N, s, deg
  gravity: [0, 0, -9806.65]             # mm/s^2
geometry: {step_file: slider_crank.step, material: steel}
ground: {volumes: [1]}
parts:
  - {name: crank,  volumes: [2]}
  - {name: rod,    volumes: [3]}
  - {name: slider, volumes: [4]}
joints:
  - {name: crank_pin,   type: revolute,      i: crank,  j: ground, location: [0, 0, 4],          axis: [0, 0, 1]}
  - {name: crank_rod,   type: revolute,      i: rod,    j: crank,  location: [0, 50, 8],         axis: [0, 0, 1]}
  - {name: rod_slider,  type: revolute,      i: slider, j: rod,    location: [141.42136, 0, 14], axis: [0, 0, 1]}
  - {name: slider_rail, type: translational, i: slider, j: ground, location: [141.42136, 0, 24], axis: [1, 0, 0]}
motions:
  - {name: drive, joint: crank_pin, type: rotation, function: "720d*time"}     # 2 rev/s
forces:
  - {name: return_spring, type: spring, i: slider, j: ground, i_point: [161.42136, 0, 24],
     j_point: [250, 0, 24], k: 2, c: 0.01, free_length: 120}       # N/mm, N*s/mm, mm
  - {name: gas_load, type: force, part: slider, point: [141.42136, 0, 24], frame: ground,
     function: ["-300*HAVSIN(time,0,0,0.125,1)*HAVSIN(time,0.125,1,0.25,0)", "0", "0"]}
markers:
  - {name: crank_pin_pt, part: rod, point: [0, 50, 8]}
analysis:
  dynamic: {end_time: 1.0, steps: 400}
```

결과 보고서 예: [docs/example_mbd_slider_crank/report.md](docs/example_mbd_slider_crank/report.md)

![slider-crank](docs/example_mbd_slider_crank/animation.gif)

### 모델 요소

| 구분 | 종류 | 설명 |
|---|---|---|
| 부품 | STEP 볼륨 (`volumes`, `auto_parts`) | 재료/밀도로 질량·CM·관성 자동 계산. 여러 볼륨을 한 부품으로 합칠 수 있음 |
| | 직접 입력 (`mass`, `cm`, `inertia`) | 형상 없는 집중질량, 또는 STEP 값 덮어쓰기. 초기 속도·각속도 지정 가능 |
| 조인트 | `fixed` `revolute` `spherical` `cylindrical` `translational` `planar` `universal` | Adams 표준 조인트 (구속 자유도 6/5/3/4/5/3/4) |
| 조인트 프리미티브 | `inline` `inplane` `orientation` `parallel_axes` `perpendicular` | (2/1/3/2/1) |
| 모션 | `rotation` (revolute/cylindrical), `translation` (translational/cylindrical) | 변위 함수 f(time). 속도·가속도는 함수에서 해석적으로 미분(자동미분)해 사용 → 구동 토크/힘·동력 출력 |
| 힘 | `spring` | 두 점 사이 선형 스프링-댐퍼 (k, c, 자유길이, 예하중) |
| | `torsion_spring` | 회전 스프링-댐퍼 (kt, ct, 기준각, 예하중) |
| | `bushing` | 6성분 부싱 (K, C, KT, CT) — J 마커 좌표계 기준 |
| | `sforce` | 두 점 사이 사용자 함수 힘 (변수 `time`, 거리 `dm`, 상대속도 `vr`) |
| | `force` / `torque` | 사용자 함수 벡터 힘·토크 (`frame: ground` 고정 방향 / `part` 부품과 함께 회전) |
| | `contact` | 구-평면, 구-구 접촉. Adams IMPACT 형 `k·δ^e + STEP(δ,0,0,dmax,c)·δ̇` + 쿨롱 마찰(정·동마찰, 전이속도) |
| 측정 | `markers` | 부품에 고정된 점의 위치·속도·가속도 |

**초기 조건**: `initial_angle` / `initial_displacement` / `initial_velocity` (조인트), `initial_velocity` / `initial_angular_velocity` (부품).
입력 위치가 구속식을 정확히 만족하지 않아도 초기 조립(질량가중 최소 이동 뉴턴법)으로 맞춥니다.

### 함수식 (Adams 문법)

`function` 은 `time` 의 식이며 각도는 라디안입니다 (`30d` = 30도). 대소문자 구분 없음.

| 함수 | 의미 |
|---|---|
| `STEP(x, x0, h0, x1, h1)` | 3차 스텝 (Adams 동일) |
| `STEP5(x, x0, h0, x1, h1)` | 5차 스텝 |
| `HAVSIN(x, x0, h0, x1, h1)` | haversine 스텝 |
| `SHF(x, x0, a, w, phi, b)` | `a·sin(w(x−x0) − phi) + b` |
| `POLY(x, x0, a0, a1, ...)` | 다항식 |
| `IF(expr, neg, zero, pos)` | Adams `IF(expr: neg, zero, pos)` 와 같음 (콜론 대신 쉼표) |
| `INTERP(x, x0, y0, x1, y1, ...)` | 표 선형 보간 |
| `SIN COS TAN ASIN ACOS ATAN SINH COSH TANH EXP LOG SQRT ABS SIGN MIN MAX`, 상수 `PI DTOR RTOD` | 수학 함수 |

### 해석 기능

- **모델 점검 (verify)**: 구속 야코비안의 계수로 실제 자유도를 계산하고, Gruebler 수와 함께 **중복 구속식**을 찾아
  자동 제외합니다 (Adams 처럼 경고 출력). 모션이 중복이면 오류. 자유도 0 이면 기구학(kinematic) 해석입니다.
- **정적평형** (`analysis.static: true`): 중력·스프링·부싱 등에 의한 평형 위치와 반력. 이후 동역학의 초기 상태로 사용.
- **동역학**: 인덱스-1 DAE (구속력은 `C M⁻¹ Cᵀ λ = …` 로 매 스텝 계산) + Baumgarte 안정화 + 주기적 위치/속도 투영으로
  구속 오차를 ~1e-7 m 이하로 유지. 적분기 LSODA(기본, 강성 자동 전환), RK45, DOP853, Radau, BDF.
- **출력 채널**
  - 부품: CM 위치·속도·가속도, 오일러각(yaw/pitch/roll), 각속도·각가속도
  - 조인트: 반력/반모멘트 (I 부품이 받는 값, I 마커 기준, 전역 좌표), 상대 각도·변위·속도
  - 모션: 구동 토크/힘, 동력 [W]
  - 힘 요소: 변형·힘 (스프링 길이·힘, 접촉 침투량·수직력·마찰력 등)
  - 마커: 위치·속도·가속도
  - 에너지: 운동·위치(중력)·탄성·합계 [J], 구속 오차

| 파일 | 내용 |
|---|---|
| `report.md` | 모델·점검 결과·주요 최대/최소값 보고서 (그림 포함) |
| `summary.json` | 질량특성, 자유도/중복구속, 정적평형 결과, 채널별 최대·최소와 발생 시각 |
| `results.csv` | 모든 채널의 시간이력 |
| `part_*.png` `joint_*.png` `motion_*.png` `force_*.png` `marker_*.png` `energy.png` | 그래프 |
| `model.png` `trajectories.png` `animation.gif` | 모델 그림, 마커·CM 궤적, 애니메이션 |
| `vtk/mbd.pvd` | ParaView 애니메이션 (부품 표면 + 부품 이름) |

### 검증 (`tests/test_mbd.py`, 해석해 비교)

| 항목 | 기준 | 결과 |
|---|---|---|
| 단진자 30° 주기 | 타원적분 해 | 오차 < 1e-5 (실제 ~1e-7) |
| 단진자 최대 핀 반력 | mg(3 − 2cos θ₀) | 1e-4 이내 |
| STEP 막대 질량특성 | 직육면체 해석값 | 기계 정밀도 |
| STEP 막대 물리진자 (90° 진폭) | 타원적분 해 | 1e-4 이내 |
| 슬라이더-크랭크 변위 | r cosθ + √(l² − r² sin²θ) | 1e-3 mm 이내 (실제 2e-5 mm) |
| 슬라이더-크랭크 자유도/중복구속 | 자유도 0, Gruebler −3, 중복 3개 | 일치 (Adams 와 동일한 판정) |
| 모터 일 = 에너지 변화 | ∫P dt = ΔE, P = dE/dt | 일치 |
| 스프링-질량 | 주기 2π√(m/k), 정적 처짐 mg/k | 1e-4 / 1e-6 |
| 회전 스프링 + 조인트 초기속도 | ω = √(kt/J), 진폭 ω₀/ω | 1e-4 |
| 자유 회전체 (중간축 불안정) | 에너지·각운동량 보존, 뒤집힘 발생 | 보존 1e-6 |
| 미끄러지며 구르는 공 | 최종 속도 5/7 v₀, v = Rω, 정지 침투량 (mg/k)^(1/e) | 0.2% / 1% |
| 포물선 운동, 부싱 정적평형, 조인트별 자유도 | 해석해 | 일치 |

### 한계

- 강체만 (유연체·모달 중립파일 미지원), 조인트 마찰·백래시 없음, 기어/커플러/캠 미지원.
- 접촉은 구-평면·구-구만 (일반 메시 대 메시 접촉 미지원). 접촉 부위는 구로 근사해 입력합니다.
- 회전 스프링·회전 모션의 각도는 ±180° 범위로 측정됩니다 (모션은 연속 회전 가능, 회전 스프링은 반 바퀴 이내에서 사용).
- 각 부품의 몸체 좌표축은 조립 시 전역축과 같게 둡니다 (출력 오일러각은 초기 자세 기준 회전).

# 유한요소 구조 동역학 — `dynfem run`

## 설치

```bash
cd dynamics_fem
pip install -e .
# (권장, 선택) 빠른 희소 Cholesky 솔버: 큰 모델에서 2~5배 빠름
#   Ubuntu: sudo apt install libsuitesparse-dev && pip install scikit-sparse
#   conda : conda install -c conda-forge scikit-sparse
```

> Linux 에서 gmsh 가 `libGLU.so.1` 을 찾지 못하면 `sudo apt install libglu1-mesa libxcursor1 libxinerama1 libxft2` 를 설치하세요.
> scikit-sparse 가 없으면 SciPy SuperLU 로 자동 전환됩니다 (결과 동일).

## 사용법 (3단계)

```bash
# 1) 형상 확인: 면/볼륨 번호와 위치 출력 + 번호가 표시된 그림
dynfem inspect model.step --png faces.png

# 2) 입력 파일 템플릿 생성 후 편집 (구속면·하중면·시간함수·해석 종류)
dynfem template input.yaml

# 3) 해석 실행
dynfem run input.yaml
```
(`dynfem` 명령 대신 `python -m dynfem ...` 도 됩니다.)

### 입력 파일 예시

```yaml
geometry:
  step_file: bracket.step
  unit: mm                      # 좌표·메시크기·출력 변위의 길이 단위 (그 외는 SI: N, Pa, kg/m^3, s)
mesh:
  size: 4.0                     # 최대 요소 크기 [mm]
  order: 2
materials:
  - name: al6061                # 라이브러리 이름 또는 E, nu, density, yield_strength 직접 입력
constraints:
  - name: bolts
    type: fixed
    where: {surfaces: [10, 11]} # inspect 로 확인한 면 번호
loads:
  - name: shock
    type: force                 # 면에 합력을 면적 균등 분포
    where: {surfaces: [6]}
    vector: [0, 0, -1000]       # [N]
    time: {type: half_sine, duration: 0.003, t0: 0.001}
  - name: gravity
    type: acceleration
    vector: [0, 0, -9.81]
damping: {type: modal, ratio: 0.02}
analysis:
  static: true
  modal: {n_modes: 20}
  transient: {method: direct, end_time: 0.02, time_step: 2.0e-5}
  harmonic: {freq_range: [50, 4000], n_points: 400, loads: [shock], load_scale: 0.02}
probes:
  - {name: load_hole_top, point: [4, 30, 61]}
```

전체 옵션과 설명은 `dynfem template` 출력에 주석으로 들어 있습니다.

### 면 선택 (`where`)

| 키 | 예 | 의미 |
|---|---|---|
| `surfaces` | `{surfaces: [3, 5]}` | inspect 가 보여준 면 번호 |
| `plane` | `{plane: {axis: x, value: min}}` | 해당 평면 위에 놓인 면 (`value`: 좌표값 / `min` / `max`) |
| `box` | `{box: {min: [0,0,0], max: [10,60,8]}}` | 상자 안에 완전히 들어오는 면 |
| `near` | `{near: {point: [4,30,55], radius: 3}}` | 면 중심이 점에서 반경 이내인 면 |

여러 키를 함께 쓰면 합집합입니다.

### 하중 종류

| type | 필수 항목 | 설명 |
|---|---|---|
| `force` | `where`, `vector` [N] | 선택 면에 합력을 면적 비례로 균등 분포 |
| `pressure` | `where`, `value` [Pa] | 면 법선 방향 압력 (+ 는 면을 누르는 방향) |
| `moment` | `where`, `vector` [N·m] | 순수 모멘트(합력 0). 면 중심 기준 강체 회전 형태로 분포 — 축 토크 등 |
| `acceleration` | `vector` [m/s²] | 체적력 ρ·a (중력: `[0,0,-9.81]`) |
| `base_acceleration` | `vector` [m/s²] | 구속면 지반가진. 결과 변위/가속도는 지반에 대한 **상대값**, 반력은 지반이 받는 총 힘 |
| `point_force` | `point`, `vector` [N] | 가장 가까운 절점에 집중하중 (응력 특이점 주의) |

모든 하중은 `time:` (시간함수) 를 가지며, 과도응답에서 `F(t) = vector × f(t)` 입니다.
조화응답에서는 `vector` 가 진폭이고 `phase_deg` 로 위상을 줄 수 있습니다.
정적해석은 각 하중의 시간함수 최대값(`multiplier: peak`, 기본)을 사용하므로 과도응답과 비교해 **동적증폭계수**가 출력됩니다.

## 출력 (`output.dir`, 기본 `results/`)

| 파일 | 내용 |
|---|---|
| `report.md` | 해석 조건·결과 요약 보고서 (그림 포함) |
| `summary.json` | 주요 결과 수치 (최대 변위/응력과 발생 시각·위치, 고유진동수, 안전계수, 반력 …) |
| `time_history.csv` | 시간별 최대 변위·최대 von Mises, 측정점 u/v/a, 구속면 반력, 하중 배율 |
| `frequency_response.csv` | 주파수별 최대 변위 진폭, 측정점 진폭·위상·가속도 |
| `modes.csv` | 고유진동수와 방향별 유효질량비 |
| `*.png`, `transient.gif` | 경계조건, 모드형상, 응력 분포, 시간이력, FRF 그래프, 애니메이션 |
| `vtk/transient.pvd` | ParaView 시간 애니메이션 (변위·속도·가속도·응력) |
| `vtk/modes.vtu`, `static.vtu`, `transient_envelope.vtu`, `transient_peak_stress.vtu`, `harmonic_*.vtu` | ParaView 결과 |
| `log.txt` | 해석 로그 |

ParaView 에서 `Warp By Vector`(displacement) 로 변형 형상을 볼 수 있습니다.

## 예제

```bash
cd examples/cantilever && dynfem run cantilever.yaml   # 외팔보 검증 예제 (~1분)
cd examples/bracket    && dynfem run bracket.yaml      # L-브래킷 충격·진동 예제 (~1.5분)
cd examples/mbd_slider_crank  && dynfem mbd slider_crank.yaml   # MBD: 모터 구동 슬라이더-크랭크 (~40초)
cd examples/mbd_bouncing_ball && dynfem mbd ball.yaml           # MBD: 튀면서 구르는 공 (접촉·마찰, ~20초)
python examples/make_examples.py                       # 예제 STEP 재생성
```

브래킷 예제의 결과 보고서: [docs/example_bracket/report.md](docs/example_bracket/report.md)

## 검증

`pytest -q tests` (FEM 21개 + MBD 11개, 약 45초) — FEM 항목:

| 항목 | 기준 | 결과 |
|---|---|---|
| 외팔보 1차 고유진동수 | Euler-Bernoulli 835.3 Hz | 833.3 Hz (−0.2%) |
| 외팔보 끝단 정적 처짐 | PL³/3EI = 0.1905 mm | 0.1910 mm (+0.3%) |
| 계단하중 동적증폭 | 비감쇠 ≈ 2 | 1.95 (고차모드 기여 포함) |
| 직접적분 vs 모드중첩 | 시간이력 일치 | 차이 < 3% |
| 모드 감쇠 (모드중첩·직접적분) | 대수감쇠율 → ζ = 0.03 | ±10% 이내 |
| 조화응답 직접 vs 모드중첩 | 모드 감쇠 2% | 차이 < 2% |
| 저주파 조화응답 | = 정적해 | 0.1% (직접), 3% (모드중첩) |
| 자유-자유 모달 | 강체모드 6개 | 6개 ≈ 0 Hz |
| 압력·모멘트·중력 하중 | 합력/합모멘트 | 기계 정밀도 |
| 지반가진 준정적 반력 | m·a | 2% 이내 |

## 이론 요약과 한계

- 운동방정식 `M ü + C u̇ + K u = F(t)`, 소변형 선형 탄성. 질량은 consistent mass.
- 과도응답: Newmark-β (기본 평균가속도 γ=0.5, β=0.25, 무조건 안정). `gamma: 0.6, beta: 0.3025` 로 고주파 수치잡음 감쇠 가능.
  시간간격 생략 시 `min(1/(20·f_max_mode), T/200)`.
- `damping: modal` 은 모드중첩뿐 아니라 직접적분에서도 계산된 모드 각각에 지정 감쇠비를 정확히 줍니다
  (저랭크 감쇠행렬 + Woodbury 공식). 계산된 최고 모드보다 높은 모드에는 강성비례 감쇠가 걸려 고주파 잡음이 줄어듭니다.
- 모드중첩(과도/조화)은 계산된 모드까지만 반영합니다. 하중의 주파수 성분보다 충분히 높은 모드까지 `n_modes` 를 잡으세요 (조화응답 최고 주파수는 최고 모드의 2/3 이하 권장).
- 응력은 요소 절점 응력을 절점에서 평균한 값입니다. 날카로운 모서리·집중하중·고정면 모서리에서는 메시를 줄일수록 커지는 특이 응력이 나타납니다.
- 지원하지 않음: 비선형(소성, 대변형), 접촉(분리/마찰), 0 이 아닌 강제변위, 열하중, 프리스트레스.
- 계산 규모: 자유도 5만 수준에서 직접적분 1000 스텝 약 1분 (CHOLMOD 기준). 큰 모델·긴 시간은 `method: modal` 이 훨씬 빠릅니다.

## 코드 구조

```
dynfem/
├─ __main__.py   CLI (inspect / template / run / mbd-template / mbd)
├─ config.py     입력 파일 로드·검증, 재료 라이브러리, 템플릿
├─ geometry.py   STEP 불러오기, 면 정보, gmsh 메시 생성
├─ elements.py   사면체/삼각형 형상함수, 적분점
├─ assembly.py   K, M 조립, 절점 응력 복원, von Mises/주응력
├─ loads.py      면 선택, 구속조건, 하중 벡터 (면 적분, 외향 법선)
├─ timefunc.py   하중 시간함수
├─ solvers.py    정적, 고유치(shift-invert), Newmark(직접/모드), 조화응답, CHOLMOD/SuperLU
├─ output.py     VTU/PVD, CSV, 3D 형상 그림, 그래프, GIF
├─ run.py        전체 해석 흐름, 결과 기록, 보고서
└─ mbd/          다물체 강체 동역학
   ├─ expr.py         Adams 함수식 파서 (안전한 AST), 자동미분(Jet)으로 f, f', f''
   ├─ rigid.py        단위, 쿼터니언, 부품·마커·상태
   ├─ constraints.py  조인트/프리미티브/모션 구속식 (값, 야코비안, 가속도항)
   ├─ forces.py       스프링, 회전스프링, 부싱, SFORCE, 벡터 힘/토크, 접촉
   ├─ system.py       운동방정식, 모델 점검, 조립, 정적평형, 시간적분, 반력·에너지
   ├─ model.py        입력 → 모델 (STEP 질량특성)
   ├─ run.py          해석 흐름, 채널 기록, summary
   ├─ post.py         CSV, 그래프, 애니메이션, VTU/PVD, 보고서
   └─ template.py     입력 템플릿
```
