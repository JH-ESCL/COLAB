# 다물체 동역학(MBD) 해석 결과

- 모델: **pitch_wing**, 단위: mm, kg, N, s, deg
- 중력: [0.0, 0.0, -9806.65] mm/s²

## 1. 부품 (STEP 형상에서 질량 특성 계산)

| 부품 | 질량 [kg] | 무게중심 [mm] | 주관성모멘트 [kg·mm²] | 출처 |
|---|---|---|---|---|
| wing | 20.0621 | (334.5, 0, 3.258e-12) | (7.084e+05, 1.714e+07, 1.782e+07) | wing.step volumes [1] |
| structure_top | 3.92264 | (-5.403e-17, 1.081e-16, -50) | (3269, 3269, 6538) | 직접 입력 |

## 2. 모델 점검

- 구속식 5개 중 독립 5개 → **자유도 7** (Gruebler 계산 7)

| 조인트 | 종류 | I 부품 | J 부품 |
|---|---|---|---|
| hinge | revolute | wing | structure_top |

| 힘 요소 | 종류 |
|---|---|
| pitch_spring | torsion_spring |
| aero | aero |
| structure_interface | structure |

## 3. 정적평형

- 수렴 (3회)
- 'wing' 무게중심: (334.4, 9.228e-05, -0.9927) mm
- 'structure_top' 무게중심: (-0.09026, 4.809e-05, -50) mm
- 반력 'hinge': F = (52.17, -0.0005539, -765.2) N

## 4. 동역학 해석

- 0 ~ 0.8 s, 출력 400 스텝, 적분기 LSODA, 함수 평가 27070회
- 최대 구속 오차: 1.01e-10 m, 전체 에너지 변화: -0.1257 J

### 주요 결과 (최대/최소)

| 채널 | 최대 | 시각 [s] | 최소 | 시각 [s] |
|---|---|---|---|---|
| hinge.F_mag_N | 2530.9 | 0.19 | 385.46 | 0.292 |
| hinge.T_mag_Nmm | 80.579 | 0.194 | 15.356 | 0.296 |
| pitch_spring.torque | -6650.4 | 0.3 | -3.8346e+05 | 0.214 |
| wing.ax_mm/s2 | 581.34 | 0.212 | -546.48 | 0.27 |
| wing.ay_mm/s2 | 0.18898 | 0.468 | -0.20519 | 0.326 |
| wing.az_mm/s2 | 2279.7 | 0.226 | -1788.5 | 0.284 |
| structure_top.ax_mm/s2 | 503.43 | 0.19 | -426.47 | 0.246 |
| structure_top.ay_mm/s2 | 0.12351 | 0.296 | -0.11905 | 0.204 |
| structure_top.az_mm/s2 | 3.7884 | 0.244 | -6.3965 | 0.184 |

## 5. 그림

### 모델 (t = 0, 부품·조인트)

![모델 (t = 0, 부품·조인트)](model.png)

### 부품 'wing' 운동

![부품 'wing' 운동](part_wing.png)

### 부품 'structure_top' 운동

![부품 'structure_top' 운동](part_structure_top.png)

### 조인트 'hinge' 반력

![조인트 'hinge' 반력](joint_hinge.png)

### 힘 요소 'pitch_spring' (torsion_spring)

![힘 요소 'pitch_spring' (torsion_spring)](force_pitch_spring.png)

### 힘 요소 'aero' (aero)

![힘 요소 'aero' (aero)](force_aero.png)

### 힘 요소 'structure_interface' (structure)

![힘 요소 'structure_interface' (structure)](force_structure_interface.png)

### 에너지 / 구속 오차

![에너지 / 구속 오차](energy.png)

## 출력 파일

- `results.csv`: 모든 채널 시간이력 (부품·조인트 반력·모션 구동력·힘 요소·마커·에너지)
- `summary.json`: 모델 정보, 점검 결과, 채널별 최대/최소
- `vtk/mbd.pvd`: ParaView 애니메이션
- `log.txt`
