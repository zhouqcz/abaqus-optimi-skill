#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
abaqus-optimi-skill v1.0 全量自动化回归测试套件（纯标准库，零外部依赖）
覆盖全部 6 个只读脚本的核心场景与对抗边界用例。
"""

import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SDIR = os.path.join(ROOT, 'scripts')
PY = sys.executable


def run_script(script, args):
    p = subprocess.run(
        [PY, '-B', os.path.join(SDIR, script)] + args,
        capture_output=True, text=True, encoding='utf-8', errors='replace'
    )
    return p.returncode, p.stdout + p.stderr


def main():
    td = tempfile.mkdtemp(prefix='abq_optimi_test_')
    passed = 0
    failed = 0

    def chk(name, cond, detail=''):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f'[PASS] {name}')
        else:
            failed += 1
            print(f'[FAIL] {name}' + (f' :: {detail}' if detail else ''))

    try:
        # 1. py_compile all scripts
        all_py = [os.path.join(SDIR, f) for f in sorted(os.listdir(SDIR)) if f.endswith('.py')]
        ok_compile = True
        for fp in all_py:
            try:
                py_compile.compile(fp, doraise=True)
            except Exception as e:
                ok_compile = False
                print('Compile error:', fp, e)
        chk('T01 py_compile all 6 scripts', ok_compile and len(all_py) == 6, f'count={len(all_py)}')

        # 2. calc_gci.py tests
        rc, out = run_script('calc_gci.py', ['--n', '6400', '1600', '400', '--phi', '1.01', '1.04', '1.16', '--dim', '2', '--structured'])
        chk('T02 GCI exact 2nd-order uniform', rc == 0 and '2.000' in out, out[:160])

        rc, out = run_script('calc_gci.py', ['--n', '9000', '4000', '1000', '--phi', '1.011111', '1.025', '1.10', '--dim', '2'])
        chk('T03 GCI exact 2nd-order non-uniform', rc == 0 and '2.00' in out, out[:160])

        rc, out = run_script('calc_gci.py', ['--n', '6400', '1600', '400', '--phi', '0.0', '0.01', '0.04', '--dim', '2'])
        chk('T04 GCI zero phi1 safe absolute error', rc == 0 and 'ZeroDivisionError' not in out, f'rc={rc}')

        rc, out = run_script('calc_gci.py', ['--n', '6400', '1600', '400', '--phi', '1.0', '1.0', '100.0', '--dim', '2'])
        chk('T05 GCI equal fine grids (1,1,100) WARN not PASS', 'WARN' in out, out[:160])

        rc, out = run_script('calc_gci.py', ['--n', '6400', '1600', '400', '--phi', '1.0', '1.1', '1.05', '--dim', '2'])
        chk('T06 GCI oscillatory convergence WARN', '振荡' in out, out[:160])

        rc, out = run_script('calc_gci.py', ['--n', '6400', '1600', '400', '--phi', '1.5', '1.1', '1.0', '--dim', '2'])
        chk('T07 GCI divergence BLOCK', rc != 0 and '发散' in out, f'rc={rc}')

        # 3. audit_inp.py tests
        inc_common = os.path.join(td, 'common_elem.inp')
        open(inc_common, 'w').write('1, 1, 2, 3, 4\n2, 2, 3, 4, 5\n')
        inp_rep = os.path.join(td, 'rep.inp')
        open(inp_rep, 'w').write(
            '*Element, type=C3D4\n*Include, input=common_elem.inp\n*Include, input=common_elem.inp\n'
        )
        rc, out = run_script('audit_inp.py', [inp_rep])
        chk('T08 audit_inp repeated & data-only *INCLUDE counts 4 C3D4', 'C3D4: 4' in out, out[:220])

        cyc_a = os.path.join(td, 'cyc_a.inp'); cyc_b = os.path.join(td, 'cyc_b.inp')
        open(cyc_a, 'w').write('*Include, input=cyc_b.inp\n')
        open(cyc_b, 'w').write('*Include, input=cyc_a.inp\n')
        rc, out = run_script('audit_inp.py', [cyc_a])
        chk('T09 audit_inp cyclic *INCLUDE catches INC-02 BLOCK', rc == 1 and 'INC-02' in out, f'rc={rc}')

        inp_nl = os.path.join(td, 'nl_bolt.inp')
        open(inp_nl, 'w').write("""*Material, name=M1
