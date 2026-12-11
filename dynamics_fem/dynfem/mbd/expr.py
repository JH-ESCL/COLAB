"""Adams-style function expressions, e.g. "360d*time", "STEP(time,0,0,0.5,100)".

Expressions are evaluated safely (whitelisted Python AST). When `time` is a
Jet (value + 1st + 2nd time derivative), the result carries exact derivatives,
which motion constraints need for velocity/acceleration consistency.

Conventions (as in Adams): angles inside expressions are radians; a number
followed by `d` is in degrees (`30d` = 30 degrees). Names are case-insensitive.
"""
from __future__ import annotations

import ast
import math
import re

import numpy as np


class Jet:
    """Truncated Taylor number: value and first/second derivative w.r.t. time."""

    __slots__ = ("v", "d1", "d2")

    def __init__(self, v, d1=0.0, d2=0.0):
        self.v, self.d1, self.d2 = float(v), float(d1), float(d2)

    @staticmethod
    def lift(x):
        return x if isinstance(x, Jet) else Jet(x)

    def __add__(self, o):
        o = Jet.lift(o)
        return Jet(self.v + o.v, self.d1 + o.d1, self.d2 + o.d2)

    __radd__ = __add__

    def __neg__(self):
        return Jet(-self.v, -self.d1, -self.d2)

    def __pos__(self):
        return self

    def __sub__(self, o):
        return self + (-Jet.lift(o))

    def __rsub__(self, o):
        return Jet.lift(o) - self

    def __mul__(self, o):
        o = Jet.lift(o)
        return Jet(self.v * o.v, self.d1 * o.v + self.v * o.d1,
                   self.d2 * o.v + 2 * self.d1 * o.d1 + self.v * o.d2)

    __rmul__ = __mul__

    def __truediv__(self, o):
        o = Jet.lift(o)
        return self * o._recip()

    def __rtruediv__(self, o):
        return Jet.lift(o) * self._recip()

    def _recip(self):
        return _chain(self, 1 / self.v, -1 / self.v ** 2, 2 / self.v ** 3)

    def __pow__(self, o):
        if isinstance(o, Jet):
            return exp(o * log(self))
        p = float(o)
        if self.v == 0 and p >= 2:
            return Jet(0.0, 0.0, 2 * self.d1 ** 2 if p == 2 else 0.0)
        return _chain(self, self.v ** p, p * self.v ** (p - 1), p * (p - 1) * self.v ** (p - 2))

    def __rpow__(self, o):
        return exp(self * math.log(float(o)))

    # comparisons use the value (piecewise functions)
    def __lt__(self, o):
        return self.v < _val(o)

    def __le__(self, o):
        return self.v <= _val(o)

    def __gt__(self, o):
        return self.v > _val(o)

    def __ge__(self, o):
        return self.v >= _val(o)

    def __float__(self):
        return self.v

    def __repr__(self):
        return f"Jet({self.v}, {self.d1}, {self.d2})"


def _val(x):
    return x.v if isinstance(x, Jet) else float(x)


def _chain(x, f, f1, f2):
    """f(x) for Jet x given f, f', f'' at x.v."""
    return Jet(f, f1 * x.d1, f2 * x.d1 ** 2 + f1 * x.d2)


def _unary(fn, d1, d2):
    def g(x):
        if isinstance(x, Jet):
            return _chain(x, fn(x.v), d1(x.v), d2(x.v))
        return fn(float(x))
    return g


sin = _unary(math.sin, math.cos, lambda v: -math.sin(v))
cos = _unary(math.cos, lambda v: -math.sin(v), lambda v: -math.cos(v))
tan = _unary(math.tan, lambda v: 1 / math.cos(v) ** 2, lambda v: 2 * math.tan(v) / math.cos(v) ** 2)
exp = _unary(math.exp, math.exp, math.exp)
log = _unary(math.log, lambda v: 1 / v, lambda v: -1 / v ** 2)
sqrt = _unary(math.sqrt, lambda v: 0.5 / math.sqrt(v), lambda v: -0.25 * v ** -1.5)
atan = _unary(math.atan, lambda v: 1 / (1 + v * v), lambda v: -2 * v / (1 + v * v) ** 2)
asin = _unary(math.asin, lambda v: 1 / math.sqrt(1 - v * v), lambda v: v / (1 - v * v) ** 1.5)
acos = _unary(math.acos, lambda v: -1 / math.sqrt(1 - v * v), lambda v: -v / (1 - v * v) ** 1.5)
sinh = _unary(math.sinh, math.cosh, math.sinh)
cosh = _unary(math.cosh, math.sinh, math.cosh)
tanh = _unary(math.tanh, lambda v: 1 - math.tanh(v) ** 2,
              lambda v: -2 * math.tanh(v) * (1 - math.tanh(v) ** 2))


def fabs(x):
    return -x if _val(x) < 0 else x


def sign(a, b):
    """Adams SIGN(a, b) = |a| * sign(b)."""
    return fabs(a) if _val(b) >= 0 else -fabs(a)


def fmin(*a):
    return min(a, key=_val)


def fmax(*a):
    return max(a, key=_val)


