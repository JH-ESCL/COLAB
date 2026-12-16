"""'주요 입력' 탭에 보일 항목 정의 (해석 종류별).

F(이름, 경로, 종류, 도움말, choices)
  종류: float, int, str, choice, bool, file, value(YAML 값: 목록·숫자·문자 아무거나), table(사전 목록)
  경로: 입력 dict 안의 키 경로 (목록 칸은 정수)
table 은 columns 에 적은 열 + '기타'(나머지 키를 YAML 한 줄로) 열로 보여 줍니다.
'전체 입력 (YAML)' 탭에서는 모든 항목을 직접 고칠 수 있습니다.
"""
from dataclasses import dataclass, field


@dataclass
class F:
    label: str
    path: tuple
    kind: str = "float"
    help: str = ""
    choices: list = field(default_factory=list)
    columns: list = field(default_factory=list)


S = "섹션"     # (S, 제목) 은 묶음 제목


def section(title):
    return (S, title)


STEP_FILTER = "형상 파일 (*.step *.stp *.iges *.igs *.brep *.stl);;모든 파일 (*)"

FORMS = {
    "structure": [
        section("형상 · 메시"),
        F("STEP 파일", ("step_file",), "file"),
        F("요소 크기 [mm]", ("mesh", "size"), help="비우면 자동"),
        section("재료"),
        F("이름", ("material", "name"), "str"),
        F("탄성계수 E [MPa]", ("material", "E")),
        F("포아송비 ν", ("material", "nu")),
        F("밀도 [t/mm³]", ("material", "density"), help="자중 계산용 (강 7.85e-9)"),
        F("항복강도 [MPa]", ("material", "yield")),
        F("중력 [mm/s²]", ("gravity",), "value", "예: [0, 0, -9806.65] (비우면 자중 없음)"),
        section("경계조건"),
        F("고정면", ("supports",), "table", "select: {faces: [번호]} / {plane: [축, 값]} / {box: [...]}",
          columns=["name", "select", "fix"]),
        section("하중"),
        F("하중", ("loads",), "table", "force [N], moment [N·mm], pressure [MPa]",
          columns=["name", "select", "force", "moment", "pressure"]),
    ],
    "fem_dynamics": [
        section("형상 · 메시"),
        F("STEP 파일", ("geometry", "step_file"), "file"),
        F("길이 단위", ("geometry", "unit"), "choice", choices=["mm", "m", "cm", "inch"]),
        F("요소 크기", ("mesh", "size")),
        F("요소 차수", ("mesh", "order"), "choice", choices=[1, 2]),
        section("재료 (첫 번째)"),
        F("이름", ("materials", 0, "name"), "str"),
        F("E [Pa]", ("materials", 0, "E")),
        F("ν", ("materials", 0, "nu")),
        F("밀도 [kg/m³]", ("materials", 0, "density")),
        section("경계조건 · 하중"),
        F("구속", ("constraints",), "table", "where: {plane: {axis: x, value: min}} / {surfaces: [번호]}",
          columns=["name", "type", "where"]),
        F("하중", ("loads",), "table", "time: {type: step} / {type: sine, freq: ..} …",
          columns=["name", "type", "where", "vector", "time"]),
        section("해석"),
        F("정적 해석", ("analysis", "static"), "bool"),
        F("고유진동 모드 수", ("analysis", "modal", "n_modes"), "int"),
        F("과도응답 종료 시각 [s]", ("analysis", "transient", "end_time")),
        F("과도응답 시간 간격 [s]", ("analysis", "transient", "time_step")),
        F("감쇠", ("damping", "type"), "choice", choices=["modal", "rayleigh", "none"]),
        F("탐침", ("probes",), "table", columns=["name", "point"]),
    ],
    "mbd": [
        section("모델"),
        F("STEP 파일", ("geometry", "step_file"), "file"),
        F("길이 단위", ("model", "units", "length"), "choice", choices=["mm", "m", "cm"]),
        F("중력", ("model", "gravity"), "value", "예: [0, 0, -9806.65] (mm 단위)"),
        section("부품 · 조인트"),
        F("부품", ("parts",), "table", "volumes: STEP 볼륨 번호 (dynfem inspect 파일.step --mbd)",
          columns=["name", "volumes", "material", "density"]),
        F("조인트", ("joints",), "table", "revolute / translational / spherical / fixed …",
          columns=["name", "type", "i", "j", "location", "axis"]),
        F("구동", ("motions",), "table", columns=["name", "joint", "type", "function"]),
        F("힘 요소", ("forces",), "table", "spring / torsion_spring / force / torque / bushing …",
          columns=["name", "type", "i", "j"]),
        section("해석"),
        F("정적 평형 먼저", ("analysis", "static"), "bool"),
        F("종료 시각 [s]", ("analysis", "dynamic", "end_time")),
        F("출력 스텝 수", ("analysis", "dynamic", "steps"), "int"),
        F("적분기", ("analysis", "dynamic", "integrator"), "choice", choices=["LSODA", "RK45", "Radau", "BDF"]),
    ],
    "aero": [
        section("형상"),
        F("형상 파일", ("geometry", "step_file"), "file"),
        F("단위 배율 → m", ("geometry", "unit_scale"), "value", "auto 또는 숫자 (mm 이면 0.001)"),
        F("형상 종류", ("analysis", "body_type"), "choice",
          choices=["auto", "aircraft", "ground_vehicle", "ground_mounted", "bluff", "streamlined"]),
        F("최대 패널 수", ("geometry", "mesh", "max_panels"), "int", "많을수록 정확, 메모리 ≈ 16·N² byte"),
        section("유동 조건"),
        F("속도 [m/s]", ("flow", "velocity"), help="속도 또는 마하수 중 하나"),
        F("마하수", ("flow", "mach")),
        F("받음각 α [deg]", ("flow", "alpha")),
        F("옆미끄럼각 β [deg]", ("flow", "beta")),
        F("고도 [m]", ("flow", "altitude")),
        F("받음각 스윕 [deg]", ("flow", "alpha_sweep"), "value", "예: [-2, 0, 2, 4, 6]"),
        section("기준값"),
        F("기준 면적 [m²]", ("reference", "area"), "value", "숫자 또는 frontal / planform"),
        F("기준 시위 [m]", ("reference", "chord"), "value"),
        F("기준 스팬 [m]", ("reference", "span"), "value"),
        F("모멘트 기준점 [m]", ("reference", "moment_center"), "value"),
        section("해석 설정"),
        F("방법", ("analysis", "method"), "choice", choices=["auto", "panel", "newtonian"]),
        F("양력면 (Kutta·후류)", ("analysis", "lifting"), "bool"),
        F("표면마찰", ("analysis", "viscous"), "bool"),
        F("압축성 보정", ("analysis", "compressibility"), "choice", choices=["karman-tsien", "prandtl-glauert", "none"]),
        F("관심 영역 (ROI)", ("roi",), "table", "box: min/max, sphere: center/radius, cylinder: p0/p1/radius",
          columns=["name", "type"]),
    ],
    "coupled": [
        section("공력 (aero)"),
        F("날개 형상 파일", ("aero", "input", "geometry", "step_file"), "file"),
        F("자유류 속도 V0 [m/s]", ("aero", "input", "flow", "velocity")),
        F("받음각 α [deg]", ("aero", "input", "flow", "alpha")),
        F("최대 패널 수", ("aero", "input", "geometry", "mesh", "max_panels"), "int"),
        F("기준 면적 [m²]", ("aero", "input", "reference", "area"), "value"),
        F("기준 시위 [m]", ("aero", "input", "reference", "chord"), "value"),
        section("공력 → 동역학 하중 전달"),
        F("하중 받는 부품", ("coupling", "aero_to_mbd", "part"), "str"),
        F("작용점 [MBD 단위]", ("coupling", "aero_to_mbd", "point"), "value"),
        F("하중 방향", ("coupling", "aero_to_mbd", "frame"), "choice", choices=["ground", "part"]),
        F("동압 이력 종류", ("coupling", "aero_to_mbd", "history", "type"), "choice",
          choices=["constant", "gust_1cos", "table"]),
        F("돌풍 시작 t0 [s]", ("coupling", "aero_to_mbd", "history", "t0")),
        F("돌풍 지속 [s]", ("coupling", "aero_to_mbd", "history", "duration")),
        F("돌풍 최대 ΔV [m/s]", ("coupling", "aero_to_mbd", "history", "dV")),
        F("(양방향) ¾ 시위점", ("coupling", "aero_to_mbd", "rate_point"), "value"),
        F("(양방향) 공력 표 α 범위", ("coupling", "aero_to_mbd", "alpha_table"), "value", "{min: -6, max: 20, step: 2}"),
        F("(양방향) 실속 경고 각 [deg]", ("coupling", "aero_to_mbd", "alpha_stall")),
        F("(양방향) 비순환 피치 감쇠", ("coupling", "aero_to_mbd", "noncirculatory"), "bool"),
        section("다물체 동역학 (mbd)"),
        F("부품", ("mbd", "input", "parts"), "table", columns=["name", "volumes", "density"]),
        F("조인트", ("mbd", "input", "joints"), "table", columns=["name", "type", "i", "j", "location", "axis"]),
        F("힘 요소", ("mbd", "input", "forces"), "table", columns=["name", "type", "kt", "ct"]),
        F("종료 시각 [s]", ("mbd", "input", "analysis", "dynamic", "end_time")),
        F("출력 스텝 수", ("mbd", "input", "analysis", "dynamic", "steps"), "int"),
        section("구조 (structure)"),
        F("구조 솔버", ("structure", "solver"), "choice", choices=["step_fea", "dynfem"]),
        F("구조 형상 파일", ("structure", "input", "step_file"), "file"),
        F("요소 크기 [mm]", ("structure", "input", "mesh_size")),
        F("탄성계수 E [MPa]", ("structure", "input", "material", "E")),
        F("항복강도 [MPa]", ("structure", "input", "material", "yield")),
        F("고정면", ("structure", "input", "supports"), "table", columns=["name", "select"]),
        F("(양방향) 집중 질량 비율", ("structure", "flexible", "mass_fraction")),
        F("(양방향) 구조 감쇠비", ("structure", "flexible", "damping_ratio")),
        section("동역학 → 구조 하중 전달"),
        F("반력 전달 조인트", ("coupling", "mbd_to_structure", "joint"), "str"),
        F("구조 쪽", ("coupling", "mbd_to_structure", "structure_side"), "choice", choices=["j", "i"]),
        F("연결 면", ("coupling", "mbd_to_structure", "where"), "value", "{plane: [z, -50]} / {faces: [..]}"),
        F("임계 시각", ("coupling", "mbd_to_structure", "instants"), "value", "[max_force, max_moment] 또는 시각 숫자"),
    ],
}
