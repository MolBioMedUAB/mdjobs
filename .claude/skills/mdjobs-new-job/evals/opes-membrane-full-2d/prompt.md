---
tags: [mdjobs-new-job]
max_turns: 30
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

Set up a 2D OPES job on mirfakts for a membrane system, from the energy minimisation (a full run, no earlier state). The system is files/example.top, files/example.gro and files/example.ndx. Bias CVs: residues 2-7 and residues 8-13, barrier 100 kJ/mol, production 200 ns, replica 1. Package it as a tar.gz for the cluster.

Input files: files/example.top, files/example.gro, files/example.ndx