def step(x, x0, h0, x1, h1):
    """Adams STEP: cubic (C1) transition from h0 at x0 to h1 at x1."""
    if _val(x) <= _val(x0):
        return h0 + 0 * x
    if _val(x) >= _val(x1):
        return h1 + 0 * x
    s = (x - x0) / (x1 - x0)
    return h0 + (h1 - h0) * s * s * (3 - 2 * s)


def step5(x, x0, h0, x1, h1):
    """Adams STEP5: quintic (C2) transition."""
    if _val(x) <= _val(x0):
        return h0 + 0 * x
    if _val(x) >= _val(x1):
        return h1 + 0 * x
    s = (x - x0) / (x1 - x0)
    return h0 + (h1 - h0) * s ** 3 * (10 - 15 * s + 6 * s * s)


def havsin(x, x0, h0, x1, h1):
    """Adams HAVSIN: haversine transition."""
    if _val(x) <= _val(x0):
        return h0 + 0 * x
    if _val(x) >= _val(x1):
        return h1 + 0 * x
    a, b = 0.5 * (h0 + h1), 0.5 * (h1 - h0)
    return a + b * sin(math.pi * (x - x0) / (x1 - x0) - math.pi / 2)


def shf(x, x0, a, w, phi, b):
    """Adams SHF simple harmonic: a*sin(w*(x-x0) - phi) + b."""
    return a * sin(w * (x - x0) - phi) + b


def poly(x, x0, *coef):
    """Adams POLY: sum c_k (x-x0)^k (Horner)."""
    out = 0 * x
    for c in reversed(coef):
        out = out * (x - x0) + c
    return out


def if_(x, neg, zero, pos):
    """Adams IF(expr: neg, zero, pos) written as IF(expr, neg, zero, pos)."""
    v = _val(x)
    return neg if v < 0 else (zero if v == 0 else pos)


def interp(x, *tv):
    """Piecewise-linear table: INTERP(time, t0, v0, t1, v1, ...)."""
    t, v = np.asarray(tv[0::2], float), np.asarray(tv[1::2], float)
    xv = _val(x)
    y = float(np.interp(xv, t, v))
    if isinstance(x, Jet):
        k = int(np.clip(np.searchsorted(t, xv) - 1, 0, len(t) - 2))
        slope = (v[k + 1] - v[k]) / (t[k + 1] - t[k]) if t[0] <= xv <= t[-1] else 0.0
        return Jet(y, slope * x.d1, slope * x.d2)
    return y


FUNCS = {
    "sin": sin, "cos": cos, "tan": tan, "exp": exp, "log": log, "sqrt": sqrt, "atan": atan,
    "asin": asin, "acos": acos, "sinh": sinh, "cosh": cosh, "tanh": tanh, "abs": fabs,
    "sign": sign, "min": fmin, "max": fmax, "step": step, "step5": step5, "havsin": havsin,
    "shf": shf, "poly": poly, "if": if_, "interp": interp,
}
CONSTS = {"pi": math.pi, "dtor": math.pi / 180, "rtod": 180 / math.pi, "e": math.e}

_DEG = re.compile(r"(?<![\w.])((?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)[dD](?![\w])")
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Call, ast.Name, ast.Load, ast.Constant,
            ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd)


class Expression:
    """Compiled expression of `time` and optional named state variables."""

    def __init__(self, text, variables=("time",)):
        if isinstance(text, (int, float)):
            text = repr(float(text))
        self.text = str(text)
        src = _DEG.sub(lambda m: f"({m.group(1)}*0.017453292519943295)", self.text)
        src = src.replace("^", "**")
        src = re.sub(r"\bIF\b", "if_", src, flags=re.I)
        try:
            tree = ast.parse(src, mode="eval")
        except SyntaxError as e:
            raise ValueError(f"함수식 문법 오류: '{self.text}' ({e.msg})") from None
        self.vars = tuple(v.lower() for v in variables)
        for node in ast.walk(tree):
            if not isinstance(node, _ALLOWED):
                raise ValueError(f"함수식 '{self.text}': 허용되지 않는 구문 {type(node).__name__}")
            if isinstance(node, ast.Name):
                n = node.id.lower()
                node.id = n
                if n not in FUNCS and n not in CONSTS and n not in self.vars and n != "if_":
                    raise ValueError(f"함수식 '{self.text}': 알 수 없는 이름 '{node.id}' "
                                     f"(사용 가능 변수: {', '.join(self.vars)})")
            if isinstance(node, ast.Call) and not isinstance(node.func, ast.Name):
                raise ValueError(f"함수식 '{self.text}': 허용되지 않는 함수 호출")
        self.code = compile(tree, "<expr>", "eval")
        env = dict(FUNCS)
        env["if_"] = if_
        env.update(CONSTS)
        self.env = {"__builtins__": {}, **env}
        self.is_constant = not any(isinstance(n, ast.Name) and n.id in self.vars for n in ast.walk(tree))

    def __call__(self, **values):
        env = dict(self.env)
        for k in self.vars:
            env[k] = values.get(k, 0.0)
        return eval(self.code, env)

    def value(self, **values):
        return _val(self(**values))

    def jet(self, t):
        """f, df/dt, d2f/dt2 at time t."""
        r = self(time=Jet(t, 1.0, 0.0))
        r = Jet.lift(r)
        return r.v, r.d1, r.d2

    def __repr__(self):
        return self.text
