#!/usr/bin/env python3
"""Generate Ada tables for the standard, fast, and robust modem profiles.

The values are computed in double precision from the FH-CSS formulas and
baked into Ada constant arrays with constrained element subtypes, so SPARK
proves every entry lies in its allowed range. Run with --check to verify the
checked-in files match the generator.
"""
import math
import os
import sys

FS = 48000
M = 16
BLOCK_SIZE = 256

PROFILES = {
    "standard": {
        "package": "Fhcss_Tables",
        "file": "fhcss_tables",
        "samples": 1536,
        "bandwidth": 1000.0,
        "base_frequency": 625.0,
    },
    "fast": {
        "package": "Fhcss_Tables_Fast",
        "file": "fhcss_tables_fast",
        "samples": 1024,
        "bandwidth": 1500.0,
        "base_frequency": 656.25,
    },
    "robust": {
        "package": "Fhcss_Tables_Robust",
        "file": "fhcss_tables_robust",
        "samples": 3072,
        "bandwidth": 500.0,
        "base_frequency": 625.0,
    },
}


def tukey_window(n, taper):
    w = [1.0] * n
    k = taper
    for i in range(k):
        v = 0.5 * (1.0 - math.cos(math.pi * i / k))
        w[i] = v
        w[n - 1 - i] = v
    return w


def fmt(v):
    if v == 0.0:
        v = 0.0  # avoid -0.0
    return f"{v:.9e}"


def validate(name, values, low, high, n):
    if len(values) != n:
        raise SystemExit(f"{name}: expected {n} values, got {len(values)}")
    for i, value in enumerate(values):
        rounded = float(fmt(value))
        if (
            not math.isfinite(value)
            or value < low
            or value > high
            or rounded < low
            or rounded > high
        ):
            raise SystemExit(
                f"{name}[{i}] out of range [{low}, {high}]: {value}"
            )


def ada_block(values, per_line=6):
    rows = [
        ", ".join(fmt(v) for v in values[i:i + per_line])
        for i in range(0, len(values), per_line)
    ]
    return "     (" + ",\n      ".join(rows) + ")"


def gen_accessor(name, values, public_type, helper_type, block_type,
                 block_count):
    parts = []
    for block in range(block_count):
        chunk = values[block * BLOCK_SIZE:(block + 1) * BLOCK_SIZE]
        parts.append(
            f"   {name}_{block} : constant {block_type} :=\n"
            f"{ada_block(chunk)};"
        )
    for block in range(block_count):
        parts.append(
            f"   function {name}_Block_{block} (I : Natural) return "
            f"{helper_type}\n"
            f"     with Pre => I < Block_Size\n"
            f"   is\n"
            f"   begin\n"
            f"      return {name}_{block} (I);\n"
            f"   end {name}_Block_{block};"
        )
    cases = []
    for block in range(block_count - 1):
        cases.append(
            f"         when {block} =>\n"
            f"            return {name}_Block_{block} (I mod Block_Size);"
        )
    last = block_count - 1
    cases.append(
        f"         when others =>\n"
        f"            return {name}_Block_{last} (I mod Block_Size);"
    )
    parts.append(
        f"   function {name} (I : Natural) return {public_type} is\n"
        f"   begin\n"
        f"      case I / Block_Size is\n"
        + "\n".join(cases) + "\n"
        f"      end case;\n"
        f"   end {name};"
    )
    return "\n\n".join(parts)


