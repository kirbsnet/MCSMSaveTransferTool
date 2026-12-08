#!/usr/bin/env python3
"""Minecraft: Story Mode Save Transfer Tool v1.0.1."""

import argparse, datetime, shutil, struct, sys, zipfile, zlib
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
    return [r for p in pages for r in parse_s1_epage(p)]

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
    chunks = [
        zlib.compressobj(6, zlib.DEFLATED, -15).compress(raw[i * CHUNK_SIZE : (i + 1) * CHUNK_SIZE])
        + zlib.compressobj(6, zlib.DEFLATED, -15).flush()
        for i in range(nchunks)
    ]
    hdr = 12 + (nchunks + 1) * 8
    offs = [hdr]
    for c in chunks:
        offs.append(offs[-1] + len(c))
    return b"ZCTT" + struct.pack("<II", 0x10000, nchunks) + b"".join(struct.pack("<Q", o) for o in offs) + b"".join(chunks)

def fmt_ts(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

def make_clean_zip(s2_dir: Path, log=print):
    zp = s2_dir.parent / f"{s2_dir.name}_patched.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(s2_dir.rglob("*")):
            if item.is_file() and not item.name.endswith(".bak"):
                zf.write(item, item.relative_to(s2_dir))
    log(f"[Zip] Exported clean archive: {zp}")

def restore_backup(bak_path: Path, s2_dir: Path, s2_slot: int, make_zip=True, force=False, confirm_fn=None, log=print):
    if not bak_path.exists():
        raise FileNotFoundError(f"Backup file not found: {bak_path}")
    est = s2_dir / f"_Minecraft2_saveslot{s2_slot}_id.estore"
    if est.exists() and est.stat().st_mtime > bak_path.stat().st_mtime + 2.0 and not force:
        msg = f"Target save ({fmt_ts(est.stat().st_mtime)}) is NEWER than backup ({fmt_ts(bak_path.stat().st_mtime)})."
        log(f"[WARNING] {msg}")
        if confirm_fn and not confirm_fn(f"{msg}\n\nOverwrite newer save with this older backup anyway?"):
            raise RuntimeError("Restore cancelled by user.")
        if not confirm_fn:
            raise RuntimeError(f"{msg} Pass --force to overwrite anyway.")
    shutil.copy2(bak_path, est)
    log(f"[Restore] Restored {bak_path.name} -> {est}")
    if make_zip:
        make_clean_zip(s2_dir, log)

def convert(s1_dir: Path, s1_slot: int, s2_dir: Path, s2_slot: int, make_zip=True, log=print):
    s1_recs = collect_s1(s1_dir, s1_slot)
    log(f"[S1] Extracted {len(s1_recs):,} events from Slot {s1_slot}.")
    est = s2_dir / f"_Minecraft2_saveslot{s2_slot}_id.estore"
    if not est.exists():
        raise FileNotFoundError(f"Missing {est}")

    bak = s2_dir.parent / f"{s2_dir.name}_{est.name}.bak"
    if not bak.exists():
        shutil.copy2(est, bak)
        log(f"[Backup] Saved external backup to {bak}")
    else:
        log(f"[Backup] Existing backup kept at {bak.name} ({fmt_ts(bak.stat().st_mtime)})")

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
    count_off, ev_start = cap_off + 29, cap_off + 33
    old_live = struct.unpack_from("<I", dec, count_off)[0]

    pos, s2_recs = ev_start, []
    while pos + 20 <= len(dec) and len(s2_recs) < old_live:
        ev_id, _, bsize, _ = struct.unpack_from("<IIII", dec, pos)
        if ev_id == 0 or bsize < 16 or pos + 8 + bsize > len(dec):
            break
        s2_recs.append((ev_id, dec[pos + 4 : pos + 8 + bsize]))
        pos += 8 + bsize
    tail = dec[pos:].rstrip(b"\x00")
    log(f"[S2] Parsed {len(s2_recs):,} / {old_live:,} existing live events.")

    shift = len(s1_recs)
    merged = b"".join(struct.pack("<I", i) + b for i, b in enumerate(s1_recs, 1)) + b"".join(struct.pack("<I", oid + shift) + b for oid, b in s2_recs)
    hdr_patch = bytearray(dec[:ev_start])
    struct.pack_into("<I", hdr_patch, cap_off, old_cap + shift)
    struct.pack_into("<I", hdr_patch, count_off, old_live + shift)

    new_zctt = zctt_pack(bytes(hdr_patch) + merged + tail)
    prefix = raw[hdr_end:zpos]
    final = bytearray(raw[:hdr_end])
    struct.pack_into("<I", final, 4, (sec0_raw & 0x80000000) | (len(prefix) + len(new_zctt)))
    final.extend(prefix + new_zctt)
    est.write_bytes(final)
    log(f"[Done] Patched {est.name} ({len(final):,} bytes) with {shift:,} S1 events!")
    if make_zip:
        make_clean_zip(s2_dir, log)

def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext
    root = tk.Tk()
    root.title("Minecraft: Story Mode Save Transfer Tool v1.0.1")
    root.geometry("630x490")
    s1_v, s2_v, bak_v = tk.StringVar(), tk.StringVar(), tk.StringVar()
    s1_s, s2_s = tk.IntVar(value=1), tk.IntVar(value=1)
    zip_v, restore_mode = tk.BooleanVar(value=True), tk.BooleanVar(value=False)

    def pick_s1():
        if d := filedialog.askdirectory(title="Select Decrypted Season 1 Folder"):
            s1_v.set(d)
            for s in (4, 3, 2, 1):
                if list(Path(d).glob(f"_saveslot{s}_id_Page*.epage")):
                    s1_s.set(s); break

    def toggle_mode():
        state = "normal" if restore_mode.get() else "disabled"
        bak_entry.configure(state=state); bak_btn.configure(state=state)
        action_btn.configure(text="Restore Backup to S2" if restore_mode.get() else "Convert & Inject", bg="#b71c1c" if restore_mode.get() else "#2e7d32")

    def write_log(m):
        box.configure(state="normal"); box.insert(tk.END, m + "\n"); box.see(tk.END); box.configure(state="disabled")

    def run():
        box.configure(state="normal"); box.delete("1.0", tk.END); box.configure(state="disabled")
        try:
            if restore_mode.get():
                if not s2_v.get() or not bak_v.get():
                    return messagebox.showwarning("Missing Path", "Select both the Season 2 folder and the .bak file.")
                confirm = lambda m: messagebox.askyesno("Newer Save Warning", m)
                restore_backup(Path(bak_v.get()), Path(s2_v.get()), s2_s.get(), zip_v.get(), confirm_fn=confirm, log=write_log)
                messagebox.showinfo("Restored", "Backup restored cleanly!")
            else:
                if not s1_v.get() or not s2_v.get():
                    return messagebox.showwarning("Missing Folder", "Select both Season 1 and Season 2 folders.")
                convert(Path(s1_v.get()), s1_s.get(), Path(s2_v.get()), s2_s.get(), zip_v.get(), write_log)
                messagebox.showinfo("Success", "Season 1 choices injected!")
        except Exception as e:
            write_log(f"[NOTICE] {e}"); messagebox.showerror("Notice", str(e))

    f = tk.Frame(root, padx=14, pady=10); f.pack(fill=tk.BOTH, expand=True)
    tk.Checkbutton(f, text="Restore Mode (revert Season 2 slot from a .bak file)", variable=restore_mode, command=toggle_mode, font=("Sans", 9, "bold")).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
    tk.Label(f, text="Season 1 Decrypted Folder:").grid(row=1, column=0, sticky="w")
    tk.Entry(f, textvariable=s1_v, width=52).grid(row=2, column=0, pady=2)
    tk.Button(f, text="Browse", command=pick_s1).grid(row=2, column=1, padx=6)
    tk.Label(f, text="S1 Slot:").grid(row=3, column=0, sticky="w")
    tk.Spinbox(f, from_=1, to=4, textvariable=s1_s, width=4).grid(row=3, column=0, padx=60, sticky="w")

    tk.Label(f, text="Season 2 Decrypted Folder:").grid(row=4, column=0, sticky="w", pady=(6, 0))
    tk.Entry(f, textvariable=s2_v, width=52).grid(row=5, column=0, pady=2)
    tk.Button(f, text="Browse", command=lambda: s2_v.set(filedialog.askdirectory(title="Select Season 2 Folder") or s2_v.get())).grid(row=5, column=1, padx=6)
    tk.Label(f, text="S2 Slot:").grid(row=6, column=0, sticky="w")
    tk.Spinbox(f, from_=1, to=4, textvariable=s2_s, width=4).grid(row=6, column=0, padx=60, sticky="w")
    tk.Checkbutton(f, text="Auto-create clean .zip next to S2 folder", variable=zip_v).grid(row=6, column=0, padx=130, sticky="w")

    tk.Label(f, text="Backup (.bak) File (for Restore Mode):").grid(row=7, column=0, sticky="w", pady=(6, 0))
    bak_entry = tk.Entry(f, textvariable=bak_v, width=52, state="disabled"); bak_entry.grid(row=8, column=0, pady=2)
    bak_btn = tk.Button(f, text="Browse", state="disabled", command=lambda: bak_v.set(filedialog.askopenfilename(title="Select .bak File", filetypes=[("Backup files", "*.bak"), ("All files", "*.*")]) or bak_v.get())); bak_btn.grid(row=8, column=1, padx=6)

    action_btn = tk.Button(f, text="Convert & Inject", command=run, bg="#2e7d32", fg="white", pady=5); action_btn.grid(row=9, column=0, columnspan=2, sticky="ew", pady=8)
    box = scrolledtext.ScrolledText(f, height=9, state="disabled", font=("Monospace", 9)); box.grid(row=10, column=0, columnspan=2, sticky="nsew")
    root.mainloop()

if __name__ == "__main__":
    if len(sys.argv) == 1:
        gui()
    else:
        ap = argparse.ArgumentParser(description="MCSM Season 1 -> Season 2 Save Converter")
        ap.add_argument("--s1", type=Path); ap.add_argument("--s1-slot", type=int, default=1, choices=[1, 2, 3, 4])
        ap.add_argument("--s2", type=Path, required=True); ap.add_argument("--s2-slot", type=int, default=1, choices=[1, 2, 3, 4])
        ap.add_argument("--restore-bak", type=Path, help="Restore S2 slot from a specific .bak file instead of converting")
        ap.add_argument("--force", action="store_true", help="Force restore even if S2 save is newer than the backup")
        ap.add_argument("--no-zip", action="store_true")
        a = ap.parse_args()
        if a.restore_bak:
            restore_backup(a.restore_bak, a.s2, a.s2_slot, not a.no_zip, a.force)
        elif a.s1:
            convert(a.s1, a.s1_slot, a.s2, a.s2_slot, not a.no_zip)
        else:
            ap.error("Provide --s1 to convert, or --restore-bak <file> to restore.")
