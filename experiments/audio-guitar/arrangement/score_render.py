import math
import re

from examples.picked_guitar import RATE

from arrangement.free_render import render


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _number(value, lower, upper):
    return (
        type(value) in (int, float) and math.isfinite(value) and lower <= value <= upper
    )


def _mapping(score, field):
    value = score.get(field)
    _require(isinstance(value, dict) and value, f"{field}: expected a nonempty object")
    return value


def _words(value, path):
    _require(
        isinstance(value, str) and value.strip(), f"{path}: expected nonempty text"
    )
    return value.split()


def compile_score(score, duration):
    """Compile the authored chart and right-hand patterns into timed plucks."""
    _require(_number(duration, 1 / RATE, 900), "duration: expected 0..900 seconds")
    _require(isinstance(score, dict), "score: expected an object")
    required = {
        "capo",
        "start",
        "bar_seconds",
        "grouping",
        "shapes",
        "patterns",
        "phrases",
        "sections",
        "guide",
    }
    missing = required - score.keys()
    unknown = score.keys() - required - {"fills"}
    _require(not missing, f"score: missing {sorted(missing)}")
    _require(not unknown, f"score: unknown fields {sorted(unknown)}")
    capo = score["capo"]
    start = score["start"]
    bar_seconds = score["bar_seconds"]
    _require(type(capo) is int and 0 <= capo <= 7, "capo: expected integer 0..7")
    _require(_number(start, 0, duration) and start < duration, "start: outside audio")
    _require(_number(bar_seconds, 0.5, 8), "bar_seconds: expected 0.5..8")
    grouping = score["grouping"]
    _require(
        isinstance(grouping, list)
        and grouping
        and all(type(n) is int and n > 0 for n in grouping)
        and 3 <= sum(grouping) <= 12,
        "grouping: expected positive integers totaling 3..12 slots",
    )
    slots = sum(grouping)
    interval = bar_seconds / slots
    _words(score["guide"], "guide")
    fills = score.get("fills", [])
    _require(
        isinstance(fills, list) and all(isinstance(text, str) for text in fills),
        "fills: expected text-only list",
    )
    shapes = {}
    for name, fingering in _mapping(score, "shapes").items():
        _require(
            isinstance(name, str)
            and re.fullmatch(r"[A-G][a-zA-Z0-9#b/()]{0,12}", name),
            f"shapes: invalid name {name!r}",
        )
        _require(
            isinstance(fingering, str)
            and re.fullmatch(r"[x0-9]{6}", fingering)
            and fingering != "xxxxxx",
            f"shapes.{name}: expected six low-to-high fret characters x/0..9",
        )
        shapes[name] = {
            string: int(fret) + capo
            for string, fret in enumerate(reversed(fingering), 1)
            if fret != "x"
        }
    patterns = {}
    for name, value in _mapping(score, "patterns").items():
        _require(
            isinstance(name, str) and re.fullmatch(r"\w+", name, re.ASCII),
            f"patterns: invalid name {name!r}",
        )
        tokens = _words(value, f"patterns.{name}")
        _require(len(tokens) == slots, f"patterns.{name}: expected {slots} tokens")
        for index, token in enumerate(tokens, 1):
            _require(
                token in {"B", "D", "U", "d", "u", "X", ".", "-"}
                or (
                    re.fullmatch(r"[1-6]{1,6}", token) and len(set(token)) == len(token)
                ),
                f"patterns.{name} slot {index}: invalid token {token!r}",
            )
        patterns[name] = tokens
    phrases = {}
    for name, value in _mapping(score, "phrases").items():
        _require(
            isinstance(name, str) and re.fullmatch(r"\w+", name, re.ASCII),
            f"phrases: invalid name {name!r}",
        )
        bars = []
        for index, token in enumerate(_words(value, f"phrases.{name}"), 1):
            path = f"phrases.{name} bar {index}"
            initial, *changes = token.split("+")
            _require(
                initial in shapes or initial == "-",
                f"{path}: unknown shape {initial!r}",
            )
            changes_by_slot = {1: initial}
            previous = 1
            for change in changes:
                match = re.fullmatch(r"(.+)@([0-9]{1,2})", change)
                _require(
                    match is not None, f"{path}: expected +Shape@N, got {change!r}"
                )
                shape, slot_text = match.groups()
                slot = int(slot_text)
                _require(
                    shape in shapes or shape == "-", f"{path}: unknown shape {shape!r}"
                )
                _require(
                    previous < slot <= slots,
                    f"{path}: change slots must increase within 2..{slots}",
                )
                changes_by_slot[slot] = shape
                previous = slot
            bars.append(changes_by_slot)
        phrases[name] = bars

    sections = score["sections"]
    _require(
        isinstance(sections, list) and sections, "sections: expected nonempty array"
    )
    timeline = []
    for index, section in enumerate(sections, 1):
        path = f"sections[{index}]"
        _require(
            isinstance(section, list) and len(section) == 3,
            f"{path}: expected [label, pattern, phrases]",
        )
        label, pattern, order = section
        _words(label, f"{path} label")
        _require(
            isinstance(pattern, str) and pattern in patterns,
            f"{path}: unknown pattern {pattern!r}",
        )
        for phrase in _words(order, f"{path} phrases"):
            _require(phrase in phrases, f"{path}: unknown phrase {phrase!r}")
            _require(
                len(timeline) + len(phrases[phrase]) <= 1801, f"{path}: too many bars"
            )
            timeline.extend((patterns[pattern], bar) for bar in phrases[phrase])

    events = []
    active = {}
    current = None
    substitutions = 0
    chucks = 0
    skipped = 0
    off_audio_slots = 0

    def release(time, strings):
        for string in strings:
            if string in active:
                event = active.pop(string)
                event[3] = min(event[3], time - event[0])
                if event[3] < 0.005:
                    events.remove(event)

    for bar_index, (pattern, changes) in enumerate(timeline):
        for slot, token in enumerate(pattern, 1):
            time = start + bar_index * bar_seconds + (slot - 1) * interval
            if time >= duration:
                off_audio_slots += 1
                continue
            if slot in changes and changes[slot] != current:
                release(time, list(active))
                current = changes[slot]
            if current == "-" or token == "-":
                release(time, list(active))
                continue
            if token == ".":
                continue
            sounding = shapes[current]
            stroke = token in {"D", "U", "d", "u", "X"}
            if token == "B":
                strings = [max(sounding)]
            elif stroke:
                strings = sorted(sounding, reverse=token in {"D", "d", "X"})
            else:
                strings = []
                for digit in token:
                    requested = int(digit)
                    actual = min(
                        sounding, key=lambda string: (abs(string - requested), string)
                    )
                    substitutions += actual != requested
                    if actual not in strings:
                        strings.append(actual)
                    else:
                        skipped += 1
            if token == "X":
                chucks += 1
                release(time, list(active))
            for offset, string in enumerate(strings):
                attack = time + offset * min(0.009, interval / 12) if stroke else time
                if attack >= duration:
                    continue
                release(attack, [string])
                velocity = {
                    "D": 0.66,
                    "U": 0.58,
                    "d": 0.42,
                    "u": 0.37,
                    "X": 0.28,
                    "B": 0.75,
                }.get(token, 0.64)
                velocity *= (
                    0.87
                    if slot not in {1 + sum(grouping[:i]) for i in range(len(grouping))}
                    else 1
                )
                length = min(0.035 if token == "X" else 2.5, duration - attack)
                if length < 0.005:
                    continue
                event = [attack, string, sounding[string], length, velocity]
                events.append(event)
                active[string] = event
    end_s = start + len(timeline) * bar_seconds
    release(min(duration, end_s), list(active))
    _require(len(events) <= 30000, "score: exceeds 30,000 note limit")
    return sorted(events), {
        "bars": len(timeline),
        "end_s": end_s,
        "overhang_s": max(0, end_s - duration),
        "off_audio_slots": off_audio_slots,
        "serious_overhang": end_s - duration >= bar_seconds,
        "muted_string_substitutions": substitutions,
        "duplicate_substitution_skips": skipped,
        "muted_chucks": chucks,
    }


def render_score(score, duration, destination):
    events, diagnostics = compile_score(score, duration)
    diagnostics["metrics"] = render(events, duration, destination)
    return events, diagnostics
