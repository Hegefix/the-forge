"""The inbox bridge: every 30 s it turns the other helpers' output into events and fires due timers.

  python3 -I bridge.py              # the loop (start.sh runs it in tmux `inbox`)
  python3 -I bridge.py --once       # one pass, then exit
  python3 -I bridge.py --check      # print the sources from config.json and whether each exists yet
  python3 -I bridge.py --backfill   # on first sight of a source, read it from the start (tests)

What it reads is in config.json next to it (or the file INBOX_CONFIG names, which only needs the keys it
changes); a missing file is an error that names it. Paths start at COORD_ROOT (see common.py). It reads config.json once,
at start: restart the bridge after an edit.

It only reads the helpers' files; it never changes them. Its own read positions are in state/offsets.json and
are saved after the events are posted, so a crash re-reads at most one pass, and the dedupe on (source, id)
drops the repeats. On first sight of a source it starts at the current end (nothing old is replayed); a source
that doesn't exist yet is read from its start once it appears. Each pass writes state/heartbeat ("<epoch>
<pid>"); wait.py --status reads it.
"""
import argparse, hashlib, json, os, re, sys, time, traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common, timer

OFFSETS = os.path.join(common.STATE, "offsets.json")
DEFAULTS = os.path.join(common.HERE, "config.json")
CONFIG = os.environ.get("INBOX_CONFIG") or DEFAULTS
INTERVAL = 30
FAIL_AFTER = 3  # passes in a row before a failing source is reported to the coordinator

# ---- rules: one line or file -> (priority, text, link), or None to skip ------------------------------------

STAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d ")


def mr_rule(line, cfg):
    """mr-watch: '<group/project>!<iid>: <change>; <change>'. High when the MR's project is in mr.repos (an empty
    list means every MR) and the line has one of mr.wake_on, after the notes of mr.bots are cut off: a bot's
    note alone wakes nobody, but '-> merged; new note by <bot>: …' still does. Everything else is low."""
    project = line.split("!", 1)[0]
    repos = cfg["repos"]
    ours = not repos or any(project == r or project.endswith("/" + r) for r in repos)
    if ours and cfg["bots"]:
        line_cut = re.sub(r"new note by (%s):.*$" % "|".join(map(re.escape, cfg["bots"])), "", line)
    else:
        line_cut = line
    high = ours and any(w in line_cut for w in cfg["wake_on"])
    return ("high" if high else "low"), line, ""  # no link: the only URL on the line would be one from a note


def janitor_rule(line, cfg):
    """KEEP / NO-MR lines wait for a decision -> normal, one event per day and text. REMOVED, CLEANED, DRY … -> low."""
    text = STAMP.sub("", line)
    if text.startswith(("KEEP ", "NO-MR ")):
        # janitor repeats the same line every pass: one event per day and text, not one per pass
        day = line[:10] if STAMP.match(line) else time.strftime("%Y-%m-%d")
        return "normal", "janitor: " + text, "", f"{day}:{hashlib.sha1(text.encode()).hexdigest()[:10]}"
    return "low", "janitor: " + text, ""


def load_rule(line, cfg):
    """'12:01 GREEN -> RED …' -> high when the new verdict is RED. Snapshot lines are skipped."""
    m = re.match(r"^\S+ (\S+) -> (\S+)", line)
    if not m:
        return None
    return ("high" if m.group(2) == "RED" else "low"), "load: " + line.split(" ", 1)[1], ""


def token_rule(line, cfg):
    """'2026-01-05 16:01 RED | today …' -> high when the verdict is RED."""
    text = STAMP.sub("", line)
    return ("high" if text.split(" ", 1)[0] == "RED" else "low"), "tokens: " + text, ""


def line_rule(line, cfg):
    return cfg.get("priority", "normal"), line, ""


