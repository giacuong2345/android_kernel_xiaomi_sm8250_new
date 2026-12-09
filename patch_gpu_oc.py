#!/usr/bin/env python3
"""
Optional Adreno 650 overclock for SM8250 (kona v2 / v2.1).

Adds new top GPU power levels to every speed-bin table in
kona-v2-gpu.dtsi (kona-v2.1 inherits it):

    820 MHz  @ RPMH level 352 (NOM_L3)
    670 MHz  @ NOM_L1          (only added to bins that lack it, e.g. bin 0)

Values were validated on-device with KonaBess. The GMU maps a voltage
level to the first hardware ARC level >= the requested one, so 352 is
rounded up if the rail does not expose it.

New levels copy the bus votes and ACD value of the bin's current top
level. qcom,initial-pwrlevel and qcom,throttle-pwrlevel are shifted so
they keep pointing at the same frequencies as before.

usage: patch_gpu_oc.py path/to/kona-v2-gpu.dtsi
"""
import re
import sys

# (frequency in Hz, RPMH voltage level)
OC_LEVELS = [
    (820000000, 352),   # NOM_L3
    (670000000, 320),   # NOM_L1
]
KGSL_MAX_PWRLEVELS = 10


def fail(msg):
    sys.exit("[!] patch_gpu_oc: " + msg)


def node_end(s, start):
    """Index just past the '};' closing the node whose '{' is at/after start."""
    i = s.index("{", start)
    depth = 0
    while i < len(s):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                end = s.index(";", i) + 1
                return end
        i += 1
    fail("unbalanced braces")


def patch_opp_table(s):
    m = re.search(r"gpu_opp_table_v2: gpu-opp-table_v2 \{\n", s)
    if not m:
        fail("gpu_opp_table_v2 not found")
    table_end = node_end(s, m.start())
    table = s[m.start():table_end]
    add = ""
    for hz, lvl in OC_LEVELS:
        if "opp-%d {" % hz in table:
            continue
        add += ("\n\t\topp-%d {\n"
                "\t\t\topp-hz = /bits/ 64 <%d>;\n"
                "\t\t\topp-microvolt = <%d>;\n"
                "\t\t};\n") % (hz, hz, lvl)
    insert_at = m.end() + len('\t\tcompatible = "operating-points-v2";\n')
    if s[m.end():insert_at] != '\t\tcompatible = "operating-points-v2";\n':
        fail("unexpected gpu_opp_table_v2 layout")
    return s[:insert_at] + add + s[insert_at:]


def patch_bin(block):
    levels = []
    for m in re.finditer(r"\t\t\tqcom,gpu-pwrlevel@(\d+) \{", block):
        end = node_end(block, m.start())
        levels.append(block[m.start():end])
    if not levels:
        fail("bin without power levels")
    head = block[:block.index(levels[0])]
    tail = block[block.index(levels[-1]) + len(levels[-1]):]

    freqs = [int(re.search(r"qcom,gpu-freq = <(\d+)>;", l).group(1)) for l in levels]
    top = levels[0]
    new = []
    for hz, _ in OC_LEVELS:
        if hz in freqs:
            continue
        if hz <= freqs[0]:
            fail("OC level %d not above current top %d" % (hz, freqs[0]))
        new.append(re.sub(r"qcom,gpu-freq = <\d+>;",
                          "qcom,gpu-freq = <%d>;" % hz, top))
    if not new:
        return block
    allv = new + levels
    if len(allv) > KGSL_MAX_PWRLEVELS:
        fail("too many power levels (%d)" % len(allv))

    body = ""
    for idx, l in enumerate(allv):
        l = re.sub(r"qcom,gpu-pwrlevel@\d+ \{", "qcom,gpu-pwrlevel@%d {" % idx, l)
        l = re.sub(r"reg = <\d+>;", "reg = <%d>;" % idx, l, count=1)
        body += l + ("\n\n" if idx < len(allv) - 1 else "")

    shift = len(new)
    for prop in ("qcom,initial-pwrlevel", "qcom,throttle-pwrlevel"):
        head = re.sub(r"(%s = <)(\d+)(>;)" % re.escape(prop),
                      lambda m: "%s%d%s" % (m.group(1), int(m.group(2)) + shift,
                                            m.group(3)), head)
    return head + body + tail


def main():
    if len(sys.argv) != 2:
        fail("usage: patch_gpu_oc.py kona-v2-gpu.dtsi")
    path = sys.argv[1]
    s = open(path).read()
    if "opp-820000000" in s:
        print("[i] patch_gpu_oc: already applied")
        return

    s = patch_opp_table(s)

    out, pos, nbins = "", 0, 0
    for m in re.finditer(r"\t\tqcom,gpu-pwrlevels-\d+ \{", s):
        end = node_end(s, m.start())
        out += s[pos:m.start()] + patch_bin(s[m.start():end])
        pos = end
        nbins += 1
    out += s[pos:]
    if nbins == 0:
        fail("no qcom,gpu-pwrlevels-N bins found")

    open(path, "w").write(out)
    print("[+] patch_gpu_oc: added %s MHz to %d speed bins" %
          ("/".join(str(hz // 1000000) for hz, _ in OC_LEVELS), nbins))


if __name__ == "__main__":
    main()
