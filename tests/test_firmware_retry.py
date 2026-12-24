"""Execute the workflow's real shell with a stub make to test retry semantics."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]


class Retry(unittest.TestCase):
    def test_explicit_retry_diagnostics_and_exit(self):
        workflow=yaml.load((ROOT/".github/workflows/build-multi-platform.yml").read_text(),Loader=yaml.BaseLoader)
        source=next(s["run"] for s in workflow["jobs"]["build"]["steps"] if s["name"]=="Compile firmware")
        source=source.replace("${{ matrix.value.RELEASE_PREFIX }}","LEDE").replace("${{ matrix.value.CONFIG_NAME }}","x86_64")
        for parallel,single,expected in ((0,0,0),(2,0,0),(2,2,2)):
            with self.subTest(parallel=parallel,single=single), tempfile.TemporaryDirectory() as d:
                work=Path(d)
                (work/"openwrt").mkdir()
                bindir=work/"bin"; bindir.mkdir()
                fake=bindir/"make"
                fake.write_text("""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$CALLS"
if [[ " $* " == *" -j1 V=s "* ]]; then
  exit "$SINGLE"
fi
echo original-parallel-diagnostic
exit "$PARALLEL"
""")
                fake.chmod(0o755)
                nproc=bindir/"nproc"; nproc.write_text("#!/bin/sh\necho 4\n"); nproc.chmod(0o755)
                calls=work/"calls"
                env={**os.environ,"PATH":str(bindir)+os.pathsep+os.environ["PATH"],"CALLS":str(calls),
                     "PARALLEL":str(parallel),"SINGLE":str(single)}
                result=subprocess.run(["bash","-e","-o","pipefail","-c",source],cwd=work,env=env,capture_output=True,text=True)
                self.assertEqual(result.returncode,expected,result.stdout+result.stderr)
                self.assertIn("original-parallel-diagnostic",result.stdout)
                self.assertEqual(result.stdout.count("::warning::"),int(parallel!=0))
                self.assertEqual(calls.read_text().splitlines(),["CCACHE_COMPILERCHECK=content -j4"]+
                    (["CCACHE_COMPILERCHECK=content -j1 V=s"] if parallel else []))