def digest_rule(text, path, cfg):
    """comms-watch digests: high when a line starts with one of [<digest.wake_on_labels>] or the head says
    URGENT; else normal. The event text is the head plus those lines; the link is the file."""
    lines = [l for l in text.splitlines() if l.strip()]
    labels = "|".join(map(re.escape, cfg["wake_on_labels"]))
    items = [l for l in lines if labels and re.match(r"^\[(%s)\]" % labels, l)]
    head = lines[0] if lines else os.path.basename(path)
    high = items or head.startswith("URGENT")
    return ("high" if high else "normal"), " ⏎ ".join([head] + items), path


def file_rule(text, path, cfg):
    """Any file: the source's priority (default normal), its non-empty lines as the text."""
    return cfg.get("priority", "normal"), " ⏎ ".join(l for l in text.splitlines() if l.strip()), path


LOG_RULES = {"mr": mr_rule, "janitor": janitor_rule, "load": load_rule, "tokens": token_rule, "line": line_rule}
DIR_RULES = {"digest": digest_rule, "file": file_rule}


def read_config(path):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        raise ValueError(f"{path} is missing (copy the kit's config.json next to bridge.py, or set INBOX_CONFIG)")
    except ValueError as e:
        raise ValueError(f"{path} is not valid JSON: {e}")


def load_config(path=None):
    """The config file -> a checked config. What it leaves out (sources, mr, digest keys) comes from the kit's
    own config.json next to this script, the one place the defaults live. Raises ValueError with what's wrong."""
    path = path or CONFIG
    base = read_config(DEFAULTS)
    cfg = base if os.path.abspath(path) == os.path.abspath(DEFAULTS) else read_config(path)
    if not isinstance(cfg, dict):
        raise ValueError(f"{path}: the top level must be an object")
    for key, kind in (("sources", list), ("mr", dict), ("digest", dict)):
        if key in cfg and not isinstance(cfg[key], kind):
            raise ValueError(f"{path}: {key} must be {'a list' if kind is list else 'an object'}")
    cfg = {"sources": cfg.get("sources", base["sources"]),
           "mr": {**base["mr"], **cfg.get("mr", {})},
           "digest": {**base["digest"], **cfg.get("digest", {})}}
    names = set()
    for s in cfg["sources"]:
        if not isinstance(s, dict):
            raise ValueError(f"source {s!r}: must be an object")
        name = s.get("name")
        if not name or name in names or name in ("timer", "hook", "bridge"):
            raise ValueError(f"source {s}: needs a unique name (not timer, hook or bridge)")
        names.add(name)
        if ("log" in s) == ("dir" in s):
            raise ValueError(f"source {name}: give exactly one of log (a file read line by line) or dir")
        rules = LOG_RULES if "log" in s else DIR_RULES
        if s.get("rule") not in rules:
            raise ValueError(f"source {name}: rule must be one of {', '.join(rules)} for a {'log' if 'log' in s else 'dir'}")
        if s.get("priority", "normal") not in common.PRIORITIES:
            raise ValueError(f"source {name}: priority must be one of {', '.join(common.PRIORITIES)}")
    for key, items in [(f"mr.{k}", cfg["mr"][k]) for k in ("repos", "bots", "wake_on")] + \
            [("digest.wake_on_labels", cfg["digest"]["wake_on_labels"])]:
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            raise ValueError(f"{key} must be a list of strings")
    return cfg


def rule_cfg(src, cfg):
    """What a rule sees: the source's own settings, plus mr/digest for those rules."""
    return {**cfg.get(src["rule"], {}), **src}


def where(src):
    return os.path.join(common.ROOT, src.get("log") or src["dir"])


# ---- readers -----------------------------------------------------------------------------------------------

def last_line_start(path, size):
    """Byte position where the last (maybe unfinished) line of the file starts: a half-written line at first
    sight must be read whole later, not from its middle."""
    n = min(size, 65536)
    with open(path, "rb") as f:
        f.seek(size - n)
        cut = f.read(n).rfind(b"\n")
    return size if cut < 0 and n < size else size - n + cut + 1  # no newline in a huge tail: keep `size`


