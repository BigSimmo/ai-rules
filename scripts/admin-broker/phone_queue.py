#!/usr/bin/env python3
"""Hermes Local's every-minute job: carry waiting risky admin commands to Josh's phone, one question at a time (JOSA-993).

Josh, 31 Dec 2026: "i want to be able to approve all admin commmands on my phone", from every agent. Nobody has to start
phone_admin.py by hand. One pass:
  1. any request already asked about whose signed yes has arrived goes to the broker, however late the reply came, and
     again every half hour if the PC was not ready, for as long as the yes stands (24 hours at most), others in between;
  2. otherwise, if no question is waiting (each gets 30 minutes on its own), the oldest unasked one is sent.
A request is asked about once, or once more after a yes without the phrase. New questions wait during quiet hours (9 pm to
7 am); a yes is used at any hour. It approves nothing itself: phone_admin.py and the broker make every check.
Prints counts only.
"""
import json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phone_admin as pa

STATE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "hermes" / "state" / "phone-queue.json"
DAY, TURN, STALE_LOCK = 24 * 3600, 30 * 60, 30 * 60


def quiet(t):
    h = time.localtime(t).tm_hour
    return h >= 21 or h < 7


def waiting(t, asked=()):
    """Requests from the last day, oldest first, and any already asked about: he has a day to answer and his yes lasts a day."""
    code, text = pa.broker("list")
    if code:
        raise pa.Stop(2, "the broker list could not be read")
    out = []
    for r in json.loads(text):
        try:
            made = datetime.fromisoformat(str(r["created"]).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
        except Exception:  # one unreadable request never stops the rest
            continue
        if 0 <= t - made < (3 * DAY if r["id"] in asked else DAY):
            out.append((made, r["id"]))
    return [i for _, i in sorted(out)]


def one_pass(state, sleep=time.sleep, now=time.time, save=lambda: None):
    t, done = now(), {"carried": 0, "asked": 0, "waiting": 0}
    for k in [k for k, v in state.items() if t - v["at"] >= 2 * DAY]:
        del state[k]
    fresh, live, tried = [], set(), False
    for rid in waiting(t, state):
        entry = state.get(rid)
        if entry and entry.get("closed"):
            continue
        try:
            req = pa.show(rid)
            p = pa.plan(req)
        except Exception:  # not held, disk or boot, approved by another agent, or not showable on a phone
            continue
        done["waiting"] += 1
        live.add(rid)
        if not entry or (entry.get("unsent", 0) in (1, 2) and t - entry["at"] >= TURN):  # a failed send is tried 3 times
            fresh.append((rid, p))
            continue
        if tried or t - entry.get("tried", 0) < TURN:  # one try a pass, then others get their turn
            continue
        seen_at = now()
        found = [r for r in pa.standing(p) or [] if r.get("id") not in entry["bare"]]
        if not found:
            continue
        try:
            res = pa.carry(req, p, found[-1], seen_at, sleep, now)
        except pa.NotStarted:  # the PC was not ready: tried again in half an hour, for as long as his yes stands
            entry["tried"], tried = now(), True
            save()
            continue
        except pa.Stop:  # final for this request: never carried or asked again
            entry["closed"] = True
        else:
            if res is None:  # a yes without the phrase
                entry["bare"].append(found[-1].get("id"))
                if len(entry["bare"]) == 1:
                    entry["again"] = True
            else:
                entry["closed"] = True
                done["carried"] += 1
        save()
        break  # one command per pass; the next one is looked up afresh in a minute
    else:
        t = now()  # a try can take 15 minutes
        again = next((k for k, v in state.items() if v.get("again") and not v.get("closed")), None)
        busy = any(k in live and not v.get("again") and t - v["at"] < TURN for k, v in state.items())
        pick = None
        if again:
            try:
                pick = (again, pa.plan(pa.show(again)))
            except pa.Stop:
                state[again]["closed"] = True
        elif not busy and fresh:
            pick = fresh[0]
        if pick and not quiet(t):
            # Recorded before it is sent: a crash can lose a question, never repeat one every minute.
            old = state.get(pick[0], {})
            new = state[pick[0]] = {"at": t, "bare": old.get("bare", []), "unsent": old.get("unsent", 0) + 1}
            save()
            pa.ask(pick[1])
            new["unsent"] = 0
            done["asked"] = 1
    return done


def main():
    STATE.parent.mkdir(parents=True, exist_ok=True)
    lock = STATE.with_suffix(".lock")
    try:
        if time.time() - lock.stat().st_mtime > STALE_LOCK:
            lock.unlink()
    except FileNotFoundError:
        pass
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
    except FileExistsError:
        return {"busy": True}
    try:
        try:
            state = json.loads(STATE.read_text("utf-8"))
            if not all(isinstance(v["at"], (int, float)) and isinstance(v["bare"], list) for v in state.values()):
                raise ValueError
        except FileNotFoundError:
            state = {}
        except (ValueError, KeyError, TypeError, AttributeError):  # damaged: kept aside; each open request may be asked once more
            os.replace(STATE, STATE.with_suffix(".damaged"))
            state = {}

        def save():
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), "utf-8")
            os.replace(tmp, STATE)
        done = one_pass(state, save=save)
        save()
        return done
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        print(json.dumps({**main(), "wakeAgent": False}))
    except Exception as e:  # a URL in the message could hold a key: name the type only
        print(json.dumps({"error": type(e).__name__, "wakeAgent": False}))
        sys.exit(1)
