# Changelog

## v1.0.0 (2026-12-06) — Initial Public Release

First public release of **`abaqus-optimi-skill`**, a standalone full-stack Abaqus FEA & user subroutine credibility audit skill and zero-dependency read-only CLI toolkit.

### Included Modules
- **Core Governance (`SKILL.md`)**: Four-state credibility gating (`BLOCK` / `WARN` / `PASS` / `NEED_DATA`), research rigor + computational pragmatism tiering, non-prescriptive subroutine audit rules, Pre-1~13 pre-submit checklist, and Post-1~8 post-solve verification pipeline.
- **8 Topic Reference Dictionaries (`references/01`–`08`)**:
  - Units, geometry clearances, surface smoothing, `*TIE` distortion, and shell normals (`01`);
  - Element locking, `C3D8I`/`ENHANCED` 15° skew sensitivity, `C3D10M`, and `SC8R` (`02`);
  - Contact discretization, overconstraints, static & explicit bolt preload, buckling/Riks, and PBC (`03`);
  - Composite static/ultimate/fatigue regimes, Cohesive Zone (`CZM`) 5-rule check & local refinement trade-offs, 3D `CELENT`, and symmetric ply pitfall (`04`);
  - Mass scaling tiers, explicit energy gates, `double=both`, implicit `STABILIZE`/`VF`/`*CONTROLS`, and deletion `INTERIOR` surfaces (`05`);
  - Force equilibrium, stress singularities, averaging overshoot, robust 3-grid GCI, and hidden Abaqus defaults (`06`);
  - User subroutine engineering audit: Standard vs Explicit 8 interface differences, single/double precision compatibility, `.inp`↔`.for` contract alignment, and fatigue cycle-jump traps (`07`);
  - Constitutive kernel audit: Voigt/tensor & `ROTSIG` closure, J2/Hill48/CPA return mapping, small-strain & finite-strain Kirchhoff `DDSDDE` FD verification, atomic rollback & `PNEWDT`, `KINC=0`, and `VUMAT` `EFFMOD`/deleted points (`08`).
- **6 Read-Only CLI Auditors (`scripts/`)**:
  - `audit_inp.py`: Streaming `.inp` auditor with `*INCLUDE` expansion, keyword continuation parsing, one-way `NLGEOM` inheritance, and per-node bolt preload `FIXED` state machine.
  - `audit_subroutine.py`: Fortran `.for`/`.f`/`.f90` auditor sharing `audit_inp` stream for per-material contract alignment, single/double precision compatibility, concurrency safety (`SAVE`/`DATA`/`COMMON`/`MODULE`), `*DEPVAR, DELETE` initialization, unit consistency, damage self-healing, and fatigue stepping.
  - `verify_ddsdde_fd.py`: Column-wise central & one-sided finite-difference auditor for `UMAT` `DDSDDE` (small-strain Cauchy & finite-strain Kirchhoff).
  - `audit_logs.py`: `.sta`/`.msg`/`.dat`/`.log` solver log diagnostic tool (Windows/Linux, full `package_dp + explicit_dp` precision check).
  - `audit_odb_credibility.py`: Abaqus Python read-only ODB energy balance, reaction sum, and cohesive damage verifier.
  - `calc_gci.py`: Robust 3-grid GCI calculator supporting non-uniform refinement ratios and NASA/NIST divergence/oscillation gating.
- **Verification & Documentation**: Automated 28-case regression suite (`tests/run_all_tests.py`), GitHub Actions CI (`.github/workflows/ci.yml`), bilingual `README.md` / `README.zh-CN.md`, authoritative `BIBLIOGRAPHY.md`, and MIT `LICENSE`.