*Density
 1.4e-9,
*Pre-tension Section, surface=S1, node="RP, 1"
*Contact Pair, interaction=INT1, type=SURFACE  TO  SURFACE
 SLV, MST
*Step, name=S1, nlgeom=YES
*Static,
 0.1, 1.0
*Dload,
 E1, GRAV, 9.81, 0., 0., -1.
*EndStep
*Step, name=S2, nlgeom=NO
*Static
 0.1, 1.0
*Boundary, fixed,
 "RP, 1", 1, 1
*End Step
""")
        rc, out = run_script('audit_inp.py', [inp_nl])
        chk('T10 audit_inp trailing comma + quoted FIXED + *ENDSTEP + NLGEOM',
            ('UNI-02' in out) and ('BLT-01` | 🟢 PASS' in out) and ('STR-01' not in out) and ('CON-01' not in out) and ('GEO-01B' in out))

        inp_blt_bad = os.path.join(td, 'bolt_s3.inp')
        open(inp_blt_bad, 'w').write("""*Pre-tension Section, surface=S1, node=B1
*Step, name=S1
*Static
0.1, 1.0
*End Step
*Step, name=S2
*Static
0.1, 1.0
*End Step
*Step, name=S3
*Static
0.1, 1.0
*Boundary, fixed
 B1, 1, 1
*End Step
""")
        rc, out = run_script('audit_inp.py', [inp_blt_bad])
        chk('T11 audit_inp bolt missing FIXED in Step-2 catches BLT-01 BLOCK', rc == 1 and 'BLT-01' in out, f'rc={rc}')

        # 4. audit_logs.py tests
        lg_mix = os.path.join(td, 'mix.log')
        open(lg_mix, 'w').write('Run package_dp.exe\nRun explicit.exe\n')
        rc, out = run_script('audit_logs.py', [lg_mix])
        chk('T12 audit_logs catches mixed precision without .sta', rc == 1 and '混用' in out, f'rc={rc}')

        lg_ok = os.path.join(td, 'okjob.log'); st_ok = os.path.join(td, 'okjob.sta')
        open(lg_ok, 'w').write('Run package_dp.exe\nRun explicit_dp.exe\nAbaqus JOB okjob COMPLETED\n')
        open(st_ok, 'w').write('Abaqus/Explicit 2026\n        1  1.0E-03 1.0E-03 00:00:01 1.0E-06  1  0.0 0.0 0.0\nTHE ANALYSIS HAS COMPLETED SUCCESSFULLY\n')
        rc, out = run_script('audit_logs.py', [st_ok])
        chk('T13 audit_logs pure double=both PASS', rc == 0 and '完整启用双精度' in out, f'rc={rc}')

        # 5. audit_subroutine.py tests
        sub_bad = os.path.join(td, 'bad_sub.for'); inp_sub = os.path.join(td, 'sub_model.inp')
        open(sub_bad, 'w').write("""      subroutine vumat(nblock,ndir,nshr,nstatev,nfieldv,nprops,
     * stepTime,totalTime,dt,props,stressOld,stateOld,stressNew,stateNew,
     * enerInternNew)
      include 'vaba_param.inc'
      real*8 work(6)
      data cnt /0/
      parameter(Xt=6.0e8, tol=1.0d-11)
      cnt = cnt + 1
      x = dabs(props(10))
      work(7) = x
      if (x .gt. Xt) then
         dmg = 0.8
      else
         dmg = 0.0
      endif
      stateNew(1, 1) = 0.0
      return
      end
""")
        open(inp_sub, 'w').write("""*Material, name=M1
*Density
 1.4e-9,
*User Material, constants=4
 1., 2., 3., 4.
*Depvar, delete=1
 5,
*Initial Conditions, type=SOLUTION
 ALL, 0.0, 1.0
