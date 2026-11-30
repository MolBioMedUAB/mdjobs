#!/usr/bin/env python3
"""Prints the six Fe(III) ligand distances (A) from a .gro (MCPB site: HD1/HD2/HD3 NE2, AN1 OD1, IE1 O, WT1 OW)."""
import sys
import numpy as np
lines = open(sys.argv[1]).read().splitlines()
n = int(lines[1])
rows = [(l[5:10].strip(), l[10:15].strip(), [float(l[20:28]), float(l[28:36]), float(l[36:44])]) for l in lines[2:2 + n]]
b = [float(x) for x in lines[2 + n].split()]
box = np.zeros((3, 3)); box[0, 0], box[1, 1], box[2, 2] = b[0], b[1], b[2]
if len(b) == 9:
    box[0, 1], box[0, 2], box[1, 0], box[1, 2], box[2, 0], box[2, 1] = b[3], b[4], b[5], b[6], b[7], b[8]
want = [('HD1', 'NE2'), ('HD2', 'NE2'), ('HD3', 'NE2'), ('AN1', 'OD1'), ('IE1', 'O'), ('WT1', 'OW')]
fe = next(np.array(x) for r, a, x in rows[:11000] if r == 'FE1')
out = []
for rn, an in want:
    x = np.array(next(x for r, a, x in rows[:11000] if r == rn and a == an))
    d = x - fe
    # minimum image (the bond is ~2 A, so a few passes over the box vectors are enough)
    for _ in range(2):
        for v in box:
            d = d - v * np.round(np.dot(d, v) / np.dot(v, v)) if np.dot(v, v) > 0 else d
    out.append(f'{rn}:{an} {np.linalg.norm(d) * 10:.2f}')
print('[Fe site] ' + ', '.join(out))
