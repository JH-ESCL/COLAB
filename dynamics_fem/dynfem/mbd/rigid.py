"""Rigid-body kinematics helpers, parts and markers.

Conventions
-----------
* Each moving part has a body frame at its centre of mass whose axes coincide
  with the global axes at assembly (t = 0). Orientation is a unit quaternion
  p = (w, x, y, z); A(p) maps body -> global.
* Velocities are the CM velocity v and the angular velocity w, both global.
* Internally SI units; `Units` converts the model units (Adams default mm, kg,
  N, s, deg) at the input/output boundary.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

LENGTH = {"m": 1.0, "mm": 1e-3, "cm": 1e-2, "in": 0.0254, "ft": 0.3048}
ANGLE = {"deg": np.pi / 180, "rad": 1.0}


@dataclass
class Units:
    length: str = "mm"
    angle: str = "deg"

    def __post_init__(self):
        if self.length not in LENGTH:
            raise ValueError(f"units.length '{self.length}' 미지원: {list(LENGTH)}")
        if self.angle not in ANGLE:
            raise ValueError(f"units.angle '{self.angle}' 미지원: {list(ANGLE)}")
        self.L = LENGTH[self.length]
        self.A = ANGLE[self.angle]


# --------------------------------------------------------------------------
# quaternions / rotations
# --------------------------------------------------------------------------
def quat_to_mat(p):
    w, x, y, z = p
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def quat_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([aw * bw - ax * bx - ay * by - az * bz,
                     aw * bx + ax * bw + ay * bz - az * by,
                     aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw])


def quat_from_rotvec(v):
    th = np.linalg.norm(v)
    if th < 1e-14:
        q = np.array([1.0, *(0.5 * v)])
        return q / np.linalg.norm(q)
    return np.array([np.cos(th / 2), *(np.sin(th / 2) * v / th)])


def rotvec_from_mat(R):
    """Rotation vector (axis * angle) of a rotation matrix."""
    c = np.clip(0.5 * (np.trace(R) - 1), -1.0, 1.0)
    th = np.arccos(c)
    w = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
    if th < 1e-7:
        return 0.5 * w
    if np.pi - th < 1e-6:
        # near 180 deg: axis from the symmetric part
        B = 0.5 * (R + np.eye(3))
        ax = np.sqrt(np.clip(np.diag(B), 0, None))
        k = int(np.argmax(ax))
        ax = B[:, k] / np.sqrt(B[k, k])
        return th * ax / np.linalg.norm(ax)
    return th / (2 * np.sin(th)) * w


def euler_zyx(R):
    """Yaw (z), pitch (y), roll (x) angles [rad] of R = Rz(yaw) Ry(pitch) Rx(roll)."""
    pitch = np.arcsin(np.clip(-R[2, 0], -1, 1))
    roll = np.arctan2(R[2, 1], R[2, 2])
    yaw = np.arctan2(R[1, 0], R[0, 0])
    return np.array([yaw, pitch, roll])


def frame_from_axis(z, x_hint=None):
    """Orthonormal frame (columns x, y, z) with z along `z`."""
    z = np.asarray(z, float)
    nz = np.linalg.norm(z)
    if nz == 0:
        raise ValueError("축 벡터의 길이가 0 입니다.")
    z = z / nz
    if x_hint is not None:
        x = np.asarray(x_hint, float)
        x = x - (x @ z) * z
        if np.linalg.norm(x) < 1e-9:
            raise ValueError("xaxis 가 축(z)과 평행합니다.")
    else:
        e = np.eye(3)[int(np.argmin(np.abs(z)))]
        x = e - (e @ z) * z
    x /= np.linalg.norm(x)
    return np.column_stack([x, cross(z, x), z])


def cross(a, b):
    """Cross product of two 3-vectors (much faster than np.cross for single vectors)."""
    return np.array([a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]])


def skew(a):
    return np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])


# --------------------------------------------------------------------------
# parts and markers
# --------------------------------------------------------------------------
@dataclass
class Part:
    name: str
    index: int                     # column block in the velocity vector; -1 for ground
    mass: float = 0.0              # kg
    cm0: np.ndarray = field(default_factory=lambda: np.zeros(3))   # m, global, at assembly
    J0: np.ndarray = field(default_factory=lambda: np.zeros((3, 3)))  # kg m^2 about CM, global axes at assembly
    v0: np.ndarray = field(default_factory=lambda: np.zeros(3))
    w0: np.ndarray = field(default_factory=lambda: np.zeros(3))
    tris: np.ndarray | None = None     # (n,3,3) surface triangles, body coords relative to CM [m]
    info: dict = field(default_factory=dict)

    @property
    def is_ground(self):
        return self.index < 0


@dataclass
class Marker:
    part: Part
    s: np.ndarray        # position in body frame [m] (relative to CM)
    axes: np.ndarray     # 3x3 columns x, y, z in body frame
    name: str = ""


def make_marker(part, point_global, axes_global=None, name=""):
    """Marker on `part` at a global point (assembly configuration)."""
    s = np.asarray(point_global, float) - (part.cm0 if not part.is_ground else 0.0)
    ax = np.eye(3) if axes_global is None else np.asarray(axes_global, float)
    return Marker(part, s, ax, name)


class State:
    """Positions/velocities of all parts at one instant (ground included as constant)."""

    def __init__(self, parts, y):
        nb = sum(1 for p in parts if not p.is_ground)
        self.nb = nb
        r = y[:3 * nb].reshape(nb, 3)
        q = y[3 * nb:7 * nb].reshape(nb, 4)
        v = y[7 * nb:10 * nb].reshape(nb, 3)
        w = y[10 * nb:13 * nb].reshape(nb, 3)
        self.r, self.q, self.v, self.w = r, q, v, w
        self.A = np.array([quat_to_mat(qq / np.linalg.norm(qq)) for qq in q]) if nb else np.zeros((0, 3, 3))

    def pose(self, part):
        if part.is_ground:
            return np.zeros(3), np.eye(3), np.zeros(3), np.zeros(3)
        i = part.index
        return self.r[i], self.A[i], self.v[i], self.w[i]

    def marker(self, m):
        """Global point, arm s (from CM), axes, point velocity, part angular velocity."""
        r, A, v, w = self.pose(m.part)
        s = A @ m.s
        return r + s, s, A @ m.axes, v + cross(w, s), w


def pack(r, q, v, w):
    return np.concatenate([np.ravel(r), np.ravel(q), np.ravel(v), np.ravel(w)])
