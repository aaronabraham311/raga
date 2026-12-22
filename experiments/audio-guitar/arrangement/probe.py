# Local measurement interface. No execution of model code.
import ast
import operator

import numpy as np
from scipy import signal
from scipy.io import wavfile

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Gt: operator.gt,
    ast.Lt: operator.lt,
    ast.GtE: operator.ge,
    ast.LtE: operator.le,
}
FUNCTIONS = {
    f: getattr(np, f)
    for f in "abs sum mean max min median std argmax argmin diff argsort".split()
}
FUNCTIONS["find_peaks"] = lambda a: signal.find_peaks(a)[0]


def restricted(expr, features):
    if not isinstance(expr, str) or len(expr) > 240:
        raise ValueError("Expression too long")
    node = ast.parse(expr, mode="eval")
    if sum(1 for _ in ast.walk(node)) > 85:
        raise ValueError("Too many operations")

    def visit(n):
        if n is None:
            return None
        if (
            isinstance(n, ast.Constant)
            and type(n.value) in (int, float)
            and abs(n.value) <= 100000
        ):
            return n.value
        if isinstance(n, ast.Name) and n.id in features:
            return features[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -visit(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            a, b = visit(n.left), visit(n.right)
            if not isinstance(a, (int, float, np.number, np.ndarray)) or not isinstance(
                b, (int, float, np.number, np.ndarray)
            ):
                raise ValueError()
            if np.prod(np.broadcast_shapes(np.shape(a), np.shape(b))) > 70000:
                raise ValueError()
            return OPS[type(n.op)](a, b)
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in OPS:
            a, b = visit(n.left), visit(n.comparators[0])
            if not np.isscalar(b):
                raise ValueError()
            return OPS[type(n.ops[0])](a, b)
        if isinstance(n, ast.Subscript):
            a = visit(n.value)
            if not isinstance(a, np.ndarray):
                raise ValueError()

            def index(s):
                if isinstance(s, ast.Slice):
                    return slice(visit(s.lower), visit(s.upper), visit(s.step))
                result = visit(s)
                if type(result) is not int:
                    raise ValueError()
                return result

            return a[
                tuple(map(index, n.slice.elts))
                if isinstance(n.slice, ast.Tuple)
                else index(n.slice)
            ]
        if isinstance(n, ast.Call):
            if (
                isinstance(n.func, ast.Attribute)
                and n.func.attr in ("reshape", "mean", "sum", "std", "max", "min")
                and not (isinstance(n.func.value, ast.Name) and n.func.value.id == "np")
            ):
                a = visit(n.func.value)
                if not isinstance(a, np.ndarray):
                    raise ValueError()
                if n.func.attr == "reshape":
                    dims = [visit(p) for p in n.args]
                    if (
                        n.keywords
                        or not 1 <= len(dims) <= 3
                        or not all(type(k) is int and -1 <= k <= 70000 for k in dims)
                    ):
                        raise ValueError()
                    return a.reshape(*dims)
                if n.args or len(n.keywords) != 1 or n.keywords[0].arg != "axis":
                    raise ValueError()
                axis = visit(n.keywords[0].value)
                if type(axis) is not int or axis not in (0, 1, 2, -1):
                    raise ValueError()
                return FUNCTIONS[n.func.attr](a, axis=axis)
            if isinstance(n.func, ast.Name):
                name = n.func.id
            elif (
                isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id in ("np", "signal")
            ):
                name = n.func.attr
            else:
                raise ValueError()
            if (
                name not in FUNCTIONS
                or not 1 <= len(n.args) <= 2
                or len(n.keywords) > 1
            ):
                raise ValueError()
            a = visit(n.args[0])
            if not isinstance(a, np.ndarray):
                raise ValueError()
            if len(n.args) == 1 and not n.keywords:
                return FUNCTIONS[name](a)
            if n.keywords and n.keywords[0].arg != "axis":
                raise ValueError()
            axis = visit(n.keywords[0].value if n.keywords else n.args[1])
            if type(axis) is not int or axis not in (0, 1, -1):
                raise ValueError()
            return FUNCTIONS[name](a, axis=axis)
        raise ValueError("Unsupported expression")

    with np.errstate(all="ignore"):
        out = np.asarray(visit(node.body))
    if out.dtype.kind not in "fibu" or not np.all(np.isfinite(out)):
        raise ValueError()
    return (
        np.round(out.astype(float), 4).tolist()
        if out.size <= 36
        else np.round(out.ravel()[:36].astype(float), 4).tolist()
    )


def measure(path):
    sr, wav = wavfile.read(path, mmap=True)
    assert sr == 44100
    x = signal.resample_poly(wav.mean(axis=1) / 32768, 1, 10)
    step = 441
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x, 882), 1764)[::step]
    spec = np.abs(np.fft.rfft(frames * np.hanning(1764), n=4096))
    f = np.fft.rfftfreq(4096, 1 / 4410)

    def pitch(lo, hi):
        keep = (f >= lo) & (f < hi)
        pc = np.rint(69 + 12 * np.log2(f[keep] / 440)).astype(int) % 12
        chroma = np.stack(
            [spec[:, keep][:, pc == i].max(axis=1) for i in range(12)], axis=1
        )
        return chroma / np.maximum(chroma.sum(axis=1, keepdims=True), 0.01)

    features = {
        "db": 20 * np.log10(1e-7 + np.sqrt(np.mean(frames**2, axis=1))),
        "bass": pitch(55, 205),
        "chroma": pitch(120, 1200),
        "flux": np.maximum(0, np.diff(spec, axis=0, prepend=spec[:1])).sum(axis=1),
    }
    features["flux"] /= max(float(np.max(features["flux"])), 1e-12)
    return features


def run_queries(qs, features):
    ans = []
    for q in qs[:5]:
        try:
            ans.append([q, restricted(q, features)])
        except (
            ValueError,
            SyntaxError,
            TypeError,
            KeyError,
            IndexError,
            ArithmeticError,
            RecursionError,
        ):
            ans.append([str(q)[:240], "unavailable"])
    return ans
