# 동역학 해석 결과 보고서

## 1. 모델

- STEP 파일: `pylon.step`
- 메시: TET10 요소 32,597개, 절점 65,525개, 자유도 196,575, 요소크기 8 mm
- 총 질량: 15.6906 kg

| 재료 | E [GPa] | ν | 밀도 [kg/m³] | 항복강도 [MPa] |
|---|---|---|---|---|
| s275 | 210 | 0.3 | 7850 | 275 |

## 2. 경계조건 및 하중

| 구분 | 이름 | 종류 | 면 번호 | 내용 |
|---|---|---|---|---|
| 구속 | base | fixed | [5] | |
| 하중 | joint_force | force | [3] | 합력 [-52.11, 0.0008403, 792.3] N, 시간함수 {'type': 'constant'} |
| 하중 | joint_moment | moment | [3] | 합력 [1.286e-11, -1.061e-14, 7.727e-13] N, 시간함수 {'type': 'constant'} |

![경계조건](setup_loads.png)

## 3. 정적해석 (하중 최대값 기준)

- 최대 변위: **0.082321 mm** (위치 (50, 50, -50))
- 최대 von Mises 응력: **3.4427 MPa** (위치 (46, -50, -1000))
- 안전계수 (s275, 항복강도 275 MPa): **79.9**
- 반력 'base': [52.11, -0.0008403, -792.3] N

## 4. 그림

### 정적해석 von Mises 응력

![정적해석 von Mises 응력](static_von_mises.png)

## 출력 파일

- `summary.json`: 주요 결과 수치
- `time_history.csv`, `frequency_response.csv`, `modes.csv`: 이력/스펙트럼 데이터
- `vtk/`: ParaView 결과 (`transient.pvd` 를 열면 시간 애니메이션, `modes.vtu` 모드형상, `transient_envelope.vtu` 최대값 분포)
- `log.txt`: 해석 로그