def head_hash(path, n):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read(n)).hexdigest()


def read_log(src, cfg, offsets, backfill):
    """New complete lines of an append-only log since the last read. offsets[name] keeps the byte position, the
    file's inode and a generation that goes up when the file is truncated or replaced, so a line that comes back
    at an old position after a rotation gets a new id instead of being dropped as a repeat."""
    name, path, rule = src["name"], where(src), LOG_RULES[src["rule"]]
    st = os.stat(path) if os.path.exists(path) else None
    size, ino = (st.st_size, st.st_ino) if st else (0, None)
    o = offsets.get(name)
    if not isinstance(o, dict):  # first sight: start at the end (a file that doesn't exist yet: at its start)
        o = {"pos": 0 if backfill or st is None else last_line_start(path, size), "ino": ino, "gen": 0}
    # a log truncated in place that grew past our position again keeps its size and inode: its first bytes differ
    rewritten = st is not None and "fp" in o and head_hash(path, o["fplen"]) != o["fp"]
    replaced = o["ino"] is not None and ino is not None and ino != o["ino"]
    if replaced and not rewritten and size >= o["pos"] and "fp" in o and st is not None \
            and head_hash(path, o["fplen"]) == o["fp"]:
        replaced = False  # cp + mv, sed -i, an editor: the same lines under a new inode, nothing to replay
    if size < o["pos"] or rewritten or replaced:
        o = {"pos": 0, "ino": ino, "gen": o["gen"] + 1}  # truncated or replaced: start over
    o["ino"] = ino if ino is not None else o["ino"]
    offsets[name] = o
    if st is not None:  # what the first bytes look like now, to spot a rewrite next pass
        o["fplen"] = min(size, 64)
        o["fp"] = head_hash(path, o["fplen"])
    if size == o["pos"]:
        return []
    with open(path, "rb") as f:
        f.seek(o["pos"])
        data = f.read()
    events, pos, rc = [], o["pos"], rule_cfg(src, cfg)
    for raw in data.split(b"\n")[:-1]:  # the piece after the last newline is unfinished: next pass
        line = raw.decode("utf-8", "replace").rstrip("\r")
        r = rule(line, rc) if line.strip() else None
        if r:  # a rule may give its own stable id as a 4th item
            events.append(common.make_event(name, src.get("kind", src["rule"]), r[0], r[1], r[2],
                                            id=r[3] if len(r) > 3 else f"{o['gen']}:{common.line_id(pos, line)}"))
        pos += len(raw) + 1
    o["pos"] = pos
    return events


def read_dir(src, cfg, offsets, backfill):
    """New files (names that sort by time; dot files are skipped) since offsets[name], the last name read.
    One event per file; a file that can't be read becomes a normal event saying so, and the next files go on."""
    name, d, rule = src["name"], where(src), DIR_RULES[src["rule"]]
    files = sorted(f for f in os.listdir(d) if not f.startswith(".") and os.path.isfile(os.path.join(d, f))) \
        if os.path.isdir(d) else []
    if name not in offsets:
        offsets[name] = "" if backfill or not files else files[-1]
    events, rc = [], rule_cfg(src, cfg)
    for f in (f for f in files if f > offsets[name]):
        path = os.path.join(d, f)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                pri, text, link = rule(fh.read(), path, rc)
        except FileNotFoundError:
            continue
        except Exception as e:  # unreadable file or a rule bug: say so, don't block the files after it
            pri, text, link = "normal", f"{name}: could not read {f}: {type(e).__name__}: {e}", path
        events.append(common.make_event(name, src.get("kind", src["rule"]), pri, text, link, id=f))
        offsets[name] = f
    return events