def build_profile(cfg):
    package = cfg["package"]
    n = cfg["samples"]
    bw = cfg["bandwidth"]
    fb = cfg["base_frequency"]
    block_count = n // BLOCK_SIZE
    if n % BLOCK_SIZE != 0:
        raise SystemExit("Symbol_Samples must be a multiple of Block_Size")
    taper = round(0.025 * n)
    mu = bw / (n / FS)

    w = tukey_window(n, taper)
    t = [i / FS for i in range(n)]

    def up_phase(i):
        tt = t[i]
        return 2.0 * math.pi * (fb * tt + 0.5 * mu * tt * tt)

    def down_phase(i):
        tt = t[i]
        return 2.0 * math.pi * (fb * tt + bw * tt - 0.5 * mu * tt * tt)

    cos_v = [math.cos(2.0 * math.pi * k / n) for k in range(n)]
    sin_v = [math.sin(2.0 * math.pi * k / n) for k in range(n)]
    up_re = []
    up_im = []
    dn_re = []
    dn_im = []
    for i in range(n):
        pu = up_phase(i)
        pd = down_phase(i)
        up_re.append(w[i] * math.cos(pu))
        up_im.append(-w[i] * math.sin(pu))
        dn_re.append(w[i] * math.cos(pd))
        dn_im.append(-w[i] * math.sin(pd))
    energy = sum(v * v for v in w)

    validate("window", w, 0.0, 1.0, n)
    validate("trig_cos", cos_v, -1.0, 1.0, n)
    validate("trig_sin", sin_v, -1.0, 1.0, n)
    validate("up_re", up_re, -1.0, 1.0, n)
    validate("up_im", up_im, -1.0, 1.0, n)
    validate("down_re", dn_re, -1.0, 1.0, n)
    validate("down_im", dn_im, -1.0, 1.0, n)
    if w[0] != 0.0 or w[n - 1] != 0.0 or max(w) != 1.0:
        raise SystemExit("window taper endpoints or peak are wrong")
    if max(abs(w[i] - w[n - 1 - i]) for i in range(n)) > 1.0e-12:
        raise SystemExit("window symmetry check failed")

    pre = "Symbol_Samples" if cfg["package"] == "Fhcss_Tables" else str(n)
    ads = f"""--  Generated by scripts/gen_tables.py. Do not edit by hand.
--  Window, baseband chirp templates and {n}-point DFT twiddle factors.
--  The data lives in {cfg["file"]}.adb as constant arrays with constrained
--  element subtypes; SPARK proves every entry lies in its allowed range.
with Fhcss_Types; use Fhcss_Types;

package {package} with SPARK_Mode is
   function Window (I : Natural) return Unit_Float
     with Global => null,
          Pre => I < {pre},
          Post => Window'Result >= 0.0 and Window'Result <= 1.0;

   Template_Energy : constant Float := {fmt(energy)};

   function Trig_Cos (I : Natural) return Unit_Float
     with Global => null,
          Pre => I < {pre},
          Post => Trig_Cos'Result >= -1.0 and Trig_Cos'Result <= 1.0;

   function Trig_Sin (I : Natural) return Unit_Float
     with Global => null,
          Pre => I < {pre},
          Post => Trig_Sin'Result >= -1.0 and Trig_Sin'Result <= 1.0;

   function Up_Re (I : Natural) return Unit_Float
     with Global => null,
          Pre => I < {pre},
          Post => Up_Re'Result >= -1.0 and Up_Re'Result <= 1.0;

   function Up_Im (I : Natural) return Unit_Float
     with Global => null,
          Pre => I < {pre},
          Post => Up_Im'Result >= -1.0 and Up_Im'Result <= 1.0;

   function Down_Re (I : Natural) return Unit_Float
     with Global => null,
          Pre => I < {pre},
          Post => Down_Re'Result >= -1.0 and Down_Re'Result <= 1.0;

   function Down_Im (I : Natural) return Unit_Float
     with Global => null,
          Pre => I < {pre},
          Post => Down_Im'Result >= -1.0 and Down_Im'Result <= 1.0;

   --  Windowed conjugate of the channel-0 baseband up-chirp (symbol 0).
   function Up_Template (I : Natural) return Complex
     with Pre => I < {pre},
          Post => Up_Template'Result.Re >= -1.0
                  and Up_Template'Result.Re <= 1.0
                  and Up_Template'Result.Im >= -1.0
                  and Up_Template'Result.Im <= 1.0;

   --  Windowed conjugate of the channel-0 down-chirp (SFD).
   function Down_Template (I : Natural) return Complex
     with Pre => I < {pre},
          Post => Down_Template'Result.Re >= -1.0
                  and Down_Template'Result.Re <= 1.0
                  and Down_Template'Result.Im >= -1.0
                  and Down_Template'Result.Im <= 1.0;
end {package};
"""
    sections = [
        "   Block_Size : constant := 256;\n"
        "   subtype Window_Value is Float range 0.0 .. 1.0;\n"
        "   type Window_Block is array (0 .. Block_Size - 1) of Window_Value;\n"
        "   type Unit_Block is array (0 .. Block_Size - 1) of Unit_Float;",
        gen_accessor("Window", w, "Unit_Float", "Window_Value",
                     "Window_Block", block_count),
        gen_accessor("Trig_Cos", cos_v, "Unit_Float", "Unit_Float",
                     "Unit_Block", block_count),
        gen_accessor("Trig_Sin", sin_v, "Unit_Float", "Unit_Float",
                     "Unit_Block", block_count),
        gen_accessor("Up_Re", up_re, "Unit_Float", "Unit_Float",
                     "Unit_Block", block_count),
        gen_accessor("Up_Im", up_im, "Unit_Float", "Unit_Float",
                     "Unit_Block", block_count),
        gen_accessor("Down_Re", dn_re, "Unit_Float", "Unit_Float",
                     "Unit_Block", block_count),
        gen_accessor("Down_Im", dn_im, "Unit_Float", "Unit_Float",
                     "Unit_Block", block_count),
        "   function Up_Template (I : Natural) return Complex is\n"
        "   begin\n"
        "      return (Re => Up_Re (I), Im => Up_Im (I));\n"
        "   end Up_Template;",
        "   function Down_Template (I : Natural) return Complex is\n"
        "   begin\n"
        "      return (Re => Down_Re (I), Im => Down_Im (I));\n"
        "   end Down_Template;",
    ]
    adb = (
        "--  Generated by scripts/gen_tables.py. Do not edit by hand.\n"
        f"package body {package} with SPARK_Mode is\n"
        + "\n\n".join(sections)
        + f"\nend {package};\n"
    )
    return ads, adb


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    outputs = {}
    for cfg in PROFILES.values():
        ads, adb = build_profile(cfg)
        out_ads = os.path.join(root, "src", cfg["file"] + ".ads")
        out_adb = os.path.join(root, "src", cfg["file"] + ".adb")
        outputs[out_ads] = ads
        outputs[out_adb] = adb
    if "--check" in sys.argv[1:]:
        ok = True
        for path, text in outputs.items():
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    current = fh.read()
            except FileNotFoundError:
                current = None
            if current != text:
                print(f"out of date: {path}", file=sys.stderr)
                ok = False
            else:
                print(f"up to date: {path}")
        raise SystemExit(0 if ok else 1)
    for path, text in outputs.items():
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("wrote", path, len(text), "bytes")


if __name__ == "__main__":
    main()
