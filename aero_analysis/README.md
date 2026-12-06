# STEP 형상 공력 해석 (Python + matplotlib)

3D **STEP 파일**과 **공력 파라미터·해석 파라미터**를 입력하면, 형상 표면을 패널로 나눠 공력 해석을 하고
**관심 영역(ROI)** 의 압력 분포·하중·계수를 **matplotlib** 그림으로 출력합니다.

```
STEP ─► gmsh 표면 삼각형 메시 ─► 유동 해석 ─► 표면마찰 ─► 전체/ROI 하중 적분 ─► 그림·CSV·JSON
         (ROI 국부 세분화)       아음속: 소스-더블릿 패널법 (Kutta 조건 + 후류)
                                 초·극초음속: 수정 Newton법
```

## GUI (권장)

```bash
pip install -r requirements.txt        # PySide6 포함
python aero_gui.py                      # Windows: aero_gui.pyw 더블클릭
```

![GUI — 결과](docs/gui_result.png)

1. **① 형상** — [찾기…] 로 STEP 파일 선택, 단위(mm 등)와 메시 크기 지정
2. **② 공력 조건** — 마하수 또는 속도, 고도, 받음각·옆미끄럼각, 받음각 스윕. 아래에 자유류 상태(q, Re/m, 해석 방법)가 바로 계산되어 표시됩니다
3. **③ 기준값** — 기준 면적·시위·스팬·모멘트 기준점 (자동 또는 [메시에서 추정값 채우기])
4. **④ 해석 설정** — 해석 방법, 양력(Kutta)/후류, 압축성 보정, 표면마찰·천이
5. **⑤ 관심 영역** — [추가] 로 ROI 를 만들고 상자/구/원기둥/STEP 면 번호로 지정. ROI 마다 국부 메시 크기,
   윗면만 고르는 법선 필터, 단면 Cp·하중 분포 그림을 켤 수 있습니다
6. **[메시 미리보기] (F5)** — 메시와 ROI 를 3D(마우스로 회전)·위·아래 모습으로 확인. '보기: STEP 면 번호' 로 면 번호 확인
7. **[해석 실행] (F9)** — 진행률·실행 기록이 아래에 표시되고, 끝나면 오른쪽에 그림 탭(확대·이동·저장 가능)과
   **계수 표**(영역별 CL, CD, Cm, 힘 …; [표 복사] → 엑셀 붙여넣기)가 열립니다.
   계수 표에서 다른 받음각을 고르고 [이 받음각으로 그림 다시 그리기] 를 누르면 그 받음각의 그림으로 바뀝니다
8. [저장] 으로 입력을 YAML 로 저장 → 나중에 [열기] 또는 명령행 `run_aero.py` 로 같은 해석을 재현

| 메시 / ROI 미리보기 | 계수 표 |
|---|---|
| ![ROI](docs/gui_roi.png) | ![표](docs/gui_table.png) |

```
aero_analysis/
├─ aero_gui.py              GUI 실행기 (aero_gui.pyw: Windows 콘솔 없이 실행)
├─ run_aero.py              실행기 (명령행)
├─ colab_aero.ipynb         Google Colab용 노트북
├─ aero/
│  ├─ config.py             입력 파일 읽기, 기본값, 자유류 상태
│  ├─ atmosphere.py         ISA 표준대기, Sutherland 점성
│  ├─ geometry.py           STEP → 표면 메시 (gmsh/OpenCASCADE), 법선 방향 정리
│  ├─ panel.py              3D 소스-더블릿 패널법, 뒷전/후류, Trefftz 유도항력, 압축성 보정
│  ├─ _kernels.py           영향계수 행렬 (numba JIT, 없으면 numpy)
│  ├─ newtonian.py          수정 Newton 이론
│  ├─ viscous.py            평판 상관식 표면마찰 (층류/천이/난류)
│  ├─ roi.py                관심 영역 선택 (box / sphere / cylinder / faces / all)
│  ├─ loads.py              힘·모멘트 적분, 계수, 단면 Cp, 축방향 하중 분포
│  ├─ plots.py              matplotlib 출력
│  ├─ gui.py                Qt GUI (입력 탭, 메시·ROI 미리보기, 결과 그림·계수 표)
│  └─ facelist.py           STEP 면 번호 확인 (--list-faces)
├─ examples/
│  ├─ make_example_step.py  예제 STEP 생성 (날개-동체, 직사각형 날개, 구)
│  ├─ wing_body.yaml        아음속 날개-동체 예제 (ROI 4개, 받음각 스윕)
│  ├─ sphere_hypersonic.yaml  M=8 구 (수정 Newton법)
│  └─ results/              예제 출력
└─ tests/test_validation.py 검증 (영향계수, ISA, 구, 날개 양력, Newton 구)
```

