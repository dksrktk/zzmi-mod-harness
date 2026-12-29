"""Simulate ZZMI panel INI branches, without executing arbitrary INI expressions."""
import ast
import itertools
import operator
import re
import subprocess
import sys
from pathlib import Path

from common import PANEL, indexed, load, need, read, sha
from ini_toggle_inventory import inventory_bytes

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.Eq: operator.eq, ast.NotEq: operator.ne,
       ast.Gt: operator.gt, ast.Lt: operator.lt, ast.GtE: operator.ge, ast.LtE: operator.le}


def expression(s, env):
    def calc(t):
        if isinstance(t, ast.Constant) and type(t.value) in (int, float):
            return t.value
        if isinstance(t, ast.Name):
            return env[t.id]
        if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.USub):
            return -calc(t.operand)
        if isinstance(t, ast.BoolOp):
            return (all if isinstance(t.op, ast.And) else any)(calc(x) for x in t.values)
        if isinstance(t, ast.Compare) and len(t.ops) == 1:
            return OPS[type(t.ops[0])](calc(t.left), calc(t.comparators[0]))
        if isinstance(t, ast.BinOp):
            return OPS[type(t.op)](calc(t.left), calc(t.right))
        raise ValueError("unsupported condition " + s)
    return calc(ast.parse(s.replace("$", "v_").replace("&&", " and ").replace("||", " or "),
                          mode="eval").body)


def sections(path):
    table = {"": []}
    block = ""
    for line in read(path).lower().splitlines():
        line = line.partition(";")[0].strip()
        if line.startswith("[") and line.endswith("]"):
            block = line[1:-1]
            need(block not in table, "duplicate INI section " + block)
            table[block] = []
        elif line:
            table[block].append(line)
    return table


def execute(table, name, env, depth=0):
    need(depth < 20, "command recursion")
    stack, active = [], True
    for line in table[name]:
        op, _, arg = line.partition(" ")
        if op == "if":
            stack.append((active, False))
            active = active and bool(expression(arg, env))
        elif op in ("else", "elif"):
            parent, taken = stack[-1]
            stack[-1] = parent, taken or active
            active = parent and not (taken or active) and (op == "else" or bool(expression(arg, env)))
        elif op == "endif":
            active = stack.pop()[0]
        elif active:
            var, val = map(str.strip, line.split("=", 1))
            if var == "run" and val.startswith("commandlist"):
                execute(table, val, env, depth + 1)
            elif var == "run" and val == "customshaderzpanel":
                env["draw_calls"] = env.get("draw_calls", 0) + 1
            elif var == "condition" and not expression(val, env):
                return
            elif var.startswith("$") or re.fullmatch("[xyzw][0-9]+", var):
                env[var.replace("$", "v_")] = expression(val, env)
    need(not stack, "unclosed condition")


def draw_lines(table):
    # Only real draws, with the conditional path that guards them.
    out = []
    for section, lines in table.items():
        stack = []
        for line in lines:
            if line.startswith("if "):
                stack.append(line)
            elif line.startswith("elif ") or line == "else":
                stack[-1] += " " + line
            elif line == "endif":
                stack.pop()
            elif re.match(r"draw(indexed)?\s*=", line) and section != "customshaderzpanel":
                out.append((section, tuple(stack), line))
        need(not stack, "unclosed " + section)
    return out


