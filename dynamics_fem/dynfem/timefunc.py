"""Load time functions f(t) (dimensionless multipliers of a load's magnitude)."""
from __future__ import annotations

import os

import numpy as np


class TimeFunction:
    def __init__(self, spec, base_dir="."):
        if spec is None:
            spec = {"type": "constant"}
        if isinstance(spec, str):
            spec = {"type": spec}
        if isinstance(spec, (int, float)):
            spec = {"type": "constant", "value": float(spec)}
        self.spec = dict(spec)
        self.kind = self.spec.get("type", "constant").lower()
        self.scale = float(self.spec.get("scale", 1.0))
        s = self.spec
        t0 = float(s.get("t0", 0.0))
        k = self.kind
        if k == "constant":
            v = float(s.get("value", 1.0))
            self._f = lambda t: np.full_like(t, v)
        elif k == "step":
            self._f = lambda t: (t >= t0).astype(float)
        elif k == "ramp":
            t1 = float(_req(s, "t1", k))
            self._f = lambda t: np.clip((t - t0) / (t1 - t0), 0.0, 1.0)
        elif k in ("pulse", "rectangular"):
            t1 = t0 + float(_req(s, "duration", k))
            self._f = lambda t: ((t >= t0) & (t <= t1)).astype(float)
        elif k == "half_sine":
            d = float(_req(s, "duration", k))
            self._f = lambda t: np.where((t >= t0) & (t <= t0 + d), np.sin(np.pi * (t - t0) / d), 0.0)
        elif k == "triangle":
            d = float(_req(s, "duration", k))
            self._f = lambda t: np.where((t >= t0) & (t <= t0 + d), 1 - np.abs(2 * (t - t0) / d - 1), 0.0)
        elif k in ("sine", "cosine"):
            fr = float(_req(s, "freq", k))
            ph = np.deg2rad(float(s.get("phase_deg", 0.0)))
            dur = s.get("duration")
            trig = np.sin if k == "sine" else np.cos
            def f(t, fr=fr, ph=ph, dur=dur, trig=trig):
                out = np.where(t >= t0, trig(2 * np.pi * fr * (t - t0) + ph), 0.0)
                if dur is not None:
                    out = np.where(t <= t0 + float(dur), out, 0.0)
                return out
            self._f = f
        elif k == "sweep":
            f0, f1 = float(_req(s, "f0", k)), float(_req(s, "f1", k))
            d = float(_req(s, "duration", k))
            def f(t, f0=f0, f1=f1, d=d):
                tau = np.clip(t - t0, 0, d)
                ph = 2 * np.pi * (f0 * tau + 0.5 * (f1 - f0) / d * tau ** 2)
                return np.where((t >= t0) & (t <= t0 + d), np.sin(ph), 0.0)
            self._f = f
        elif k in ("table", "csv"):
            if k == "csv":
                path = s["file"] if os.path.isabs(s["file"]) else os.path.join(base_dir, s["file"])
                data = np.loadtxt(path, delimiter=s.get("delimiter", ","), comments="#",
                                  skiprows=int(s.get("skip_rows", 0)))
                tt, vv = data[:, 0], data[:, 1]
            else:
                tt, vv = np.asarray(_req(s, "t", k), float), np.asarray(_req(s, "values", k), float)
            if len(tt) != len(vv) or len(tt) < 2 or np.any(np.diff(tt) < 0):
                raise ValueError("시간함수 table/csv: t 와 values 길이가 같고 t 가 증가해야 합니다.")
            after = s.get("after", "hold")   # 'hold' last value or 'zero'
            right = vv[-1] if after == "hold" else 0.0
            self._f = lambda t: np.interp(t, tt, vv, left=vv[0] if tt[0] <= 0 else 0.0, right=right)
        else:
            raise ValueError(f"알 수 없는 시간함수 type: {k}")

    def __call__(self, t):
        t = np.asarray(t, float)
        return self.scale * self._f(t)

    def describe(self):
        items = ", ".join(f"{k}={v}" for k, v in self.spec.items() if k != "type")
        return f"{self.kind}({items})" if items else self.kind


def _req(spec, key, kind):
    if key not in spec:
        raise ValueError(f"시간함수 '{kind}' 에는 '{key}' 값이 필요합니다.")
    return spec[key]
