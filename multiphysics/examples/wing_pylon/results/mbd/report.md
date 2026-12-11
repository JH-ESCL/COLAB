# 다물체 동역학(MBD) 해석 결과

- 모델: **pitch_wing**, 단위: mm, kg, N, s, deg
- 중력: [0.0, 0.0, -9806.65] mm/s²

## 1. 부품 (STEP 형상에서 질량 특성 계산)

| 부품 | 질량 [kg] | 무게중심 [mm] | 주관성모멘트 [kg·mm²] | 출처 |
|---|---|---|---|---|
| wing | 20.0621 | (334.5, 0, 3.258e-12) | (7.084e+05, 1.714e+07, 1.782e+07) | wing.step volumes [1] |

## 2. 모델 점검

- 구속식 5개 중 독립 5개 → **자유도 1** (Gruebler 계산 1)

| 조인트 | 종류 | I 부품 | J 부품 |
|---|---|---|---|
| hinge | revolute | wing | ground |

| 힘 요소 | 종류 |
|---|---|
| pitch_spring | torsion_spring |
| aero_force | force |
| aero_moment | torque |

## 3. 정적평형

- 수렴 (2회)
- 'wing' 무게중심: (334.5, 3.005e-16, -0.6576) mm
- 반력 'hinge': F = (29.38, -0.0004729, -361.7) N

## 4. 동역학 해석

- 0 ~ 0.8 s, 출력 400 스텝, 적분기 LSODA, 함수 평가 4150회
- 최대 구속 오차: 2.46e-11 m, 전체 에너지 변화: 0.4778 J

### 주요 결과 (최대/최소)

| 채널 | 최대 | 시각 [s] | 최소 | 시각 [s] |
|---|---|---|---|---|
| hinge.F_mag_N | 794.01 | 0.174 | 334.05 | 0.33 |
| hinge.T_mag_Nmm | 31.342 | 0.174 | 17.637 | 0.032 |
| pitch_spring.torque | -5309.2 | 0.268 | -1.8115e+05 | 0.198 |
| aero_force.x_N | -29.382 | 0 | -52.214 | 0.174 |
| aero_force.y_N | 0.00084033 | 0.174 | 0.00047288 | 0 |
| aero_force.z_N | 992.37 | 0.174 | 558.44 | 0 |
| wing.ax_mm/s2 | 123.94 | 0.332 | -81.36 | 0.242 |
| wing.ay_mm/s2 | 1.0575e-09 | 0.032 | -2.5031e-10 | 0.02 |
| wing.az_mm/s2 | 1453.8 | 0.33 | -1554.9 | 0.268 |

## 5. 그림

### 모델 (t = 0, 부품·조인트)

![모델 (t = 0, 부품·조인트)](model.png)

### 부품 'wing' 운동

![부품 'wing' 운동](part_wing.png)

### 조인트 'hinge' 반력

![조인트 'hinge' 반력](joint_hinge.png)

### 힘 요소 'pitch_spring' (torsion_spring)

![힘 요소 'pitch_spring' (torsion_spring)](force_pitch_spring.png)

### 힘 요소 'aero_force' (force)

![힘 요소 'aero_force' (force)](force_aero_force.png)

### 힘 요소 'aero_moment' (torque)

![힘 요소 'aero_moment' (torque)](force_aero_moment.png)

### 에너지 / 구속 오차

![에너지 / 구속 오차](energy.png)

## 출력 파일

- `results.csv`: 모든 채널 시간이력 (부품·조인트 반력·모션 구동력·힘 요소·마커·에너지)
- `summary.json`: 모델 정보, 점검 결과, 채널별 최대/최소
- `vtk/mbd.pvd`: ParaView 애니메이션
- `log.txt`