def toggles(c, ini, spec, baseline=None):
    table = sections(ini)
    inv = inventory_bytes(ini.read_bytes())
    keys = {b["section"].lower(): b for b in inv["bindings"]}
    c.test("H11", "unique keys", not inv["duplicate_key_strings"], inv["duplicate_key_strings"])
    draws = draw_lines(table)
    c.test("H11", "visible draw", bool(draws), len(draws))
    if baseline:
        before = sections(baseline)
        c.test("H11", "draw branches preserved", draw_lines(before) == draws)
        for key, lines in before.items():
            if key.startswith("key"):
                original = [x for x in lines if x.startswith(("condition", "key ", "back "))]
                c.test("H11", key, key in table and all(x in table[key] for x in original))
    expected = set()
    for part in spec["toggles"]:
        var = part["var"].lower()
        condition = re.compile(re.escape(var) + r"\b")
        linked = [x for x in draws if condition.search(" ".join(x[1]))]
        c.test("H11", var + "/draw", bool(linked), linked, "incomplete")
        states = part["values"]
        need(len(states) >= 2 and len(set(states)) == len(states), "missing states")
        key = part.get("binding", "").lower()
        if key:
            expected.add(key)
            k = keys[key]
            c.test("H11", key + "/active", any(spec["active"].lower() in s.lower()
                   for s in k["condition"]))
            if k["assignments"]:
                seq = re.search(re.escape(var) + r"\s*=\s*([-\d, ]+)", "\n".join(table[key]))
                c.test("H11", var + "/cycle", seq and list(map(int, seq[1].split(","))) == states)
    actual = {k for k in keys if not k.startswith("keyzpanel")}
    c.test("H11", "key coverage", actual == expected | set(spec.get("other_keys", [])),
           sorted(actual ^ expected), "incomplete")


def simulate(c, ini, spec):
    t = sections(ini)
    text = read(ini).lower()
    env = dict(cursor_showing=0, cursor_x=0, cursor_y=0, window_width=1920, window_height=1080)
    for name, val in re.findall(r"global\s+(?:persist\s+)?\$(\w+)\s*=\s*([.\d-]+)", text):
        env["v_"+name] = float(val)
    for reg in re.findall(r"\b[xyzw]\d+\b", text):
        env[reg] = 0
    active = spec["active"].lower()
    enabled = active.replace("$", "v_")
    c.test("H12", "active lifecycle", "post "+active+" = 0" in t["present"] and
           any(active+" = 1" in lines for k, lines in t.items() if k.startswith("textureoverride"))
           and "run = commandlistzpanelmenu" in t["present"])
    env.update({enabled: 1, "v_zpalt": 1, "v_zpopen": 1})
    menu = "commandlistzpanelmenu"
    for on, opened, alt in itertools.product((0,1), repeat=3):
        sample = {**env, enabled:on, "v_zpopen":opened, "v_zpalt":alt}
        execute(t, menu, sample)
        c.test("H12",f"menu/{on}/{opened}/{alt}",
               sample.get("draw_calls",0) == int(on and (opened or alt)))
    for width, height in [(1280, 720), (1920, 1080), (3440, 1440)]:
        state = dict(env, window_width=width, window_height=height)
        execute(t, menu, state)
        state.update(cursor_x=state["v_zpx"]+.05*state["v_zpw"],
                     cursor_y=state["v_zpy"]+.02*state["v_zph"], v_zpdown=1)
        execute(t, menu, state)
        drag = state["v_zpdrag"] == 1
        state.update(cursor_x=1, cursor_y=1)
        execute(t, menu, state)
        state["v_zpdown"] = 0
        execute(t, menu, state)
        c.test("H12", f"drag/{width}", drag and state["v_zpdrag"] == 0 and
               all(abs(state["v_zp"+a]+state["v_zp"+b]-1) < 1e-5 for a,b in ("xw","yh")))
    state = dict(env, v_zpopen=0, cursor_x=.03, cursor_y=.33, v_zpdown=1)
    execute(t, menu, state)
    c.test("H12", "folded tab", state["v_zpopen"] == 1)
    execute(t, "keyzpanelopen", state)
    c.test("H12", "Home", not state["v_zpopen"])
    state["v_zpx"] = .6
    execute(t, "keyzpanelreset", state)
    c.test("H12", "reset", state["v_zpx"] == env["v_zpx"])
    rows = re.findall(r"\$zpcx >= (\d+) && \$zpcx < (\d+) && \$zpcy >= (\d+) && \$zpcy < (\d+)\s+\$zphover = (\d+)", text)
    boxes = {int(idx): tuple(map(int, (x, r, y, b))) for x,r,y,b,idx in rows}
    c.test("H12", "row count", set(boxes) == set(range(1, len(spec["toggles"])+1)) | {98})
    first = dict(env)
    execute(t, menu, first)
    scale = first["v_zpscale"]
    def click(i, s):
        x,r,y,b = boxes[i]
        s.update(cursor_x=first["v_zpx"]+(x+r)/2*scale/1920,
                 cursor_y=first["v_zpy"]+(y+b)/2*scale/1080, v_zpdown=1, v_zplast=0)
        execute(t, menu, s)
    click(98, state := dict(env))
    c.test("H12", "close", not state["v_zpopen"])
    for i, part in enumerate(spec["toggles"], 1):
        var = part["var"].lower().replace("$", "v_")
        values = part["values"]
        key = part.get("binding", "").lower()
        for val, on in itertools.product(values, (0, 1)):
            a = {**env, var: val, enabled: on}
            b = a.copy()
            expected = values[(values.index(val)+1) % len(values)] if on else val
            if key:
                if not all(expression(x[12:], a) for x in t[key] if x.startswith("condition = ")):
                    expected = val
                execute(t, key, a)
            click(i, b)
            execute(t, menu, b)
            c.test("H12", f"{var}/{val}/active={on}", b[var] == expected and (not key or
                   all(a[p["var"].lower().replace("$","v_")] == b[p["var"].lower().replace("$","v_")]
                       for p in spec["toggles"])), [a[var], b[var], expected])
        if key:
            # Hold every other toggle in each possible state, including states which disable the key.
            for other in spec["toggles"]:
                if other is part:
                    continue
                peer = other["var"].lower().replace("$","v_")
                for alt in other["values"]:
                    a = {**env, peer:alt, var:values[0]}
                    b = a.copy()
                    for _ in values:
                        execute(t,key,a)
                        click(i,b)
                        if (a[var],a[peer]) != (b[var],b[peer]):
                            c.mark("H12",f"conflict/{var}/{peer}/{alt}","failed")
                            break
                    c.test("H12",f"cycle/{var}/{peer}/{alt}",a[var]==values[0] and a[peer]==alt)


