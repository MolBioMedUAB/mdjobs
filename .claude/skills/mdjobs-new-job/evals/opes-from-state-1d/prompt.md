---
tags: [mdjobs-new-job]
max_turns: 30
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

Set up a 1D OPES job on mirfakts. It should start from the unbiased run in ./files/source_run (it has unbiased.gro, unbiased.cpt, plumed_variant.txt and an mdp folder). The system is files/example.top, files/example.gro and files/example.ndx. Bias CV: residues 2-13 only, barrier 100 kJ/mol, production 200 ns, replica 2. Package it as a tar.gz for the cluster.

Input files: files/example.top, files/example.gro, files/example.ndx, files/source_run/
