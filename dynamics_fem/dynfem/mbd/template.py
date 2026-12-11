TEMPLATE = """\
# =====================================================================
#  다물체 강체 동역학(MBD) 입력 파일 — dynfem mbd <이 파일>
#  - 메시 없음: STEP 솔리드에서 질량·무게중심·관성텐서를 바로 계산
#  - 단위계 (Adams 기본과 동일): 길이 mm, 질량 kg, 힘 N, 시간 s, 각도 deg
#    강성 N/mm, 감쇠 N*s/mm, 비틀림강성 N*mm/deg, 토크 N*mm
#  - 함수식(function)은 Adams 처럼 time 의 식, 각도는 rad (30d = 30도)
#    사용 함수: STEP, STEP5, HAVSIN, SHF, POLY, IF, INTERP, SIN, COS, EXP, SQRT, ABS, MIN, MAX ...
#  - 볼륨(부품) 번호: dynfem inspect model.step --mbd
# =====================================================================
model:
  name: my_mechanism
  units: {length: mm, angle: deg}
  gravity: [0, 0, -9806.65]          # mm/s^2 (생략 시 -z 방향 중력)

geometry:
  step_file: model.step              # 부품 솔리드가 들어 있는 STEP (조립품 가능)
  # auto_parts: true                 # 나머지 솔리드를 모두 자동으로 부품화 (body<번호>)
  # material: steel

ground:
  volumes: [1]                       # 고정된 솔리드 (표시용, 생략 가능)

parts:
  - name: link1
    volumes: [2]                     # STEP 볼륨 번호 (여러 개면 한 부품으로 합침)
    material: steel                  # 또는 density: 7850 [kg/m^3]
    # initial_velocity: [0, 0, 0]          # 무게중심 초기속도 [mm/s]
    # initial_angular_velocity: [0, 0, 0]  # 초기 각속도 [deg/s]
  # - name: point_mass               # STEP 없이 직접 입력도 가능
  #   mass: 1.0                      # kg
  #   cm: [0, 0, -500]               # mm
  #   inertia: [10, 10, 10]          # [Ixx, Iyy, Izz(, Ixy, Ixz, Iyz)] kg*mm^2, 무게중심 기준

joints:                              # i 부품이 j 부품(기본 ground)에 대해 움직임
  - name: pin
    type: revolute                   # fixed revolute spherical cylindrical translational planar universal
                                     # (primitive) inline inplane orientation parallel_axes perpendicular
    i: link1
    j: ground
    location: [0, 0, 0]              # mm
    axis: [0, 0, 1]                  # 회전축 / 병진축 / 평면 법선
    # xaxis: [1, 0, 0]               # 조인트 x축 (선택)
    # initial_angle: 30              # 초기 조립 시 조인트 각도 [deg] (revolute/cylindrical)
    # initial_displacement: 10       # 초기 변위 [mm] (translational/cylindrical)
    # initial_velocity: 90           # 초기 상대속도 [deg/s 또는 mm/s]
  # universal, perpendicular 는 axis 대신 axis_i(부품 i), axis_j(부품 j) — 서로 수직인 두 축

motions:                             # 조인트 강제 구동 (변위 함수)
  # - name: drive
  #   joint: pin
  #   type: rotation                 # rotation (revolute/cylindrical) | translation (translational/cylindrical)
  #   function: "360d*time"          # 1 회전/s

forces:
  # - {name: spring1, type: spring, i: link1, j: ground, i_point: [100,0,0], j_point: [100,0,200],
  #    k: 1.0, c: 0.01, free_length: 150, preload: 0}         # N/mm, N*s/mm, mm, N (+: 밀어냄)
  # - {name: tsp, type: torsion_spring, i: link1, j: ground, location: [0,0,0], axis: [0,0,1],
  #    kt: 100, ct: 1, angle0: 0, preload: 0}                  # N*mm/deg, N*mm*s/deg, deg, N*mm
  # - {name: mount, type: bushing, i: link1, j: ground, location: [0,0,0],
  #    K: [100,100,100], C: [1,1,1], KT: [1e3,1e3,1e3], CT: [10,10,10]}
  # - {name: actuator, type: sforce, i: link1, j: ground, i_point: [..], j_point: [..],
  #    function: "-50*(dm-150) - 0.5*vr"}                       # 두 점 사이 힘, 변수 time, dm, vr
  # - {name: push, type: force, part: link1, point: [100,0,0], function: ["0", "0", "-10*STEP(time,0,0,0.1,1)"],
  #    frame: ground}                                          # ground | part (부품과 함께 회전)
  # - {name: motor, type: torque, part: link1, function: ["0", "0", "500"], frame: ground}   # N*mm
  # - name: floor
  #   type: contact                  # 구-평면 / 구-구 접촉 (Adams IMPACT 형태 + 쿨롱 마찰)
  #   sphere: {part: link1, center: [100,0,0], radius: 5}
  #   plane:  {part: ground, point: [0,0,-50], normal: [0,0,1]}   # 또는 sphere2: {part, center, radius}
  #   stiffness: 1.0e5               # N/mm^e
  #   exponent: 1.5
  #   damping: 0.2                   # N*s/mm
  #   penetration: 0.01              # mm
  #   mu_static: 0.3
  #   mu_dynamic: 0.2
  #   v_static: 1.0                  # mm/s
  #   v_dynamic: 10.0                # mm/s

markers:                             # 위치·속도·가속도를 기록할 점 (부품에 고정)
  - {name: tip, part: link1, point: [100, 0, 0]}

analysis:
  # static: true                     # 정적평형 해석 (동역학 전 초기상태로 사용)
  dynamic:
    end_time: 2.0                    # s
    steps: 400                       # 출력 스텝 수
    integrator: LSODA                # LSODA(자동 강성 전환, 기본) | RK45 | DOP853 | Radau | BDF
    # rtol: 1.0e-7
    # max_step: 1.0e-3               # 짧은 충격 하중이 있으면 지정

output:
  dir: results
  plots: true
  animation: true                    # GIF
  vtk: true                          # ParaView 애니메이션 (vtk/mbd.pvd)
"""