def presentation(c, output, ini, spec, data, label_hash=None):
    # Visibility is judged from the actual atlas by the reviewing session.
    style = data["panel"]
    need(style["theme_basis"].strip() and style["legibility"].strip(),"panel visual evidence")
    for name in ("preview.png","atlas.png"):
        c.test("H12",name,style[name]==sha(Path(output)/name))
    generated={}
    if label_hash:
        p=Path(output)/"labels.json"
        need(sha(p)==label_hash,"panel labels changed after binding")
        manifest=load(p)
        need(manifest["images"]=={name:sha(Path(output)/name) for name in ("preview.png","atlas.png")},
             "labels refer to different panel images")
        generated=manifest["labels"]
        need(set(generated)=={p["var"] for p in spec["toggles"]},"generated label coverage")
    rows = indexed(style["rows"],"var")
    t = sections(ini)
    c.test("H12","labels",set(rows)=={p["var"] for p in spec["toggles"]})
    for p in spec["toggles"]:
        row = rows[p["var"]]
        label=p.get("label",generated.get(p["var"]))
        need(label and re.search("[가-힣]",row["label"]) and row["label"]==label and
             generated.get(p["var"],label)==label,"localized label missing or mismatched: "+p["var"])
        need(set(row["states"])==set(map(str,p["values"])) and all(row["states"].values()),"state labels")
        if p.get("binding"):
            c.test("H12",row["label"]+"/shortcut",
                   "key = "+row["key"].lower() in t[p["binding"].lower()])


def inspect(c, output, ini, spec):
    output = Path(output)
    for f in ("menu.hlsl", "menu.dds"):
        c.test("H12", f, sha(ini.parent/"ZZPanel"/f) == sha(output/"patch/ZZPanel"/f))
    c.test("H12", "final INI", sha(ini) == sha(output/"patch"/ini.name))
    p = subprocess.run([sys.executable, "-I", "-B", str(PANEL/"check.py"), str(output)],
                       capture_output=True, encoding="utf8", errors="replace")
    c.test("H12", "VS/PS/DDS/rows", p.returncode == 0, (p.stderr or p.stdout)[-420:])
    simulate(c, ini, spec)
