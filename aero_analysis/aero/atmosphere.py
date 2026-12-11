"""ISA 표준대기(0–86 km)와 Sutherland 점성 법칙."""
import numpy as np

R_AIR = 287.05287      # J/(kg K)
GAMMA = 1.4
G0 = 9.80665

# (기저 지오퍼텐셜 고도 [m], 기온감률 [K/m])
_LAYERS = [(0.0, -0.0065), (11000.0, 0.0), (20000.0, 0.001), (32000.0, 0.0028),
           (47000.0, 0.0), (51000.0, -0.0028), (71000.0, -0.002), (84852.0, 0.0)]


def isa(alt_m):
    """기하 고도 [m] → (T [K], p [Pa], rho [kg/m^3])."""
    r_earth = 6356766.0
    h = r_earth * alt_m / (r_earth + alt_m)          # 지오퍼텐셜 고도
    if h < -5000 or h > 84852:
        raise ValueError(f"ISA 범위 밖의 고도: {alt_m} m")
    T, p = 288.15, 101325.0
    for i, (hb, lap) in enumerate(_LAYERS[:-1]):
        h_top = _LAYERS[i + 1][0]
        dh = min(h, h_top) - hb
        if lap == 0.0:
            p_new = p * np.exp(-G0 * dh / (R_AIR * T))
            T_new = T
        else:
            T_new = T + lap * dh
            p_new = p * (T_new / T) ** (-G0 / (lap * R_AIR))
        if h <= h_top or i == len(_LAYERS) - 2:
            return T_new, p_new, p_new / (R_AIR * T_new)
        T, p = T_new, p_new
    raise RuntimeError("unreachable")


def sutherland_mu(T):
    """동점성 아닌 점성계수 mu [Pa s]."""
    return 1.458e-6 * T ** 1.5 / (T + 110.4)


def speed_of_sound(T):
    return np.sqrt(GAMMA * R_AIR * T)
