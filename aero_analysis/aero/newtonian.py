"""수정 Newton 이론 (초음속·극초음속 근사).

바람을 맞는 면: Cp = Cp_max · sin²δ   (δ = 자유류와 면 사이 각, Cp_max = 수직충격파 뒤 정체점 Cp)
그늘진 면   : Cp = 0 (고전 Newton) 또는 -1/M² (진공 근사)
다른 부품에 가려지는 효과(shadowing)는 고려하지 않습니다.
"""
import numpy as np


def cp_max_rayleigh(M, g=1.4):
    if M <= 1.0:
        return 2.0 / (g * M * M) * ((1 + 0.5 * (g - 1) * M * M) ** (g / (g - 1)) - 1)
    a = ((g + 1) ** 2 * M * M / (4 * g * M * M - 2 * (g - 1))) ** (g / (g - 1))
    b = (1 - g + 2 * g * M * M) / (g + 1)
    return 2.0 / (g * M * M) * (a * b - 1)


def solve(mesh, vhat, M, gamma=1.4, shadow="zero"):
    cosn = mesh.normal @ vhat                    # <0 이면 바람을 맞는 면
    cpm = cp_max_rayleigh(M, gamma)
    cp = np.where(cosn < 0, cpm * cosn ** 2, 0.0 if shadow == "zero" else -1.0 / (M * M))
    V = vhat - np.outer(cosn, np.ones(3)) * mesh.normal     # 접선 방향 (마찰 방향용)
    return V, cp, cpm