## 설치

```bash
pip install -r requirements.txt          # numpy scipy matplotlib gmsh pyyaml numba PySide6
```

- Linux에서 `import gmsh` 가 `libGLU.so.1` 오류를 내면: `apt-get install -y libglu1-mesa libxcursor1 libxft2 libxinerama1`
- `numba` 는 선택입니다. 있으면 영향계수 행렬 계산이 약 20배 빨라집니다.
- `PySide6` 는 GUI 에만 필요합니다. Linux 에서 `libEGL.so.1` 오류가 나면 `apt-get install -y libegl1 libxkbcommon0`.

## 명령행 사용법

```bash
cd aero_analysis
python run_aero.py examples/wing_body.yaml                     # 설정 파일대로 실행
python run_aero.py examples/wing_body.yaml --alpha 6 --mach 0.4 --out results/a6
python run_aero.py examples/wing_body.yaml --sweep -4:12:2     # 받음각 스윕
python run_aero.py my.yaml --step my_part.step                 # STEP 파일만 바꿔서
python run_aero.py my.yaml --list-faces                        # ROI 지정용 STEP 면 번호 표·그림(00_faces.png)
python -m pytest tests -q -s                                   # 검증
```

Python에서 바로 쓰기:

```python
from aero import load_config, run_analysis
cfg = load_config("examples/wing_body.yaml")
cfg["flow"]["alpha"] = 6.0
res = run_analysis(cfg)                    # res.primary["coef"]["right_wing"]["CL"] ...
```

## 입력 파일 (YAML 또는 JSON)

전체 예시는 `examples/wing_body.yaml`, 모든 항목과 기본값은 `aero/config.py` 의 `DEFAULTS` 에 있습니다.

**좌표계**: x = 기수→꼬리(하류), y = 오른쪽 날개, z = 위. STEP 형상을 이 방향으로 맞춰 주세요.

| 구역 | 항목 | 설명 |
|---|---|---|
| `geometry` | `step_file` | STEP 경로 (설정 파일 기준 상대 경로 가능) |
| | `unit_scale` | STEP 단위 → m (mm 파일이면 `0.001`) |
| | `fuse` / `heal` | 여러 솔리드 합치기 / OCC 형상 치유 |
| | `mesh.size_min/size_max` | 요소 크기 [m] |
| | `mesh.curvature_points` | 곡률 세분화 (원 한 바퀴당 요소 수) |
| | `mesh.max_panels` | 패널 수 상한. 넘으면 모든 크기를 같은 비율로 키워 다시 생성. 메모리 ≈ 16·N² byte |
| | `mesh.refine` | 국부 세분화 영역 (ROI 형식 + `mesh_size`) |
| **공력** `flow` | `mach` 또는 `velocity` | 하나만 지정 |
| | `altitude` | ISA 고도 [m]. `temperature`, `pressure`, `density`, `viscosity` 로 직접 지정 가능 |
| | `alpha`, `beta` | 받음각·옆미끄럼각 [deg] (`alpha` 에서 상세 그림) |
| | `alpha_sweep` | 받음각 리스트 → 스윕 그래프 |
| `reference` | `area`, `chord`, `span`, `moment_center` | 기준 면적·시위·스팬·모멘트 기준점 (생략 시 형상에서 추정). `area: frontal` = 정면 투영 면적 (자동차), `planform` = 위 투영 (기본) |
| **해석** `analysis` | `method` | `auto` (M<0.85 패널법, M≥1.2 수정 Newton) / `panel` / `newtonian` |
| | `lifting` | 날카로운 뒷전에서 Kutta 조건 + 후류 |
| | `te_max_wedge_deg` | 이 각보다 뾰족한 하류 모서리를 뒷전으로 판정 |
| | `te_region` | 뒷전을 찾을 상자 목록 (자동 판정이 틀릴 때) |
| | `wake_length`, `wake_direction` | 후류 길이(형상 크기 배수), 방향 `body`(+x, 기본) / `freestream` |
| | `junction` | `trim`: 동체에 닿은 날개 뿌리 뒷전의 후류 제외 (아래 참고) |
| | `compressibility` | `karman-tsien` / `prandtl-glauert` / `none` |
| | `viscous`, `transition_re` | 표면마찰 on/off, 천이 Re_x (0 = 완전 난류) |
| | `newtonian_shadow` | 그늘면 Cp: `zero` / `vacuum` (-1/M²) |
| | `ground` | `{enabled, z}` 지면 효과 (움직이는 지면, 영상법). α = 0° 에서만 |
| | `base_pressure` | `{enabled, cp, max_angle_deg}` 뒤를 향한 면에 경험적 박리 후류 Cp 지정 |
| `roi` | (목록) | 아래 참고 |
| `output` | `dir`, `dpi`, `show`, `plots` | 출력 폴더, 해상도, 창 띄우기, 그릴 그림 |
| | `sections` | `{roi, axis: x|y|z, positions: [...]}` 단면 Cp |
| | `distribution` | `{roi, axis, bins}` 축 방향 하중 분포 |

