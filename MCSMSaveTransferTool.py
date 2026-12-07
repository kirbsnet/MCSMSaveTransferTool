#!/usr/bin/env python3
"""MCSMSaveTransferTool Version 1.0.0."""

import argparse, shutil, struct, sys, zipfile, zlib
from pathlib import Path

CHUNK_SIZE = 65536

def parse_s1_epage(path: Path) -> list[bytes]:
    data = path.read_bytes()
    if data[:4] != b"5VSM":
        raise ValueError(f"{path.name} is not a valid Season 1 (5VSM) .epage file.")
    sec0, _, _, ntypes = struct.unpack_from("<IIII", data, 4)
    off = 20 + ntypes * 12
    slen = struct.unpack_from("<I", data, off + 16)[0]
    pos = off + 20 + slen
    cap = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    recs, end = [], 20 + ntypes * 12 + sec0
    while pos + 20 <= end and len(recs) < cap:
        _, _, bsize, _ = struct.unpack_from("<IIII", data, pos)
        if bsize < 16 or pos + 8 + bsize > end:
            break
        recs.append(data[pos + 4 : pos + 8 + bsize])
        pos += 8 + bsize
    return recs

def collect_s1(s1_dir: Path, slot: int) -> list[bytes]:
    pages = sorted(s1_dir.glob(f"_saveslot{slot}_id_Page*.epage"), key=lambda p: int(p.stem.split("Page")[1]))
    if not pages:
        raise FileNotFoundError(f"No _saveslot{slot}_id_Page*.epage files in {s1_dir}")
    out = []
    for p in pages:
        out.extend(parse_s1_epage(p))
    return out

def zctt_unpack(data: bytes, pos: int) -> bytearray:
    _, nchunks = struct.unpack_from("<II", data, pos + 4)
    offs = [struct.unpack_from("<Q", data, pos + 12 + i * 8)[0] for i in range(nchunks + 1)]
    out = bytearray()
    for i in range(nchunks):
        out.extend(zlib.decompress(data[pos + offs[i] : pos + offs[i + 1]], -15))
    return out

def zctt_pack(raw: bytes) -> bytes:
    if len(raw) % CHUNK_SIZE:
        raw += b"\x00" * (CHUNK_SIZE - len(raw) % CHUNK_SIZE)
    nchunks = len(raw) // CHUNK_SIZE
    chunks = []
    for i in range(nchunks):
        c = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=-15)
        chunks.append(c.compress(raw[i * CHUNK_SIZE : (i + 1) * CHUNK_SIZE]) + c.flush())
    hdr = 12 + (nchunks + 1) * 8
    offs = [hdr]
    for c in chunks:
        offs.append(offs[-1] + len(c))
    out = bytearray(b"ZCTT" + struct.pack("<II", 0x10000, nchunks))
    for o in offs:
        out.extend(struct.pack("<Q", o))
    for c in chunks:
        out.extend(c)
    return bytes(out)

def export_clean_zip(s2_dir: Path, log=print) -> Path:
    zip_path = s2_dir.parent / f"{s2_dir.name}_patched.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(s2_dir.rglob("*")):
            if item.is_file() and not item.name.endswith(".bak"):
                zf.write(item, item.relative_to(s2_dir))
    log(f"[Zip] Exported clean Apollo-ready archive: {zip_path}")
    return zip_path

def convert(s1_dir: Path, s1_slot: int, s2_dir: Path, s2_slot: int, make_zip: bool = True, log=print):
    s1_recs = collect_s1(s1_dir, s1_slot)
    log(f"[S1] Extracted {len(s1_recs):,} events from Slot {s1_slot}.")

    est = s2_dir / f"_Minecraft2_saveslot{s2_slot}_id.estore"
    # Store backup outside the save folder so Apollo never imports a .bak file
    bak = s2_dir.parent / f"{s2_dir.name}_{est.name}.bak"
    legacy_bak = est.with_suffix(".estore.bak")
    if legacy_bak.exists() and not bak.exists():
        shutil.move(legacy_bak, bak)
    elif legacy_bak.exists():
        legacy_bak.unlink()

    if bak.exists():
        shutil.copy2(bak, est)
        log(f"[Backup] Restored clean baseline from {bak.name}")
    elif est.exists():
        shutil.copy2(est, bak)
        log(f"[Backup] Saved external backup to {bak}")
    else:
        raise FileNotFoundError(f"Missing {est}")

    raw = est.read_bytes()
    if raw[:4] != b"6VSM":
        raise ValueError(f"{est.name} is not a valid Season 2 (6VSM) file.")
    sec0_raw, _, _, ntypes = struct.unpack_from("<IIII", raw, 4)
    hdr_end = 20 + ntypes * 12
    zpos = raw.find(b"ZCTT", hdr_end)
    dec = zctt_unpack(raw, zpos)

    marker = f"_Minecraft2_saveslot{s2_slot}_id.estore".encode("ascii")
    midx = dec.find(marker)
    if midx == -1:
        raise ValueError("Embedded active page marker not found in .estore.")
    cap_off = midx + len(marker)
    old_cap = struct.unpack_from("<I", dec, cap_off)[0]
    count_off = cap_off + 29
    old_live_count = struct.unpack_from("<I", dec, count_off)[0]
    ev_start = cap_off + 33

    pos, s2_recs = ev_start, []
    while pos + 20 <= len(dec) and len(s2_recs) < old_live_count:
        ev_id, _, bsize, _ = struct.unpack_from("<IIII", dec, pos)
        if ev_id == 0 or bsize < 16 or pos + 8 + bsize > len(dec):
            break
        s2_recs.append((ev_id, dec[pos + 4 : pos + 8 + bsize]))
        pos += 8 + bsize
    tail = dec[pos:].rstrip(b"\x00")
    log(f"[S2] Parsed {len(s2_recs):,} / {old_live_count:,} existing live events.")

    shift = len(s1_recs)
    merged = bytearray()
    for i, body in enumerate(s1_recs, 1):
        merged.extend(struct.pack("<I", i) + body)
    for old_id, body in s2_recs:
        merged.extend(struct.pack("<I", old_id + shift) + body)

    hdr_patch = bytearray(dec[:ev_start])
    struct.pack_into("<I", hdr_patch, cap_off, old_cap + shift)
    struct.pack_into("<I", hdr_patch, count_off, old_live_count + shift)

    new_dec = bytearray(hdr_patch + merged + tail)
    new_zctt = zctt_pack(bytes(new_dec))
    prefix = raw[hdr_end:zpos]
    final = bytearray(raw[:hdr_end])
    struct.pack_into("<I", final, 4, (sec0_raw & 0x80000000) | (len(prefix) + len(new_zctt)))
    final.extend(prefix + new_zctt)
    est.write_bytes(final)
    log(f"[Done] Patched {est.name} ({len(final):,} bytes) with {shift:,} S1 events!")

    if make_zip:
        export_clean_zip(s2_dir, log=log)