*Step
*Dynamic, Explicit
, 0.01
*End Step
""")
        rc, out = run_script('audit_subroutine.py', [sub_bad, '--inp', inp_sub])
        for code_id in ('SUB-F02B', 'SUB-F02C', 'SUB-F02D', 'SUB-F03', 'SUB-F05C', 'SUB-F08', 'SUB-F10', 'SUB-X03', 'SUB-X06', 'SUB-X07'):
            chk(f'T14 audit_subroutine catches {code_id}', code_id in out)

        sub_pl = os.path.join(td, 'pl_usdfld.for'); inp_pl = os.path.join(td, 'pl_usdfld.inp')
        open(sub_pl, 'w').write("""      subroutine usdfld(field,statev,pnewdt,direct,t,celent,time,dtime)
      include 'aba_param.inc'
      do k = 1, 3
         if (k .eq. 2) cycle
      enddo
      dn = 50.0d0 * time(1)
      field(1) = 1.0d0
      field(2) = 0.0d0
      statev(1) = dn
      return
      end
""")
        open(inp_pl, 'w').write("""*Material, name=STEEL_P
*Elastic
 210000., 0.3
*Plastic, dependencies=2
 400., 0., , 0., 0.
*Depvar
 2,
*User Defined Field
*Step
*Static
 0.1, 1.0
*End Step
""")
        rc, out = run_script('audit_subroutine.py', [sub_pl, '--inp', inp_pl])
        chk('T15 audit_subroutine accepts *PLASTIC dependencies & TIME(1)', rc == 0 and '`SUB-X02` | 🟢 PASS' in out and '`SUB-F09` | ⚪ NEED_DATA' in out, f'rc={rc}')

        # 6. verify_ddsdde_fd.py tests
        rc, out = run_script('verify_ddsdde_fd.py', ['--self-test'])
        chk('T16 verify_ddsdde_fd --self-test PASS', rc == 0 and 'SELF-TEST PASS' in out, f'rc={rc}')

        fd_fs = os.path.join(td, 'fd_fs.json')
        json.dump({
            'ntens': 2, 'ndi': 1, 'h': 1e-7, 'finite_strain': True,
            'ddsdde': [[1, 0], [0, 1]], 'stress_plus': [[1e-7, 0], [0, 1e-7]], 'stress_minus': [[-1e-7, 0], [0, -1e-7]]
        }, open(fd_fs, 'w'))
        rc, out = run_script('verify_ddsdde_fd.py', [fd_fs])
        chk('T17 verify_ddsdde_fd finite_strain without J -> NEED_DATA', rc == 2 and 'NEED_DATA' in out, f'rc={rc}')

        fd_nan = os.path.join(td, 'fd_nan.json')
        json.dump({
            'ntens': 2, 'ndi': 1, 'h': 1e-7, 'stress_base': [float('nan'), 0.0],
            'ddsdde': [[1, 0], [0, 1]], 'stress_plus': [[1e-7, 0], [0, 1e-7]], 'stress_minus': [[-1e-7, 0], [0, -1e-7]]
        }, open(fd_nan, 'w'))
        rc, out = run_script('verify_ddsdde_fd.py', [fd_nan])
        chk('T18 verify_ddsdde_fd NaN in stress_base rejected cleanly', rc == 2 and 'NaN' in out, f'rc={rc}')

        # 7. audit_odb_credibility.py time-alignment unit check (without requiring odbAccess)
        src_odb = open(os.path.join(SDIR, 'audit_odb_credibility.py'), encoding='utf-8').read()
        ns = {}
        exec(compile(src_odb[src_odb.index('def max_ratio_after_startup'):src_odb.index('def audit_odb')], 'odb_u', 'exec'), ns)
        r_no, t_no = ns['max_ratio_after_startup']([(2.0, 10.0)], [(0.0, 100.0), (1e-5, 200.0)])
        r_ok, t_ok = ns['max_ratio_after_startup']([(1e-5, 10.0)], [(0.0, 1.0), (1e-5, 200.0)])
        chk('T19 audit_odb_credibility non-overlapping->None & micro-time exact match',
            (r_no is None and t_no is None) and (r_ok is not None and abs(r_ok - 0.05) < 1e-9),
            f'no=({r_no},{t_no}), ok=({r_ok},{t_ok})')

    finally:
        shutil.rmtree(td, ignore_errors=True)

    print('\n========================================')
    print(f'REGRESSION SUITE RESULT: {passed} PASS / {failed} FAIL (Total {passed + failed})')
    print('========================================')
    sys.exit(0 if failed == 0 else 1)


if __name__ == '__main__':
    main()