### 관심 영역 (ROI)

패널 중심이 영역 안에 있으면 포함됩니다. `mesh_size` 를 주면 그 영역만 촘촘하게 메시를 만듭니다.

```yaml
roi:
  - {name: right_wing, type: box, min: [0.5, 0.095, -0.2], max: [1.2, 1.0, 0.2], mesh_size: 0.02}
  - {name: wing_upper, type: box, min: [...], max: [...], normal: [0, 0, 1], normal_min_dot: 0.0}  # 윗면만
  - {name: nose,     type: sphere,   center: [0, 0, 0], radius: 0.25}
  - {name: fuselage, type: cylinder, p0: [0, 0, 0], p1: [1.8, 0, 0], radius: 0.092}
  - {name: flap,     type: faces,    faces: [12, 13]}       # --list-faces 로 확인한 STEP 면 번호
  - {name: everything, type: all}
```

ROI 이름은 영문을 권장합니다 (그림에 한글을 쓰려면 NanumGothic 등 한글 글꼴이 필요).

## 출력

| 파일 | 내용 |
|---|---|
| `01_surface_cp.png` | 전체 Cp: 등각·옆·위·아래 모습, ROI 경계선 |
| `02_roi_<name>.png` | ROI 확대 Cp·Cf, ROI 계수 표 (CL, CD 압력/마찰, CY, Cl, Cm, Cn, 힘 [N], 전체 대비 %) |
| `03_sections_<name>_<axis>.png` | ROI 단면 Cp (y/z 단면: x/c, 윗면 실선·아랫면 점선, 임계 Cp*; x 단면: 둘레 각) |
| `04_loads.png` | 영역별 CL, CD(압력+마찰), Cm 비교 |
| `05_distribution_<name>_<axis>.png` | ROI 축 방향 양력·항력 분포 [N/m], 스팬 하중 c·cl |
| `06_sweep.png` | 받음각 스윕: CL-α, CD-α, Cm-α, 극곡선 (전체 + ROI) |
| `07_surface_cf.png` | 전체 표면마찰 계수 |
| `summary.json`, `coefficients.csv` | 받음각·영역별 계수 |
| `panels.csv` | 패널별 위치, 법선, 면적, 면 번호, Cp, Cf, 힘, ROI 소속 |

모멘트 부호: Cl(롤) 오른쪽 날개 내려가면 +, Cm(피치) 기수 들면 +, Cn(요) 기수 오른쪽이면 +.

## 자동차 등 날개가 아닌 형상

닫힌 솔리드라면 형상 종류는 상관없습니다 (자동차, 기차, 건물, 드론 동체 …). 자동차는 다음처럼 설정합니다.
GUI 에서는 ④ 해석 설정 탭의 **[자동차 설정 적용]** 버튼이 아래 값을 한 번에 넣어 줍니다.

```yaml
reference: {area: frontal}          # 정면 투영 면적 기준 CD
flow:      {velocity: 33.3, alpha: 0}
analysis:
  method: panel
  lifting: false                    # 날카로운 뒷전/후류 없음
  transition_re: 1.0e+5
  ground: {enabled: true, z: 0.0}   # 지면 z (형상 최저점보다 아래)
  base_pressure: {enabled: true, cp: -0.2, max_angle_deg: 30}
```

```bash
python examples/make_car_step.py          # ahmed_25.step, car.step 생성 (gmsh)
python run_aero.py examples/ahmed_body.yaml
python run_aero.py examples/car.yaml
```

| 예제 | 결과 (정면 면적 기준) | 참고 |
|---|---|---|
| Ahmed body, 뒤 경사 25°, 40 m/s (4320 패널) | CD = 0.307 (압력 0.247 + 마찰 0.060) | 풍동 CD ≈ 0.285 (Ahmed 1984) |
| 　└ 영역별 | 경사면 0.145, 뒷면 0.135, 앞 −0.018 | |
| 세단형 차체 (바퀴 없음), 120 km/h (6200 패널) | CD = 0.267, CL = −0.56 | 실차 CD 0.25 ~ 0.35 |

`examples/results/ahmed_body/`, `examples/results/car/` 에 그림이 있습니다.

