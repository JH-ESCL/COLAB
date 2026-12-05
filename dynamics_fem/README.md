# dynfem — STEP 형상 기반 3D 구조 동역학 해석기

3D **STEP 파일**과 **하중 조건(YAML 입력 파일)** 을 받아 유한요소법으로 동역학 해석을 수행하고
결과(수치·그래프·3D 형상 그림·애니메이션·ParaView 파일·보고서)를 출력하는 Python 프로그램입니다.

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
python examples/make_examples.py                       # 예제 STEP 재생성
```

브래킷 예제의 결과 보고서: [docs/example_bracket/report.md](docs/example_bracket/report.md)

## 검증

`pytest -q tests` (21개, 약 10초) — 해석해와 비교:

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
├─ __main__.py   CLI (inspect / template / run)
├─ config.py     입력 파일 로드·검증, 재료 라이브러리, 템플릿
├─ geometry.py   STEP 불러오기, 면 정보, gmsh 메시 생성
├─ elements.py   사면체/삼각형 형상함수, 적분점
├─ assembly.py   K, M 조립, 절점 응력 복원, von Mises/주응력
├─ loads.py      면 선택, 구속조건, 하중 벡터 (면 적분, 외향 법선)
├─ timefunc.py   하중 시간함수
├─ solvers.py    정적, 고유치(shift-invert), Newmark(직접/모드), 조화응답, CHOLMOD/SuperLU
├─ output.py     VTU/PVD, CSV, 3D 형상 그림, 그래프, GIF
└─ run.py        전체 해석 흐름, 결과 기록, 보고서
```
