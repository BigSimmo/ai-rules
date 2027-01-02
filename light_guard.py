"""The lighter patient filter for the PC's Python guards (Josh typed this rule, 1 Jan 2027, 10:55 pm Perth): hide only
labelled patient numbers, Medicare numbers and passwords, and let everything else through. Same names as patient_filter.py,
so a guard only changes the file it loads. Python twin of light-guard.mjs. Mail and the library keep patient_filter.py.
check_*: blocked only if patient_filter.py refuses AND one of the three kinds is there. redact_*: hides, never refuses.
"""
import importlib.util
import json
import re
import sys
import urllib.parse
from pathlib import Path


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(file))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses and typing look a module up by name
    spec.loader.exec_module(module)
    return module


_full = _load("_light_guard_full", "patient_filter.py")
_light = _load("_light_guard_light", "light_filter.py")
_light._find = _full.find_core_spans  # the same file, already loaded
globals().update({k: v for k, v in vars(_full).items() if not k.startswith("__") and k not in ("_load", "_full", "_light")})
_WHY = {"medicare": "medicare_number", "secret": "secret"}
_OTHER = {"card_number", "bank_account", "tax_file_number", "passport_number"}


def _decoded(value):
    """A web address can carry the same words as "UMRN%20A1234567", so it is also read decoded."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return urllib.parse.unquote_plus(text) if re.search(r"%[0-9A-Fa-f]{2}", text) else ""


def _narrow(value, before):
    if not before["blocked"]:
        return before
    kinds = set(_light.light_filter(value)[1]) | set(_light.light_filter(_decoded(value))[1])
    reasons = [r for r in before["reasons"] if ("secret" in kinds if r == "secret" else "medicare" in kinds if "medicare" in r
               else r not in _OTHER and "number" in kinds)]
    if not reasons:
        reasons = [_WHY[k] for k in _WHY if k in kinds]
    return {**before, "blocked": bool(reasons), "reasons": reasons, "notices": []}


def check_patient_data(text, *args, **kw):
    return _narrow(text if isinstance(text, str) else "", _full.check_patient_data(text, *args, **kw))


def check_object_patient_data(value, *args, **kw):
    return _narrow(value, _full.check_object_patient_data(value, *args, **kw))


def _reasons(kinds):
    return [_WHY.get(k, "labelled_patient_number") for k in dict.fromkeys(kinds)]


def redact_patient_data(text, *_args, **_kw):
    if not isinstance(text, str) or not text:
        return (text if isinstance(text, str) else ""), []
    spans = _light.light_spans(text)
    return (_light.cut(text, spans), _reasons(k for *_, k in spans)) if spans else (text, [])


def redact_object_patient_data(value, *_args, **_kw):
    out, kinds = _light.light_filter(value)
    return {"value": out, "changed": bool(kinds), "blocked": False, "reasons": _reasons(kinds)}