**자동차 해석의 한계 (중요)**
- 패널법은 퍼텐셜 유동이라 **박리를 계산하지 못합니다.** 자동차 항력의 대부분은 뒤쪽 박리 후류의 낮은 압력(압력항력)인데,
  이것을 `base_pressure` 의 경험값 Cp 로 대신합니다. 그래서 **CD 는 이 값에 직접 좌우됩니다**
  (Ahmed body: 후면 Cp −0.13 → CD ≈ 0.26, −0.2 → 0.31, −0.3 → 0.37). 후면 모델을 끄면 뭉툭한 뒷면에서 압력이 비물리적으로 회복되어 Ahmed body 압력항력이 −0.35 로 나옵니다(의미 없음).
- 경사 뒷유리·트렁크의 C-필러 와류, 휠 하우스, 바퀴 회전, 냉각 유동, 바닥 요철은 모델링하지 않습니다.
- **양력(CL)은 신뢰하기 어렵습니다.** 매끈한 바닥과 움직이는 지면에서 바닥 아래 흐름이 실제보다 빨라져 다운포스가 과대 예측됩니다
  (Ahmed body 풍동 CL ≈ +0.3, 계산 −0.23). 앞부분·지붕·앞유리의 Cp 분포, 형상 변경에 따른 상대 비교는 유용합니다.
- 지면 효과는 받음각 0° 에서만 정확합니다 (영상법). 바퀴가 지면에 닿는 형상은 바퀴를 조금 띄우세요.
- 정량적인 항력·양력이 필요하면 RANS/LES CFD (OpenFOAM 등)가 필요합니다.

## 해석 방법과 한계

**소스-더블릿 패널법 (아음속, M < ~0.7)** — Morino/Dirichlet 정식화, 상수 강도 삼각형 패널.
영향계수는 정확한 해석식(입체각, ∫1/r dS)으로 계산하고, 표면 속도는 더블릿 강도의 표면 기울기로 구합니다.
날카로운 뒷전에서 Kutta 조건(μ_w = μ_윗면 − μ_아랫면)을 걸고 곧은 후류를 붙여 양력을 만듭니다.
압축성은 Karman-Tsien(또는 Prandtl-Glauert)으로 보정하고, 최소 Cp 가 임계 Cp* 보다 낮으면 경고합니다.
유도항력은 압력 적분보다 **Trefftz 평면 해석(`CDi_trefftz`)** 이 더 정확합니다 (날개 후류만 고려).

**수정 Newton법 (M > ~3 권장)** — Cp = Cp_max·sin²δ, Cp_max는 수직충격파 뒤 정체점 값. 부품끼리 가리는 효과는 무시.

**표면마찰** — 평판 상관식(Blasius 층류, Prandtl 1/7 난류 + 압축성 보정). 진행 거리는 국부 앞전에서 자유류 방향 거리로 추정.

| 검증 (`tests/test_validation.py`) | 결과 |
|---|---|
| 영향계수 vs 수치 적분 | 0.2 % 이내 |
| 구 퍼텐셜 유동 Cp = 1 − 9/4 sin²θ (2266 패널) | RMS 오차 0.006, 합력 ≈ 0 |
| NACA0012 직사각형 날개 AR 6, α = 5° | CL 0.38 ~ 0.44 (패널 수에 따라), 이론 0.37 ~ 0.40, Oswald e ≈ 1.0 |
| M = 8 구, 수정 Newton법 | CD 0.9125 (이론 0.9137) |
| 지면 위 구 (영상법) vs 거울상 구 2개 | 힘 차이 0.1 %, Cp RMS 차이 2e-5 |
| Ahmed body 25° (지면 + 후면 Cp −0.2) | CD 0.307 (풍동 0.285) |

주의할 점:
- **닫힌 솔리드**여야 합니다. 열린 면, 두께 없는 판(shell)은 패널법이 맞지 않습니다 (`heal: true` 시도).
- **뒷전은 날카로워야** 양력이 생깁니다. 뭉툭한 뒷전(평평한 base 면)은 뒷전으로 판정되지 않습니다.
- 메시는 등방 삼각형이라 가늘고 긴 날개에서는 패널이 많이 필요합니다. **ROI에 `mesh_size`** 를 주어 관심 부위만 촘촘하게 하세요.
  패널 수 N 에 대해 메모리 ≈ 16·N² byte (8000 패널 ≈ 1 GB), 시간 ≈ N³.
- **날개-동체 접합부**: 날개 뿌리 뒷전에서 나간 후류 가장자리 와류가 동체 표면을 따라 붙어 흐르면 동체에 큰 가짜 흡입(Cp ≪ −1)이
  생깁니다. 기본값 `junction: trim` 은 동체에 닿은 뒷전 모서리를 Kutta 조건에서 빼서 이를 막습니다 (뿌리 근처 양력이 약간 줄어듦).
- 박리, 실속, 천음속 충격파, 점성-비점성 상호작용은 모델링하지 않습니다. 큰 받음각·천음속(0.85 < M < 1.2)·박리 유동은 CFD가 필요합니다.