def track_failures(failed):
    """Count the passes each source (or "timers") has failed in a row in state/failures.json. On the
    FAIL_AFTER-th one, return one high event naming it and its error, so a feed that went silent reaches the
    coordinator; wait.py --status lists the failing ones. A source that works again is dropped."""
    fails = common.read_json(common.FAILURES, {})
    fails = {k: v for k, v in fails.items() if k in failed}
    events = []
    for name, err in failed.items():
        f = fails.setdefault(name, {"n": 0, "since": time.time_ns()})
        f["n"] += 1
        f["err"] = err
        if f["n"] == FAIL_AFTER:  # once per run of failures: a new run has a new `since`
            events.append(common.make_event(
                "bridge", "source-failing", "high",
                f"inbox: {name} failed {f['n']} passes in a row, so nothing from it arrives: {err} (see state/bridge.log)",
                id=f"{name}:{f['since']}"))
    common.write_atomic(common.FAILURES, json.dumps(fails, indent=1, sort_keys=True) + "\n")
    return events


def pass_once(cfg=None, backfill=False, now=None):
    cfg = cfg or load_config()
    offsets = common.read_json(OFFSETS, {})
    events, failed = [], {}
    for src in cfg["sources"]:
        try:
            events += (read_log if "log" in src else read_dir)(src, cfg, offsets, backfill)
        except Exception as e:  # one broken source must not stop the others
            log(f"{src['name']}: {type(e).__name__}: {e}")
            failed[src["name"]] = f"{type(e).__name__}: {e}"
    added = common.post_events(events)
    common.write_atomic(OFFSETS, json.dumps(offsets, indent=1, sort_keys=True) + "\n")
    try:
        added += timer.run_due(now)
    except Exception as e:  # e.g. a hand-edited timers.json that is not valid JSON: the heartbeat still counts
        log(f"timers: {type(e).__name__}: {e}")
        failed["timers"] = f"{type(e).__name__}: {e}"
    return added + common.post_events(track_failures(failed))


LOG_MAX, LOG_KEEP = 1_000_000, 200_000  # bytes: state/bridge.log is cut to its last LOG_KEEP when it passes LOG_MAX


def trim_log(path=None):
    """start.sh appends the bridge's output to state/bridge.log with `tee -a`; keep the last part when it grows
    past LOG_MAX. Cut in place (same file), because tee keeps its handle on it."""
    path = path or os.path.join(common.STATE, "bridge.log")
    try:
        if os.path.getsize(path) <= LOG_MAX:
            return
        with open(path, "r+b") as f:
            f.seek(-LOG_KEEP, os.SEEK_END)
            tail = f.read().partition(b"\n")[2]  # start at a line start
            f.seek(0); f.write(tail); f.truncate()
    except OSError:
        pass


def log(msg):
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--once", action="store_true")
    p.add_argument("--check", action="store_true")
    p.add_argument("--backfill", action="store_true")
    a = p.parse_args()
    try:
        cfg = load_config()
    except ValueError as e:
        sys.exit(f"bridge.py: {e}")
    if a.check:
        print(f"config: {CONFIG}; paths from {common.ROOT}")
        for s in cfg["sources"]:
            print(f"  {s['name']:<12} {s['rule']:<8} {'found' if os.path.exists(where(s)) else 'not there yet'}  {where(s)}")
        return
    failed = False
    with common.locked("bridge", blocking=False) as ok:
        if not ok:
            sys.exit("bridge.py: another bridge is running (state/bridge.lock)")
        log(f"inbox bridge started, inbox {common.INBOX}, sources under {common.ROOT}")
        while True:
            trim_log()
            try:
                added = pass_once(cfg, a.backfill)
                if added:
                    n = {k: sum(e["priority"] == k for e in added) for k in common.PRIORITIES}
                    log(f"posted {len(added)} (high {n['high']}, normal {n['normal']}, low {n['low']})")
                # only a pass that worked counts as alive: a bridge failing every pass looks down to wait.py
                common.write_atomic(common.HEARTBEAT, f"{time.time():.0f} {os.getpid()}\n")
            except Exception:
                log("pass failed:\n" + traceback.format_exc())
                failed = True
            if a.once:
                sys.exit(1 if failed else 0)
            time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
