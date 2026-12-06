# `abaqus-optimi-skill`

<p align="center">
  <strong>Full-Stack Abaqus FEA &amp; User Subroutine Credibility Audit Skill (AI Agent Skill + Zero-Dependency Read-Only CLI Toolkit)</strong>
</p>

<p align="center">
  <a href="README.md"><strong>English</strong></a> | <a href="README.zh-CN.md"><strong>简体中文</strong></a>
</p>

<p align="center">
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/release-v1.0.0%20(2026--12--06)-blue.svg" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B%20Stdlib-brightgreen.svg" alt="Python">
  <img src="https://img.shields.io/badge/Abaqus-Standard%20%26%20Explicit-orange.svg" alt="Abaqus">
</p>

> **Mission**: Stop trusting jobs just because Abaqus printed `THE ANALYSIS HAS COMPLETED SUCCESSFULLY`.  
> `abaqus-optimi-skill` is an independent **simulation governance, pre-submit trap detection, user subroutine auditing, and post-solve verification** skill designed for FEA engineers and AI coding agents.

---

## Feature Directory / Quick Navigation

1. **[Pre-Submit `.inp` Static Audit](#1-pre-submit-inp-static-audit)** — Derived units, assembly clearances, `*TIE` distortion, `C3D4`/`C3D8I`/`ENHANCED` locking & skew traps, contact (`S2S`/`SMALL SLIDING`/`UNSYMM`), bolt preload (`*PRE-TENSION SECTION` + `FIXED` & explicit thermal contraction), composites & Cohesive Zone (`CZM`), mass scaling, `*CONTROLS` relaxation.
2. **[User Subroutine Full-Stack Audit (`UMAT` / `VUMAT` / `USDFLD` / `VUSDFLD`)](#2-user-subroutine-full-stack-audit)** — Single/double precision compatibility, 72-column truncation, `SAVE`/`DATA`/`COMMON` concurrency hazards, `.inp`↔`.for` contract & unit alignment, `*DEPVAR, DELETE` slot initialization, self-healing detection, fatigue cycle-jump consistency, Voigt/tensor & `ROTSIG`, J2/Hill48/CPA return mapping, `KINC=0`/`EFFMOD`/`PNEWDT`.
3. **[Consistent Tangent `DDSDDE` Finite-Difference Verification](#3-ddsdde-finite-difference-verification)** — Column-wise central & one-sided FD audit distinguishing active-set switches and factor-of-2 shear errors, supporting both small-strain Cauchy and finite-strain Kirchhoff stress measures.
4. **[Post-Solve Logs, ODB Energy Gates & 3-Grid GCI](#4-post-solve-logs-odb-energy-gates--3-grid-gci)** — `.sta`/`.msg`/`.dat`/`.log` diagnostics (`double=both` vs mixed precision, SDI vs equilibrium cutbacks), ODB energy balance (`ALLKE`/`ALLAE`/`ALLSD`/`ALLVD`/`ALLCD`/`ETOTAL`), stress singularities, and robust non-uniform 3-grid GCI.
5. **[Design Principles](#design-principles)** — Four-state gating (`BLOCK` / `WARN` / `PASS` / `NEED_DATA`), research rigor with computational pragmatism, and non-prescriptive subroutine hazard reporting.
6. **[Repository Manifest & Quick Start](#repository-manifest)** — Complete file table, CLI usage, and AI Agent integration.

---

## Core Capabilities

### 1. Pre-Submit `.inp` Static Audit
- **Streaming Read-Only Parser (`scripts/audit_inp.py`)**: Expands `*INCLUDE` recursively (detecting cycles while allowing repeated includes and data-only includes), handles keyword continuations, tracks irreversible `NLGEOM=YES` inheritance, and validates per-bolt, per-step `*BOUNDARY, FIXED` state machines (including `OP=NEW` resets).
- **Domain Trap Dictionaries (`references/01`–`05`)**:
  - Units & geometry (`mm-N-MPa-tonne-s` derived quantities, surface geometric correction, shell normals);
  - Elements & hourglass control (`C3D4`, `C3D8I`/`ENHANCED` 15° skew collapse, `SC8R` vs `S4R`/`CPS4R`, `C3D10M`);
  - Contact, overconstraints & bolt preload (static `*PRE-TENSION SECTION`, explicit orthogonal uniaxial thermal contraction with series-stiffness calibration, buckling/Riks, PBC);
  - Composites & Cohesive Zone (`CZM` thickness/stiffness/process-zone length trade-offs, local `1–2 mm` peel-zone refinement with zero-thickness independent parts, 3D `CELENT`/`VUCHARLENGTH`, odd-ply `COMPOSITE, SYMMETRIC` pitfall);
  - Mass scaling tiers, explicit energy criteria, `*STATIC, STABILIZE`/`VF`, and element deletion `INTERIOR` surfaces.

### 2. User Subroutine Full-Stack Audit
- **Automated Cross-File Auditor (`scripts/audit_subroutine.py`)**: Shares the streaming `.inp` parser from `audit_inp.py` to audit `.for`/`.f`/`.f90` against `.inp` contracts per material:
  - Fixed-form 72-column truncation vs 73–80 card sequence columns, Tabs, non-ASCII characters;
  - Single & double precision compatibility (`vaba_param.inc`/`aba_param.inc`, hardcoded `REAL*4/8`, non-generic `DABS`/`DSQRT`, single-precision effective resolution limits);
  - Concurrency safety (mutable vs read-only `SAVE`, implicit static `DATA`, `COMMON`, `MODULE`, loop I/O);
  - Cross-file contract checks (`*DEPVAR`, `*USER MATERIAL, CONSTANTS`, `*USER DEFINED FIELD` & `DEPENDENCIES` across all material cards, `*DEPVAR, DELETE=k` `1.0` initialization, hardcoded strength/modulus unit consistency);
  - Damage self-healing detection, instantaneous degradation regularity, implicit fatigue `DTIME`/`TIME` stepping, and `UMAT` `PNEWDT`/`ROTSIG` checks.
- **Constitutive Kernel & Interface Dictionaries (`references/07`–`08`)**: Covers Standard vs Explicit 8 interface differences (`VUMAT` `(12, 23, 31)` shear order & tensor shear strain), Voigt/tensor closure, J2 radial return, Hill48 convexity & $R_{ij}$ vs Lankford $r$-values, non-associated CPA, `KINC=0` & zero-strain calls, `VUMAT` `EFFMOD` / deleted points / `strainInc(*,3)` / `enerInternNew`, atomic rollback, and 5-level V&V pyramid.

### 3. `DDSDDE` Finite-Difference Verification
- **`scripts/verify_ddsdde_fd.py`**: Audits full discrete stress-update mappings column by column using central and left/right one-sided finite differences. Automatically classifies `CENTER_MATCH`, `NON_SMOOTH_SWITCH` (hardening kinks / active-set transitions), `FACTOR_OF_TWO_ERROR` (engineering vs tensor shear factor), and `TANGENT_MISMATCH`. Supports both small-strain Cauchy and finite-strain Kirchhoff ($\frac{1}{J}\frac{\partial\Delta(J\boldsymbol{\sigma})}{\partial\Delta\boldsymbol{\varepsilon}}$) measures, and clearly distinguishes material-level `*USER MATERIAL, UNSYMM` from step-level `*STEP, UNSYMM=YES`.

### 4. Post-Solve Logs, ODB Energy Gates & 3-Grid GCI
- **Solver Log Diagnostics (`scripts/audit_logs.py`)**: Parses `.sta`/`.msg`/`.dat`/`.log` (Windows & Linux), verifies full `package_dp + explicit_dp` precision pairs, flags mixed precision even without `.sta`, distinguishes SDI contact chatter from equilibrium failures, and checks `WarnElemGContThickReduce`.
- **ODB Credibility Verifier (`scripts/audit_odb_credibility.py`)**: Runs under Abaqus Python (`readOnly=True`) to audit quasi-static & dynamic energy ratios (`ALLKE`, `ALLAE`, `ALLSD`, `ALLVD`, `ALLCD`, `ALLPW`, `ALLCW`, `ETOTAL` drift) with time-scale-adaptive matching, reaction sums, and cohesive `SDEG`/`STATUS`.
- **Robust 3-Grid GCI Calculator (`scripts/calc_gci.py`)**: Monotonic bisection solver for both uniform and non-uniform mesh refinement ratios ($r_{21} \neq r_{32}$), implementing NASA/NIST oscillation and general divergence gating without silent fallback.

---

## Design Principles

- **Four-State Credibility Placard**: Every check outputs `🔴 BLOCK`, `🟡 WARN`, `🟢 PASS`, or `⚪ NEED_DATA`. Missing evidence never passes silently.
- **Research Rigor + Computational Pragmatism**: Separates true physical/interface errors (`BLOCK`) from engineering scale compromises (`WARN` + actionable low-cost alternatives).
- **Non-Prescriptive Subroutine Auditing**: Reports objective hazards in existing subroutines without overriding user modeling choices; explicitly flags when severe structural defects require switching theory/methods.
- **Read-Only & Zero External Dependencies**: All static tools use Python 3.10+ standard library only and never mutate user models.

---

## Repository Manifest

| Path | Role | Entry / Usage |
| :--- | :--- | :--- |
| `SKILL.md` | Master AI agent routing guide, Pre-1~13 & Post-1~8 checklists | Loaded by AI Agent |
| `references/01_units_geometry_assembly.md` | Units, clearances, surface smoothing, Tie distortion, shell normals | Reference doc |
| `references/02_elements_mesh_traps.md` | Element locking, `C3D8I`/`ENHANCED` 15° skew, `C3D10M`, `SC8R` | Reference doc |
| `references/03_contact_tie_bolt_bc.md` | Contact, overconstraints, static & explicit bolt preload, buckling/Riks, PBC | Reference doc |
| `references/04_composites_cohesive_fatigue.md` | Composite regimes, CZM 5 rules & local refinement, 3D `CELENT`, symmetric plies | Reference doc |
| `references/05_solver_mass_scaling_softening.md` | Mass scaling, explicit energy gates, `double=both`, `STABILIZE`/`VF`, deletion | Reference doc |
| `references/06_postprocess_gci_defaults.md` | Equilibrium, singularities, averaging overshoot, GCI, hidden Abaqus defaults | Reference doc |
| `references/07_subroutine_engineering_audit.md` | Standard vs Explicit subroutine differences, `.inp`↔`.for` contract, fatigue | Reference doc |
| `references/08_umat_vumat_constitutive_audit.md` | Voigt/tensor, J2/Hill48/CPA return mapping, Kirchhoff FD, `PNEWDT`, `EFFMOD` | Reference doc |
| `scripts/audit_inp.py` | Read-only streaming `.inp` auditor | `python3 scripts/audit_inp.py <model.inp>` |
| `scripts/audit_subroutine.py` | Read-only Fortran subroutine & `.inp` contract auditor | `python3 scripts/audit_subroutine.py <sub.for> --inp <model.inp>` |
| `scripts/verify_ddsdde_fd.py` | `UMAT` `DDSDDE` finite-difference verifier | `python3 scripts/verify_ddsdde_fd.py <payload.json>` |
| `scripts/audit_logs.py` | `.sta`/`.msg`/`.dat`/`.log` solver log diagnostician | `python3 scripts/audit_logs.py <job_dir_or_sta>` |
| `scripts/audit_odb_credibility.py` | Abaqus Python ODB energy & damage verifier | `abaqus python scripts/audit_odb_credibility.py <job.odb>` |
| `scripts/calc_gci.py` | Robust 3-grid GCI calculator | `python3 scripts/calc_gci.py --n N1 N2 N3 --phi P1 P2 P3 --dim 3` |
| `tests/run_all_tests.py` | Automated 28-case regression suite (CI verified) | `python3 tests/run_all_tests.py` |
| `BIBLIOGRAPHY.md` | SIMULIA manuals, ASME/NASA/NIST V&V standards, and paper DOIs | Reference index |

---

## Quick Start

```bash
# Run full automated regression suite (28 tests, Python 3.10+ stdlib only)
python3 tests/run_all_tests.py

# Pre-submit .inp audit
python3 scripts/audit_inp.py path/to/model.inp

# Cross-file Fortran user subroutine + .inp audit
python3 scripts/audit_subroutine.py path/to/subroutine.for --inp path/to/model.inp

# UMAT DDSDDE finite-difference check (built-in self-test or custom JSON)
python3 scripts/verify_ddsdde_fd.py --self-test
python3 scripts/verify_ddsdde_fd.py path/to/fd_payload.json --tol 1e-4

# Solver log diagnosis (.sta / .msg / .dat / .log)
python3 scripts/audit_logs.py path/to/job_directory_or_sta

# 3-grid GCI convergence check
python3 scripts/calc_gci.py --n 53260 7330 106 --phi -5.381 -5.406 -5.360 --dim 3 --unstructured

# Post-solve ODB energy & damage verification (Abaqus Python)
abaqus python scripts/audit_odb_credibility.py path/to/job.odb
abaqus python scripts/audit_odb_credibility.py path/to/job.odb --dynamic
```

### AI Agent Skill Installation
Copy this repository into your agent's `skills/abaqus-optimi-skill/` folder. The agent automatically loads `SKILL.md` and on-demand topic references when reviewing Abaqus setups, user subroutines, solver logs, or ODB credibility.

---

**Keywords**: Abaqus, FEA, Finite Element Analysis, Verification and Validation (V&V), UMAT, VUMAT, USDFLD, VUSDFLD, DDSDDE, Finite Difference Tangent, Composite Progressive Damage, Cohesive Zone Model (CZM), Bolt Preload, Mass Scaling, Grid Convergence Index (GCI), AI Agent Skill.

## License

[MIT License](LICENSE)
