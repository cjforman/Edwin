import sys
sys.path.insert(0, "D:/Source/Edwin")
import multitool as mt  # noqa

path = sys.argv[1]
base = "--base" in sys.argv
text = open(path, encoding="utf-8").read()
text += mt.tower_mark(2, ((95, 140), (110, 140)), 1.67) + "\n"
text += mt.tower_mark(1, ((95, 155), (110, 155)), 2.49, 0.75 if base else 0) + "\n"
print("before", mt.tower_first_report(text))
tf = mt.tower_first(text)
print("after", mt.tower_first_report(tf))
open(path + ".tf", "w", newline="\n").write(tf)
out = mt.prepare_multi(tf, {1: {}, 2: {}})
import toolchanger  # noqa
out = toolchanger.frame_parks(out, brush=False)
open(path + ".fin", "w", newline="\n").write(out)
p, s = mt.check_multi(out, {1: {}, 2: {}})
print(p)
print(s)
print([ln for ln in text.splitlines() if "toolchanges" in ln])