def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext

    root = tk.Tk()
    root.title("MCSM S1 -> S2 Cross-Region Converter")
    root.geometry("620x450")
    s1_v, s2_v = tk.StringVar(), tk.StringVar()
    s1_s, s2_s = tk.IntVar(value=1), tk.IntVar(value=1)
    zip_v = tk.BooleanVar(value=True)

    def pick_s1():
        d = filedialog.askdirectory(title="Select Decrypted Season 1 Folder")
        if d:
            s1_v.set(d)
            for s in (4, 3, 2, 1):
                if list(Path(d).glob(f"_saveslot{s}_id_Page*.epage")):
                    s1_s.set(s)
                    break

    def pick_s2():
        d = filedialog.askdirectory(title="Select Decrypted Season 2 Folder")
        if d:
            s2_v.set(d)

    def write_log(msg):
        box.configure(state="normal")
        box.insert(tk.END, msg + "\n")
        box.see(tk.END)
        box.configure(state="disabled")

    def run():
        if not s1_v.get() or not s2_v.get():
            return messagebox.showwarning("Missing Folder", "Select both Season 1 and Season 2 folders.")
        box.configure(state="normal")
        box.delete("1.0", tk.END)
        box.configure(state="disabled")
        try:
            convert(Path(s1_v.get()), s1_s.get(), Path(s2_v.get()), s2_s.get(), zip_v.get(), write_log)
            messagebox.showinfo("Success", "Season 1 choices injected and clean zip exported!")
        except Exception as e:
            write_log(f"[ERROR] {e}")
            messagebox.showerror("Error", str(e))

    f = tk.Frame(root, padx=14, pady=12)
    f.pack(fill=tk.BOTH, expand=True)
    tk.Label(f, text="Season 1 Decrypted Folder:").grid(row=0, column=0, sticky="w")
    tk.Entry(f, textvariable=s1_v, width=52).grid(row=1, column=0, pady=2)
    tk.Button(f, text="Browse", command=pick_s1).grid(row=1, column=1, padx=6)
    tk.Label(f, text="S1 Slot:").grid(row=2, column=0, sticky="w")
    tk.Spinbox(f, from_=1, to=4, textvariable=s1_s, width=4).grid(row=2, column=0, padx=60, sticky="w")

    tk.Label(f, text="Season 2 Decrypted Folder:").grid(row=3, column=0, sticky="w", pady=(8, 0))
    tk.Entry(f, textvariable=s2_v, width=52).grid(row=4, column=0, pady=2)
    tk.Button(f, text="Browse", command=pick_s2).grid(row=4, column=1, padx=6)
    tk.Label(f, text="S2 Slot:").grid(row=5, column=0, sticky="w")
    tk.Spinbox(f, from_=1, to=4, textvariable=s2_s, width=4).grid(row=5, column=0, padx=60, sticky="w")
    tk.Checkbutton(f, text="Auto-create clean .zip next to S2 folder", variable=zip_v).grid(row=5, column=0, padx=130, sticky="w")

    tk.Button(f, text="Convert & Inject", command=run, bg="#2e7d32", fg="white", pady=5).grid(row=6, column=0, columnspan=2, sticky="ew", pady=10)
    box = scrolledtext.ScrolledText(f, height=10, state="disabled", font=("Monospace", 9))
    box.grid(row=7, column=0, columnspan=2, sticky="nsew")
    root.mainloop()

if __name__ == "__main__":
    if len(sys.argv) == 1:
        gui()
    else:
        ap = argparse.ArgumentParser(description="MCSM Season 1 -> Season 2 Save Converter")
        ap.add_argument("--s1", type=Path, required=True, help="Season 1 decrypted save folder")
        ap.add_argument("--s1-slot", type=int, default=1, choices=[1, 2, 3, 4])
        ap.add_argument("--s2", type=Path, required=True, help="Season 2 decrypted save folder")
        ap.add_argument("--s2-slot", type=int, default=1, choices=[1, 2, 3, 4])
        ap.add_argument("--no-zip", action="store_true", help="Skip creating the patched .zip archive")
        a = ap.parse_args()
        convert(a.s1, a.s1_slot, a.s2, a.s2_slot, make_zip=not a.no_zip)
