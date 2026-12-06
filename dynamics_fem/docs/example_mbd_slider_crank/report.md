# 다물체 동역학(MBD) 해석 결과

- 모델: **slider_crank**, 단위: mm, kg, N, s, deg
- 중력: [0.0, 0.0, -9806.65] mm/s²

## 1. 부품 (STEP 형상에서 질량 특성 계산)

| 부품 | 질량 [kg] | 무게중심 [mm] | 주관성모멘트 [kg·mm²] | 출처 |
|---|---|---|---|---|
| crank | 0.0628667 | (7.778e-14, 25, 4) | (1.609, 21.04, 21.98) | slider_crank.step volumes [2] |
| rod | 0.10616 | (70.71, 25, 11) | (2.023, 229.9, 231.3) | slider_crank.step volumes [3] |
| slider | 0.1884 | (141.4, 3.998e-16, 24) | (20.41, 31.4, 39.25) | slider_crank.step volumes [4] |

## 2. 모델 점검

- 구속식 21개 중 독립 18개 → **자유도 0** (Gruebler 계산 -3)
- ⚠ 중복 구속: 'slider_rail' 식 [1, 3, 4] 제외

| 조인트 | 종류 | I 부품 | J 부품 |
|---|---|---|---|
| crank_pin | revolute | crank | ground |
| crank_rod | revolute | rod | crank |
| rod_slider | revolute | slider | rod |
| slider_rail | translational | slider | ground |
| drive (모션) | rotation: `720d*time` | crank | ground |

| 힘 요소 | 종류 |
|---|---|
| return_spring | spring |
| gas_load | force |

## 3. 동역학 해석

- 0 ~ 1 s, 출력 400 스텝, 적분기 LSODA, 함수 평가 13148회
- 최대 구속 오차: 1.12e-07 m, 전체 에너지 변화: 1.428e-13 J

### 주요 결과 (최대/최소)

| 채널 | 최대 | 시각 [s] | 최소 | 시각 [s] |
|---|---|---|---|---|
| crank_pin.F_mag_N | 281.96 | 0.125 | 3.5702 | 0.6775 |
| crank_pin.T_mag_Nmm | 5429.4 | 0.125 | 93.831 | 0.695 |
| crank_rod.F_mag_N | 281.71 | 0.125 | 2.98 | 0.56 |
| crank_rod.T_mag_Nmm | 4142.7 | 0.125 | 12.602 | 0.7075 |
| rod_slider.F_mag_N | 281 | 0.125 | 1.8496 | 0.56 |
| rod_slider.T_mag_Nmm | 2809.9 | 0.125 | 0.86514 | 0.56 |
| slider_rail.F_mag_N | 38.764 | 0.1775 | 3.5042e-09 | 0.125 |
| slider_rail.T_mag_Nmm | 1.6679e-09 | 0.8975 | 1.4929e-17 | 0.275 |
| drive.F_mag_N | 0 | 0 | 0 | 0 |
| drive.T_mag_Nmm | 6504.4 | 0.305 | 1.1681e-07 | 0.625 |
| drive.drive_torque_Nmm | 6504.4 | 0.305 | -5965 | 0.4425 |
| drive.power_W | 81.737 | 0.305 | -74.958 | 0.4425 |
| return_spring.force_N | 180.26 | 0.37 | -20.132 | 0.12 |
| crank.ax_mm/s2 | 3947.8 | 0.125 | -3947.8 | 0.375 |
| crank.ay_mm/s2 | 3947.8 | 0.25 | -3947.8 | 0 |
| crank.az_mm/s2 | 6.1145e-05 | 0.3725 | -8.004e-05 | 0.26 |
| rod.ax_mm/s2 | 6579.7 | 0.125 | -9211.6 | 0.875 |
| rod.ay_mm/s2 | 3947.8 | 0.25 | -3947.8 | 1 |
| rod.az_mm/s2 | 5.8644e-05 | 0.77 | -3.2909e-05 | 0.26 |
| slider.ax_mm/s2 | 5507.1 | 0.685 | -10528 | 0.375 |
| slider.ay_mm/s2 | 1.6971e-06 | 0.1425 | -9.8232e-07 | 0.895 |
| slider.az_mm/s2 | 9.3121e-05 | 0.77 | -2.8171e-05 | 0.8975 |
| crank_pin_pt.ax_mm/s2 | 7895.7 | 0.125 | -7895.7 | 0.875 |
| crank_pin_pt.ay_mm/s2 | 7895.7 | 0.75 | -7895.7 | 0.5 |
| crank_pin_pt.az_mm/s2 | 5.8266e-05 | 0.3725 | -7.7516e-05 | 0.26 |
| rod_mid.ax_mm/s2 | 6579.7 | 0.125 | -9211.6 | 0.875 |
| rod_mid.ay_mm/s2 | 3947.9 | 0.25 | -3947.9 | 1 |
| rod_mid.az_mm/s2 | 5.8642e-05 | 0.77 | -3.2908e-05 | 0.26 |

## 4. 그림

### 모델 (t = 0, 부품·조인트)

![모델 (t = 0, 부품·조인트)](model.png)

### 부품 'crank' 운동

![부품 'crank' 운동](part_crank.png)

### 부품 'rod' 운동

![부품 'rod' 운동](part_rod.png)

### 부품 'slider' 운동

![부품 'slider' 운동](part_slider.png)

### 조인트 'crank_pin' 반력

![조인트 'crank_pin' 반력](joint_crank_pin.png)

### 조인트 'crank_rod' 반력

![조인트 'crank_rod' 반력](joint_crank_rod.png)

### 조인트 'rod_slider' 반력

![조인트 'rod_slider' 반력](joint_rod_slider.png)

### 조인트 'slider_rail' 반력

![조인트 'slider_rail' 반력](joint_slider_rail.png)

### 모션 'drive' 반력

![모션 'drive' 반력](motion_drive.png)

### 힘 요소 'return_spring' (spring)

![힘 요소 'return_spring' (spring)](force_return_spring.png)

### 힘 요소 'gas_load' (force)

![힘 요소 'gas_load' (force)](force_gas_load.png)

### 마커 'crank_pin_pt'

![마커 'crank_pin_pt'](marker_crank_pin_pt.png)

### 마커 'rod_mid'

![마커 'rod_mid'](marker_rod_mid.png)

### 에너지 / 구속 오차

![에너지 / 구속 오차](energy.png)

### 마커 궤적

![마커 궤적](trajectories.png)

### 애니메이션

![애니메이션](animation.gif)

## 출력 파일

- `results.csv`: 모든 채널 시간이력 (부품·조인트 반력·모션 구동력·힘 요소·마커·에너지)
- `summary.json`: 모델 정보, 점검 결과, 채널별 최대/최소
- `vtk/mbd.pvd`: ParaView 애니메이션
- `log.txt`
